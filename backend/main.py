import logging
import os
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

load_dotenv()

from . import auth, core, intelligence, media, pdf_export, performance

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


@asynccontextmanager
async def lifespan(app):
    core.init_db()
    yield


app = FastAPI(title="SitePilot AI", lifespan=lifespan)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, error: RequestValidationError):
    details = [{key: entry[key] for key in ("loc", "msg", "type")} for entry in error.errors()]
    return JSONResponse({"detail": details}, status_code=422)


@app.middleware("http")
async def protect_browser_requests(request: Request, call_next):
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        origin = request.headers.get("origin")
        if origin:
            allowed = {s.strip().rstrip("/") for s in os.environ.get(
                "SITEPILOT_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000").split(",")}
            same = urlsplit(origin).netloc == request.headers.get("host") and urlsplit(origin).scheme == request.url.scheme
            if origin not in allowed and not same:
                return JSONResponse({"detail": "Unrecognised request origin."}, status_code=403)
    response = await call_next(request)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


for router in (auth.router, performance.router, intelligence.router, intelligence.company_router, media.router, pdf_export.router):
    app.include_router(router, prefix="/api")


@app.get("/api/health")
def health():
    return {"status": "ok"}
