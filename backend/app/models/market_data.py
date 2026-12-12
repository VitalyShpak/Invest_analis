from typing import Optional

from sqlalchemy import Column, Integer, BigInteger, String, DateTime, Float, Boolean, Text, Enum as SQLEnum
from sqlalchemy.sql import func
from sqlalchemy.orm import relationship
import enum

from app.database import Base

# Import AssetClass first to avoid circular reference
from app.models.portfolio import AssetClass


class DataSource(str, enum.Enum):
    MOEX = "moex"
    MANUAL = "manual"


class MarketData(Base):
    __tablename__ = "market_data"

    id = Column(Integer, primary_key=True, index=True)
    ticker = Column(String(20), unique=True, index=True, nullable=False)
    # Полное наименование с MOEX (SECNAME), может быть длиннее краткого SHORTNAME
    name = Column(String(512), nullable=False)
    asset_class = Column(SQLEnum(AssetClass), nullable=False)
    
    # Идентификаторы
    isin = Column(String(12), index=True, nullable=True)  # ISIN код инструмента
    secid = Column(String(50), nullable=True)  # SecID от MOEX
    
    # Current price data
    last_price = Column(Float)
    open_price = Column(Float)  # Цена открытия текущей сессии
    prev_close = Column(Float)  # Цена закрытия предыдущей сессии
    high_price = Column(Float)
    low_price = Column(Float)
    close_price = Column(Float)
    # Объём торгов MOEX может превышать предел INTEGER (2 147 483 647).
    volume = Column(BigInteger)
    
    # Currency
    currency = Column(String(3), default="RUB")
    
    # Metadata
    source = Column(SQLEnum(DataSource), default=DataSource.MOEX)
    is_tradable = Column(Boolean, default=True)
    
    # Тексты в БД: company_description — развёрнутое описание эмитента/контекста (3–4 предложения);
    # description — опционально, короткая служебная строка (если понадобится).
    description = Column(Text)
    company_description = Column(Text)
    sector = Column(String(100))
    country = Column(String(50))
    
    # Cache metadata
    last_updated = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    cache_expires = Column(DateTime(timezone=True), nullable=True)
    
    # Historical data (stored as JSON string for simplicity)
    price_history = Column(Text)  # JSON array of {date, price}
    
    # Связь с выплатами
    payments = relationship("Payment", back_populates="market_data")
    daily_prices = relationship(
        "SecurityDailyPrice",
        back_populates="market_data",
        cascade="all, delete-orphan",
    )

    def _reference_price_for_change(self) -> Optional[float]:
        """База для изменения за день: открытие; если нет — предыдущее закрытие, иначе close."""
        if self.open_price is not None and self.open_price > 0:
            return float(self.open_price)
        if self.prev_close is not None and self.prev_close > 0:
            return float(self.prev_close)
        if self.close_price is not None and self.close_price > 0:
            return float(self.close_price)
        return None
    
    @property
    def change_percent(self) -> float:
        """Изменение к текущей цене: от открытия; при отсутствии открытия — от цены закрытия (prev_close / close)."""
        if self.last_price is None:
            return 0.0
        base = self._reference_price_for_change()
        if not base or base <= 0:
            return 0.0
        return ((float(self.last_price) / base) - 1) * 100

    @property
    def change(self) -> float:
        """Alias для карточек рынка — то же, что change_percent."""
        return self.change_percent
    
    @property
    def change_absolute(self) -> float:
        """Абсолютное изменение: last − база (открытие или закрытие)."""
        if self.last_price is None:
            return 0.0
        base = self._reference_price_for_change()
        if base is None:
            return 0.0
        return float(self.last_price) - base
