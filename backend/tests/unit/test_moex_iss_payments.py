import unittest
from unittest.mock import AsyncMock, call, patch

from app.models.payments import PaymentType
from app.moex_iss import MOEXImportError
from app.scripts import load_market_payments as payments
from app.services import scheduled_data_sync_service as sync


def table(columns, rows):
    return {"columns": columns, "data": rows}


class MoexIssPaymentsTest(unittest.IsolatedAsyncioTestCase):
    async def test_coupons_and_amortizations_follow_iss_cursors(self):
        page_one = {
            "coupons": table(["coupondate", "value"], [["2026-03-01", 10]]),
            "amortizations": table(["amortdate", "value"], [["2026-09-01", 100]]),
            "coupons.cursor": table(["INDEX", "TOTAL", "PAGESIZE"], [[0, 3, 1]]),
            "amortizations.cursor": table(["INDEX", "TOTAL", "PAGESIZE"], [[0, 1, 1]]),
        }
        page_two = {
            "coupons": table(["coupondate", "value"], [["2026-09-01", 20]]),
            "amortizations": table(["amortdate", "value"], []),
            "coupons.cursor": table(["INDEX", "TOTAL", "PAGESIZE"], [[1, 3, 1]]),
        }
        page_three = {
            "coupons": table(["coupondate", "value"], [["2027-03-01", 30]]),
            "amortizations": table(["amortdate", "value"], []),
            "coupons.cursor": table(["INDEX", "TOTAL", "PAGESIZE"], [[2, 3, 1]]),
        }
        fake_fetch = AsyncMock(side_effect=[page_one, page_two, page_three])
        with patch.object(payments, "fetch_iss_json", fake_fetch), patch.object(payments, "REQUEST_DELAY_SECONDS", 0):
            rows = await payments.fetch_bond_payments(None, "BOND")
        self.assertEqual([kind for kind, _ in rows], [PaymentType.COUPON, PaymentType.AMORTIZATION,
                                                     PaymentType.COUPON, PaymentType.COUPON])
        self.assertTrue(fake_fetch.await_args.args[1].endswith("&start=2"))

    async def test_dividend_response_without_table_fails_instead_of_reporting_success(self):
        fake_fetch = AsyncMock(return_value={"description": table(["name"], [["SBER"]])})
        with patch.object(payments, "fetch_iss_json", fake_fetch), patch.object(payments, "REQUEST_DELAY_SECONDS", 0):
            with self.assertRaisesRegex(MOEXImportError, "dividends"):
                await payments.load_dividends_for_stocks(None, None, [(1, "SBER", "Сбербанк")])

    async def test_fund_load_continues_after_an_unavailable_ticker(self):
        db = AsyncMock()
        fund_rows = [{"registryclosedate": "2026-03-01", "value": 10}]
        fetch = AsyncMock(side_effect=[None, fund_rows])
        save = AsyncMock(return_value="inserted")
        with (
            patch.object(payments, "fetch_dividend_rows", fetch),
            patch.object(payments, "upsert_dividend", save),
            patch.object(payments, "REQUEST_DELAY_SECONDS", 0),
        ):
            with self.assertRaisesRegex(MOEXImportError, "для 1 из 2 инструментов"):
                await payments.load_dividends_for_stocks(
                    db, None, [(1, "SBMX", "Фонд 1"), (2, "EQMX", "Фонд 2")],
                    payment_type=PaymentType.FUND_DISTRIBUTION,
                )
        self.assertEqual(fetch.await_args_list, [call(None, "SBMX"), call(None, "EQMX")])
        save.assert_awaited_once_with(db, 2, "EQMX", "Фонд 2", fund_rows[0], PaymentType.FUND_DISTRIBUTION)
        db.commit.assert_awaited_once()

    async def test_manual_sync_reports_partial_completion(self):
        with (
            patch.object(sync, "_manual_sync_task", None),
            patch.object(sync, "run_full_data_sync", AsyncMock(side_effect=sync.PartialSyncError("Выплаты недоступны"))),
        ):
            self.assertEqual(sync.schedule_manual_full_sync(), (True, "started"))
            with self.assertRaises(sync.PartialSyncError):
                await sync._manual_sync_task
            self.assertEqual(sync.get_manual_sync_status(), {
                "running": False, "state": "completed_with_errors", "error": "Выплаты недоступны",
            })

    async def test_nightly_scheduler_is_started_when_default_is_disabled(self):
        with (
            patch.object(sync.settings, "DATA_SYNC_ENABLED", False),
            patch.object(sync, "data_sync_scheduler_loop", AsyncMock()) as loop,
        ):
            await sync.start_data_sync_scheduler()
            loop.assert_awaited_once()
