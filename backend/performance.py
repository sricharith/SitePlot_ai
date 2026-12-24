"""Per-assignment review decisions and immutable approved score movements."""

from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field
from sqlalchemy import (
    JSON, CheckConstraint, Date, DateTime, ForeignKey, String, Text, UniqueConstraint,
    func, or_, select, update,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column

from .auth import Input, public_assignment
from .core import (
    Assignment, Base, Company, Record, Site, User, accessible_sites, admin, audit,
    current_user, get_db, local_provisioning_only, now, site_access,
)


router = APIRouter()
DEFAULT_RULES = {"minor": 2, "moderate": 5, "major": 10}
LIMITATION = ("Scores reflect individually approved management decisions. Project complexity, shared "
              "responsibilities and assignment duration are not normalized for comparison.")


class ScoreRule(Base):
    __tablename__ = "score_rules"
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), primary_key=True)
    values: Mapped[dict] = mapped_column(JSON)


class PerformanceEvent(Base):
    __tablename__ = "performance_events"
    __table_args__ = (
        UniqueConstraint("assignment_id", "underlying_id"),
        CheckConstraint("proposed_points >= 0 AND approved_points >= 0"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    assignment_id: Mapped[int] = mapped_column(ForeignKey("site_manager_assignments.id"), index=True)
    issue_id: Mapped[int] = mapped_column(ForeignKey("records.id"))
    underlying_id: Mapped[int] = mapped_column(ForeignKey("records.id"))
    incident_date: Mapped[date] = mapped_column(Date)
    category: Mapped[str] = mapped_column(String(20))
    description: Mapped[str] = mapped_column(Text)
    responsibility_assessment: Mapped[str] = mapped_column(Text)
    evidence_ids: Mapped[list] = mapped_column(JSON)
    evidence_snapshot: Mapped[list] = mapped_column(JSON, default=list)
    avoidable: Mapped[bool]
    attributable: Mapped[bool]
    repeated: Mapped[bool]
    proposed_points: Mapped[int]
    approved_points: Mapped[int] = mapped_column(default=0)
    status: Mapped[str] = mapped_column(String(30))
    dispute_status: Mapped[str] = mapped_column(String(30), default="none")
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    verified_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class ScoreReview(Base):
    __tablename__ = "score_reviews"
    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("performance_events.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(30))
    note: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class PerformanceHistory(Base):
    __tablename__ = "performance_history"
    __table_args__ = (UniqueConstraint("event_id", "reason"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    assignment_id: Mapped[int] = mapped_column(ForeignKey("site_manager_assignments.id"), index=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("performance_events.id"))
    delta: Mapped[int]
    score: Mapped[int]
    reason: Mapped[str] = mapped_column(String(30))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class RulesInput(Input):
    minor: int = Field(ge=0, le=100)
    moderate: int = Field(ge=0, le=100)
    major: int = Field(ge=0, le=100)


class Proposal(Input):
    assignment_id: int
    issue_id: int
    incident_date: date
    category: Literal["minor", "moderate", "major"]
    description: str = Field(min_length=1, max_length=4000)
    responsibility_assessment: str = Field(min_length=1, max_length=4000)
    evidence_ids: list[int] = Field(min_length=1, max_length=60)
    attributable: bool
    avoidable: bool
    repeated: bool = False
    proposed_points: int | None = Field(default=None, ge=0, le=100)


class Review(Input):
    action: Literal["verify", "approve", "reject", "dispute", "uphold", "reverse"]
    note: str = Field(min_length=1, max_length=4000)
    additional_review: bool = False
    attributable: bool | None = None
    avoidable: bool | None = None
    approved_points: int | None = Field(default=None, ge=0, le=100)


def scoring_rules(db, company_id):
    row = db.get(ScoreRule, company_id)
    return dict(row.values if row else DEFAULT_RULES)


def classification(score):
    if score >= 90:
        return "Excellent"
    if score > 75:
        return "Good"
    if score >= 60:
        return "Needs improvement"
    return "Poor" if score >= 40 else "Critical"


def view_fields(row, names):
    return {name: getattr(row, name) for name in names.split()}


def event_json(db, event):
    values = view_fields(event, "id assignment_id issue_id incident_date category description "
        "responsibility_assessment evidence_ids attributable avoidable repeated proposed_points "
        "approved_points status dispute_status created_by verified_by approved_by approved_at created_at evidence_snapshot")
    reviews = db.scalars(select(ScoreReview).where(ScoreReview.event_id == event.id).order_by(ScoreReview.id))
    values["reviews"] = [view_fields(r, "id user_id action note created_at") for r in reviews]
    return values


def assignment_summary(db, assignment, site):
    history = db.scalars(select(PerformanceHistory).where(
        PerformanceHistory.assignment_id == assignment.id).order_by(PerformanceHistory.id)).all()
    deductions = -sum(entry.delta for entry in history)
    score = max(0, 100 - deductions)
    events = db.scalars(select(PerformanceEvent).where(
        PerformanceEvent.assignment_id == assignment.id).order_by(PerformanceEvent.id.desc()))
    return {**public_assignment(db, assignment), "starting_score": 100, "score": score,
            "total_deductions": deductions, "progress": site.progress,
            "final_classification": classification(score) if site.status == "completed" else None,
            "final_score": score if site.status == "completed" else None,
            "qualifies_as_good": score > 75 if site.status == "completed" else None,
            "history": [view_fields(h, "id event_id delta score reason created_at") for h in history],
            "events": [event_json(db, event) for event in events]}


def performance_site(site_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)):
    query = select(Site).where(Site.id == site_id, Site.company_id == user.company_id)
    if user.role != "COMPANY_ADMIN":
        mine = select(Assignment.site_id).where(Assignment.user_id == user.id,
                                               Assignment.start_date <= now().date())
        query = query.where(Site.id.in_(mine))
    site = db.scalar(query)
    if site is None:
        raise HTTPException(404, "Performance record unavailable.")
    return site


def performance_view(db, site, user):
    if site.company_id != user.company_id:
        raise HTTPException(404, "Site unavailable.")
    query = select(Assignment).where(Assignment.site_id == site.id)
    if user.role != "COMPANY_ADMIN":
        query = query.where(Assignment.user_id == user.id, Assignment.start_date <= now().date())
    return {"assignments": [assignment_summary(db, a, site) for a in db.scalars(query.order_by(Assignment.id))],
            "rules": scoring_rules(db, site.company_id), "limitation": LIMITATION}


@router.get("/sites/{site_id}/performance")
def performance(site: Site = Depends(performance_site), user: User = Depends(current_user),
                db: Session = Depends(get_db)):
    return performance_view(db, site, user)


@router.get("/performance/rules")
def get_rules(user: User = Depends(admin), db: Session = Depends(get_db)):
    return scoring_rules(db, user.company_id)


@router.put("/performance/rules")
def set_rules(payload: RulesInput, user: User = Depends(admin), db: Session = Depends(get_db)):
    db.execute(update(Company).where(Company.id == user.company_id).values(name=Company.name))
    old = scoring_rules(db, user.company_id)
    values = payload.model_dump()
    db.merge(ScoreRule(company_id=user.company_id, values=values))
    audit(db, None, user.id, "score.rules_updated", {"before": old, "after": values})
    db.commit()
    return values


def assignment_for(db, site, aid):
    assignment = db.scalar(select(Assignment).where(Assignment.site_id == site.id, Assignment.id == aid))
    if assignment is None:
        raise HTTPException(404, "Assignment unavailable.")
    return assignment


def sources(db, site_id, ids):
    allowed = {"observation", "transcript", "document_section", "schedule", "document", "deviation",
               "task", "report", "event", "audio"}
    records = list(db.scalars(select(Record).where(Record.id.in_(ids), Record.site_id == site_id,
        Record.kind.in_(allowed), Record.status.not_in(["rejected", "superseded", "disputed"]))))
    if len(records) != len(set(ids)):
        raise HTTPException(422, "Use current evidence records from this site.")
    return records


def locked_site_status(db, site_id):
    # Order score approvals against the transaction that completes the site.
    db.execute(update(Site).where(Site.id == site_id).values(status=Site.status))
    return db.scalar(select(Site.status).where(Site.id == site_id))


@router.post("/sites/{site_id}/performance/events", status_code=201)
def propose(payload: Proposal, site: Site = Depends(site_access), user: User = Depends(admin),
            db: Session = Depends(get_db)):
    if locked_site_status(db, site.id) == "completed":
        raise HTTPException(409, "This project is completed.")
    assignment = assignment_for(db, site, payload.assignment_id)
    day = payload.incident_date
    if day > now().date() or day < assignment.start_date or (assignment.end_date and day > assignment.end_date):
        raise HTTPException(422, "Incident date must be in the manager's assignment and cannot be in the future.")
    if not payload.description.strip() or not payload.responsibility_assessment.strip():
        raise HTTPException(422, "Describe the management failure and its attribution.")
    issue = db.scalar(select(Record).where(Record.id == payload.issue_id, Record.site_id == site.id,
        Record.kind.in_(["deviation", "task"]), Record.status.not_in(["rejected", "superseded"])))
    if issue is None:
        raise HTTPException(422, "Select a current deviation or management task from this site.")
    documents = sources(db, site.id, payload.evidence_ids)
    evidence_snapshot = [
        {"id": r.id, "site_id": site.id, "kind": r.kind, "title": r.title,
         "excerpt": r.body[:1500], "status": r.status, "created_at": r.created_at.isoformat(),
         **{key: r.data[key] for key in ("filename", "page", "section", "start", "end", "timestamp")
            if key in r.data}} for r in documents
    ]
    # Follow a suggested task back to its deviation so both cannot charge the same incident.
    underlying = issue
    if issue.kind == "task" and issue.data.get("suggested") and issue.data.get("evidence_ids"):
        linked = db.scalar(select(Record).where(Record.id == issue.data["evidence_ids"][0],
                           Record.kind == "deviation", Record.site_id == site.id))
        underlying = linked or issue
    origin = underlying.data.get("source_id", underlying.id)
    if not isinstance(origin, int) or not db.scalar(select(Record.id).where(
        Record.id == origin, Record.site_id == site.id)):
        origin = underlying.id
    # Distinct documents can describe one delivery. Reuse the original underlying ID
    # only when an explicit common reference and incident date establish the match.
    reference = str((underlying.data.get("facts") or {}).get("reference") or "").strip().casefold()
    if reference:
        previous = db.execute(select(PerformanceEvent, Record).join(
            Record, Record.id == PerformanceEvent.issue_id).where(
            PerformanceEvent.assignment_id == assignment.id, PerformanceEvent.incident_date == day))
        for existing, previous_issue in previous:
            if previous_issue.kind == "task" and previous_issue.data.get("suggested"):
                linked_ids = previous_issue.data.get("evidence_ids") or []
                if linked_ids:
                    previous_issue = db.scalar(select(Record).where(
                        Record.site_id == site.id, Record.id == linked_ids[0],
                        Record.kind == "deviation")) or previous_issue
            previous_ref = (previous_issue.data.get("facts") or {}).get("reference") or ""
            if str(previous_ref).strip().casefold() == reference:
                origin = existing.underlying_id
                break
    rule_points = scoring_rules(db, user.company_id)[payload.category]
    points = rule_points if payload.proposed_points is None else payload.proposed_points
    if points > rule_points:
        raise HTTPException(422, "The allocation cannot exceed the company's deduction rule.")
    values = payload.model_dump(exclude={"proposed_points"})
    values["evidence_ids"] = list(dict.fromkeys(payload.evidence_ids))
    event = PerformanceEvent(**values, underlying_id=origin, created_by=user.id, evidence_snapshot=evidence_snapshot,
              status="proposed" if payload.attributable and payload.avoidable else "requires_review",
              proposed_points=points)
    db.add(event)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "This incident already has an assessment for this assignment.") from None
    audit(db, site.id, user.id, "performance.proposed", {"event_id": event.id})
    db.commit()
    return event_json(db, event)


def change_score(db, event, delta, reason):
    total = db.scalar(select(func.coalesce(func.sum(PerformanceHistory.delta), 0)).where(
        PerformanceHistory.assignment_id == event.assignment_id))
    db.add(PerformanceHistory(assignment_id=event.assignment_id, event_id=event.id, delta=delta,
                              score=max(0, min(100, 100 + total + delta)), reason=reason))


def require_evidence(db, site, event):
    evidence = sources(db, site.id, event.evidence_ids)
    if not any(r.status in {"verified", "approved"} for r in evidence):
        raise HTTPException(409, "Verify supporting evidence before verifying attribution.")


@router.post("/sites/{site_id}/performance/events/{event_id}/review")
def review(event_id: int, payload: Review, site: Site = Depends(performance_site),
           user: User = Depends(current_user), db: Session = Depends(get_db)):
    site_status = locked_site_status(db, site.id)
    query = select(PerformanceEvent).join(Assignment).where(
        PerformanceEvent.id == event_id, Assignment.site_id == site.id)
    if user.role != "COMPANY_ADMIN":
        query = query.where(Assignment.user_id == user.id, Assignment.start_date <= now().date())
    event = db.scalar(query)
    if event is None:
        raise HTTPException(404, "Performance assessment unavailable.")
    action, status = payload.action, event.status
    if not payload.note.strip():
        raise HTTPException(422, "Record the reason for this decision.")
    if action == "dispute":
        assignment = assignment_for(db, site, event.assignment_id)
        if user.id != assignment.user_id:
            raise HTTPException(403, "Only the assigned manager can file a dispute.")
        if event.dispute_status == "open" or status in {"rejected", "reversed"}:
            raise HTTPException(409, "This decision cannot be disputed in its current state.")
        event.dispute_status = "open"
    elif user.role != "COMPANY_ADMIN":
        raise HTTPException(403, "Company administrator review required.")
    elif action in {"uphold", "reverse"}:
        if event.dispute_status != "open":
            raise HTTPException(409, "There is no open dispute.")
        event.dispute_status = "upheld" if action == "uphold" else "reversed"
        if action == "reverse":
            if status == "approved":
                change_score(db, event, event.approved_points, "reversal")
            event.status = "reversed"
    elif event.dispute_status == "open":
        raise HTTPException(409, "Resolve the manager's dispute first.")
    elif action == "reject" and status in {"proposed", "requires_review", "verified"}:
        event.status = "rejected"
    elif action == "verify" and status in {"proposed", "requires_review"}:
        if site_status == "completed":
            raise HTTPException(409, "This project is completed.")
        require_evidence(db, site, event)
        for key in ("avoidable", "attributable"):
            if getattr(payload, key) is not None:
                setattr(event, key, getattr(payload, key))
        if not (event.avoidable and event.attributable):
            raise HTTPException(409, "Verify both avoidability and the manager's assigned responsibility.")
        event.verified_by, event.status = user.id, "verified"
    elif action == "approve" and status == "verified":
        if site_status == "completed":
            raise HTTPException(409, "This project is completed.")
        require_evidence(db, site, event)
        if (event.category == "major" or event.repeated) and (
                not payload.additional_review or event.verified_by == user.id):
            raise HTTPException(409, "A second administrator must review this severe or repeated incident.")
        points = event.proposed_points if payload.approved_points is None else payload.approved_points
        if points > event.proposed_points:
            raise HTTPException(422, "Approved points cannot exceed the proposed deduction.")
        event.approved_points, event.approved_by, event.approved_at = points, user.id, now()
        event.status = "approved"
        change_score(db, event, -points, "deduction")
    else:
        raise HTTPException(409, "That review transition is unavailable.")
    db.add(ScoreReview(event_id=event.id, user_id=user.id, action=action, note=payload.note.strip()))
    audit(db, site.id, user.id, "performance." + action, {"event_id": event.id})
    db.commit()
    return event_json(db, event)


@router.get("/overview")
def overview(user: User = Depends(current_user), db: Session = Depends(get_db)):
    sites = list(db.scalars(accessible_sites(user).order_by(Site.name)))
    site_ids = [s.id for s in sites]
    assignments = select(Assignment, Site).join(Site).where(Site.company_id == user.company_id)
    if user.role != "COMPANY_ADMIN":
        assignments = assignments.where(Assignment.user_id == user.id, Assignment.start_date <= now().date())
    summaries = []
    pending = 0
    for a, site in db.execute(assignments.order_by(Assignment.id)):
        delta = db.scalar(select(func.coalesce(func.sum(PerformanceHistory.delta), 0)).where(
            PerformanceHistory.assignment_id == a.id))
        pending += db.scalar(select(func.count(PerformanceEvent.id)).where(
            PerformanceEvent.assignment_id == a.id, or_(PerformanceEvent.dispute_status == "open",
            PerformanceEvent.status.in_(["proposed", "verified", "requires_review"]))))
        summaries.append(dict(assignment_id=a.id, site_id=a.site_id, site_name=site.name,
            manager_name=db.get(User, a.user_id).name, score=max(0, 100 + delta),
            start_date=a.start_date, end_date=a.end_date, site_status=site.status))
    def count(kind, predicate):
        return db.scalar(select(func.count(Record.id)).where(
            Record.site_id.in_(site_ids), Record.kind == kind, predicate))
    return {"site_count": len(sites), "performance": summaries,
            "open_deviations": count("deviation", Record.status.not_in(["resolved", "rejected", "closed", "superseded"])),
            "open_tasks": count("task", Record.status.in_(["open", "in_progress"])),
            "pending_approvals": pending + sum(count(kind, Record.status == "submitted_for_approval")
                                               for kind in ("claim", "report"))}
