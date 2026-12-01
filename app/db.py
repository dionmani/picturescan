"""SQL Server models (connection details come from .env)."""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (Date, DateTime, ForeignKey, Integer, String, Unicode, UnicodeText,
                        create_engine)
from sqlalchemy.engine import URL
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

from . import config

_host, _, _port = config.DB_HOST.partition(":")
DB_URL = URL.create(
    "mssql+pyodbc",
    username=config.DB_USER,
    password=config.DB_PASSWORD,
    host=_host,
    port=int(_port) if _port else 1433,
    database=config.DB_NAME,
    query={"driver": config.ODBC_DRIVER, "TrustServerCertificate": "yes", "Encrypt": "yes"},
)

engine = create_engine(DB_URL, pool_pre_ping=True, pool_recycle=1800)
SessionLocal = sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class Scan(Base):
    """One pass of the scanner over the whole flatbed."""
    __tablename__ = "scans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    scanned_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    dpi: Mapped[int] = mapped_column(Integer)
    color: Mapped[str] = mapped_column(String(10))
    width: Mapped[int] = mapped_column(Integer)
    height: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(12), default="review")  # review | saved | discarded
    original_path: Mapped[str | None] = mapped_column(Unicode(400))   # full bed on the share

    photos: Mapped[list["Photo"]] = relationship(
        back_populates="scan", order_by="Photo.position", cascade="all, delete-orphan")


class Photo(Base):
    """One photo cut out of a scan."""
    __tablename__ = "photos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    scan_id: Mapped[int] = mapped_column(ForeignKey("scans.id"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    quad: Mapped[str] = mapped_column(String(300))       # JSON [[x,y]*4] in scan pixels
    rotation: Mapped[int] = mapped_column(Integer, default=0)
    auto_detected: Mapped[bool] = mapped_column(default=True)
    name: Mapped[str | None] = mapped_column(Unicode(200))
    taken_date: Mapped[date | None] = mapped_column(Date)
    taken_precision: Mapped[str | None] = mapped_column(String(5))  # year | month | day
    status: Mapped[str] = mapped_column(String(12), default="pending")  # pending | saved
    file_path: Mapped[str | None] = mapped_column(Unicode(400))
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    saved_at: Mapped[datetime | None] = mapped_column(DateTime)

    scan: Mapped[Scan] = relationship(back_populates="photos")


def init_db() -> None:
    Base.metadata.create_all(engine)
