from sqlalchemy import Column, Integer, String, DateTime, JSON
from sqlalchemy.sql import func

from app.database import Base


class AdminAudit(Base):
    __tablename__ = "admin_audit"

    id = Column(Integer, primary_key=True)
    actor_id = Column(Integer, nullable=False, index=True)
    actor_username = Column(String(100), nullable=False)
    target_user_id = Column(Integer, nullable=True)
    action = Column(String(64), nullable=False)
    changes = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
