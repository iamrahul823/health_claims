"""The web service. Start it with: uvicorn starr.api:app"""
import json
import os
import threading
from contextlib import asynccontextmanager
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from starr.core_system import CoreSystem
from starr.pipeline import Pipeline
from starr.reader import Reader
from starr.store import Store


class EvalClaim(BaseModel):
    claim_id: str = Field(min_length=1, max_length=100)
    policy_number: str = Field(min_length=1, max_length=100)
    files: list[str] = Field(min_length=1, max_length=200)
    network: bool | None = None


def create_app(pipeline: Pipeline | None = None) -> FastAPI:
    @asynccontextmanager
    async def life(app):
        app.state.pipeline = p = pipeline or Pipeline(Store(os.environ.get("STARR_DATA") or "data"), Reader(), CoreSystem())
        worker = threading.Thread(target=p.run, daemon=True)
        worker.start()
        yield
        p.stopping = True
        p.wake.set()
        if hasattr(p.reader, "stop"):
            p.reader.stop()

    app = FastAPI(title="Starr claims copilot", lifespan=life, docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/health")
    def health(request: Request):
        waiting = request.app.state.pipeline.store.run("SELECT status, COUNT(*) AS n FROM claims GROUP BY status")
        return {"ok": True, "claims": {r["status"]: r["n"] for r in waiting}}

    if os.environ.get("STARR_EVAL_API") == "1":  # the test hook from the brief
        @app.post("/api/eval/claims")
        def receive(claim: EvalClaim, request: Request):
            p = request.app.state.pipeline
            p.store.add(claim.claim_id, claim.policy_number.strip(), {"files": claim.files, "network": claim.network, "policy_number": claim.policy_number.strip()})
            p.wake.set()
            base = os.environ.get("STARR_PUBLIC_URL") or str(request.base_url)
            return {"status_url": f"{base.rstrip('/')}/api/eval/claims/{quote(claim.claim_id, safe='')}"}

        @app.get("/api/eval/claims/{claim_id:path}")
        def status(claim_id: str, request: Request):
            claim = request.app.state.pipeline.store.claim(claim_id)
            if claim is None:
                raise HTTPException(404, "This claim was not received")
            result = json.loads(claim["result"]) if claim["status"] == "ready" else None
            return {"status": claim["status"],
                    "result": {k: result[k] for k in ("decision", "payable_amount", "fields", "fraud_flags")} if result else None}

    return app


app = create_app()
