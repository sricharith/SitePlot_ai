"""Evidence-backed report and claim preparation. Callers own access checks and commits."""
from datetime import date, timedelta
import re

from fastapi import HTTPException

from .agents_sources import rows, require_record, same_activity, normalize
from .core import add_record


def source_day(source):
    return (source.data.get("facts", {}).get("event_date") or source.data.get("date")
            or source.data.get("fields", {}).get("event_date")
            or source.created_at.date().isoformat())


def cited(record, text=None):
    return f"{text or record.body or record.title} [#{record.id}]"


def report(db, site_id, user_id, typ, day, photo_ids):
    photos = [require_record(db, site_id, pid, {"photo"}) for pid in dict.fromkeys(photo_ids)]
    if typ in {"daily", "risk"} and len({p.data.get("sha256") for p in photos if p.data.get("sha256") and p.status not in {"rejected", "superseded", "failed"}}) < 2:
        raise HTTPException(422, "Attach at least two distinct evidence photos before generating this report.")
    start = day - timedelta(days=6) if typ == "weekly" else day
    items = rows(db, site_id, {"event", "deviation", "contradiction", "task"})
    during = [r for r in items if start.isoformat() <= source_day(r) <= day.isoformat()]
    events = [r for r in during if r.kind == "event"]
    confirmed = []
    for event in events:
        src = require_record(db, site_id, event.data["source_id"])
        if src.status == "verified":
            confirmed.append((event, src))
    refs = set()
    parts = []
    missing = []

    def section(title, entries):
        if entries:
            parts.append(title + "\n" + "\n".join(entries))

    if typ != "risk":
        section("Verified site observations", [cited(src, src.body[:850]) for _, src in confirmed])
        refs.update(src.id for _, src in confirmed)
        for field in ("workforce", "equipment", "quantity", "completion"):
            vals = [cited(src, str(ev.data["facts"][field])) for ev, src in confirmed if field in ev.data["facts"]]
            if vals:
                section(field.title(), vals)
            else:
                missing.append(field)
        if not confirmed:
            missing.append("verified site observations for the reporting period")
    deviations = [r for r in during if r.kind == "deviation"]
    if typ == "risk":
        deviations = [r for r in items if r.kind == "deviation" and r.status != "resolved" and source_day(r) <= day.isoformat()]
    section("Deviations and reported impacts", [cited(r, f"{r.status.title()} · {r.body}") for r in deviations])
    refs.update(r.id for r in deviations)
    if not any(r.data.get("planned_date") and r.data.get("actual_date") for r in deviations):
        comparisons = []
        for ev, src in confirmed:
            facts = ev.data.get("facts", {})
            if facts.get("planned_date") and facts.get("actual_date"):
                comparisons.append(cited(src, f"{ev.title}: planned {facts['planned_date']}, actual {facts['actual_date']}"))
        section("Planned and actual activities", comparisons)
        if not comparisons:
            missing.append("comparable planned and actual dates")
    outstanding = [r for r in items if r.kind in {"task", "contradiction"} and r.status not in {"closed", "resolved"} and source_day(r) <= day.isoformat()]
    section("Outstanding actions and source conflicts", [cited(r, f"{r.status.title()} · {r.title}") for r in outstanding])
    refs.update(r.id for r in outstanding)
    if typ == "weekly":
        recurring = {}
        for r in deviations:
            recurring.setdefault(normalize(r.title), []).append(r)
        section("Repeated issue reports", [f"{group[0].title}: {len(group)} records " + " ".join(f"[#{r.id}]" for r in group)
                                           for group in recurring.values() if len(group) > 1])
    section("Information requiring verification", missing)
    parts.append(f"Evidence photos attached: {len(photos)}." if photos else "No evidence photos attached.")
    return add_record(db, site_id, user_id, "report", f"{typ.title()} report · {day.isoformat()}", "\n\n".join(parts),
                      {"report_type": typ, "date": day.isoformat(), "from": start.isoformat(),
                       "evidence_ids": sorted(refs), "photo_ids": [p.id for p in photos], "missing": missing, "version": 1}, "draft")


