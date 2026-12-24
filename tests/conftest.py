import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from backend import core
from backend.main import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    engine = create_engine("sqlite:///" + (tmp_path / "test.db").as_posix(),
                           connect_args={"check_same_thread": False})
    @event.listens_for(engine, "connect")
    def foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")
    core.Base.metadata.create_all(engine)
    monkeypatch.setattr(core, "SessionLocal", sessionmaker(engine, expire_on_commit=False))
    monkeypatch.setattr(core, "engine", engine)
    monkeypatch.setenv("SITEPILOT_STORAGE", str(tmp_path / "uploads"))
    monkeypatch.setenv("OPENROUTER_API_KEY", "")
    clients = []
    def create():
        client = TestClient(app)
        clients.append(client)
        return client
    yield create
    for connection in clients:
        connection.close()
    engine.dispose()


@pytest.fixture
def api(client):
    return client()


@pytest.fixture
def site_team(api, client):
    from datetime import date
    from secrets import token_urlsafe
    from backend.auth import hash_password
    from backend.core import Company, User, Site, Assignment

    password = token_urlsafe(16)
    reviewer = client()
    with core.SessionLocal.begin() as db:
        company = Company(name="Practice")
        db.add(company)
        db.flush()
        members = []
        for role in ("SITE_MANAGER", "COMPANY_ADMIN"):
            member = User(company_id=company.id, name=role, email=role.lower()+"@example.test",
                          role=role, password_hash=hash_password(password))
            db.add(member)
            members.append(member)
        sites = [Site(company_id=company.id, name=name) for name in ("North", "South")]
        db.add_all(sites)
        db.flush()
        for site in sites:
            db.add(Assignment(site_id=site.id,user_id=members[0].id,start_date=date.today()))
    for session, member in zip((api, reviewer), members):
        assert session.post("/api/auth/login",json={"email":member.email,"password":password}).is_success
    return api, reviewer, [f"/api/sites/{s.id}" for s in sites]
