"""Scoped orchestration and human-controlled workflow endpoints."""
from datetime import date as Day
import re
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_, select, update

from .agents_sources import PUBLIC_KINDS, SOURCE_KINDS, INACTIVE, process_source, rows, require_record
from .agents_reports import prepare_claim, report
from .core import Assignment, Record, accessible_sites, add_record, admin, audit, current_user, get_db, manager_writer, now, record_dict, site_access

router = APIRouter(prefix="/sites/{site_id}")
company_router = APIRouter(prefix="/company")


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Observation(Input):
    text: str = Field(min_length=1, max_length=16000)
    title: str | None = Field(None, max_length=180)
    date: Day | None = None
    activity: str | None = Field(None, max_length=200)
    event_date: Day | None = None
    planned_date: Day | None = None
    actual_date: Day | None = None
    delay_days: int | None = Field(None, ge=0, le=9999)
    responsible_party: str | None = Field(None, max_length=200)


class Review(Input):
    status: str = Field(min_length=1, max_length=40)
    reason: str | None = Field(None, max_length=3000)
    body: str | None = Field(None, min_length=1, max_length=90000)
    title: str | None = Field(None, min_length=1, max_length=200)
    confirm_issued: bool = False
    version: int | None = Field(None, ge=1)


class ReportRequest(Input):
    kind: Literal["daily", "weekly", "risk"]
    date: Day
    photo_ids: list[int] = Field(default_factory=list, max_length=20)


class ClaimRequest(Input):
    deviation_id: int
    type: str = Field(default="Delay notice", min_length=1, max_length=100)


class TaskRequest(Input):
    title: str = Field(min_length=1, max_length=200)
    body: str = Field("", max_length=5000)
    assignee_id: int | None = None
    due_date: Day | None = None
    evidence_ids: list[int] = Field(default_factory=list, max_length=60)


class Question(Input):
    question: str = Field(min_length=1, max_length=2000)
    date: Day | None = None


def finish(db, site, user, record, action):
    audit(db, site.id, user.id, action, {"record_id": record.id})
    db.commit()
    return record_dict(record)


@router.get("/records")
def records(kind: str | None = None, q: str = Query("", max_length=300), site=Depends(site_access), db=Depends(get_db)):
    query = select(Record).where(Record.site_id == site.id, Record.kind.in_(PUBLIC_KINDS))
    if kind:
        query = query.where(Record.kind == kind)
    if q.strip():
        query = query.where(or_(Record.title.icontains(q.strip(), autoescape=True), Record.body.icontains(q.strip(), autoescape=True)))
    return [record_dict(r) for r in db.scalars(query.order_by(Record.id.desc()))]


@router.get("/records/{record_id}")
def record_detail(record_id: int, site=Depends(site_access), db=Depends(get_db)):
    return record_dict(require_record(db, site.id, record_id))


@router.post("/observations", status_code=201)
def observation(payload: Observation, site=Depends(site_access), user=Depends(manager_writer), db=Depends(get_db)):
    meta = payload.model_dump(mode="json", exclude_none=True, exclude={"text","title","date"})
    record = add_record(db, site.id, user.id, "observation", payload.title or payload.text.splitlines()[0][:120],
                        payload.text, {"fields": meta, "date": payload.date.isoformat() if payload.date else None})
    process_source(db, site.id, user.id, record)
    return finish(db, site, user, record, "observation.created")


@router.post("/reports", status_code=201)
def make_report(payload: ReportRequest, site=Depends(site_access), user=Depends(manager_writer), db=Depends(get_db)):
    from .pdf_export import freeze_submission
    rec = report(db, site.id, user.id, payload.kind, payload.date, payload.photo_ids)
    rec.status = "submitted_for_approval"
    rec.data = {**rec.data, "submitted_by": user.id, "submitted_at": now().isoformat()}
    freeze_submission(db, site, rec)
    return finish(db, site, user, rec, "report.generated_and_submitted")


@router.post("/claims", status_code=201)
def make_claim(payload: ClaimRequest, site=Depends(site_access), user=Depends(manager_writer), db=Depends(get_db)):
    rec = prepare_claim(db, site.id, user.id, payload.deviation_id, payload.type)
    return finish(db, site, user, rec, "claim.drafted")


