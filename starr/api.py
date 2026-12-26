"""The web service. Start it with: uvicorn starr.api:app"""
import hashlib
import json
import os
import re
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from starr import assistant, officer
from starr.auth import Auth
from starr.core_system import CoreSystem
from starr.pipeline import Pipeline
from starr.reader import Reader
from starr.store import Store


LARGEST_REQUEST = 210_000_000
MOST_WAITING = 500
HEADERS = {  # the browser runs only files from this server, and no other site can show our pages in a frame
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' blob:; font-src 'self'; connect-src 'self'; "
                               "form-action 'self'; base-uri 'none'; frame-ancestors 'none'; object-src 'none'",
    "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer", "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin", "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
}


WEB = Path(__file__).parent / "web"


def first_page() -> tuple[str, str]:
    """index.html with the version of our page files in their address: /v/3f2a.../app.js. The browser can then keep them for good,
    and after an update every file is the new one. All scripts are asked for at once, not one after the other."""
    files = sorted(p for p in WEB.iterdir() if p.suffix in (".js", ".css"))
    version = hashlib.sha256(b"".join(p.name.encode() + p.read_bytes() for p in files)).hexdigest()[:12]
    page = (WEB / "index.html").read_text(encoding="utf-8")
    early = "".join(f'<link rel="modulepreload" href="/v/{version}/{p.name}">\n' for p in files if p.suffix == ".js")
    page = page.replace('href="/app.css"', f'href="/v/{version}/app.css"').replace('src="/app.js"', f'src="/v/{version}/app.js"')
    return version, page.replace("</head>", early + "</head>")


def is_upload(path: str) -> bool:
    return path == "/api/claims" or bool(re.fullmatch(r"/api/claims/\d+/reply", path))


class EvalClaim(BaseModel):
    claim_id: str = Field(min_length=1, max_length=100)
    policy_number: str = Field(min_length=1, max_length=100)
    files: list[Annotated[str, Field(max_length=4000)]] = Field(min_length=1, max_length=200)
    network: bool | None = None


def create_app(pipeline: Pipeline | None = None, helper=None) -> FastAPI:
    @asynccontextmanager
    async def life(app):
        app.state.pipeline = p = pipeline or Pipeline(Store(os.environ.get("STARR_DATA") or "data"), Reader(), CoreSystem())
        app.state.auth = Auth(p.store)
        app.state.assistant = helper or assistant.model_from_settings()
        app.state.sender = sender = officer.Sender(p.store, p.core)
        for job in (p.run, sender.run):
            threading.Thread(target=job, daemon=True).start()
        yield
        for x in (p, sender):
            x.stopping = True
            x.wake.set()
        for model in (p.reader, p.hand, app.state.assistant):
            if hasattr(model, "stop"):
                model.stop()

    app = FastAPI(title="Starr claims copilot", lifespan=life, docs_url=None, redoc_url=None, openapi_url=None)
    https = (os.environ.get("STARR_PUBLIC_URL") or "").startswith("https://")
    app.state.cookie = "__Host-starr" if https else "starr"  # with __Host- the browser accepts the cookie only over HTTPS

    version, page = first_page()

    @app.middleware("http")
    async def protect(request: Request, call_next):
        size = request.headers.get("content-length", "0")
        if request.method == "POST" and (not size.isdigit() or int(size) > (LARGEST_REQUEST if is_upload(request.url.path) else 1_000_000)):
            return JSONResponse({"detail": "The request is too large"}, 413)
        if request.method == "POST" and is_upload(request.url.path) and app.state.auth.user(request.cookies.get(app.state.cookie)) is None:
            return JSONResponse({"detail": "Please log in"}, 401)  # before the files are received
        request.scope["headers"] = [h for h in request.scope["headers"] if h[0] != b"range"]  # CVE-2025-62727: a crafted Range header can stop the server
        response = await call_next(request)
        for name, value in HEADERS.items():
            response.headers[name] = value
        if https:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        elif response.status_code == 200 and request.url.path.startswith((f"/v/{version}/", "/fonts/")):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        else:  # the browser asks if its copy is still the newest, so an update is seen at once
            response.headers.setdefault("Cache-Control", "no-cache")
        return response

    app.include_router(officer.router)

    @app.get("/health")
    def health(request: Request):
        request.app.state.pipeline.store.run("SELECT 1")
        return {"ok": True}

    if os.environ.get("STARR_EVAL_API") == "1":  # the test hook from the brief
        @app.post("/api/eval/claims")
        def receive(claim: EvalClaim, request: Request):
            p = request.app.state.pipeline
            if p.store.run("SELECT COUNT(*) AS n FROM claims WHERE status='queued'")[0]["n"] >= MOST_WAITING:
                raise HTTPException(429, "Too many claims are waiting. Try again later")
            p.store.add(claim.claim_id, claim.policy_number.strip(), {"files": claim.files, "network": claim.network, "claim_type": "hospitalisation", "policy_number": claim.policy_number.strip()})
            p.wake.set()
            base = os.environ.get("STARR_PUBLIC_URL") or str(request.base_url)
            return {"status_url": f"{base.rstrip('/')}/api/eval/claims/{quote(claim.claim_id, safe='')}"}

        @app.get("/api/eval/claims/{claim_id:path}")
        def status(claim_id: str, request: Request):
            claim = request.app.state.pipeline.store.claim(claim_id)
            if claim is None or claim["source"] != "api":  # an uploaded claim is only for people with a login
                raise HTTPException(404, "This claim was not received")
            result = json.loads(claim["result"]) if claim["status"] == "ready" else None
            return {"status": claim["status"],
                    "result": {k: result[k] for k in ("decision", "payable_amount", "fields", "fraud_flags")} | {"claim_type": result.get("claim_type", "inpatient")} if result else None}

    @app.api_route("/", methods=["GET", "HEAD"])
    def index():
        return HTMLResponse(page)

    app.mount(f"/v/{version}", StaticFiles(directory=WEB))
    app.mount("/", StaticFiles(directory=WEB, html=True))
    return app


app = create_app()
