"""What the officer's screen can ask the server for. Every function here needs a login."""
import json
import re
import secrets
import statistics
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from PIL import Image
from pydantic import BaseModel, Field

from starr import assistant, clause_reader, letters, quick_answers, rulebook
from starr.auth import TooManyTries
from starr.core_system import CoreError, Refused
from starr.corrections import NotPossible, second_person
from starr.local_model import ModelError
from starr.pipeline import INDIA
from starr.policy_text import clauses_for
from starr.rules import SETTINGS_2027 as RULES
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
CLAIM_TYPES = RULES["claim_types"]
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
def me(request: Request, user: dict = Depends(person)):
    return user | {"reasons": REASONS, "claim_types": CLAIM_TYPES, "assistant": True, "assistant_ai": request.app.state.assistant.ready}


@router.get("/rules")
def rules(user: dict = Depends(person)):
    """Both sets of rules, for officers and supervisors. Nobody can change a rule here."""
    return rulebook.book(datetime.now(INDIA).date(), clause_reader.saved())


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
            "plan": (result.get("policy") or {}).get("plan"), "claim_type": result.get("claim_type"), "final": row["final"], "final_payable": row["final_payable"], "officer": row["officer"],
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
    words, meanings = {}, {}
    if result and "pages" in result:
        for page in result["pages"]:
            try:
                with Image.open(page_image(request, number, page["file"]), formats=["PNG"]) as picture:
                    page["width"], page["height"] = picture.size
            except HTTPException:
                page["width"] = page["height"] = 0
        words = clauses_for(result)
        meanings = rulebook.meanings(result, words, clause_reader.saved())
    history = [e | {"hash": e["hash"][:12]} for e in store.events(row["claim_id"])]
    decision = next(iter(store.run("SELECT * FROM decisions WHERE claim_id=? AND round=?", row["claim_id"], row["round"])), None)
    ahead = store.run("SELECT count(*) n FROM claims WHERE status='processing' OR (status='queued' AND number<?)", number)[0]["n"] if row["status"] == "queued" else 0
    return summary(row) | {"ahead": ahead, "round": row["round"], "result": result, "clauses": words, "meanings": meanings, "events": history, "to_check": to_check(result or {}), "second_person": second_person(result or {}), "decision": dict(decision) if decision else None,
                           "questions": questions(store, row["claim_id"]),
                           "letters": [dict(r) for r in store.run("SELECT officer, at, kind, language FROM letters WHERE claim_id=? ORDER BY id", row["claim_id"])]}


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


# ---------- questions to the assistant ----------

WAITING = threading.BoundedSemaphore(4)  # more questions than this at the same time are refused


class Question(BaseModel):
    question: str = Field(min_length=3, max_length=400)


def questions(store, claim_id) -> list[dict]:
    rows = store.run("SELECT * FROM questions WHERE claim_id=? ORDER BY id DESC LIMIT 30", claim_id)
    return [{k: r[k] for k in ("id", "officer", "at", "question", "seconds")} | json.loads(r["answer"]) for r in reversed(rows)]


def page_words(request: Request, number: int, result: dict) -> dict:
    out = {}
    for p in result.get("pages", []):
        try:
            out[p["file"]] = json.loads(page_image(request, number, p["file"]).with_suffix(".words.json").read_text(encoding="utf-8"))
        except (HTTPException, OSError, ValueError):
            pass  # an older claim: the fields are used
    return out


def claims_waiting(store) -> bool:
    return bool(store.run("SELECT 1 FROM claims WHERE status IN ('queued','processing') LIMIT 1"))


def claim_lines(request: Request, row, text: str) -> dict:
    result = json.loads(row["result"])
    return assistant.sources(result, clauses_for(result), page_words(request, row["number"], result), text)


@router.post("/claims/{number}/ask/prepare")
def prepare(number: int, request: Request, user: dict = Depends(person_writing)):
    row, model = find(request, number), request.app.state.assistant
    if row["status"] == "ready" and model.ready and not claims_waiting(store_of(request)) and WAITING.acquire(blocking=False):
        def job(lines):
            try:
                assistant.prepare(model, lines)
            except ModelError:
                pass  # the question itself will tell the officer
            finally:
                WAITING.release()
        threading.Thread(target=job, args=(claim_lines(request, row, ""),), daemon=True).start()
    return {"ok": True}