@router.post("/tasks", status_code=201)
def make_task(payload: TaskRequest, site=Depends(site_access), user=Depends(manager_writer), db=Depends(get_db)):
    for rid in payload.evidence_ids:
        require_record(db, site.id, rid)
    if payload.assignee_id is not None:
        today = now().date()
        a = db.scalar(select(Assignment).where(Assignment.site_id == site.id, Assignment.user_id == payload.assignee_id,
                        Assignment.start_date <= today, or_(Assignment.end_date.is_(None), Assignment.end_date >= today)))
        if a is None:
            raise HTTPException(422, "Choose a currently assigned Site Manager.")
    rec = add_record(db, site.id, user.id, "task", payload.title, payload.body,
                     payload.model_dump(mode="json", exclude={"title","body"}), "open")
    return finish(db, site, user, rec, "task.created")


DOC_FLOW = {
    "draft": {"draft", "needs_information", "ready_for_review", "submitted_for_approval"},
    "needs_information": {"draft", "ready_for_review", "submitted_for_approval"},
    "ready_for_review": {"draft", "submitted_for_approval", "needs_information"},
    "submitted_for_approval": {"approved","rejected","needs_information"},
    "rejected": {"draft"}, "approved": {"issued_externally", "closed", "draft"}, "issued_externally": {"closed"},
}


@router.post("/records/{record_id}/review")
def review(record_id: int, payload: Review, site=Depends(site_access), user=Depends(current_user), db=Depends(get_db)):
    rec = require_record(db, site.id, record_id)
    target = payload.status
    is_approval = target in {"approved", "rejected"}
    uploaded_pdf = rec.kind == "document" and rec.title.lower().endswith(".pdf")
    if rec.kind == "task":
        if user.role != "COMPANY_ADMIN":
            raise HTTPException(403, "Only a company administrator can change task status.")
    elif user.role == "COMPANY_ADMIN" and (not is_approval or rec.kind not in {"report","claim"} and not uploaded_pdf):
        raise HTTPException(403, "Administrators may approve or reject submitted documents.")
    if uploaded_pdf:
        from .media import is_reviewable_pdf
        if not is_reviewable_pdf(rec):
            raise HTTPException(422, "The source is not a reviewable PDF.")
        if not is_approval or user.role != "COMPANY_ADMIN":
            raise HTTPException(403, "Only an administrator may decide on an uploaded PDF.")
    is_document = rec.kind in {"report","claim"} or uploaded_pdf
    edited = payload.body is not None or payload.title is not None
    if edited and (not is_document or target != "draft"):
        raise HTTPException(422, "Draft text can be changed only when saving a report or notice as a draft.")
    if is_document:
        if is_approval and user.role != "COMPANY_ADMIN":
            raise HTTPException(403, "Company Admin approval is required.")
        if is_approval and (rec.kind == "report" or uploaded_pdf) and payload.version is None:
            raise HTTPException(422, "Select the PDF version you reviewed.")
        initial_status = "submitted_for_approval" if uploaded_pdf and rec.status in {"extracted","extraction_failed"} else rec.status
        if target not in DOC_FLOW.get(initial_status, set()) or rec.kind == "report" and rec.status == "approved":
            raise HTTPException(409, "This workflow transition is unavailable.")
        if target in {"submitted_for_approval", "approved", "issued_externally"}:
            cited_ids = set(rec.data.get("evidence_ids", []))
            cited = list(db.scalars(select(Record).where(Record.site_id == site.id, Record.id.in_(cited_ids))))
            cited_ids.update(n for item in cited for n in item.data.get("evidence_ids", []))
            withdrawn = db.scalar(select(Record.id).where(Record.site_id == site.id, Record.id.in_(cited_ids),
                                 Record.status.in_(INACTIVE | {"disputed"})).limit(1))
            if withdrawn:
                raise HTTPException(409, f"Source #{withdrawn} changed after drafting. Prepare a current draft before proceeding.")
        if target == "issued_externally" and (rec.kind != "claim" or not payload.confirm_issued):
            raise HTTPException(422, "Explicitly confirm that a human already issued the approved notice externally.")
    elif rec.kind == "contradiction":
        if target != "resolved" or rec.status != "unresolved":
            raise HTTPException(409, "Choose an unresolved discrepancy to resolve.")
    elif rec.kind == "task":
        if target not in {"open","in_progress","closed"} or rec.status in INACTIVE:
            raise HTTPException(422, "Unsupported task action.")
    elif rec.kind in SOURCE_KINDS | {"deviation", "event"}:
        if target not in {"verified","disputed","rejected","resolved"} or rec.status == "superseded":
            raise HTTPException(422, "Unsupported evidence review.")
    else:
        raise HTTPException(422, "This record cannot be changed in this workflow.")
    if target in {"disputed","rejected","resolved"} and not payload.reason:
        raise HTTPException(422, "Record the reason or resolution for the audit trail.")
    data = dict(rec.data)
    version_key = "version" if is_document else "review_version"
    revision = data.get(version_key, 1)
    if payload.version is not None and revision != payload.version:
        raise HTTPException(409, "This record changed. Reload it before reviewing.")
    if rec.kind == "report" and is_approval and not data.get("pdf_version"):
        from .pdf_export import freeze_submission
        freeze_submission(db, site, rec)
        data = dict(rec.data)
    if edited:
        supplied = {int(n) for n in re.findall(r"\[#(\d+)\]", payload.body or "")}
        for rid in supplied:
            require_record(db, site.id, rid)
        data["evidence_ids"] = sorted(set(data.get("evidence_ids", [])) | supplied)
    history = {"version": revision, "status": rec.status, "to": target, "reviewer_id": user.id, "reason": payload.reason, "at": now().isoformat()}
    if edited:
        history.update(body=rec.body, title=rec.title)
    data["history"] = [*data.get("history", []), history]
    data[version_key] = revision + 1
    if is_document and target == "submitted_for_approval":
        data.update(submitted_by=user.id, submitted_at=history["at"])
    if is_document and is_approval:
        data.update(decided_version=revision, decided_by=user.id, decided_at=history["at"], decision_reason=payload.reason)
    if target == "resolved":
        data["resolution"] = payload.reason
    version_field = Record.data[version_key].as_integer()
    version_check = version_field == revision if version_key in rec.data else version_field.is_(None)
    result = db.execute(update(Record).where(Record.id == rec.id, Record.site_id == site.id, Record.status == rec.status, version_check)
        .values(data=data, body=payload.body if payload.body is not None else rec.body,
                title=payload.title if payload.title is not None else rec.title, status=target)
        .execution_options(synchronize_session=False))
    if result.rowcount != 1:
        raise HTTPException(409, "This record changed. Reload it before reviewing.")
    db.refresh(rec)
    if rec.kind == "report" and target == "submitted_for_approval":
        from .pdf_export import freeze_submission
        freeze_submission(db, site, rec)
    if rec.kind in SOURCE_KINDS:
        for derived in rows(db, site.id, {"event"}, active=False):
            if derived.data.get("source_id") == rec.id and derived.status != "superseded":
                derived.status = target
    return finish(db, site, user, rec, "record." + target)


