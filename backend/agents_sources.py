"""Observation capture, document intelligence, deterministic risk and project memory."""
from __future__ import annotations

import re
from datetime import date

from fastapi import HTTPException
from sqlalchemy import select

from .core import Record, add_record


PUBLIC_KINDS = {
    "observation", "audio", "transcript", "document", "document_section", "photo",
    "event", "deviation", "contradiction", "claim", "report", "task", "schedule",
}
SOURCE_KINDS = {"observation", "transcript", "document_section", "schedule"}
INACTIVE = {"rejected", "superseded"}
ALIASES = {
    "activity": ("activity", "affected activity", "task", "vorgang", "aktivität", "tätigkeit"),
    "reference": ("reference", "event id", "delivery id", "order id", "vorgangsnummer"),
    "event_date": ("event date", "date", "datum", "ereignisdatum"),
    "planned_date": ("planned date", "planned finish", "planned", "plandatum", "soll"),
    "actual_date": ("actual date", "actual finish", "actual delivery date", "actual", "ist datum", "ist"),
    "delivery_date": ("delivery date", "lieferdatum"),
    "delay_days": ("delay days", "delay duration", "verspätung tage"),
    "responsible_party": ("responsible party", "responsible", "owner", "verantwortlich"),
    "completion": ("completion", "completion status", "activity status", "status"),
    "cost": ("cost", "amount", "kosten"), "location": ("location", "ort"),
    "quantity": ("quantity", "menge"), "workforce": ("workforce", "workers", "personal"),
    "equipment": ("equipment", "machinery", "geräte"), "impact": ("impact", "auswirkung"),
    "decision": ("decision", "entscheidung"), "action": ("action", "maßnahme"),
}
DATE_KEYS = {"planned_date", "actual_date", "event_date", "delivery_date"}
NUMBERS = dict(zip("one two three four five six seven eight nine ten".split(), range(1, 11)))
NUMBERS.update(dict(zip("ein zwei drei vier fünf sechs sieben acht neun zehn".split(), range(1, 11))))
NUMBERS.update({"einen": 1, "einem": 1})


def normalize(value):
    return " ".join(str(value).lower().replace("_", " ").replace("-", " ").split())


def iso_day(value):
    value = str(value or "").strip()
    try:
        if re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", value):
            d, m, y = value.split(".")
            return date(int(y), int(m), int(d)).isoformat()
        return date.fromisoformat(value[:10]).isoformat() if re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:[ T]00:00:00)?", value) else None
    except ValueError:
        return None


def rows(db, site_id, kinds, active=True):
    query = select(Record).where(Record.site_id == site_id, Record.kind.in_(kinds))
    if active:
        query = query.where(Record.status.not_in(INACTIVE))
    records = list(db.scalars(query.order_by(Record.id.desc())).all())
    if not active:
        return records
    # Historical documents retain their original citations. Operational findings must
    # stop driving decisions when a linked source has been withdrawn or disputed.
    inactive_ids = set(db.scalars(select(Record.id).where(Record.site_id == site_id,
                      Record.status.in_(INACTIVE | {"disputed"}))))
    return [r for r in records if r.kind not in {"event","deviation","contradiction","task"}
            or not inactive_ids.intersection(r.data.get("evidence_ids", []))]


def require_record(db, site_id, rid, kinds=PUBLIC_KINDS):
    rec = db.scalar(select(Record).where(Record.site_id == site_id, Record.id == rid, Record.kind.in_(kinds)))
    if rec is None:
        raise HTTPException(404, "Project record was not found")
    return rec