@router.post("/claims/{number}/ask")
def ask(number: int, body: Question, request: Request, user: dict = Depends(person_writing)):
    row, store, model = find(request, number), store_of(request), request.app.state.assistant
    if row["status"] != "ready":
        raise HTTPException(409, "The claim is still being read")
    begun, text = time.monotonic(), " ".join(body.question.split())
    lines = claim_lines(request, row, text)
    answer = quick_answers.answer(text, json.loads(row["result"]), lines)  # the usual questions, at once and without AI
    if answer is None and not model.ready:
        answer = {"found": False, "answer": "I can answer only the usual questions on this server, for example what was cut and why.", "sources": assistant.closest(text, lines), "by": "program"}
    if answer is None:
        if claims_waiting(store):
            raise HTTPException(503, "This question needs the AI, and new claims are being read first. Try again in a minute")
        if not WAITING.acquire(blocking=False):
            raise HTTPException(429, "Other questions are waiting. Try again in a minute")
        try:
            answer = assistant.ask(model, text, lines, questions(store, row["claim_id"])[-3:]) | {"by": "ai"}
        except ModelError:
            raise HTTPException(503, "The assistant is busy or did not start. Your claim is not changed. Try again in a minute")
        finally:
            WAITING.release()
    seconds = round(time.monotonic() - begun, 1)
    store.run("INSERT INTO questions (claim_id, round, officer, at, question, answer, seconds) VALUES (?,?,?,?,?,?,?)",
              row["claim_id"], row["round"], user["name"], now(), text, json.dumps(answer, ensure_ascii=False), seconds)
    store.log(row["claim_id"], user["name"], "asked the assistant", found=answer["found"], lines=[s["id"] for s in answer["sources"]], seconds=seconds)
    return questions(store, row["claim_id"])[-1]


# ---------- upload ----------

@router.post("/claims")
def upload(request: Request, policy_number: str = Form(max_length=40), claim_id: str = Form("", max_length=60), files: list[UploadFile] = File(),
           network: str = Form("", pattern="^(yes|no|)$"), claim_type: str = Form("hospitalisation", max_length=40), user: dict = Depends(person_writing)):
    policy_number, claim_id = policy_number.strip().upper(), claim_id.strip().upper()
    if not re.fullmatch(r"[A-Z0-9\-/]{4,40}", policy_number):
        raise HTTPException(422, "Write the policy number, for example STH2400074")
    if claim_id and not re.fullmatch(r"[A-Z0-9\-_/]{3,60}", claim_id):
        raise HTTPException(422, "The claim number can have letters, digits and -")
    if claim_type not in CLAIM_TYPES:
        raise HTTPException(422, "This claim type is not in the rules")
    claim_id = claim_id or f"UP-{datetime.now(INDIA):%y%m%d}-{secrets.token_hex(3).upper()}"
    store = store_of(request)
    if store.claim(claim_id):
        raise HTTPException(409, f"Claim {claim_id} exists already. Open it to add pages")
    names = save_files(store, files)
    store.add(claim_id, policy_number, {"uploads": names, "network": {"yes": True, "no": False}.get(network), "claim_type": claim_type, "policy_number": policy_number}, source="upload", actor=user["name"])
    request.app.state.pipeline.wake.set()
    return {"number": store.claim(claim_id)["number"], "claim_id": claim_id}


@router.post("/claims/{number}/reply")
def reply(number: int, request: Request, round: int = Form(), files: list[UploadFile] = File(), user: dict = Depends(person_writing)):
    """The hospital answered: its new pages join the claim, and everything is checked again."""
    store, row = store_of(request), find(request, number)
    if row["status"] != "ready" or row["round"] != round:
        raise HTTPException(409, "The claim changed. Load it again")
    if row["final"] and row["final"] != "query":
        raise HTTPException(409, "This claim is decided. A supervisor must open it again first")
    if row["sent"] == "waiting":
        raise HTTPException(409, "The query is on its way to the core system. Try again in a minute")
    if "work" not in json.loads(row["result"]):
        raise HTTPException(409, "This claim was read by an older version. Add it again as a new claim")
    if not store.add_pages(row, save_files(store, files, f"r{round}_"), user["name"]):
        raise HTTPException(409, "The claim changed. Load it again")
    request.app.state.pipeline.wake.set()
    return {"ok": True}


def save_files(store, files: list[UploadFile], start="") -> list[str]:
    if len(files) > MAX_FILES:
        raise HTTPException(422, f"A claim can have {MAX_FILES} files")
    batch, total, names, contents = secrets.token_hex(8), 0, [], []
    for n, f in enumerate(files, 1):
        data = f.file.read(MAX_FILE + 1)
        total += len(data)
        name = re.sub(r"[^\w.\-]", "_", Path(f.filename or "file").name)[-70:].lstrip(".") or f"file_{n}"
        if len(data) > MAX_FILE or total > MAX_ALL:
            raise HTTPException(413, f"{name} is too large. One file can have 50 MB, and all files together 200 MB")
        if not data.startswith(SIGNATURES):
            raise HTTPException(415, f"{name} is not a PDF, JPG or PNG file")
        contents.append((f"{start}{n:02}_{name}", data))
    folder = store.folder / "uploads" / batch
    folder.mkdir(parents=True)
    for name, data in contents:
        (folder / name).write_bytes(data)
        names.append(f"{batch}/{name}")
    return names


