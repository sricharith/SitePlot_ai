"""Intent routing and evidence-grounded responses within an authorised site."""
from datetime import date, timedelta
import re

from fastapi import HTTPException
from sqlalchemy import select

from .agents_reports import source_day
from .agents_sources import SOURCE_KINDS, rows
from .core import Record, now
from .provider import review_questions


def question_route(question):
    q = question.lower()
    routes = [
        ("performance", "performance", "score", "deduction", "punkte", "leistung"),
        ("documents", "contradict", "conflict", "widerspr", "discrepan"),
        ("claims", "claim", "notice", "anspruch", "anzeige"),
        ("tasks", "task", "action", "approval", "aufgabe", "freigabe", "overdue", "überfällig", "missed follow"),
        ("memory", "evidence", "source", "beleg", "nachweis"),
        ("deviations", "deviat", "delay", "risk", "behind", "verspät", "risik", "verzöger"),
        ("reports", "weekly", "week", "yesterday", "daily", "bericht", "gestern", "progress", "woche"),
    ]
    return next((name for name, *terms in routes if any(term in q for term in terms)), "memory")


def report_intent(question, today):
    q = question.lower()
    if not re.search(r"\b(?:generate|create|prepare|draft|write|erstell\w*|generier\w*)\b", q) or not re.search(r"report|bericht", q):
        return None
    typ = "weekly" if re.search(r"week|woche", q) else "risk" if re.search(r"risk|risik", q) else "daily"
    day = today - timedelta(days=1) if re.search(r"yesterday|gestern", q) else today
    match = re.search(r"\b\d{4}-\d{2}-\d{2}\b", q)
    if match:
        try:
            day = date.fromisoformat(match[0])
        except ValueError:
            raise HTTPException(422, "Invalid report date.")
    return {"type": "compose_report", "kind": typ, "date": day.isoformat()}


def answer_question(db, site, user, question, day, *, allow_provider=True):
    from .performance import performance_view
    compose = report_intent(question, day or now().date())
    if compose:
        note = "Attach at least two distinct evidence photos before generation." if compose["kind"] in {"daily","risk"} else "Review the reporting period and generate the weekly report."
        return {"agent": "reports", "answer": f"Prepare the {compose['kind']} report for {compose['date']}. {note}",
                "action": compose, "evidence_ids": [], "provider_status": "local"}
    agent = question_route(question)
    if agent == "performance":
        view = performance_view(db, site, user)
        lines = []
        ids = set()
        for entry in view["assignments"]:
            lines.append(f"{entry['manager_name']} · assignment {entry['id']} · {entry['score']}/100.")
            for item in entry.get("events", []):
                ids.update(item.get("evidence_ids", []))
                lines.append(f"{item.get('status', item.get('review_status','Review'))}: {item.get('description','Performance review')}")
        return {"answer": "\n".join(lines) or "No performance assignment is available.", "agent": agent, "evidence_ids": sorted(ids), "provider_status": "local"}
    kinds = {
        "memory": SOURCE_KINDS | {"report","deviation"}, "reports": SOURCE_KINDS | {"report","deviation","task"},
        "deviations": {"deviation"}, "claims": {"claim"}, "documents": {"contradiction"}, "tasks": {"task","claim","report"},
    }[agent]
    candidates = rows(db, site.id, kinds)
    q = question.lower()
    overdue = "overdue" in q or "überfällig" in q or "missed follow" in q
    if overdue:
        cutoff = (day or now().date()).isoformat()
        candidates = [r for r in candidates if r.kind == "task" and r.status != "closed" and r.data.get("due_date") and r.data["due_date"] < cutoff]
    elif "approval" in q or "freigabe" in q:
        candidates = [r for r in candidates if r.status in {"submitted_for_approval","ready_for_review"}]
    elif agent == "tasks":
        candidates = [r for r in candidates if r.kind == "task" and r.status != "closed"]
    if agent in {"deviations","documents"}:
        candidates = [r for r in candidates if r.status != "resolved"]
    today = day or now().date()
    match = re.search(r"\b\d{4}-\d{2}-\d{2}\b", q)
    if match:
        try:
            today = date.fromisoformat(match[0])
        except ValueError:
            raise HTTPException(422, "Invalid calendar date in question.")
    if "yesterday" in q or "gestern" in q:
        today -= timedelta(days=1)
    if not overdue and (match or any(t in q for t in ("week", "woche", "yesterday", "gestern","today","heute"))):
        lower = today - timedelta(days=6) if "week" in q or "woche" in q else today
        candidates = [r for r in candidates if lower.isoformat() <= source_day(r) <= today.isoformat()]
    noise = set("show what which when where were was have does give this that the missing from evidence happened site about with there records information please current project give list yesterday today last week progress weekly daily summarize summarise your previous sources delayed delay currently activities are why for behind schedule status open tell find evidence gegen zeige welche meine nachweise unresolved contradictions issues still awaiting approval notice tasks during".split())
    terms = {t for t in re.findall(r"[\w-]{3,}", q) if t not in noise}
    def relevance(r):
        text = (r.title + " " + r.body).lower()
        return sum(t in text for t in terms)
    ranked = sorted(candidates, key=lambda r: (relevance(r), r.id), reverse=True)
    if terms and (agent == "memory" or any(relevance(r) for r in ranked)):
        ranked = [r for r in ranked if relevance(r)]
    if re.search(r"\b(?:those|that issue|the above|those records|diese belege|dazu)\b", q):
        prior = db.scalar(select(Record).where(Record.site_id == site.id, Record.created_by == user.id, Record.kind == "chat").order_by(Record.id.desc()).limit(1))
        if prior:
            refs = set(prior.data.get("evidence_ids", []))
            ranked = [r for r in candidates if r.id in refs or refs.intersection(r.data.get("evidence_ids", []))]
    chosen = ranked[:8]
    lines = []
    for r in chosen:
        if agent == "claims" and any(t in q for t in ("missing","fehl","readiness")):
            details = ", ".join(f"{i['item']} ({i['status']})" for i in r.data.get("checklist", []) if i["status"] not in {"Available","Not applicable"})
        elif agent == "deviations":
            facts = r.data.get("facts", {})
            details = r.body[:430]
            if facts.get("impact"):
                details += "\nReported impact: " + str(facts["impact"])[:240]
            if r.data.get("variance_days") is not None:
                details += f"\nRecorded dates: planned {r.data['planned_date']}, actual {r.data['actual_date']}."
        elif agent == "tasks" and r.data.get("due_date"):
            details = f"Due {r.data['due_date']}. {r.body[:400]}"
        else:
            details = r.body[:550]
        lines.append(f"{r.title} · {r.status}\n{details} [#{r.id}]")
    questions, provider_status = review_questions(agent) if chosen and allow_provider else ([], "local")
    if questions:
        lines.append("Suggested review questions\n" + "\n".join(questions))
    return {"answer": "\n\n".join(lines) or "No matching project records were found for this question.",
            "agent": agent, "evidence_ids": [r.id for r in chosen], "provider_status": provider_status}
