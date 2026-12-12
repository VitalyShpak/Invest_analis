from sqlalchemy import Boolean, CheckConstraint, Column, Integer

from app.database import Base


class DataSyncSchedule(Base):
    """Единственная запись хранит выбор администратора для ночной синхронизации."""

    __tablename__ = "data_sync_schedule"
    __table_args__ = (CheckConstraint("id = 1", name="ck_data_sync_schedule_singleton"),)

    id = Column(Integer, primary_key=True)
    enabled = Column(Boolean, nullable=False)