# ---------- corrections ----------

class Correction(BaseModel):
    round: int
    page: str = Field("", max_length=120)
    field: str = Field(max_length=30)
    value: str = Field("", max_length=200)
    line: int | None = Field(None, ge=0, le=500)  # for a bill line; none means a new line
    label: str = Field("", max_length=120)
    reason: str = Field(min_length=5, max_length=500)


@router.post("/claims/{number}/correct")
def correct_value(number: int, body: Correction, request: Request, user: dict = Depends(person_writing)):
    row = find(request, number)
    if row["status"] != "ready" or row["round"] != body.round:
        raise HTTPException(409, "The claim changed. Load it again")
    if row["final"]:
        raise HTTPException(409, "This claim is decided. A supervisor must open it again first")
    if "work" not in json.loads(row["result"]):
        raise HTTPException(409, "This claim was read by an older version. Add it again as a new claim")
    try:
        return request.app.state.pipeline.correct(row, body.model_dump(exclude={"round"}) | {"reason": body.reason.strip()}, user["name"])
    except NotPossible as error:
        raise HTTPException(422, str(error))
    except LookupError:
        raise HTTPException(409, "The claim changed. Load it again")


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
    known = clauses_for(result)
    if changed and body.decision != "query" and body.payable < proposed[1] and known and body.clause not in known:
        raise HTTPException(422, "Add a policy clause. You cannot pay less without one")
    # An officer recommends a rejection. It goes to the core system only after a supervisor agrees.
    # The same holds when a correction removed a warning or raised the amount, and the claim is paid.
    second = second_person(result) if body.decision in ("approve", "partial") else ""
    committee = bool(body.decision == "reject" or second) and user["role"] != "supervisor"
    with store.lock:
        current = find(request, number)
        if current["round"] != body.round or current["status"] != "ready":
            raise HTTPException(409, "The claim changed while you worked on it. Load it again")
        if current["final"]:
            raise HTTPException(409, f"{current['officer']} decided this claim already")
        store.run("INSERT INTO decisions (claim_id, round, decision, payable, proposed_decision, proposed_payable, reason_code, reason, clause, officer, at, sent) "
                  "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", row["claim_id"], row["round"], body.decision, body.payable, *proposed,
                  body.reason_code if changed else "", body.reason.strip(), body.clause if changed else "", user["name"], now(), "committee" if committee else "waiting")
        store.log(row["claim_id"], user["name"], ("rejection recommended" if body.decision == "reject" else "payment recommended") if committee else "proposal changed" if changed else "proposal accepted", decision=body.decision, payable=body.payable,
                  proposed_decision=proposed[0], proposed_payable=proposed[1], reason_code=body.reason_code, reason=body.reason.strip(), clause=body.clause, checked=body.checked, rules=result.get("versions"), second_person=second)
    request.app.state.sender.wake.set()
    return {"ok": True}


class Round(BaseModel):
    round: int


@router.post("/claims/{number}/confirm")
def confirm_decision(number: int, body: Round, request: Request, user: dict = Depends(person_writing)):
    if user["role"] != "supervisor":
        raise HTTPException(403, "Only a supervisor can confirm this")
    store = store_of(request)
    with store.lock:
        row = find(request, number)
        if row["sent"] != "committee" or row["round"] != body.round:
            raise HTTPException(409, "The claim changed. Load it again")
        store.run("UPDATE decisions SET sent='waiting' WHERE claim_id=? AND round=?", row["claim_id"], row["round"])
        store.log(row["claim_id"], user["name"], "rejection confirmed" if row["final"] == "reject" else "payment confirmed")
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


@router.post("/claims/{number}/resend")
def resend(number: int, body: Round, request: Request, user: dict = Depends(person_writing)):
    """Send a decision again that the core system did not take. The request ID stays the same, so it cannot be recorded twice."""
    store = store_of(request)
    with store.lock:
        row = find(request, number)
        if row["sent"] != "problem" or row["round"] != body.round:
            raise HTTPException(409, "The claim changed. Load it again")
        store.run("UPDATE decisions SET sent='waiting', tries=0, problem='' WHERE claim_id=? AND round=?", row["claim_id"], row["round"])
        store.log(row["claim_id"], user["name"], "sent again")
    request.app.state.sender.wake.set()
    return {"ok": True}


# ---------- letters ----------

class Letter(BaseModel):
    round: int
    language: str = Field(pattern="^(en|hi)$")
    asks: list[str] = Field([], max_length=60)
    extra: str = Field("", max_length=600)
    save: bool = False


