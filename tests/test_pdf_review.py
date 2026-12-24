from datetime import date
from secrets import token_urlsafe

import pymupdf
import pytest

from backend import core
from backend.auth import hash_password


def create_report(manager, scope):
    response = manager.post(scope + "/reports", json={"kind": "weekly", "date": date.today().isoformat()})
    assert response.status_code == 201, response.text
    assert response.json()["status"] == "submitted_for_approval"
    return response.json()


def upload(manager, scope, name, content):
    return manager.post(scope + "/uploads", files={"file": (name, content)}, data={"kind": "document"})


def test_generated_pdf_review_and_archived_versions(site_team):
    manager, admin, (scope, _) = site_team
    report = create_report(manager, scope)
    rid = report["id"]
    review = scope + f"/records/{rid}/review"
    rows = admin.get("/api/admin/pdfs").json()
    assert len(rows) == 1 and rows[0]["site_name"] == "North"
    old_url = rows[0]["pdf_url"]
    old_content = admin.get(old_url).content
    assert old_content.startswith(b"%PDF")
    assert manager.get("/api/admin/pdfs").status_code == 403
    assert manager.post(review,json={"status":"approved","version":1}).status_code == 403
    assert admin.post(review,json={"status":"approved"}).status_code == 422
    assert admin.post(review,json={"status":"rejected","version":1}).status_code == 422
    assert admin.post(review,json={"status":"approved","version":9}).status_code == 409
    reject = admin.post(review,json={"status":"rejected","version":1,"reason":"Add the work location."})
    assert reject.status_code == 200, reject.text
    assert reject.json()["data"]["decided_version"] == 1
    assert admin.get(old_url).content == old_content
    assert admin.get("/api/admin/pdfs").json()[0]["status"] == "rejected"
    edit = manager.post(review,json={"status":"draft","body":"Human-reviewed location: loading bay.", "version":2})
    assert edit.is_success and admin.get("/api/admin/pdfs").json() == []
    submit = manager.post(review,json={"status":"submitted_for_approval","version":3})
    assert submit.is_success and submit.json()["data"]["pdf_version"] == 4
    row = admin.get("/api/admin/pdfs").json()[0]
    assert row["version"] == 4 and row["pdf_url"] != old_url
    new_bytes = admin.get(row["pdf_url"]).content
    with pymupdf.open(stream=new_bytes,filetype="pdf") as pdf:
        assert "loading bay" in pdf[0].get_text()
    assert admin.get(old_url).content == old_content
    assert admin.post(review,json={"status":"approved","version":1}).status_code == 409
    decision = admin.post(review,json={"status":"approved","version":4})
    assert decision.is_success and decision.json()["data"]["decided_version"] == 4
    assert manager.get(scope + f"/reports/{rid}/pdf").content == new_bytes
    assert admin.get("/api/admin/pdfs").json()[0]["status"] == "approved"


def test_uploaded_pdfs_validated_and_scoped(site_team, client):
    manager, admin, (north, south) = site_team
    with pymupdf.open() as pdf:
        pdf.new_page()  # Scanned or text-free PDFs remain reviewable.
        content = pdf.tobytes()
    good = upload(manager, north, "scan.PDF", content).json()
    assert good["data"]["extraction_status"] == "extraction_failed"
    assert good["status"] == "submitted_for_approval"
    bad = upload(manager, south, "renamed.pdf", b"plain text renamed to PDF").json()
    upload(manager, south, "note.txt", b"Supplier note")
    generated = create_report(manager,south)
    rows = admin.get("/api/admin/pdfs").json()
    assert {row["id"] for row in rows} == {good["id"], generated["id"]}
    assert {row["site_name"] for row in rows} == {"North","South"}
    row = next(row for row in rows if row["id"] == good["id"])
    reviewed = admin.get(row["pdf_url"])
    assert reviewed.headers["content-type"].startswith("application/pdf") and reviewed.content == content
    dec = admin.post(north+f"/records/{good['id']}/review",json={"status":"approved","version":1})
    assert dec.is_success and dec.json()["data"]["decided_version"] == 1
    assert admin.post(south+f"/records/{bad['id']}/review",json={"status":"approved","version":1}).status_code == 422
    outsider = client()
    secret = token_urlsafe(16)
    with core.SessionLocal.begin() as db:
        company = core.Company(name="Unrelated")
        db.add(company)
        db.flush()
        db.add(core.User(company_id=company.id,name="Other",email="other@example.test",role="COMPANY_ADMIN",password_hash=hash_password(secret)))
    assert outsider.post("/api/auth/login",json={"email":"other@example.test","password":secret}).is_success
    assert outsider.get("/api/admin/pdfs").json() == []
    assert outsider.get(row["pdf_url"]).status_code == 404
    assert outsider.post(north+f"/records/{good['id']}/review",json={"status":"rejected","version":2,"reason":"Other tenant"}).status_code == 404


def test_admin_cannot_author_site_work(site_team):
    manager, admin, (scope, _) = site_team
    report = create_report(manager,scope)
    rid = report["id"]
    for path, payload in [
        ("/observations", {"text":"Try to enter a site diary"}),
        ("/reports", {"kind":"weekly","date":date.today().isoformat()}),
        ("/tasks", {"title":"Site action"}),
        ("/claims", {"deviation_id":rid}),
        (f"/transcripts/{rid}/correct", {"text":"changed"}),
        (f"/records/{rid}/review", {"status":"draft","body":"changed"}),
    ]:
        assert admin.post(scope + path,json=payload).status_code == 403
    assert admin.post(scope + f"/audio/{rid}/transcribe").status_code == 403
    for kind, name in [("document","report.pdf"),("audio","capture.wav"),("photo","attachment.png")]:
        assert admin.post(scope+"/uploads",files={"file":(name,b"data")},data={"kind":kind}).status_code == 403
