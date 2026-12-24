"""Integrated intelligence tests plus isolated checks of the optional provider."""
from uuid import uuid4
from unittest.mock import MagicMock

import httpx
import pytest

from backend import provider


def post(api, path, body, code=None):
    response = api.post(path, json=body)
    if code is None:
        assert response.is_success, response.text
    else:
        assert response.status_code == code, response.text
    return response.json()


@pytest.fixture
def workspace(site_team):
    manager, _, sites = site_team
    return manager, sites[0]


def bring_evidence(api, root, title, text, **fields):
    return post(api, root+"/observations", {"title":title,"text":text,**fields})


def list_kind(api, root, kind):
    result = api.get(root+"/records",params={"kind":kind})
    assert result.is_success
    return result.json()


def review(api, root, record, status, **extras):
    return post(api, f"{root}/records/{record['id']}/review", {"status":status, **extras})


def test_quantities_variance_and_conflicts(workspace):
    api, root = workspace
    a = bring_evidence(api, root, "Planned delivery", "Reference: D-18\nActivity: Delivery\nPlanned date: 2026-03-04")
    b = bring_evidence(api, root, "Supplier record", "Reference: D-18\nActivity: Delivery\nActual date: 2026-03-06")
    deviations = list_kind(api,root,"deviation")
    assert len(deviations) == 1
    assert deviations[0]["data"]["variance_days"] == 2
    assert set(deviations[0]["data"]["evidence_ids"]) == {a["id"], b["id"]}
    c = bring_evidence(api, root, "Delivery note", "Reference: D-18\nActivity: Delivery\nActual date: 2026-03-07")
    conflict = list_kind(api,root,"contradiction")[0]
    assert conflict["status"] == "unresolved"
    assert {b["id"], c["id"]} == set(conflict["data"]["evidence_ids"])
    resolved = review(api,root,conflict,"resolved",reason="Both dates retained for the reviewer; signed note checked.")
    assert resolved["data"]["history"][0]["status"] == "unresolved"
    assert resolved["data"]["resolution"]


@pytest.mark.parametrize("message", ["No delay was reported.", "The delivery was not delayed by two days.",
                                      "Die Betonlieferung war nicht verspätet.", "Activity: Walls\nDelay days: 0"])
def test_negation_is_not_a_delay(workspace, message):
    api, root = workspace
    bring_evidence(api, root, "Site diary", message)
    assert not list_kind(api,root,"deviation")


def test_claim_review_citations_and_withdrawal(workspace, site_team):
    api, root = workspace
    observation = bring_evidence(api, root, "Concrete", "The concrete delivery was delayed by two days. Because of this, foundation work could not continue as planned. We also had additional labour and equipment costs.")
    dev = list_kind(api,root,"deviation")[0]
    assert dev["data"]["facts"]["delay_days"] == 2
    assert dev["data"]["facts"]["activity"] == "foundation work"
    review(api,root,observation,"verified")
    draft = post(api,root+"/claims",{"deviation_id":dev["id"],"type":"Additional-cost notice"})
    checklist = {r["item"]:r["status"] for r in draft["data"]["checklist"]}
    assert checklist["Cost amount"] == "Missing"
    assert checklist["Potential contractual deadline"] == "Missing"
    assert checklist["Affected activity"] == "Available"
    draft = review(api,root,draft,"draft",body=draft["body"]+"\nHuman reviewed draft.",version=1)
    assert draft["data"]["version"] == 2 and draft["data"]["history"][0]["body"]
    post(api,f"{root}/records/{draft['id']}/review",{"status":"draft","body":"Stale edit","version":1},409)
    review(api,root,draft,"submitted_for_approval")
    review(api,root,observation,"rejected",reason="Superseded by signed record")
    post(api,root+"/claims",{"deviation_id":dev["id"]},409)
    post(site_team[1],f"{root}/records/{draft['id']}/review",{"status":"approved","version":3},409)


def test_claim_human_external_confirmation(workspace, site_team):
    api, root = workspace
    bring_evidence(api,root,"Delivery","The delivery was delayed by 2 days.")
    dev = list_kind(api,root,"deviation")[0]
    draft = post(api,root+"/claims",{"deviation_id":dev["id"]})
    path = f"{root}/records/{draft['id']}/review"
    post(api,path,{"status":"issued_externally","confirm_issued":True},409)
    review(api,root,draft,"submitted_for_approval")
    review(site_team[1],root,draft,"approved",version=2)
    post(api,path,{"status":"issued_externally"},422)
    issued = review(api,root,draft,"issued_externally",confirm_issued=True)
    assert issued["status"] == "issued_externally"


