"""Проверки реальных HTTP-маршрутов и транзакций на временной SQLite БД."""
import unittest
from unittest.mock import patch, AsyncMock

import httpx
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.database import Base, get_db
from app.models import User, AdminAudit, Portfolio, RefreshToken
from app.routers import admin, auth, users, maintenance
from app.utils.security import create_access_token, create_refresh_token, get_password_hash, verify_password


class AdminApiTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with self.sessions() as db:
            db.add_all([
                User(id=1, username="admin", email="admin@example.com", role="admin",
                     hashed_password=get_password_hash("admin-password"), is_active=True, is_verified=True),
                User(id=2, username="regular", email="regular@example.com", role="user",
                     hashed_password=get_password_hash("regular-password"), is_active=True, is_verified=True),
                User(id=3, username="pending", email="pending@example.com", role="user",
                     hashed_password="unused", is_active=True, is_verified=False, verification_token="pending-token"),
            ])
            await db.commit()
        self.app = FastAPI()
        for router in (admin.router, auth.router, users.router, maintenance.router):
            self.app.include_router(router, prefix="/api")

        async def override_db():
            async with self.sessions() as db:
                yield db
        self.app.dependency_overrides[get_db] = override_db
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://test")

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.engine.dispose()

    def headers(self, uid=1):
        return {"Authorization": f"Bearer {create_access_token({'sub': str(uid)})}"}

    async def test_admin_routes_reject_regular_and_unauthenticated_users(self):
        for method, url, body in [
            ("GET", "/api/admin/users", None), ("GET", "/api/admin/overview", None),
            ("GET", "/api/admin/audit", None), ("GET", "/api/admin/sync", None),
            ("POST", "/api/admin/sync", None),
            ("PUT", "/api/admin/sync/schedule", {"enabled": True}),
            ("POST", "/api/admin/users", {"username": "attack", "email": "attack@example.com", "password": "password123"}),
            ("PATCH", "/api/admin/users/1", {"role": "user"}),
        ]:
            with self.subTest(method=method, url=url):
                r = await self.client.request(method, url, headers=self.headers(2), json=body)
                self.assertEqual(r.status_code, 403, r.text)
                r = await self.client.request(method, url, json=body)
                self.assertIn(r.status_code, (401, 403), r.text)

    async def test_registration_cannot_set_role(self):
        r = await self.client.post("/api/auth/register", json={
            "username": "escalation", "email": "escalation@example.com", "password": "password123", "role": "admin",
        })
        self.assertEqual(r.status_code, 422)
        async with self.sessions() as db:
            self.assertIsNone(await db.scalar(select(User).where(User.username == "escalation")))

    async def test_registration_defaults_to_user(self):
        with patch("app.services.auth_service.EmailService.send_registration_verification", return_value=False):
            r = await self.client.post("/api/auth/register", json={
                "username": "newuser", "email": "newuser@example.com", "password": "password123",
            })
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json()["role"], "user")

    async def test_users_search_filters_pagination_and_no_secrets(self):
        r = await self.client.get("/api/admin/users", params={"role": "user", "verified": False, "q": "pending", "page_size": 1}, headers=self.headers())
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["total"], 1)
        self.assertEqual(r.json()["items"][0]["username"], "pending")
        self.assertNotIn("hashed_password", r.text)
        self.assertNotIn("verification_token", r.text)
        r = await self.client.get("/api/admin/users?q=%25", headers=self.headers())
        self.assertEqual(r.json()["total"], 0)
        r = await self.client.get("/api/admin/users?page=0", headers=self.headers())
        self.assertEqual(r.status_code, 422)

    async def test_create_technical_admin_and_conflict(self):
        payload = {"username": "techadmin", "email": "tech@example.com", "password": "password123", "role": "admin"}
        r = await self.client.post("/api/admin/users", json=payload, headers=self.headers())
        self.assertEqual(r.status_code, 201, r.text)
        self.assertTrue(r.json()["is_verified"])
        async with self.sessions() as db:
            user = await db.get(User, r.json()["id"])
            self.assertTrue(verify_password(payload["password"], user.hashed_password))
            self.assertIsNone(await db.scalar(select(Portfolio).where(Portfolio.user_id == user.id)))
            self.assertEqual((await db.scalar(select(AdminAudit))).action, "user.created")
        r = await self.client.post("/api/admin/users", json=payload, headers=self.headers())
        self.assertEqual(r.status_code, 409)

    async def test_confirm_email_and_audit(self):
        r = await self.client.patch("/api/admin/users/3", json={"is_verified": True}, headers=self.headers())
        self.assertEqual(r.status_code, 200, r.text)
        async with self.sessions() as db:
            self.assertIsNone((await db.get(User, 3)).verification_token)
        r = await self.client.get("/api/admin/audit", headers=self.headers())
        entry = r.json()["items"][0]
        self.assertEqual(entry["actor_id"], 1)
        self.assertEqual(entry["target_user_id"], 3)
        self.assertEqual(entry["changes"]["is_verified"], {"before": False, "after": True})

    async def test_blocking_revokes_access_and_refresh(self):
        login = await self.client.post("/api/auth/login", json={"email": "regular@example.com", "password": "regular-password"})
        self.assertEqual(login.status_code, 200, login.text)
        r = await self.client.patch("/api/admin/users/2", json={"is_active": False}, headers=self.headers())
        self.assertEqual(r.status_code, 200, r.text)
        r = await self.client.get("/api/users/me", headers={"Authorization": f"Bearer {login.json()['access_token']}"})
        self.assertEqual(r.status_code, 403)
        r = await self.client.post("/api/auth/refresh", json={"refresh_token": login.json()["refresh_token"]})
        self.assertEqual(r.status_code, 401)
        async with self.sessions() as db:
            self.assertIsNone(await db.scalar(select(RefreshToken).where(RefreshToken.user_id == 2)))

    async def test_cannot_revoke_own_access(self):
        for updates in ({"role": "user"}, {"is_active": False}, {"is_verified": False}):
            r = await self.client.patch("/api/admin/users/1", json=updates, headers=self.headers())
            self.assertEqual(r.status_code, 409, r.text)

    async def test_role_changes_take_effect_for_existing_jwt(self):
        r = await self.client.patch("/api/admin/users/2", json={"role": "admin"}, headers=self.headers())
        self.assertEqual(r.status_code, 200, r.text)
        r = await self.client.get("/api/admin/users", headers=self.headers(2))
        self.assertEqual(r.status_code, 200)
        r = await self.client.patch("/api/admin/users/2", json={"role": "user"}, headers=self.headers())
        self.assertEqual(r.status_code, 200)
        r = await self.client.get("/api/admin/users", headers=self.headers(2))
        self.assertEqual(r.status_code, 403)

    async def test_refresh_token_cannot_authorize_api(self):
        r = await self.client.get("/api/admin/users", headers={"Authorization": f"Bearer {create_refresh_token({'sub': '1'})}"})
        self.assertEqual(r.status_code, 401)

    async def test_invalid_updates_rejected(self):
        for body in ({"role": "superadmin"}, {"is_active": None}, {}, {"password": "newpassword"}):
            r = await self.client.patch("/api/admin/users/2", json=body, headers=self.headers())
            self.assertEqual(r.status_code, 422, r.text)

    async def test_unverified_admin_has_no_access(self):
        async with self.sessions() as db:
            user = await db.get(User, 3)
            user.role = "admin"
            await db.commit()
        r = await self.client.get("/api/admin/users", headers=self.headers(3))
        self.assertEqual(r.status_code, 403)

    async def test_revoking_verification_prevents_legacy_bypass(self):
        r = await self.client.patch("/api/admin/users/2", json={"is_verified": False}, headers=self.headers())
        self.assertEqual(r.status_code, 200, r.text)
        r = await self.client.get("/api/users/me", headers=self.headers(2))
        self.assertEqual(r.status_code, 403)

    async def test_overview_reports_real_counts_and_no_configuration_secrets(self):
        with patch.object(admin.Redis, "from_url") as factory:
            factory.return_value.ping = AsyncMock(return_value=True)
            factory.return_value.aclose = AsyncMock()
            r = await self.client.get("/api/admin/overview", headers=self.headers())
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["counts"]["users"], 3)
        self.assertEqual(r.json()["counts"]["admins"], 1)
        self.assertTrue(r.json()["services"]["redis"])
        self.assertNotIn("SMTP_PASSWORD", r.text)
        self.assertNotIn("SECRET_KEY", r.text)

    async def test_sync_requires_admin_and_conflict_is_reported(self):
        r = await self.client.get("/api/maintenance/moex-full-sync/status", headers=self.headers(2))
        self.assertEqual(r.status_code, 403)
        with patch.object(admin.sync, "schedule_manual_full_sync", return_value=(True, "started")):
            r = await self.client.post("/api/admin/sync", headers=self.headers())
            self.assertEqual(r.status_code, 202, r.text)
        with patch.object(admin.sync, "schedule_manual_full_sync", return_value=(False, "already_running")):
            r = await self.client.post("/api/admin/sync", headers=self.headers())
            self.assertEqual(r.status_code, 409)

    async def test_nightly_sync_uses_saved_setting_without_restart(self):
        overview_url = "/api/admin/overview"
        schedule_url = "/api/admin/sync/schedule"
        headers = self.headers()
        with (
            patch.object(admin.settings, "DATA_SYNC_ENABLED", False),
            patch.object(admin.settings, "DATA_SYNC_AT", "03:15"),
            patch.object(admin.Redis, "from_url") as redis,
            patch.object(admin.sync, "AsyncSessionLocal", self.sessions),
            patch.object(admin.sync, "_run_full_data_sync_impl", AsyncMock()) as importer,
        ):
            redis.return_value.ping = AsyncMock(return_value=True)
            redis.return_value.aclose = AsyncMock()

            initial = await self.client.get(overview_url, headers=headers)
            self.assertFalse(initial.json()["sync_enabled"])
            self.assertEqual(initial.json()["sync_at"], "03:15")
            self.assertFalse(await admin.sync.run_full_data_sync(scheduled=True))
            importer.assert_not_awaited()

            invalid = await self.client.put(schedule_url, headers=headers, json={"enabled": "true"})
            self.assertEqual(invalid.status_code, 422)
            enabled = await self.client.put(schedule_url, headers=headers, json={"enabled": True})
            self.assertEqual(enabled.status_code, 200, enabled.text)
            self.assertTrue(enabled.json()["enabled"])
            self.assertTrue((await self.client.get(overview_url, headers=headers)).json()["sync_enabled"])
            self.assertTrue(await admin.sync.run_full_data_sync(scheduled=True))
            importer.assert_awaited_once()

            with patch.object(admin.settings, "DATA_SYNC_ENABLED", True):
                disabled = await self.client.put(schedule_url, headers=headers, json={"enabled": False})
                self.assertEqual(disabled.status_code, 200, disabled.text)
                self.assertFalse((await self.client.get(overview_url, headers=headers)).json()["sync_enabled"])
                self.assertFalse(await admin.sync.run_full_data_sync(scheduled=True))
                importer.assert_awaited_once()
            self.assertTrue(await admin.sync.run_full_data_sync())

        audit = await self.client.get("/api/admin/audit", headers=headers)
        entry = audit.json()["items"][0]
        self.assertEqual(entry["actor_id"], 1)
        self.assertEqual(entry["action"], "sync.schedule_updated")
        self.assertEqual(entry["changes"], {"enabled": False})


if __name__ == "__main__":
    unittest.main()
