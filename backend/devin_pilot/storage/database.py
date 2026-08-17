"""Database engine and schema.

Analyses are stored as validated JSON documents rather than shredded across dozens of
tables: the report is produced atomically, always read whole, and its shape is already
guaranteed by Pydantic. The indexed columns are the ones that are actually queried
(organization, creation time, analysis id).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone

from sqlalchemy import DateTime, Float, ForeignKey, Integer, String, Text, create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from devin_pilot.config import Settings, get_settings


class Base(DeclarativeBase):
    pass


def _utcnow() -> datetime:
    return datetime.now(tz=timezone.utc)


class AnalysisRecord(Base):
    __tablename__ = "analyses"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    organization: Mapped[str] = mapped_column(String(255), index=True)
    source: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    repositories_analyzed: Mapped[int] = mapped_column(Integer, default=0)
    pull_requests_analyzed: Mapped[int] = mapped_column(Integer, default=0)
    tasks_mined: Mapped[int] = mapped_column(Integer, default=0)
    average_suitability: Mapped[float] = mapped_column(Float, default=0.0)
    report_json: Mapped[str] = mapped_column(Text)
    dataset_json: Mapped[str] = mapped_column(Text)


class ExperimentRecord(Base):
    __tablename__ = "experiments"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    analysis_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("analyses.id", ondelete="CASCADE"), index=True
    )
    opportunity_id: Mapped[str] = mapped_column(String(128), index=True)
    executor: Mapped[str] = mapped_column(String(64))
    is_simulated: Mapped[int] = mapped_column(Integer, default=1)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    run_json: Mapped[str] = mapped_column(Text)


def create_db_engine(settings: Settings | None = None) -> Engine:
    resolved = settings or get_settings()
    url = resolved.resolved_database_url
    connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
    engine = create_engine(url, future=True, connect_args=connect_args)
    Base.metadata.create_all(engine)
    return engine


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


@contextmanager
def session_scope(factory: sessionmaker[Session]) -> Iterator[Session]:
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
