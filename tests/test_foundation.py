"""End-to-end tenant, assignment, review and scoring contracts."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta, datetime, timezone

import pytest
from fastapi import HTTPException

from backend.performance import classification
from scripts.provision import provision


PW = "example-test-kit-24"
TODAY = datetime.now(timezone.utc).date()


def success(response):
    assert 200 <= response.status_code < 300, response.text
    return response.json()


def register(browser, company="Atlas"):
    owner = provision("company", {
        "company_name": company, "name": company + " Administrator",
        "email": f"admin@{company.lower()}.example", "password": PW,
    })
    login(browser, owner)
    return owner


def new_user(browser, name, role="SITE_MANAGER"):
    return provision("user", {
        "name": name, "email": f"{name.lower()}@atlas.example", "password": PW, "role": role,
    }, company_id=success(browser.get("/api/auth/me"))["company_id"])


def login(browser, user):
    return success(browser.post("/api/auth/login", json={"email": user["email"], "password": PW}))


def new_site(browser, name):
    company = success(browser.get("/api/auth/me"))["company_id"]
    sid = provision("site", {"name": name}, company_id=company)["id"]
    return f"/api/sites/{sid}"


def assign(browser, site, user, **dates):
    return provision("assign", {
        "user_id": user["id"], "responsibility": "Escalate overdue concrete delivery follow-ups.", **dates,
    }, site_id=int(site.rsplit("/", 1)[1]))


def propose(site, data):
    return provision("propose", data, site_id=int(site.rsplit("/", 1)[1]))


def assert_provision_denied(status, command, data, **context):
    with pytest.raises(HTTPException) as problem:
        provision(command, data, **context)
    assert problem.value.status_code == status


def assignment_score(browser, site, aid):
    view = success(browser.get(site + "/performance"))
    return next(a for a in view["assignments"] if a["id"] == aid)


def observation(browser, site, ref="DEL-42", day=TODAY):
    source = success(browser.post(site + "/observations", json={
        "text": f"Reference: {ref}\nActivity: Foundation work\nDelay days: 2\nSupplier missed delivery.",
        "title": f"Delivery record {ref}", "event_date": day.isoformat(),
    }))
    deviations = success(browser.get(site + "/records", params={"kind": "deviation"}))
    issue = next(d for d in deviations if d["data"]["source_id"] == source["id"])
    return source["id"], issue["id"]


def payload(aid, source, issue, **overrides):
    return {"assignment_id": aid, "issue_id": issue, "incident_date": TODAY.isoformat(),
            "category": "minor", "description": "Assigned follow-up was left incomplete.",
            "responsibility_assessment": "Review the manager's explicitly assigned escalation duty.",
            "evidence_ids": [source], "avoidable": True, "attributable": True, **overrides}


def verify_evidence(browser, site, source):
    return success(browser.post(f"{site}/records/{source}/review", json={"status": "verified"}))


def decide(browser, site, event, action, **extras):
    return browser.post(f"{site}/performance/events/{event}/review",
                        json={"action": action, "note": f"Human review recorded for {action}.", **extras})


def test_tenant_roles_site_scope_and_sessions(api, client):
    unauthenticated, foreign, manager_browser = client(), client(), client()
    assert unauthenticated.get("/api/sites").status_code == 401
    owner = register(api)
    register(foreign, "Baker")
    a, b = new_site(api, "First"), new_site(api, "Second")
    outside = new_site(foreign, "Foreign")
    person = new_user(api, "Ari")
    assert login(manager_browser, person)["role"] == "SITE_MANAGER"
    assert manager_browser.get("/api/users").status_code == 403
    assert manager_browser.post("/api/sites", json={"name": "Forbidden"}).status_code == 403
    assert success(manager_browser.get("/api/sites")) == []
    assign(api, a, person)
    assert [s["name"] for s in success(manager_browser.get("/api/sites"))] == ["First"]
    assert manager_browser.get(b + "/performance").status_code == 404
    assert api.get(outside + "/records").status_code == 404
    assert foreign.get(a + "/records").status_code == 404
    outsider = new_user(foreign, "Dana")
    assert_provision_denied(404, "assign", {"user_id": outsider["id"]}, site_id=int(a.split("/")[-1]))
    assert manager_browser.patch(a, json={"name": "Forbidden"}).status_code == 403
    assert success(manager_browser.get("/api/auth/me"))["company_id"] == owner["company_id"]
    source, _ = observation(manager_browser, a)
    assert manager_browser.get(f"{a}/records/{source}").status_code == 200
    assert foreign.get(f"{outside}/records/{source}").status_code == 404
    assert api.get(f"{b}/records/{source}").status_code == 404
    assert manager_browser.post(b + "/chat", json={"question": "List evidence"}).status_code == 404
    denied = manager_browser.post("/api/sites", json={"role": "COMPANY_ADMIN", "name": "Forged"})
    assert denied.status_code == 403
    assert manager_browser.post("/api/auth/logout").status_code == 204
    assert manager_browser.get(a + "/records").status_code == 401
    assert manager_browser.post("/api/auth/login", json={"email": person["email"], "password": "bad"}).status_code == 401
    assert login(manager_browser, person)["id"] == person["id"]


def test_review_dispute_history_and_duplicate_deduction(api, client):
    register(api)
    manager = new_user(api, "Lina")
    browser = client()
    login(browser, manager)
    site = new_site(api, "River")
    other = new_site(api, "Viaduct")
    aid = assign(api, site, manager)["id"]
    other_aid = assign(api, other, manager)["id"]
    source, issue = observation(browser, site)
    score = assignment_score(browser, site, aid)
    assert (score["score"], score["events"], score["history"]) == (100, [], [])
    body = payload(aid, source, issue)
    endpoint = site + "/performance/events"
    assert browser.post(endpoint, json=body).status_code == 403
    event = success(api.post(endpoint, json=body))["id"]
    assert_provision_denied(409, "propose", body, site_id=int(site.split("/")[-1]))
    assert decide(api, site, event, "approve").status_code == 409
    assert decide(api, site, event, "verify").status_code == 409
    verify_evidence(browser, site, source)
    success(decide(api, site, event, "verify"))
    assert decide(browser, site, event, "approve").status_code == 403
    assert assignment_score(api, site, aid)["score"] == 100
    success(decide(api, site, event, "approve"))
    assert decide(api, site, event, "approve").status_code == 409
    assert assignment_score(browser, site, aid)["score"] == 98
    assert assignment_score(browser, other, other_aid)["score"] == 100
    event_view = assignment_score(browser, site, aid)["events"][0]
    assert event_view["evidence_snapshot"][0]["id"] == source
    assert event_view["responsibility_assessment"] == body["responsibility_assessment"]
    success(decide(browser, site, event, "dispute"))
    assert success(api.get("/api/overview"))["pending_approvals"] == 1
    success(decide(api, site, event, "reverse"))
    reread = assignment_score(browser, site, aid)
    assert reread["score"] == 100
    assert [h["delta"] for h in reread["history"]] == [-2, 2]
    assert [r["action"] for r in reread["events"][0]["reviews"]] == ["verify", "approve", "dispute", "reverse"]
    _, second_issue = observation(browser, site)
    assert_provision_denied(409, "propose", {**body, "issue_id": second_issue}, site_id=int(site.split("/")[-1]))


def test_shared_attribution_periods_and_additional_review(api, client):
    register(api)
    coadmin = new_user(api, "Reviewer", "COMPANY_ADMIN")
    other_admin = client()
    login(other_admin, coadmin)
    one, two = new_user(api, "One"), new_user(api, "Two")
    mgr1, mgr2 = client(), client()
    login(mgr1, one)
    login(mgr2, two)
    site = new_site(api, "Excavation")
    aid = assign(api, site, one)["id"]
    bid = assign(api, site, two)["id"]
    assert_provision_denied(409, "assign", {"user_id": one["id"]}, site_id=int(site.split("/")[-1]))
    source, issue = observation(mgr1, site)
    verify_evidence(mgr1, site, source)
    proposed = payload(aid, source, issue, category="major", proposed_points=3, attributable=False)
    yesterday = (TODAY - timedelta(days=1)).isoformat()
    assert_provision_denied(422, "propose", {**proposed, "incident_date": yesterday}, site_id=int(site.split("/")[-1]))
    first = propose(site, proposed)
    assert first["status"] == "requires_review"
    assert decide(api, site, first["id"], "verify").status_code == 409
    success(decide(api, site, first["id"], "verify", attributable=True))
    assert decide(api, site, first["id"], "approve", additional_review=True).status_code == 409
    assert decide(other_admin, site, first["id"], "approve").status_code == 409
    success(decide(other_admin, site, first["id"], "approve", additional_review=True))
    assert assignment_score(mgr1, site, aid)["score"] == 97
    assert assignment_score(mgr2, site, bid)["score"] == 100
    assert decide(mgr2, site, first["id"], "dispute").status_code == 404
    second = propose(site, {**proposed, "assignment_id": bid, "proposed_points": 1})
    assert second["assignment_id"] == bid
    summaries = success(api.get("/api/overview"))["performance"]
    assert sorted(r["score"] for r in summaries) == [97, 100]


def test_historical_manager_scope_and_final_threshold(api, client):
    owner = register(api)
    person = new_user(api, "Historian")
    browser = client()
    login(browser, person)
    site = new_site(api, "Archive")
    start, end = TODAY - timedelta(days=10), TODAY - timedelta(days=2)
    aid = assign(api, site, person, start_date=start.isoformat(), end_date=end.isoformat())["id"]
    assert success(browser.get("/api/sites")) == []
    assert browser.get(site + "/records").status_code == 404
    successor = new_user(api, "Successor")
    current = client()
    login(current, successor)
    assign(api, site, successor)
    source, issue = observation(current, site, day=end)
    verify_evidence(current, site, source)
    provision("rules", {"minor": 25, "moderate": 26, "major": 30}, company_id=owner["company_id"])
    event = propose(site, payload(aid, source, issue, incident_date=end.isoformat()))["id"]
    success(decide(api, site, event, "verify"))
    success(decide(api, site, event, "approve"))
    source2, issue2 = observation(current, site, ref="DEL-43", day=end)
    pending = propose(site, payload(aid, source2, issue2, incident_date=end.isoformat()))["id"]
    provision("edit-site", {"status": "completed", "progress": 100}, site_id=int(site.split("/")[-1]))
    archived = assignment_score(browser, site, aid)
    assert archived["score"] == archived["final_score"] == 75
    assert archived["final_classification"] == "Needs improvement"
    assert archived["qualifies_as_good"] is False
    assert "complexity" in success(browser.get(site + "/performance"))["limitation"].lower()
    assert decide(api, site, pending, "verify").status_code == 409
    assert success(browser.get("/api/overview"))["performance"][0]["score"] == 75
    success(decide(browser, site, event, "dispute"))
    success(decide(api, site, event, "reverse"))
    assert assignment_score(browser, site, aid)["final_score"] == 100


def test_concurrent_approve_retries_create_one_ledger_entry(api, client):
    owner = register(api)
    second_session = client()
    login(second_session, owner)
    person = new_user(api, "Omar")
    site = new_site(api, "Tower")
    aid = assign(api, site, person)["id"]
    manager = client()
    login(manager, person)
    source, issue = observation(manager, site)
    verify_evidence(manager, site, source)
    event = propose(site, payload(aid, source, issue))["id"]
    success(decide(api, site, event, "verify"))
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda browser: decide(browser, site, event, "approve"), [api, second_session]))
    assert sorted(response.status_code for response in responses) == [200, 409]
    score = assignment_score(api, site, aid)
    assert score["score"] == 98 and len(score["history"]) == 1


def test_uncertain_attribution_rejection_keeps_full_score(api, client):
    register(api)
    person = new_user(api, "Alex")
    site = new_site(api, "Depot")
    aid = assign(api, site, person)["id"]
    manager = client()
    login(manager, person)
    source, issue = observation(manager, site)
    event = propose(site, payload(aid, source, issue, attributable=False, avoidable=False))["id"]
    success(decide(api, site, event, "reject"))
    assert decide(api, site, event, "approve").status_code == 409
    score = assignment_score(api, site, aid)
    assert (score["score"], score["history"], score["events"][0]["status"]) == (100, [], "rejected")


@pytest.mark.parametrize(("score", "label"), [
    (0, "Critical"), (39, "Critical"), (40, "Poor"), (59, "Poor"),
    (60, "Needs improvement"), (75, "Needs improvement"), (76, "Good"),
    (89, "Good"), (90, "Excellent"), (100, "Excellent"),
])
def test_final_classification_boundaries(score, label):
    assert classification(score) == label
