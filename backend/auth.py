"""Company setup, session authentication, sites, and dated responsibilities."""

import hashlib
import hmac
import os
import secrets
from datetime import date, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from sqlalchemy import delete, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .core import (
    Assignment, Company, LoginSession, Site, User, accessible_sites, admin, audit,
    current_user, get_db, local_provisioning_only, now, site_access,
)


router = APIRouter()
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
Email = Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, max_length=254,
                                        pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")]
Password = Annotated[str, Field(min_length=10, max_length=256)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Credentials(Input):
    email: Email
    password: Annotated[str, Field(min_length=1, max_length=256)]


class NewUser(Input):
    name: Name
    email: Email
    password: Password
    role: Literal["SITE_MANAGER", "COMPANY_ADMIN"] = "SITE_MANAGER"


class NewCompany(Input):
    company_name: Name
    name: Name
    email: Email
    password: Password


class NewSite(Input):
    name: Name
    location: str = Field(default="", max_length=240)
    description: str = Field(default="", max_length=4000)


class SiteUpdate(Input):
    name: Name | None = None
    location: str | None = Field(default=None, max_length=240)
    description: str | None = Field(default=None, max_length=4000)
    status: Literal["active", "completed"] | None = None
    progress: int | None = Field(default=None, ge=0, le=100)

    @field_validator("name", "location", "description", "status")
    @classmethod
    def require_value(cls, value):
        if value is None:
            raise ValueError("A value is required.")
        return value


class NewAssignment(Input):
    user_id: int
    start_date: date = Field(default_factory=lambda: now().date())
    end_date: date | None = None
    responsibility: str = Field(default="", max_length=2000)


class EndAssignment(Input):
    end_date: date


class CompanyUpdate(Input):
    name: Name


def hash_password(password, salt=None):
    salt = secrets.token_bytes(16) if salt is None else salt
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=1,
                            maxmem=64 * 1024**2, dklen=32)
    return salt.hex() + "." + digest.hex()


def password_matches(password, stored):
    salt = bytes.fromhex(stored.partition(".")[0])
    return hmac.compare_digest(hash_password(password, salt), stored)


def public_user(db, user):
    return dict(id=user.id, name=user.name, email=user.email, role=user.role,
                company_id=user.company_id, company_name=db.get(Company, user.company_id).name)


def public_site(site):
    return {field: getattr(site, field) for field in (
        "id", "company_id", "name", "location", "description", "status", "progress",
    )}


def public_assignment(db, assignment):
    return dict(id=assignment.id, site_id=assignment.site_id, user_id=assignment.user_id,
                manager_name=db.get(User, assignment.user_id).name, start_date=assignment.start_date,
                end_date=assignment.end_date, responsibility=assignment.responsibility)


def new_session(db, request, response, user):
    token = secrets.token_urlsafe(40)
    expires = now() + timedelta(hours=12)
    db.execute(delete(LoginSession).where(LoginSession.expires_at <= now()))
    previous = request.cookies.get("sp_session")
    if previous:
        db.execute(delete(LoginSession).where(
            LoginSession.digest == hashlib.sha256(previous.encode()).hexdigest()))
    db.add(LoginSession(digest=hashlib.sha256(token.encode()).hexdigest(),
                        user_id=user.id, expires_at=expires))
    secure = os.getenv("COOKIE_SECURE", "").lower() in ("1", "true") or request.url.scheme == "https"
    response.set_cookie("sp_session", token, httponly=True, secure=secure, samesite="strict",
                        max_age=12 * 3600, path="/")
    response.headers["Cache-Control"] = "no-store"


def flush_user(db, user):
    db.add(user)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "This email cannot be registered.") from None


@router.post("/auth/register", status_code=201, dependencies=[Depends(local_provisioning_only)])
def register(payload: NewCompany, request: Request, response: Response, db: Session = Depends(get_db)):
    user = create_company_owner(payload, db)
    new_session(db, request, response, user)
    db.commit()
    return public_user(db, user)


def create_company_owner(payload: NewCompany, db: Session) -> User:
    company = Company(name=payload.company_name)
    db.add(company)
    db.flush()
    user = User(company_id=company.id, role="COMPANY_ADMIN", name=payload.name,
                email=payload.email, password_hash=hash_password(payload.password))
    flush_user(db, user)
    audit(db, None, user.id, "company.created", {"company_id": company.id})
    return user


@router.post("/auth/login")
def login(payload: Credentials, request: Request, response: Response, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == payload.email))
    if user is None:
        hash_password(payload.password)
        raise HTTPException(401, "Invalid email or password.")
    if not password_matches(payload.password, user.password_hash):
        raise HTTPException(401, "Invalid email or password.")
    new_session(db, request, response, user)
    db.commit()
    return public_user(db, user)


