"""Exercise the persisted site workflow through the same public API as the browser."""
from datetime import date
from io import BytesIO
import os
from pathlib import Path

import pymupdf
import pytest
from docx import Document
from openpyxl import Workbook
from PIL import Image


@pytest.fixture
def site(api, site_team):
    def post(url, **kwargs):
        response = api.post(url, **kwargs)
        assert response.is_success, (url, response.text)
        return response.json()
    return site_team[2][0], post


def test_delivery_to_pdf_and_notice(api, site, site_team):
    root, post = site
    def upload(name, content, kind, category):
        return post(root + "/uploads", files={"file":(name, content)}, data={"kind":kind,"category":category})
    day = date.today().isoformat()
    src = upload("schedule.csv", b"activity,planned_date,actual_date\nfoundation work,2026-05-01,2026-05-03", "document", "schedule")
    assert src["status"] == "extracted"
    obs = post(root+"/observations", json={"text":"The concrete delivery was delayed by two days. Foundation work could not continue as planned.", "date":day})
    post(root+f"/records/{obs['id']}/review", json={"status":"verified"})
    deviations = api.get(root+"/records?kind=deviation").json()
    assert any(r["data"]["variance_days"] == 2 for r in deviations)
    ids = []
    for color in ("red","blue"):
        image = BytesIO()
        Image.new("RGB", (24,18), color).save(image, "PNG")
        ids.append(upload(color+".png", image.getvalue(), "photo", "report_attachment")["id"])
    for kind in ("daily","risk"):
        assert api.post(root+"/reports",json={"kind":kind,"date":day,"photo_ids":ids[:1]}).status_code == 422
        report = post(root+"/reports",json={"kind":kind,"date":day,"photo_ids":ids})
        result = api.get(root+f"/reports/{report['id']}/pdf")
        assert result.status_code == 200
        with pymupdf.open(stream=result.content,filetype="pdf") as pdf:
            assert all(pdf[i].get_images() for i in [-2,-1])
            assert "Photo evidence" in pdf[-1].get_text()
    week = post(root+"/reports",json={"kind":"weekly","date":day})
    assert obs["id"] in week["data"]["evidence_ids"]
    claim = post(root+"/claims",json={"deviation_id":deviations[0]["id"],"type":"Delay notice"})
    assert claim["data"]["checklist"]
    url = root+f"/records/{claim['id']}/review"
    for status in ("draft","submitted_for_approval"):
        post(url,json={"status":status, **({"body":claim["body"]+"\nReviewed by manager."} if status=="draft" else {})})
    assert site_team[1].post(url,json={"status":"approved","version":3}).is_success
    assert api.post(url,json={"status":"issued_externally"}).status_code == 422
    post(url,json={"status":"issued_externally","confirm_issued":True})
    task = api.get(root+"/records?kind=task").json()[0]
    task_url = root+f"/records/{task['id']}"
    assert api.post(task_url+"/review",json={"status":"closed"}).status_code == 403
    assert api.get(task_url).json()["status"] == "open"
    for version, status in enumerate(("in_progress", "closed"), 1):
        result = site_team[1].post(task_url+"/review",json={"status":status,"version":version})
        assert result.is_success, result.text
        assert api.get(task_url).json()["status"] == status
    answer = post(root+"/assistant",json={"question":"Which activities are delayed?"})
    assert answer["evidence_ids"] and api.get(root+"/assistant").json()


@pytest.mark.parametrize("ext", ["pdf","docx","xlsx","txt"])
def test_document_format(api,site,ext):
    root, post = site
    content = BytesIO()
    phrase = "Foundation work"
    if ext == "pdf":
        with pymupdf.open() as doc:
            doc.new_page().insert_text((50,50),phrase)
            doc.save(content)
    elif ext == "docx":
        doc = Document()
        doc.add_paragraph(phrase)
        doc.save(content)
    elif ext == "xlsx":
        doc = Workbook()
        doc.active.append(["activity"])
        doc.active.append([phrase])
        doc.save(content)
    else:
        content.write(phrase.encode())
    record = post(root+"/uploads",files={"file":("practice."+ext,content.getvalue())},data={"kind":"document"})
    assert record["status"] == ("submitted_for_approval" if ext == "pdf" else "extracted")
    section = api.get(root+"/records?kind=document_section").json()[0]
    assert phrase in section["body"] and section["data"]["source_id"] == record["id"]
    assert api.get(root+f"/files/{record['id']}").content == content.getvalue()


def test_local_voice(api,site,site_team):
    audio = os.getenv("SITEPILOT_TEST_AUDIO")
    if not audio:
        pytest.skip("Set SITEPILOT_TEST_AUDIO to the practice delivery recording for the real CPU transcription check.")
    root,post=site
    original = Path(audio).read_bytes()
    record = post(root+"/uploads",files={"file":("practice.wav",original)},data={"kind":"audio"})
    transcript = post(root+f"/audio/{record['id']}/transcribe")
    assert "concrete" in transcript["body"].lower() and transcript["data"]["segments"]
    revised = post(root+f"/transcripts/{transcript['id']}/correct",json={"text":"The concrete delivery was delayed by two days."})
    assert revised["data"]["previous_id"] == transcript["id"]
    assert api.get(root+f"/records/{transcript['id']}").json()["body"] == transcript["body"]
    assert api.get(root+f"/files/{record['id']}").content == original
    post(root+f"/records/{revised['id']}/review", json={"status":"verified"})
    photos = []
    for color in ("green", "yellow"):
        image = BytesIO()
        Image.new("RGB", (24,18), color).save(image, "PNG")
        photo = post(root+"/uploads", files={"file":(color+".png",image.getvalue())}, data={"kind":"photo"})
        photos.append(photo["id"])
    report = post(root+"/reports", json={"kind":"daily","date":date.today().isoformat(),"photo_ids":photos})
    reviewer = site_team[1]
    queue = reviewer.get("/api/admin/pdfs")
    assert queue.is_success
    submission = next(r for r in queue.json() if r["id"] == report["id"])
    assert submission["status"] == "submitted_for_approval"
    pdf_url = root+f"/reports/{report['id']}/pdf"
    pdf = reviewer.get(pdf_url).content
    with pymupdf.open(stream=pdf, filetype="pdf") as document:
        assert "concrete delivery" in document[0].get_text().lower()
    decision = reviewer.post(root+f"/records/{report['id']}/review",
                             json={"status":"approved","version":submission["version"],"reason":"Reviewed the PDF."})
    assert decision.is_success, decision.text
    assert api.get(pdf_url).content == pdf
    assert api.get(root+f"/records/{report['id']}").json()["status"] == "approved"


def test_invalid_sources(api,site):
    root,post=site
    for ext,kind in (("pdf","document"),("wav","audio")):
        record=post(root+"/uploads",files={"file":("broken."+ext,b"not a valid file")},data={"kind":kind})
        if kind=="document":
            assert record["status"]=="extraction_failed"
        else:
            assert api.post(root+f"/audio/{record['id']}/transcribe").status_code==422
    assert api.post(root+"/uploads",files={"file":("broken.png",b"broken")},data={"kind":"photo"}).status_code==422