def extract_facts(record):
    text = record.body or ""
    # Typed fields, table headers and exact labelled lines outrank narrative heuristics.
    explicit = {}
    for line in text.splitlines():
        match = re.fullmatch(r"\s*([\w /-]{1,40})\s*[:=]\s*(.{1,500})", line)
        if match:
            explicit[normalize(match[1])] = match[2].strip()
    explicit.update({normalize(k): str(v).strip() for k, v in (record.data.get("fields") or {}).items() if v is not None})
    facts = {}
    for key, aliases in ALIASES.items():
        value = next((explicit[a] for a in aliases if explicit.get(a)), None)
        if key in DATE_KEYS:
            value = iso_day(value)
        elif key == "delay_days":
            value = int(value) if value and re.fullmatch(r"\d{1,4}", value) else None
        if value is not None and value != "":
            facts[key] = value
    if not facts.get("event_date") and record.data.get("date"):
        facts["event_date"] = iso_day(record.data["date"])
    if not facts.get("activity"):
        match = re.search(r"\b(foundation work|foundation works|concrete pouring|concrete delivery|fundamentarbeiten|betonlieferung)\b(?=\s+(?:could not|was unable|cannot|konnte|did not|is behind))", text, re.I)
        if not match:
            match = re.search(r"\b(foundation work|foundation works|concrete delivery|fundamentarbeiten|betonlieferung)\b", text, re.I)
        if match:
            facts["activity"] = match[0]
    if "delay_days" not in facts:
        match = re.search(r"\b(?:delay(?:ed)?(?: by| of)?|verspätung(?: von)?|verzögert(?: um)?)\s+(\w+)\s+(?:days?|tag(?:e|en)?)\b", text, re.I)
        if match and not re.search(r"\b(?:not|no|never|kein\w*|nicht)\b(?:\s+[\w-]+){0,3}\s*$", text[max(0, match.start()-55):match.start()], re.I):
            token = match[1].lower()
            n = int(token) if re.fullmatch(r"\d{1,4}", token) else NUMBERS.get(token)
            if n is not None:
                facts["delay_days"] = n
    for key, pattern in (("impact", r"could not continue|could not proceed|konnte nicht"),
                         ("reported_cost", r"additional .{0,60}costs|mehrkosten|zusätzliche.{0,35}kosten")):
        if not facts.get(key):
            sentence = next((s.strip() for s in re.split(r"(?<=[.!?])\s+|\n", text) if re.search(pattern, s, re.I)), None)
            if sentence:
                facts[key] = sentence[:600]
    return {k: v for k, v in facts.items() if v is not None}


def evidence_ids(record):
    return [record.id, *record.data.get("evidence_ids", [])]


def same_activity(a, b):
    if a.get("reference") and b.get("reference"):
        return normalize(a["reference"]) == normalize(b["reference"])
    if a.get("event_date") and b.get("event_date") and a["event_date"] != b["event_date"]:
        return False
    return bool(a.get("activity") and b.get("activity") and normalize(a["activity"]) == normalize(b["activity"]))


def process_source(db, site_id, user_id, record):
    """Call inside the caller's transaction. Result IDs are stable on replay."""
    if record.site_id != site_id or record.kind not in SOURCE_KINDS or record.status in INACTIVE:
        return
    previous = rows(db, site_id, {"event"})
    if any(e.data.get("source_id") == record.id for e in previous):
        return
    facts = extract_facts(record)
    if not facts and record.kind == "document_section":
        return
    activity = facts.get("activity") or record.title
    add_record(db, site_id, user_id, "event", str(activity)[:200], record.body[:1500],
                       {"source_id": record.id, "facts": facts, "evidence_ids": [record.id]}, record.status)
    candidates = [e for e in previous if same_activity(facts, e.data.get("facts", {}))]
    compared_fields = set()
    for other in candidates:
        old = other.data["facts"]
        conflicts = [k for k in ("planned_date", "actual_date", "delivery_date", "delay_days", "completion")
                     if k in facts and k in old and normalize(facts[k]) != normalize(old[k])]
        if facts.get("reference") and old.get("reference") and facts.get("event_date") and old.get("event_date") and facts["event_date"] != old["event_date"]:
            conflicts.append("event_date")
        # One current disagreement per field is sufficient for the new source.
        # Other comparisons remain represented by the earlier source records.
        conflicts = [field for field in conflicts if field not in compared_fields]
        if conflicts:
            compared_fields.update(conflicts)
            oid = other.data["source_id"]
            body = "\n".join(f"{k.replace('_', ' ').title()}: {old[k]} [#{oid}] / {facts[k]} [#{record.id}]" for k in conflicts)
            add_record(db, site_id, user_id, "contradiction", f"Conflicting records · {activity}"[:200], body,
                       {"fields": conflicts, "evidence_ids": [oid, record.id], "activity": activity}, "unresolved")
    detect_deviation(db, site_id, user_id, record, facts, candidates)