@router.get("/auth/me")
def me(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return public_user(db, user)


@router.post("/auth/logout", status_code=204)
def logout(request: Request, db: Session = Depends(get_db)):
    digest = hashlib.sha256(request.cookies.get("sp_session", "").encode()).hexdigest()
    db.execute(delete(LoginSession).where(LoginSession.digest == digest))
    db.commit()
    response = Response(status_code=204)
    response.delete_cookie("sp_session", path="/", httponly=True, samesite="strict")
    return response


@router.get("/users")
def users(user: User = Depends(admin), db: Session = Depends(get_db)):
    rows = db.scalars(select(User).where(User.company_id == user.company_id).order_by(User.name, User.id))
    return [public_user(db, item) for item in rows]


@router.patch("/company")
def update_company(payload: CompanyUpdate, user: User = Depends(admin), db: Session = Depends(get_db)):
    company = db.get(Company, user.company_id)
    audit(db, None, user.id, "company.renamed", {"before": company.name, "after": payload.name})
    company.name = payload.name
    db.commit()
    return {"id": company.id, "name": company.name}


@router.post("/users", status_code=201)
def create_user(payload: NewUser, user: User = Depends(admin), db: Session = Depends(get_db)):
    member = User(company_id=user.company_id, name=payload.name, role=payload.role,
                  email=payload.email, password_hash=hash_password(payload.password))
    flush_user(db, member)
    audit(db, None, user.id, "user.created", {"user_id": member.id, "role": member.role})
    db.commit()
    return public_user(db, member)


@router.get("/sites")
def sites(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return [public_site(site) for site in db.scalars(accessible_sites(user).order_by(Site.name, Site.id))]


@router.post("/sites", status_code=201)
def create_site(payload: NewSite, user: User = Depends(admin), db: Session = Depends(get_db)):
    site = Site(company_id=user.company_id, **payload.model_dump())
    db.add(site)
    db.flush()
    audit(db, site.id, user.id, "site.created")
    db.commit()
    return public_site(site)


@router.patch("/sites/{site_id}")
def edit_site(payload: SiteUpdate, site: Site = Depends(site_access),
              user: User = Depends(admin), db: Session = Depends(get_db)):
    changes = payload.model_dump(exclude_unset=True)
    if site.status == "completed" and changes.get("status") == "active":
        raise HTTPException(409, "Completed sites have a final performance ledger.")
    before = {field: getattr(site, field) for field in changes}
    for field, value in changes.items():
        setattr(site, field, value)
    audit(db, site.id, user.id, "site.updated", {"before": before, "after": changes})
    db.commit()
    return public_site(site)


@router.get("/sites/{site_id}/assignments")
def assignments(site: Site = Depends(site_access), db: Session = Depends(get_db)):
    rows = db.scalars(select(Assignment).where(Assignment.site_id == site.id)
                      .order_by(Assignment.start_date, Assignment.id))
    return [public_assignment(db, row) for row in rows]


@router.post("/sites/{site_id}/assignments", status_code=201)
def assign(payload: NewAssignment, site: Site = Depends(site_access),
           user: User = Depends(admin), db: Session = Depends(get_db)):
    # Serialize assignment edits with site completion and other interval changes.
    db.execute(update(Site).where(Site.id == site.id).values(name=Site.name))
    if db.scalar(select(Site.status).where(Site.id == site.id)) == "completed":
        raise HTTPException(409, "The site is completed.")
    member = db.scalar(select(User).where(User.id == payload.user_id, User.company_id == user.company_id,
                                          User.role == "SITE_MANAGER"))
    if member is None:
        raise HTTPException(404, "Site manager unavailable.")
    if payload.end_date and payload.end_date < payload.start_date:
        raise HTTPException(422, "Assignment ends before it begins.")
    collision = select(Assignment.id).where(Assignment.site_id == site.id, Assignment.user_id == member.id,
                    or_(Assignment.end_date.is_(None), Assignment.end_date >= payload.start_date))
    if payload.end_date:
        collision = collision.where(Assignment.start_date <= payload.end_date)
    if db.scalar(collision) is not None:
        raise HTTPException(409, "An assignment overlaps this period.")
    assignment = Assignment(site_id=site.id, **payload.model_dump())
    db.add(assignment)
    db.flush()
    audit(db, site.id, user.id, "assignment.created", {"assignment_id": assignment.id})
    db.commit()
    return public_assignment(db, assignment)


@router.patch("/sites/{site_id}/assignments/{assignment_id}")
def end_assignment(assignment_id: int, payload: EndAssignment, site: Site = Depends(site_access),
                   user: User = Depends(admin), db: Session = Depends(get_db)):
    db.execute(update(Site).where(Site.id == site.id).values(name=Site.name))
    assignment = db.scalar(select(Assignment).where(Assignment.id == assignment_id,
                                                   Assignment.site_id == site.id))
    if assignment is None:
        raise HTTPException(404, "Assignment unavailable.")
    if assignment.end_date is not None or payload.end_date < max(assignment.start_date, now().date()):
        raise HTTPException(409, "Choose a current or future end date for an open assignment.")
    assignment.end_date = payload.end_date
    assignment.revision += 1
    audit(db, site.id, user.id, "assignment.ended",
          {"assignment_id": assignment.id, "end_date": payload.end_date.isoformat()})
    db.commit()
    return public_assignment(db, assignment)
