import hashlib
import logging
import os
from functools import lru_cache
from pathlib import Path
import threading
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
import pymupdf
from PIL import Image
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .core import LOCAL_DATA, Record, Site, User, add_record, audit, manager_writer, get_db, now, site_access
from .extraction import extract
from .intelligence import process_source

router = APIRouter(prefix="/sites/{site_id}")
logger = logging.getLogger("sitepilot.media")
audio_lock = threading.Lock()
FORMATS = {
    "document": {".pdf", ".docx", ".xlsx", ".csv", ".txt"},
    "photo": {".jpg", ".jpeg", ".png"},
    "audio": {".wav", ".mp3", ".ogg", ".webm", ".mp4", ".m4a", ".flac"},
}
AUDIO_TYPES = {".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".mp4": "audio/mp4"}


def file_path(record):
    root = Path(os.environ.get("SITEPILOT_STORAGE") or LOCAL_DATA / "uploads")
    return root / str(record.site_id) / str(record.id)


def is_reviewable_pdf(record):
    if record.kind != "document" or Path(record.title).suffix.lower() != ".pdf":
        return False
    path = file_path(record)
    if not path.is_file():
        return False
    # Older uploads have no validation flag. Inspect their actual file type.
    if "valid_pdf" in record.data:
        return record.data["valid_pdf"] is True
    try:
        with pymupdf.open(path) as document:
            return document.is_pdf and not document.needs_pass and 0 < len(document) <= 200
    except (OSError, RuntimeError, ValueError):
        return False


def scoped(db, site, rid, kinds):
    record = db.scalar(select(Record).where(Record.id == rid, Record.site_id == site.id, Record.kind.in_(kinds)))
    if record is None:
        raise HTTPException(404, "Source not found.")
    return record


def public(record):
    return {k: getattr(record, k) for k in ("id", "site_id", "kind", "title", "body", "data", "status", "created_at", "created_by")}


@router.post("/uploads", status_code=201)
def upload(file: UploadFile = File(), kind: Literal["document", "audio", "photo"] = Form(),
           category: str = Form("general", max_length=80), site: Site = Depends(site_access),
           user: User = Depends(manager_writer), db: Session = Depends(get_db)):
    name = Path((file.filename or "").replace("\\", "/")).name.strip()
    suffix = Path(name).suffix.lower()
    if len(name) > 200 or suffix not in FORMATS[kind]:
        raise HTTPException(415, "Unsupported filename or file format.")
    limit = 25_000_000 if kind == "audio" else 10_000_000
    record = add_record(db, site.id, user.id, kind, name, data={"filename": name, "category": category}, status="uploaded")
    path = file_path(record)
    path.parent.mkdir(parents=True, exist_ok=True)
    size, digest = 0, hashlib.sha256()
    try:
        with path.open("wb") as destination:
            while chunk := file.file.read(65536):
                size += len(chunk)
                if size > limit:
                    raise HTTPException(413, "File exceeds the upload limit.")
                digest.update(chunk)
                destination.write(chunk)
        if size == 0:
            raise HTTPException(422, "File is empty.")
        record.data = {**record.data, "size": size, "sha256": digest.hexdigest()}
        if kind == "photo":
            try:
                with Image.open(path) as picture:
                    if picture.format not in {"JPEG", "PNG"} or picture.width * picture.height > 24_000_000:
                        raise ValueError()
                    picture.verify()
            except Exception:
                raise HTTPException(422, "Attach a valid JPEG or PNG up to 24 megapixels.") from None
            record.status = "attached"
        elif kind == "document":
            try:
                sections = extract(path, suffix)
            except Exception as exc:
                record.status = "extraction_failed"
                record.data = {**record.data, "message": str(exc) if type(exc) is ValueError and
                               str(exc).startswith(("Document exceeds", "PDF is", "No machine-readable",
                                                   "CSV exceeds", "Office document", "Worksheet exceeds"))
                               else "Unable to extract text. Check the file format and encoding."}
            else:
                summary = []
                references = []
                for section in sections:
                    meta = {"source_id": record.id, "filename": name, "category": category,
                            "section": section.locator, "page": section.page, "fields": section.fields}
                    part = add_record(db, site.id, user.id, "document_section", f"{name} · {section.locator}", section.text, meta)
                    process_source(db, site.id, user.id, part)
                    if len(summary) < 4:
                        excerpt = " ".join(section.text.split())
                        summary.append(f"{section.locator}: {excerpt[:240]}{'…' if len(excerpt) > 240 else ''} [#{part.id}]")
                        references.append(part.id)
                record.status = "extracted"
                record.body = "Source excerpts\n" + "\n".join(summary)
                record.data = {**record.data, "section_count": len(sections), "evidence_ids": references}
        if kind == "document" and suffix == ".pdf":
            valid = is_reviewable_pdf(record)
            record.data = {**record.data, "valid_pdf": valid, "extraction_status": record.status}
            if valid:
                record.data = {**record.data, "version": 1, "submitted_by": user.id, "submitted_at": now().isoformat()}
                record.status = "submitted_for_approval"
        audit(db, site.id, user.id, "source_uploaded", {"record_id": record.id, "kind": kind})
        db.commit()
    except Exception:
        db.rollback()
        path.unlink(missing_ok=True)
        raise
    return public(record)


@router.get("/files/{record_id}")
def download(record_id: int, preview: bool = False, site: Site = Depends(site_access), db: Session = Depends(get_db)):
    record = scoped(db, site, record_id, FORMATS)
    path = file_path(record)
    if not path.is_file():
        raise HTTPException(404, "File unavailable.")
    suffix = Path(record.title).suffix.lower()
    audio = record.kind == "audio"
    mime = AUDIO_TYPES.get(suffix, "audio/" + suffix[1:]) if audio else "application/pdf" if is_reviewable_pdf(record) else "application/octet-stream"
    return FileResponse(path, media_type=mime, filename=record.title,
                        content_disposition_type="inline" if audio or (preview and mime == "application/pdf") else "attachment",
                        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@lru_cache(maxsize=1)
def whisper_model():
    from faster_whisper import WhisperModel
    model = os.getenv("STT_MODEL", "small")
    local = Path("data/models/whisper-small")
    if model == "small" and all((local / name).is_file() for name in ("model.bin", "config.json", "tokenizer.json")):
        model = str(local.resolve())
    return WhisperModel(model, device=os.getenv("STT_DEVICE", "cpu"),
                        compute_type=os.getenv("STT_COMPUTE_TYPE", "int8"))


@router.post("/audio/{record_id}/transcribe")
def transcribe(record_id: int, site: Site = Depends(site_access), user: User = Depends(manager_writer),
               db: Session = Depends(get_db)):
    record = scoped(db, site, record_id, ["audio"])
    if record.data.get("transcript_id"):
        return public(scoped(db, site, record.data["transcript_id"], ["transcript"]))
    if not audio_lock.acquire(blocking=False):
        raise HTTPException(409, "Transcription in progress. Retry when it completes.")
    try:
        db.refresh(record)
        if record.data.get("transcript_id"):
            return public(scoped(db, site, record.data["transcript_id"], ["transcript"]))
        try:
            import av
            with av.open(str(file_path(record))) as container:
                if not container.streams.audio or container.duration and container.duration > 900 * av.time_base:
                    raise ValueError("Unsupported audio duration.")
            segments, info = whisper_model().transcribe(str(file_path(record)), beam_size=3, vad_filter=True)
            timestamps = [{"start": s.start, "end": s.end, "text": s.text.strip()} for s in segments if s.text.strip()]
            if not timestamps:
                raise ValueError("No speech.")
        except Exception as exc:
            logger.info("transcription_failed audio_id=%d error_type=%s", record.id, type(exc).__name__)
            record.status = "transcription_failed"
            db.commit()
            raise HTTPException(422, "Transcription failed. Check the audio, model availability and 15-minute limit.") from None
        transcript = add_record(db, site.id, user.id, "transcript", record.title + " · transcript",
                                " ".join(s["text"] for s in timestamps),
                                {"source_id": record.id, "filename": record.title, "segments": timestamps,
                                 "language": info.language, "version": 1})
        record.data = {**record.data, "transcript_id": transcript.id, "original_transcript_id": transcript.id}
        record.status = "transcribed"
        process_source(db, site.id, user.id, transcript)
        audit(db, site.id, user.id, "audio_transcribed", {"audio_id": record.id, "transcript_id": transcript.id})
        db.commit()
        return public(transcript)
    finally:
        audio_lock.release()


class Correction(BaseModel):
    text: str = Field(min_length=1, max_length=60000)


@router.post("/transcripts/{record_id}/correct")
def correct(record_id: int, payload: Correction, site: Site = Depends(site_access),
            user: User = Depends(manager_writer), db: Session = Depends(get_db)):
    old = scoped(db, site, record_id, ["transcript"])
    audio = scoped(db, site, old.data["source_id"], ["audio"])
    if audio.data["transcript_id"] != old.id:
        raise HTTPException(409, "Open the latest transcript before correcting it.")
    if not payload.text.strip():
        raise HTTPException(422, "Enter a corrected transcript.")
    changed = db.execute(update(Record).where(Record.id == old.id, Record.status != "superseded")
                         .values(status="superseded"))
    if changed.rowcount != 1:
        raise HTTPException(409, "This transcript already has a newer version.")
    revision = add_record(db, site.id, user.id, "transcript", old.title, payload.text.strip(),
                          {"source_id": audio.id, "filename": audio.title, "previous_id": old.id,
                           "version": old.data["version"] + 1, "original_id": audio.data["original_transcript_id"]})
    audio.data = {**audio.data, "transcript_id": revision.id}
    for derived in db.scalars(select(Record).where(Record.site_id == site.id,
            Record.kind.in_(["event", "deviation", "contradiction", "task"]))):
        meta = derived.data or {}
        if derived.kind == "task" and (not meta.get("suggested") or derived.status != "open"):
            continue
        if old.id in meta.get("evidence_ids", []) or meta.get("source_id") == old.id:
            audit(db, site.id, user.id, "derived_record_superseded",
                  {"record_id": derived.id, "previous_status": derived.status, "revision": revision.id})
            derived.status = "superseded"
    process_source(db, site.id, user.id, revision)
    audit(db, site.id, user.id, "transcript_corrected", {"previous_id": old.id, "record_id": revision.id})
    db.commit()
    return public(revision)