def letter_parts(request: Request, number: int):
    row = find(request, number)
    if row["status"] != "ready":
        raise HTTPException(409, "The claim is still being read")
    result = json.loads(row["result"])
    decision = next(iter(store_of(request).run("SELECT * FROM decisions WHERE claim_id=? AND round=?", row["claim_id"], row["round"])), None)
    return row, result, dict(decision) if decision else {"decision": result["decision"], "payable": 0 if result["decision"] == "reject" else result["payable_amount"], "clause": ""}


@router.get("/claims/{number}/letter")
def letter_choices(number: int, request: Request, user: dict = Depends(person)):
    row, result, decision = letter_parts(request, number)
    asks, left = letters.asks(result, to_check(result))
    kind = decision["decision"]
    return {"kind": kind, "asks": asks if kind == "query" else [], "left": left if kind == "query" else [], "needs_words": letters.needs_words(kind, result, decision),
            "final": bool(row["final"]) and row["sent"] != "committee"}


@router.post("/claims/{number}/letter")
def make_letter(number: int, body: Letter, request: Request, user: dict = Depends(person_writing)):
    """A draft for the screen, or with 'save' the final letter. Only a decided claim has a final letter."""
    row, result, decision = letter_parts(request, number)
    if row["round"] != body.round:
        raise HTTPException(409, "The claim changed. Load it again")
    kind, chosen = decision["decision"], [a for a in letters.asks(result, to_check(result))[0] if a["id"] in body.asks]
    if body.save:
        if not row["final"] or row["sent"] == "committee":
            raise HTTPException(409, "Decide the claim first. A letter before that is only a draft")
        if kind == "query" and not chosen and not body.extra.strip():
            raise HTTPException(422, "Choose at least one thing to ask for, or write it yourself")
        if letters.needs_words(kind, result, decision) and len(body.extra.strip()) < 10:
            raise HTTPException(422, "You changed the proposal. Explain it to the patient in your own words")
    known = clauses_for(result)
    text = letters.letter(kind, body.language, {k: row[k] for k in ("claim_id", "policy_number", "reference")}, result, known, str(datetime.now(INDIA).date()), chosen, body.extra, decision)
    if body.save:
        store = store_of(request)
        store.run("INSERT INTO letters (claim_id, round, officer, at, kind, language, letter) VALUES (?,?,?,?,?,?,?)", row["claim_id"], row["round"], user["name"], now(), kind, body.language, json.dumps(text, ensure_ascii=False))
        store.log(row["claim_id"], user["name"], "letter made", kind=kind, language=body.language, asked_for=[a["id"] for a in chosen])
    return text


# ---------- sending decisions to the core system ----------

def remark(d) -> str:
    """What the core system stores beside the decision. The officer's own words come first."""
    usual = {"approve": "Approved as proposed", "partial": "Approved in part as proposed", "reject": "Rejected as proposed", "query": "Query. Nothing is payable until it is answered"}
    return d["reason"] or usual[d["decision"]]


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
            answer = self.core.submit(claim_id, d["decision"], d["payable"], remark(d), f"starr-{d['number']}-{d['round']}-{d['at']}")
            back = self.core.status(claim_id)
            fits = back["reference"] == answer["reference"] and float(back["payable"] or 0) == d["payable"]
            problem = "" if fits else f"The core system shows {back['reference']} with ₹{back['payable'] or 0}"
            self.store.run("UPDATE decisions SET sent=?, reference=?, problem=? WHERE claim_id=? AND round=?", "confirmed" if fits else "problem", answer["reference"], problem, *key)
            self.store.log(claim_id, "core system", "decision confirmed" if fits else "decision does not match", reference=answer["reference"], status=back["status"], problem=problem)
        except Exception as error:  # an answer in a form that we do not expect must not stop the decisions behind it
            problem = str(error) if isinstance(error, CoreError) else f"The answer of the core system was not understood ({type(error).__name__})"
            tries = d["tries"] + 1
            # When the core system is down, we go on until it answers. A refusal needs a person at once, an odd answer after 10 tries.
            stop = isinstance(error, Refused) or (not isinstance(error, CoreError) and tries >= 10)
            self.store.run("UPDATE decisions SET tries=?, problem=?, sent=? WHERE claim_id=? AND round=?", tries, problem, "problem" if stop else "waiting", *key)
            if stop or tries <= 10 or tries % 60 == 0:  # a long failure does not fill the audit trail
                self.store.log(claim_id, "core system", "sending failed", error=problem, tries=tries)
            self.wake.wait(min(60, 5 * tries))
        return True

    def run(self):
        while not self.stopping:
            self.wake.clear()
            try:
                busy = self.one()
            except Exception as error:  # for example the disk is full: wait and go on
                print(f"sending: {type(error).__name__}: {error}", flush=True)
                busy = False
            if not busy:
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
                     "FROM claims c LEFT JOIN decisions d ON d.claim_id=c.claim_id AND d.round=c.round WHERE c.source!='sample'")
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