def prepare_claim(db, site_id, user_id, deviation_id, notice_type):
    dev = require_record(db, site_id, deviation_id, {"deviation"})
    if dev.status in {"superseded", "rejected","disputed"} or not any(r.id == dev.id for r in rows(db, site_id, {"deviation"})):
        raise HTTPException(409, "Choose an active deviation supported by current evidence.")
    sources = [require_record(db, site_id, rid) for rid in dev.data["evidence_ids"]]
    facts = dev.data.get("facts", {})
    sources_by_id = {s.id: s for s in sources}
    for event in rows(db, site_id, {"event"}):
        if same_activity(facts, event.data.get("facts", {})):
            src = require_record(db, site_id, event.data["source_id"])
            sources_by_id[src.id] = src
    activity = str(facts.get("activity", "")).strip().lower()
    ref = str(facts.get("reference", "")).strip().lower()
    for item in rows(db, site_id, {"document_section", "report"}):
        category = normalize(item.data.get("category", ""))
        generic_notice_clause = ("contract" in category or "vertrag" in category) and re.search(
            r"\b(?:notice|notification|anzeige|mitteilung)\b", item.body, re.I)
        if item.status != "disputed" and (generic_notice_clause or (activity and activity in item.body.lower()) or (ref and ref in item.body.lower())):
            sources_by_id[item.id] = item
    candidates = list(sources_by_id.values())
    conflicts = [r for r in rows(db, site_id, {"contradiction"}) if r.status != "resolved" and set(r.data.get("evidence_ids", [])) & sources_by_id.keys()]
    checklist = []
    def check(label, docs, applicable=True, review=False):
        status = "Not applicable" if not applicable else "Missing" if not docs else "Requires review" if review else "Available" if all(s.status in {"verified", "approved", "issued_externally", "closed"} for s in docs) else "Unverified"
        checklist.append({"item": label, "status": status, "evidence_ids": [s.id for s in docs]})

    # Evaluate against each source's own extraction to avoid assigning a fact to the wrong source.
    events = {r.data["source_id"]: r.data.get("facts", {}) for r in rows(db, site_id, {"event"})}
    for key, label in (("event_date","Event date"), ("activity","Affected activity"), ("planned_date","Planned date"),
                       ("actual_date","Actual date"), ("delay_days","Reported delay duration"), ("responsible_party","Responsible party")):
        matches = [s for s in candidates if events.get(s.id, {}).get(key) is not None]
        check(label, matches, review=any(key in c.data.get("fields", []) for c in conflicts))
    check("Supporting daily records", [s for s in candidates if s.kind == "report" and s.data.get("report_type") == "daily"])
    def categories(*words):
        return [s for s in candidates if any(w in normalize(s.data.get("category", "")) for w in words)]
    check("Relevant correspondence", categories("correspondence", "email", "meeting"))
    cost_relevant = bool(facts.get("reported_cost") or facts.get("cost") or "cost" in notice_type.lower())
    check("Cost amount", [s for s in candidates if events.get(s.id, {}).get("cost")], cost_relevant)
    check("Supporting cost records", categories("invoice", "cost", "receipt"), cost_relevant)
    contracts = categories("contract", "vertrag")
    notices = [s for s in contracts if re.search(r"\b(?:notice|notification|anzeige|mitteilung)\b", s.body, re.I)]
    deadlines = [s for s in notices if re.search(r"\b(?:within|no later than|innerhalb|spätestens)\b", s.body, re.I)]
    check("Potential contractual clauses", contracts, review=True)
    check("Contract notice requirements", notices, review=True)
    check("Potential contractual deadline", deadlines, review=True)
    timeline = sorted((s for s in candidates if s not in contracts),
                      key=lambda s: (events.get(s.id, {}).get("event_date") or "9999", s.id))
    body = [f"{notice_type} — draft for contractual review", "Subject: " + dev.title,
            "Reported issue", cited(dev), "Source chronology"]
    for s in timeline:
        body.append(f"{events.get(s.id, {}).get('event_date') or 'Event date unverified'} · {s.status} · " + cited(s, s.body[:450]))
    if conflicts:
        body += ["Unresolved discrepancies", *[cited(c, c.title) for c in conflicts]]
    if contracts:
        body += ["Contract excerpts for human review", *[cited(s, s.body[:650]) for s in contracts]]
    gaps = [c["item"] + " (" + c["status"] + ")" for c in checklist if c["status"] not in {"Available", "Not applicable"}]
    body += ["Outstanding information", "\n".join(gaps) if gaps else "Checklist complete.",
             "Contractual or legal review is required before issuance. Confirm the intended recipient, relevant terms and deadlines."]
    refs = list(dict.fromkeys([dev.id, *sources_by_id.keys(), *(c.id for c in conflicts)]))
    return add_record(db, site_id, user_id, "claim", f"{notice_type} · {dev.title}"[:200], "\n\n".join(body),
                      {"deviation_id": dev.id, "type": notice_type, "checklist": checklist, "evidence_ids": refs, "version": 1}, "draft")
