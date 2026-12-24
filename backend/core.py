"""Persistence, authenticated identity, and tenant-scoped resource lookups."""

import hashlib
import os
from datetime import date, datetime, timezone
from pathlib import Path

from fastapi import Depends, HTTPException, Request
from sqlalchemy import (
    JSON, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer,
    String, Text, UniqueConstraint, create_engine, event, inspect, or_, select, text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker
from sqlalchemy.pool import StaticPool


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class Company(Base):
    __tablename__ = "companies"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(160))


class User(Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("role IN ('COMPANY_ADMIN','SITE_MANAGER')"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    name: Mapped[str] = mapped_column(String(160))
    email: Mapped[str] = mapped_column(String(254), unique=True)
    password_hash: Mapped[str] = mapped_column(String(256))
    role: Mapped[str] = mapped_column(String(20))


class LoginSession(Base):
    __tablename__ = "login_sessions"
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)


class Site(Base):
    __tablename__ = "sites"
    __table_args__ = (
        CheckConstraint("progress IS NULL OR progress BETWEEN 0 AND 100"),
        CheckConstraint("status IN ('active','completed')"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    name: Mapped[str] = mapped_column(String(160))
    location: Mapped[str] = mapped_column(String(240), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    progress: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Assignment(Base):
    __tablename__ = "site_manager_assignments"
    __table_args__ = (
        UniqueConstraint("user_id", "site_id", "start_date"),
        CheckConstraint("end_date IS NULL OR end_date >= start_date"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    site_id: Mapped[int] = mapped_column(ForeignKey("sites.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    responsibility: Mapped[str] = mapped_column(Text, default="")
    revision: Mapped[int] = mapped_column(default=0)


class Record(Base):
    __tablename__ = "records"
    __table_args__ = (Index("ix_record_scope_kind", "site_id", "kind", "id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    site_id: Mapped[int] = mapped_column(ForeignKey("sites.id"))
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    kind: Mapped[str] = mapped_column(String(60))
    title: Mapped[str] = mapped_column(String(500))
    body: Mapped[str] = mapped_column(Text, default="")
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(40), default="reported")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Audit(Base):
    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    site_id: Mapped[int | None] = mapped_column(ForeignKey("sites.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    action: Mapped[str] = mapped_column(String(100))
    details: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class ProvisioningAudit(Base):
    __tablename__ = "local_provisioning_audit"
    id: Mapped[int] = mapped_column(primary_key=True)
    operator: Mapped[str] = mapped_column(String(256))
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    site_id: Mapped[int | None] = mapped_column(ForeignKey("sites.id"))
    action: Mapped[str] = mapped_column(String(100))
    details: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


# Desktop projects may be located in a synchronised OneDrive checkout.
LOCAL_DATA = Path(os.getenv("LOCALAPPDATA") or (Path.home() / ".local" / "share")) / "SitePilotAI"
DATABASE_URL = os.getenv("DATABASE_URL") or "sqlite:///" + (LOCAL_DATA / "sitepilot.db").as_posix()
sqlite = DATABASE_URL.startswith("sqlite")
options = {"connect_args": {"check_same_thread": False, "timeout": 20}} if sqlite else {}
if sqlite and (":memory:" in DATABASE_URL or DATABASE_URL == "sqlite://"):
    options["poolclass"] = StaticPool
engine = create_engine(DATABASE_URL, **options)
SessionLocal = sessionmaker(engine, expire_on_commit=False)

if sqlite:
    @event.listens_for(engine, "connect")
    def sqlite_options(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=20000")


def init_db():
    from . import performance  # register the immutable ledger tables
    if sqlite and engine.url.database and engine.url.database != ":memory:":
        Path(engine.url.database).parent.mkdir(parents=True, exist_ok=True)
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        columns = inspect(connection).get_columns("performance_events")
        if "evidence_snapshot" not in {column["name"] for column in columns}:
            connection.execute(text("ALTER TABLE performance_events ADD COLUMN evidence_snapshot "
                                    "JSON NOT NULL DEFAULT '[]'"))


def get_db():
    with SessionLocal() as db:
        yield db


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    token = request.cookies.get("sp_session", "")
    if not token or len(token) > 128:
        raise HTTPException(401, "Please sign in.")
    digest = hashlib.sha256(token.encode()).hexdigest()
    user = db.scalar(select(User).join(LoginSession).where(
        LoginSession.digest == digest, LoginSession.expires_at > now()
    ))
    if user is None:
        raise HTTPException(401, "Please sign in.")
    return user


def admin(user: User = Depends(current_user)):
    if user.role != "COMPANY_ADMIN":
        raise HTTPException(403, "Company administrator access required.")
    return user


def manager_writer(user: User = Depends(current_user)) -> User:
    if user.role != "SITE_MANAGER":
        raise HTTPException(403, "Site managers create and edit project records.")
    return user


def local_provisioning_only():
    """HTTP requests never receive the local machine operator's setup authority."""
    raise HTTPException(403, "This operation requires local provisioning.")


def accessible_sites(user):
    query = select(Site).where(Site.company_id == user.company_id)
    if user.role == "SITE_MANAGER":
        today = now().date()
        assigned = select(Assignment.site_id).where(
            Assignment.user_id == user.id, Assignment.start_date <= today,
            or_(Assignment.end_date.is_(None), Assignment.end_date >= today),
        )
        query = query.where(Site.id.in_(assigned))
    return query


def site_access(site_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)) -> Site:
    site = db.scalar(accessible_sites(user).where(Site.id == site_id))
    if site is None:
        raise HTTPException(404, "Site unavailable.")
    return site


def add_record(db, site_id, user_id, kind, title, body="", data=None, status="reported"):
    record = Record(site_id=site_id, created_by=user_id, kind=kind, title=title,
                    body=body, data=data or {}, status=status)
    db.add(record)
    db.flush()
    return record


def audit(db, site_id, user_id, action, details=None):
    operator = db.info.get("local_operator")
    if operator:
        company_id = db.get(User, user_id).company_id
        db.add(ProvisioningAudit(operator=operator, company_id=company_id, site_id=site_id,
                                 action=action, details=details or {}))
        return
    db.add(Audit(site_id=site_id, user_id=user_id, action=action, details=details or {}))


def record_dict(record):
    data = {key: value for key, value in record.data.items()
            if key not in {"path", "storage_path", "file_path", "storage_key"} and not key.startswith("_")}
    return dict(id=record.id, site_id=record.site_id, created_by=record.created_by,
                kind=record.kind, title=record.title, body=record.body, status=record.status,
                data=data, created_at=record.created_at)