@router.post("/assistant")
def assistant(payload: Question, site=Depends(site_access), user=Depends(current_user), db=Depends(get_db)):
    from .agents_assistant import answer_question
    answer = answer_question(db, site, user, payload.question, payload.date)
    if user.role == "COMPANY_ADMIN":
        if answer.get("action"):
            answer = {"answer": "Site Managers generate reports. Submitted PDFs are available for administrator review.",
                      "agent": "reports", "evidence_ids": [], "provider_status": "local"}
        return answer
    add_record(db, site.id, user.id, "chat", payload.question[:180], answer["answer"], {**answer, "question": payload.question}, "saved")
    db.commit()
    return answer


@router.get("/assistant")
def chat_history(site=Depends(site_access), user=Depends(current_user), db=Depends(get_db)):
    chats = db.scalars(select(Record).where(Record.kind == "chat", Record.site_id == site.id, Record.created_by == user.id).order_by(Record.id))
    return [dict(c.data, id=c.id, created_at=c.created_at) for c in chats]


@company_router.post("/assistant")
def company_assistant(payload: Question, user=Depends(admin), db=Depends(get_db)):
    from .agents_assistant import answer_question, report_intent
    if report_intent(payload.question, payload.date or now().date()):
        return {"answer":"Select a site to prepare its evidence-backed report.", "results":[], "evidence_ids":[], "agent":"reports", "provider_status":"local"}
    results = []
    for site in db.scalars(accessible_sites(user)):
        response = answer_question(db, site, user, payload.question, payload.date, allow_provider=False)
        results.append({"site_id":site.id, "site_name":site.name, **response})
    return {"answer":"\n\n".join(f"{r['site_name']}\n{r['answer']}" for r in results) or "No construction sites are registered.",
            "results":results, "evidence_ids":[eid for r in results for eid in r["evidence_ids"]],
            "agent":"company_reporting", "provider_status":"local"}
