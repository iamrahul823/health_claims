"""What the officer's screen can ask the server for. Every function here needs a login."""
import json
import re
import secrets
import statistics
import threading
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from PIL import Image
from pydantic import BaseModel, Field

from starr.auth import TooManyTries
from starr.core_system import CoreError
from starr.pipeline import INDIA
from starr.policy_text import clauses
from starr.store import now

REASONS = {
    "read": "Page read wrongly",
    "match": "Wrong bill item or category",
    "clause": "Wrong policy clause",
    "limit": "Limit, co-pay or room rent wrong",
    "medical": "Medical judgement differs",
    "document": "New or missing document",
    "duplicate": "Duplicate handled wrongly",
    "fraud": "Fraud warning not supported",
    "other": "Another reason",
}
MAX_FILES, MAX_FILE, MAX_ALL = 60, 50_000_000, 200_000_000
SIGNATURES = (b"%PDF-", b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")
router = APIRouter(prefix="/api")


# ---------- who is asking ----------

def store_of(request: Request):
    return request.app.state.pipeline.store


def person(request: Request) -> dict:
    user = request.app.state.auth.user(request.cookies.get(request.app.state.cookie))
    if user is None:
        raise HTTPException(401, "Please log in")
    return user


def person_writing(request: Request, user: dict = Depends(person)) -> dict:
    """For every change: the page must send the secret of this session. Another website cannot know it."""
    if not secrets.compare_digest(request.headers.get("x-csrf-token", ""), user["csrf"]):
        raise HTTPException(403, "This page is out of date. Load it again")
    return user


class Login(BaseModel):
    name: str = Field(max_length=100)
    password: str = Field(max_length=200)


@router.post("/login")
def login(body: Login, request: Request):
    if request.headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none"):
        raise HTTPException(403, "Log in from the page of this site")
    auth = request.app.state.auth
    try:
        token, user = auth.login(body.name, body.password, request.client.host if request.client else "")
    except TooManyTries:
        raise HTTPException(429, "Too many wrong tries. Wait 15 minutes")
    if not token:
        raise HTTPException(401, "The name or the password is wrong")
    answer = JSONResponse(user)
    answer.set_cookie(request.app.state.cookie, token, httponly=True, samesite="strict", secure=request.app.state.cookie.startswith("__Host-"), path="/")
    return answer


@router.post("/logout")
def logout(request: Request, user: dict = Depends(person_writing)):
    request.app.state.auth.logout(request.cookies[request.app.state.cookie], user["name"])
    return {"ok": True}


@router.get("/me")
def me(user: dict = Depends(person)):
    return user | {"reasons": REASONS}


# ---------- the list ----------

LIST = """SELECT c.*, d.decision AS final, d.payable AS final_payable, d.officer, d.at AS decided_at, d.sent, d.reference
          FROM claims c LEFT JOIN decisions d ON d.claim_id=c.claim_id AND d.round=c.round"""


def summary(row) -> dict:
    result = json.loads(row["result"]) if row["result"] else {}
    fields = result.get("fields", {})
    return {"number": row["number"], "claim_id": row["claim_id"], "policy_number": row["policy_number"], "status": row["status"], "step": row["step"],
            "source": row["source"], "received_at": row["received_at"], "ready_at": row["ready_at"], "patient": fields.get("patient_name"),
            "diagnosis": fields.get("diagnosis"), "billed": fields.get("total_billed"), "proposed": result.get("decision"), "payable": result.get("payable_amount"),
            "flags": result.get("fraud_flags", []), "checks": len(to_check(result)), "pages": [{"file": p["file"], "kind": p["kind"]} for p in result.get("pages", [])],
            "plan": (result.get("policy") or {}).get("plan"), "final": row["final"], "final_payable": row["final_payable"], "officer": row["officer"],
            "decided_at": row["decided_at"], "sent": row["sent"], "reference": row["reference"]}


@router.get("/claims")
def claims(request: Request, user: dict = Depends(person)):
    return {"claims": [summary(r) for r in store_of(request).run(LIST + " ORDER BY c.number DESC LIMIT 1000")], "now": now()}


# ---------- one claim ----------

def find(request: Request, number: int):
    row = next(iter(store_of(request).run(LIST + " WHERE c.number=?", number)), None)
    if row is None:
        raise HTTPException(404, "This claim does not exist")
    return row


def page_image(request: Request, number: int, file: str) -> Path:
    path = store_of(request).folder / "claims" / str(number) / f"{file}.png"
    if not re.fullmatch(r"[\w.\-]{1,120}", file) or not path.exists():
        raise HTTPException(404, "This page does not exist")
    return path


@router.get("/claims/{number}")
def claim(number: int, request: Request, user: dict = Depends(person)):
    row, store = find(request, number), store_of(request)
    if row["status"] == "ready" and not row["opened_at"]:
        store.run("UPDATE claims SET opened_at=? WHERE number=? AND opened_at IS NULL", now(), number)
        store.log(row["claim_id"], user["name"], "opened")
    result = json.loads(row["result"]) if row["result"] else None
    words = {}
    if result and "pages" in result:
        for page in result["pages"]:
            try:
                with Image.open(page_image(request, number, page["file"]), formats=["PNG"]) as picture:
                    page["width"], page["height"] = picture.size
            except HTTPException:
                page["width"] = page["height"] = 0
        words = clauses((result.get("policy") or {}).get("plan") or "")
    history = [e | {"hash": e["hash"][:12]} for e in store.events(row["claim_id"])]
    decision = next(iter(store.run("SELECT * FROM decisions WHERE claim_id=? AND round=?", row["claim_id"], row["round"])), None)
    return summary(row) | {"round": row["round"], "result": result, "clauses": words, "events": history, "to_check": to_check(result or {}), "decision": dict(decision) if decision else None}


@router.get("/claims/{number}/pages/{file}")
def page(number: int, file: str, request: Request, size: str = "full", user: dict = Depends(person)):
    """The page as a small JPG. The first call makes it and later calls use the saved copy."""
    find(request, number)
    path, width = page_image(request, number, file), {"thumb": 360}.get(size, 1700)
    ready = path.with_name(f"{file}.{width}.jpg")
    if not ready.exists() or ready.stat().st_mtime < path.stat().st_mtime:
        with Image.open(path, formats=["PNG"]) as picture:
            picture = picture.convert("RGB")
            picture.thumbnail((width, width * 3), Image.LANCZOS)
            part = ready.with_name(f"{ready.name}.{secrets.token_hex(4)}.part")
            picture.save(part, "JPEG", quality=82, optimize=True)
            part.replace(ready)
    return FileResponse(ready, media_type="image/jpeg", headers={"Cache-Control": "private, no-store"})


# ---------- upload ----------

@router.post("/claims")
def upload(request: Request, policy_number: str = Form(max_length=40), claim_id: str = Form("", max_length=60), files: list[UploadFile] = File(),
           user: dict = Depends(person_writing)):
    policy_number, claim_id = policy_number.strip().upper(), claim_id.strip().upper()
    if not re.fullmatch(r"[A-Z0-9\-/]{4,40}", policy_number):
        raise HTTPException(422, "Write the policy number, for example STH2400074")
    if claim_id and not re.fullmatch(r"[A-Z0-9\-_/]{3,60}", claim_id):
        raise HTTPException(422, "The claim number can have letters, digits and -")
    if len(files) > MAX_FILES:
        raise HTTPException(422, f"A claim can have {MAX_FILES} files")
    claim_id = claim_id or f"UP-{datetime.now(INDIA):%y%m%d}-{secrets.token_hex(3).upper()}"
    pipeline, store = request.app.state.pipeline, store_of(request)
    if store.claim(claim_id):
        raise HTTPException(409, f"Claim {claim_id} exists already")
    batch, total, names = secrets.token_hex(8), 0, []
    contents = []
    for n, f in enumerate(files, 1):
        data = f.file.read(MAX_FILE + 1)
        total += len(data)
        name = re.sub(r"[^\w.\-]", "_", Path(f.filename or "file").name)[-80:].lstrip(".") or f"file_{n}"
        if len(data) > MAX_FILE or total > MAX_ALL:
            raise HTTPException(413, f"{name} is too large. One file can have 50 MB, and all files together 200 MB")
        if not data.startswith(SIGNATURES):
            raise HTTPException(415, f"{name} is not a PDF, JPG or PNG file")
        contents.append((f"{n:02}_{name}", data))
    folder = store.folder / "uploads" / batch
    folder.mkdir(parents=True)
    for name, data in contents:
        (folder / name).write_bytes(data)
        names.append(f"{batch}/{name}")
    store.add(claim_id, policy_number, {"uploads": names, "network": None, "policy_number": policy_number}, source="upload", actor=user["name"])
    pipeline.wake.set()
    return {"number": store.claim(claim_id)["number"], "claim_id": claim_id}


# ---------- the decision ----------

class Decision(BaseModel):
    round: int
    decision: str = Field(pattern="^(approve|partial|reject|query)$")
    payable: int = Field(ge=0, le=100_000_000)
    reason_code: str = Field("", max_length=30)
    reason: str = Field("", max_length=1000)
    clause: str = Field("", max_length=10)
    checked: list[str] = Field([], max_length=200)  # the warnings that the officer looked at


def to_check(result: dict) -> list[str]:
    """The officer must look at each of these before a decision."""
    return list(dict.fromkeys([s["message"] for s in result.get("signals", []) if s["level"] == "red"] + result.get("notes", [])))


@router.post("/claims/{number}/decision")
def decide(number: int, body: Decision, request: Request, user: dict = Depends(person_writing)):
    store = store_of(request)
    row = find(request, number)
    if row["status"] != "ready":
        raise HTTPException(409, "This claim is not ready")
    result = json.loads(row["result"])
    billed = result["fields"]["total_billed"]
    if body.decision in ("reject", "query") and body.payable:
        raise HTTPException(422, "A rejected claim or a query pays ₹0")
    if body.decision in ("approve", "partial") and not 0 < body.payable <= billed:
        raise HTTPException(422, f"The amount must be between ₹1 and the bill of ₹{billed:,}")
    # A proposed query still shows the amount we calculated, but nothing is paid until the query is answered.
    proposed = result["decision"], 0 if result["decision"] in ("reject", "query") else result["payable_amount"]
    changed = (body.decision, body.payable) != proposed
    if changed and (body.reason_code not in REASONS or len(body.reason.strip()) < 10):
        raise HTTPException(422, "You changed the proposal. Choose a reason and write at least 10 characters")
    left = [x for x in to_check(result) if x not in body.checked]
    if left:
        raise HTTPException(422, f"Look at this first: {left[0]}")
    known = clauses((result.get("policy") or {}).get("plan") or "")
    if changed and body.decision != "query" and body.payable < proposed[1] and known and body.clause not in known:
        raise HTTPException(422, "Add a policy clause. You cannot pay less without one")
    # An officer recommends a rejection. It goes to the core system only after a supervisor agrees.
    committee = body.decision == "reject" and user["role"] != "supervisor"
    with store.lock:
        current = find(request, number)
        if current["round"] != body.round or current["status"] != "ready":
            raise HTTPException(409, "The claim changed while you worked on it. Load it again")
        if current["final"]:
            raise HTTPException(409, f"{current['officer']} decided this claim already")
        store.run("INSERT INTO decisions (claim_id, round, decision, payable, proposed_decision, proposed_payable, reason_code, reason, clause, officer, at, sent) "
                  "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", row["claim_id"], row["round"], body.decision, body.payable, *proposed,
                  body.reason_code if changed else "", body.reason.strip(), body.clause if changed else "", user["name"], now(), "committee" if committee else "waiting")
        store.log(row["claim_id"], user["name"], "rejection recommended" if committee else "proposal changed" if changed else "proposal accepted", decision=body.decision, payable=body.payable,
                  proposed_decision=proposed[0], proposed_payable=proposed[1], reason_code=body.reason_code, reason=body.reason.strip(), clause=body.clause, checked=body.checked)
    request.app.state.sender.wake.set()
    return {"ok": True}


class Round(BaseModel):
    round: int


@router.post("/claims/{number}/confirm")
def confirm_rejection(number: int, body: Round, request: Request, user: dict = Depends(person_writing)):
    if user["role"] != "supervisor":
        raise HTTPException(403, "Only a supervisor can confirm a rejection")
    store = store_of(request)
    with store.lock:
        row = find(request, number)
        if row["sent"] != "committee" or row["round"] != body.round:
            raise HTTPException(409, "The claim changed. Load it again")
        store.run("UPDATE decisions SET sent='waiting' WHERE claim_id=? AND round=?", row["claim_id"], row["round"])
        store.log(row["claim_id"], user["name"], "rejection confirmed")
    request.app.state.sender.wake.set()
    return {"ok": True}


class Reopen(BaseModel):
    round: int
    reason: str = Field(min_length=10, max_length=1000)


@router.post("/claims/{number}/reopen")
def reopen(number: int, body: Reopen, request: Request, user: dict = Depends(person_writing)):
    if user["role"] != "supervisor":
        raise HTTPException(403, "Only a supervisor can open a decided claim again")
    store = store_of(request)
    with store.lock:
        row = find(request, number)
        if not row["final"] or row["round"] != body.round:
            raise HTTPException(409, "The claim changed. Load it again")
        if row["sent"] == "waiting":
            raise HTTPException(409, "The decision is on its way to the core system. Try again in a minute")
        store.run("UPDATE claims SET round=round+1, opened_at=NULL WHERE number=?", number)
        store.log(row["claim_id"], user["name"], "opened again", reason=body.reason.strip())
    return {"ok": True}


# ---------- sending decisions to the core system ----------

class Sender:
    """Sends each decision once and reads the status back. Runs in its own thread, so the officer does not wait."""
    def __init__(self, store, core):
        self.store, self.core = store, core
        self.wake, self.stopping = threading.Event(), False

    def one(self) -> bool:
        d = next(iter(self.store.run("SELECT d.*, c.number FROM decisions d JOIN claims c ON c.claim_id=d.claim_id WHERE d.sent='waiting' ORDER BY d.tries, d.at LIMIT 1")), None)
        if d is None:
            return False
        key, claim_id = (d["claim_id"], d["round"]), d["claim_id"]
        try:
            # The request ID depends only on the claim and the round, so a new try can never create a second submission.
            answer = self.core.submit(claim_id, d["decision"], d["payable"], d["reason"] or "Proposal accepted", f"starr-{d['number']}-{d['round']}-{d['at']}")
            back = self.core.status(claim_id)
            fits = back["reference"] == answer["reference"] and float(back["payable"] or 0) == d["payable"]
            problem = "" if fits else f"The core system shows {back['reference']} with ₹{back['payable'] or 0}"
            self.store.run("UPDATE decisions SET sent=?, reference=?, problem=? WHERE claim_id=? AND round=?", "confirmed" if fits else "problem", answer["reference"], problem, *key)
            self.store.log(claim_id, "core system", "decision confirmed" if fits else "decision does not match", reference=answer["reference"], status=back["status"], problem=problem)
        except CoreError as error:
            tries = d["tries"] + 1
            self.store.run("UPDATE decisions SET tries=?, problem=?, sent=? WHERE claim_id=? AND round=?", tries, str(error), "waiting" if tries < 10 else "problem", *key)
            self.store.log(claim_id, "core system", "sending failed", error=str(error), tries=tries)
            self.wake.wait(min(60, 5 * tries))
        return True

    def run(self):
        while not self.stopping:
            self.wake.clear()
            if not self.one():
                self.wake.wait(10)


# ---------- numbers for the team ----------

def seconds(a: str, b: str) -> float:
    return (datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds()


def middle(values) -> float | None:
    return round(statistics.median(values), 1) if values else None


def slow(values) -> float | None:
    """90 of 100 claims are at least this quick."""
    return round(sorted(values)[max(0, -(-9 * len(values) // 10) - 1)], 1) if values else None


@router.get("/metrics")
def metrics(request: Request, user: dict = Depends(person)):
    store = store_of(request)
    rows = store.run("SELECT c.*, d.decision AS final, d.at AS decided_at, d.reason_code, d.officer, d.sent, d.proposed_decision, d.proposed_payable, d.payable AS final_payable "
                     "FROM claims c LEFT JOIN decisions d ON d.claim_id=c.claim_id AND d.round=c.round")
    ready = [r for r in rows if r["status"] == "ready"]
    decided = [r for r in ready if r["final"]]
    results = {r["number"]: json.loads(r["result"]) for r in ready}
    steps: dict[str, list[float]] = {}
    for x in results.values():
        for k, v in x.get("seconds", {}).items():
            steps.setdefault(k, []).append(v)
    reasons, days = {}, {}
    for r in decided:
        if r["reason_code"]:
            reasons[r["reason_code"]] = reasons.get(r["reason_code"], 0) + 1
    today = datetime.now(INDIA).date()
    for back in range(13, -1, -1):
        days[str(today - timedelta(days=back))] = {"received": 0, "decided": 0}
    for r in rows:
        for name, at in (("received", r["received_at"]), ("decided", r["decided_at"])):
            day = str(datetime.fromisoformat(at).astimezone(INDIA).date()) if at else ""
            if day in days:
                days[day][name] += 1
    waiting = [seconds(r["received_at"], now()) / 3600 for r in ready if not r["final"]]
    proposals = {}
    for x in results.values():
        proposals[x["decision"]] = proposals.get(x["decision"], 0) + 1
    return {"total": len(rows), "working": sum(r["status"] in ("queued", "processing") for r in rows), "waiting": len(waiting), "failed": sum(r["status"] == "failed" for r in rows),
            "decided": len(decided), "changed": sum(bool(r["reason_code"]) for r in decided), "reasons": reasons, "proposals": proposals,
            "seconds_to_proposal": middle([seconds(r["received_at"], r["ready_at"]) for r in ready]),
            "seconds_to_decision": middle([seconds(r["received_at"], r["decided_at"]) for r in decided]),
            "slow_seconds_to_decision": slow([seconds(r["received_at"], r["decided_at"]) for r in decided]),
            "seconds_with_officer": middle([seconds(r["opened_at"], r["decided_at"]) for r in decided if r["opened_at"]]),
            "oldest_hours": round(max(waiting), 1) if waiting else None, "over_4_days": sum(h > 96 for h in waiting),
            "paid": sum(r["final_payable"] for r in decided if r["final"] in ("approve", "partial")),
            "pages": sum(len(x["pages"]) for x in results.values()), "flags": sum(bool(x["fraud_flags"]) for x in results.values()),
            "steps": {k: middle(v) for k, v in steps.items()}, "days": days,
            "core": {k: sum(r["sent"] == k for r in decided) for k in ("confirmed", "waiting", "problem", "committee")}}


@router.get("/audit")
def audit(request: Request, user: dict = Depends(person)):
    store = store_of(request)
    if user["role"] != "supervisor":
        raise HTTPException(403, "Only a supervisor can see the full audit trail")
    rows = [dict(r) | {"detail": json.loads(r["detail"]), "hash": r["hash"][:12]} for r in store.run("SELECT * FROM events ORDER BY id DESC LIMIT 300")]
    return {"events": rows, "total": store.run("SELECT COUNT(*) AS n FROM events")[0]["n"], "broken": store.broken_event()}
