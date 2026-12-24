from io import BytesIO
from xml.sax.saxutils import escape

from fastapi import APIRouter, Depends, HTTPException, Response
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.utils import ImageReader
from reportlab.platypus import Image, PageBreak, Paragraph, SimpleDocTemplate, Spacer
from sqlalchemy import ForeignKey, LargeBinary, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.orm import Session

from .core import Base, Record, Site, admin, get_db, record_dict, site_access
from .media import file_path, is_reviewable_pdf, scoped

router = APIRouter()
QUEUE_STATES = {"submitted_for_approval", "approved", "rejected"}


class SubmittedPDF(Base):
    __tablename__ = "submitted_pdfs"
    record_id: Mapped[int] = mapped_column(ForeignKey("records.id"), primary_key=True)
    version: Mapped[int] = mapped_column(primary_key=True)
    content: Mapped[bytes] = mapped_column(LargeBinary)


def render_pdf(db, site, record):
    stream = BytesIO()
    doc = SimpleDocTemplate(stream, pagesize=A4, title=record.title, author="SitePilot AI",
                            leftMargin=48, rightMargin=48, topMargin=52, bottomMargin=48)
    styles = getSampleStyleSheet()
    body = ParagraphStyle("Body", parent=styles["BodyText"], fontSize=10.5, leading=15, spaceAfter=6)
    story = [Paragraph(escape(site.name), styles["Heading3"]), Paragraph(escape(record.title), styles["Title"]),
             Paragraph(escape(f"Status: {record.status}  |  Record #{record.id}"), body), Spacer(1, 10)]
    for paragraph in record.body.splitlines():
        if paragraph.strip():
            story.append(Paragraph(escape(paragraph), body))
    evidence = record.data.get("evidence_ids", [])
    if evidence:
        story.append(Paragraph("Source evidence", styles["Heading2"]))
        rows = db.scalars(select(Record).where(Record.site_id == site.id, Record.id.in_(evidence)))
        for source in rows:
            label = f"[#{source.id}] {source.title} ({source.status})"
            story.append(Paragraph(escape(label), body))
    for index, photo_id in enumerate(record.data.get("photo_ids", []), 1):
        photo = scoped(db, site, photo_id, ["photo"])
        path = file_path(photo)
        if not path.is_file():
            raise HTTPException(409, "A photo attachment is unavailable. Restore the file before export.")
        width, height = ImageReader(str(path)).getSize()
        scale = min((doc.width - 12) / width, (doc.height - 120) / height)
        story.extend([PageBreak(), Paragraph("Photo evidence", styles["Heading2"]),
                      Paragraph(escape(f"Attachment {index} · {photo.title} [#{photo.id}]"), body),
                      Spacer(1, 12), Image(str(path), width=width * scale, height=height * scale)])

    def footer(canvas, document):
        canvas.setFillColor(colors.HexColor("#475569"))
        canvas.setFont("Helvetica", 9)
        canvas.drawString(48, 26, "SitePilot AI")
        canvas.drawRightString(A4[0] - 48, 26, str(document.page))

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return stream.getvalue()


def freeze_submission(db, site, record):
    """Capture bytes in the transaction that submits this reviewed content."""
    version = record.data.get("version", 1)
    snapshot = db.get(SubmittedPDF, (record.id, version))
    if snapshot is None:
        content = render_pdf(db, site, record)
        try:
            with db.begin_nested():
                snapshot = SubmittedPDF(record_id=record.id, version=version, content=content)
                db.add(snapshot)
                db.flush()
        except IntegrityError:
            snapshot = db.get(SubmittedPDF, (record.id, version))
            if snapshot is None:
                raise
    record.data = {**record.data, "pdf_version": version}
    return snapshot


@router.get("/admin/pdfs")
def pdf_queue(user=Depends(admin), db: Session = Depends(get_db)):
    items = db.execute(select(Record, Site.name).join(Site, Site.id == Record.site_id)
                       .where(Site.company_id == user.company_id, Record.kind.in_(("document", "report")))
                       .order_by(Record.id.desc()))
    result = []
    for record, site_name in items:
        version = record.data.get("version", 1)
        status = record.status
        prefix = f"/api/sites/{record.site_id}"
        if record.kind == "report" and status in QUEUE_STATES:
            pdf_version = record.data.get("pdf_version", version)
            url = f"{prefix}/reports/{record.id}/pdf?version={pdf_version}&preview=true"
        elif is_reviewable_pdf(record) and status in QUEUE_STATES | {"extracted", "extraction_failed"}:
            url = f"{prefix}/files/{record.id}?preview=true"
            if status in {"extracted", "extraction_failed"}:
                status = "submitted_for_approval"
        else:
            continue
        result.append({**record_dict(record), "status":status, "site_name":site_name, "version":version, "pdf_url":url})
    return result


@router.get("/sites/{site_id}/reports/{record_id}/pdf")
def export_pdf(record_id: int, version: int | None = None, preview: bool = False, site: Site = Depends(site_access), db: Session = Depends(get_db)):
    record = scoped(db, site, record_id, ["report", "claim"])
    current = record.data.get("version", 1)
    if record.kind == "report" and (record.status in QUEUE_STATES or version is not None):
        requested = version if version is not None else record.data.get("pdf_version", current)
        snapshot = db.get(SubmittedPDF, (record.id, requested))
        if snapshot is None:
            if requested != current or record.status not in QUEUE_STATES or record.data.get("pdf_version"):
                raise HTTPException(404, "Submitted PDF version unavailable.")
            snapshot = freeze_submission(db, site, record)
            db.commit()
        content = snapshot.content
    else:
        content = render_pdf(db, site, record)
    disposition = "inline" if preview else "attachment"
    return Response(content, media_type="application/pdf", headers={
        "Content-Disposition": f'{disposition}; filename="sitepilot-{record.kind}-{record.id}.pdf"',
        "Cache-Control": "private, no-store",
    })