def detect_deviation(db, site_id, user_id, source, facts, related):
    activity = facts.get("activity") or source.title
    plan, actual = facts.get("planned_date"), facts.get("actual_date")
    refs = [source.id]
    # Cross-record date comparison requires one unambiguous counterpart value.
    missing = "planned_date" if actual and not plan else "actual_date" if plan and not actual else None
    if missing:
        values = {r.data["facts"][missing] for r in related if r.data["facts"].get(missing)}
        if len(values) == 1:
            value = values.pop()
            refs.extend(r.data["source_id"] for r in related if r.data["facts"].get(missing) == value)
            plan, actual = (value, actual) if missing == "planned_date" else (plan, value)
    delta = (date.fromisoformat(actual) - date.fromisoformat(plan)).days if plan and actual else None
    if delta is not None and delta > 0:
        body = f"{activity}: recorded actual date {actual} falls {delta} calendar day(s) after planned date {plan}."
        status = "detected"
    elif plan and not actual and normalize(facts.get("completion", "")) in {"incomplete", "not started", "unfinished", "nicht begonnen", "unfertig"} and plan < date.today().isoformat():
        body = f"{activity}: planned date {plan} has passed and the source reports '{facts['completion']}'. Actual completion requires verification."
        status = "detected"
    elif facts.get("delay_days", 0) > 0:
        body = f"{activity}: reported delay of {facts['delay_days']} day(s)."
        status = "reported"
    elif has_reported_issue(source.body):
        body = f"Review this reported issue: {source.body[:550]}"
        status = "reported"
    else:
        return
    refs = list(dict.fromkeys(refs))
    deviation = add_record(db, site_id, user_id, "deviation", str(activity)[:200], body + " " + " ".join(f"[#{i}]" for i in refs),
                           {"facts": facts, "planned_date": plan, "actual_date": actual, "variance_days": delta,
                            "evidence_ids": refs, "source_id": source.id}, status)
    add_record(db, site_id, user_id, "task", ("Review " + str(activity))[:200],
               "Verify the reported circumstances and record the follow-up decision.",
               {"evidence_ids": [deviation.id, *refs], "suggested": True}, "open")


def has_reported_issue(body):
    for sentence in re.split(r"[.;!?\n]|\b(?:but|aber|however)\b", body, flags=re.I):
        for issue in re.finditer(r"\b(?:delays?|delayed|blocked|defects?|obstructions?|incomplete|dependenc(?:y|ies)|behind schedule|mängel|mangel|behinderung|verzögerung|verspätet)\b", sentence, re.I):
            preceding = sentence[max(0, issue.start()-65):issue.start()]
            following = sentence[issue.end():issue.end()+45]
            if re.search(r"\b(?:no|not|without|neither|never|kein\w*|nicht|ohne)\b(?:\s+[\w-]+){0,5}\s*$", preceding, re.I):
                continue
            if re.match(r"\s*(?:(?:days?\s*)?:\s*(?:0|none)\b|(?:of|by)\s+(?:0|zero)\b|(?:was |were |is |has been |had been )?(?:ruled out|avoided|prevented)\b)", following, re.I):
                continue
            return True
    return False