def test_assistant_report_handoff_and_historical_evidence(workspace, site_team):
    api, root = workspace
    obs = bring_evidence(api,root,"Pour record","Steelwork completed at the north abutment.",date="2024-05-03")
    answer = post(api,root+"/assistant",{"question":"Show evidence for abutment", "date":"2026-11-20"})
    assert obs["id"] in answer["evidence_ids"]
    handoff = post(api,root+"/assistant",{"question":"Generate yesterday's risk report","date":"2026-11-20"})
    assert handoff["action"] == {"type":"compose_report","kind":"risk","date":"2026-11-19"}
    assert not list_kind(api,root,"report")
    post(api,root+"/reports",{"kind":"risk","date":"2026-11-19","photo_ids":[]},422)
    assert len(api.get(root+"/assistant").json()) == 2
    assert not list_kind(api,root,"chat")
    other_site = site_team[2][1]
    assert api.get(other_site+"/assistant").json() == []
    company = post(site_team[1],"/api/company/assistant",{"question":"Show evidence for abutment"})
    assert len(company["results"]) == 2 and obs["id"] in company["evidence_ids"]


def test_overdue_tasks_and_verified_weekly_report(workspace):
    api, root = workspace
    due = post(api,root+"/tasks",{"title":"Confirm delivery","due_date":"2026-04-09"})
    future = post(api,root+"/tasks",{"title":"Next week's review","due_date":"2026-04-17"})
    answer = post(api,root+"/assistant",{"question":"Show overdue actions","date":"2026-04-10"})
    assert answer["evidence_ids"] == [due["id"]] and future["id"] not in answer["evidence_ids"]
    obs = bring_evidence(api,root,"Diary","Activity: Formwork\nWorkforce: 6",date="2026-04-07")
    review(api,root,obs,"verified")
    other = bring_evidence(api,root,"Diary","Activity: Steelwork\nWorkforce: 20",date="2026-04-07")
    report = post(api,root+"/reports",{"kind":"weekly","date":"2026-04-10"})
    assert obs["id"] in report["data"]["evidence_ids"] and other["id"] not in report["data"]["evidence_ids"]
    assert "6" in report["body"] and "equipment" in report["data"]["missing"]


@pytest.mark.parametrize("HTTP_status,content,expected", [
    (200,'{"questions":["Which source documents can support the timeline?"]}',"available"),
    (200,"invalid json","unavailable"), (200,'{"nothing":[]}',"unavailable"),
    (200,'{"questions":["The notice deadline is 21 days?"]}',"invalid_response"),
    (401,"bad credentials","unavailable"), (429,"rate limited","unavailable"),
    (503,"down","unavailable"), (0,"timeout","unavailable"),
])
def test_provider_contract(monkeypatch, HTTP_status, content, expected):
    # No real key, HTTP transport, project context or user prompt is used.
    monkeypatch.setenv("OPENROUTER_API_KEY","local-fixture-only")
    monkeypatch.setenv("OPENROUTER_BASE_URL","https://openrouter.ai/api/v1")
    monkeypatch.setattr(provider, "_cache", {})
    connection = MagicMock()
    monkeypatch.setattr(provider.httpx, "Client", lambda **kw: connection)
    caller = connection.__enter__.return_value.post
    if HTTP_status:
        caller.return_value = httpx.Response(HTTP_status,json={"choices":[{"message":{"content":content}}]})
    else:
        caller.side_effect = httpx.ReadTimeout("timed out")
    result = provider.review_questions("claims")
    assert result[1] == expected
    assert provider.review_questions("claims") == result
    assert caller.call_count == 1
    outgoing = caller.call_args.kwargs["json"]
    assert outgoing["messages"][1]["content"] == provider.TOPICS["claims"]
    assert outgoing["max_tokens"] <= 300
    assert not provider.review_questions("arbitrary private site text")[0]
    assert caller.call_count == 1


def test_provider_unconfigured(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY",raising=False)
    assert provider.review_questions("claims") == ([], "unconfigured")

