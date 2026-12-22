"""One claim from the queue to a result: files, reading, core system, fraud checks, money rules.

A file or page that cannot be read becomes a problem for the officer. It never becomes a fraud flag.
"""
import json
import statistics
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from PIL import Image

from starr import fraud
from starr.core_system import CoreError, PolicyNotFound
from starr.files import MAX_PAGES, FileProblem, download, file_name, to_images
from starr.fraud import ClaimPages, Member, Page
from starr.pages import PageRead, join_bills, read_page
from starr.reader import ReaderError
from starr.rules import BillLine, Claim, calculate, rupees
from starr.store import MAX_ATTEMPTS, Store

INDIA = timezone(timedelta(hours=5, minutes=30))
MAX_CLAIM_BYTES = 300_000_000


# ---------- reading ----------

def is_upright(words) -> bool:
    if len(words) < 3:
        return True
    tall = [w for w in words if abs(w["box"][2][1] - w["box"][0][1]) > 1.5 * abs(w["box"][1][0] - w["box"][0][0]) and len(w["text"]) > 3]
    return len(tall) < len(words) / 2 and statistics.mean(w["score"] for w in words) > 0.7


def read_upright(reader, image: Path) -> list[dict]:
    """Read a page. When the text looks sideways or upside down, turn the page and keep the best reading."""
    words = reader.read(image)
    if is_upright(words):
        return words
    picture = Image.open(image).copy()
    best, best_picture, best_score = words, picture, 0.0
    for angle in (90, 270, 180):
        turned = picture.rotate(angle, expand=True)
        turned.save(image)
        words = reader.read(image)
        score = sum(w["score"] * len(w["text"]) for w in words) if is_upright(words) else 0
        if score > best_score:
            best, best_picture, best_score = words, turned, score
    best_picture.save(image)
    return best


def read_again(reader, image: Path) -> list[dict]:
    """A second reading at another size, to find out if a problem is on the paper or in our reading."""
    with Image.open(image, formats=["PNG"]) as picture:
        zoom = 1.5 if max(picture.size) < 2500 else 0.7
        path = image.with_name(image.stem + ".second.png")
        picture.resize((int(picture.width * zoom), int(picture.height * zoom)), Image.LANCZOS).save(path)
    try:
        return [w | {"box": [[x / zoom, y / zoom] for x, y in w["box"]]} for w in reader.read(path)]
    finally:
        path.unlink()


def total_of(page: Page) -> Decimal:
    return sum((a for _, a in page.lines), Decimal(0))


def settle(first: PageRead, second: PageRead, problems: list[str], notes: list[str]) -> PageRead:
    """Compare two readings of one page. A value that changes between readings is not used as proof."""
    a, b = first.page, second.page
    changes = {}
    if a.kind == "bill" and b.kind == "bill" and (a.lines, a.printed_total) != (b.lines, b.printed_total) and a.printed_total != total_of(a):
        if b.lines and b.printed_total == total_of(b):
            notes.append(f"{a.file}: the second reading of the bill adds up to {rupees(b.printed_total)}, and it was used")
            first = replace(first, lines=second.lines)
            changes.update(lines=b.lines, printed_total=b.printed_total)
        elif [x for _, x in a.lines] != [x for _, x in b.lines] or a.printed_total != b.printed_total:
            problems.append(f"{a.file}: two readings of the bill give different amounts. Look at the page")
            changes.update(printed_total=None)
    for name in ("admission", "discharge", "page_date", "room_days", "room_rate"):
        x, y = getattr(a, name), getattr(b, name)
        if x is not None and y is not None and x != y:
            problems.append(f"{a.file}: two readings of the {name.replace('_', ' ')} differ: {x} and {y}. Look at the page")
            changes[name] = None
    return replace(first, page=replace(a, **changes)) if changes else first


# ---------- putting the pages together ----------

def first(values):
    return next((v for v in values if v), None)


def member_of(policy: dict | None, number: str, reads: list[PageRead]) -> Member:
    if policy:
        return Member(policy["name"], policy["date_of_birth"], policy["sex"], number, policy["policy_start"])
    pages = [r.page for r in reads]  # no answer from the core system: the pages are compared with each other
    return Member(first(p.patient for p in pages) or "", first(p.date_of_birth for p in pages), first(p.sex for p in pages), number, date.min)


def build_claim(policy: dict | None, network, reads: list[PageRead], flags: list[str], problems: list[str]) -> Claim:
    bills = [r for r in reads if r.page.kind == "bill" and r.lines]
    summaries = [r for r in reads if r.page.kind == "discharge"]
    bill = bills[0] if bills else PageRead(Page("", "bill"))
    numbers = {fraud.code(r.page.bill_no) for r in bills} - {""}
    if len(numbers) > 1:
        problems = problems + [f"The claim has {len(numbers)} different bills. Only bill {bill.page.bill_no} was calculated"]
    medical = first(r for r in summaries + bills + reads if r.diagnosis) or PageRead(Page("", ""))
    admission = first(r.page.admission for r in [bill] + summaries)
    discharge = first(r.page.discharge for r in summaries + [bill])
    p, policy = bill.page, policy or {}
    return Claim(plan=policy.get("plan"), sum_insured=policy.get("sum_insured"), date_of_birth=policy.get("date_of_birth"), policy_start=policy.get("policy_start"),
                 admission=admission, discharge=discharge, diagnosis=medical.diagnosis, icd=medical.icd, procedure=medical.procedure,
                 room_rate=p.room_rate, room_days=p.room_days, is_icu=bill.is_icu, network=network, fraud_flags=flags, problems=problems,
                 lines=[BillLine(l.label, l.amount, l.page) for l in bill.lines])


def fields_of(claim: Claim, pages: ClaimPages) -> dict:
    """The five fields of the test API."""
    name = fraud.patient(pages) if any(p.patient for p in pages.pages) else None
    if name and pages.member.name and fraud.compare_name(name, pages.member.name, fraud.SETTINGS) == "":
        name = pages.member.name  # the same name: use the spelling of the core system ("lyer" is "Iyer")
    period = fraud.stay(pages)
    discharge = claim.discharge
    if period and discharge and claim.admission and discharge < claim.admission:
        discharge = period[1]  # the printed date is impossible: admission + room days
    return {"patient_name": name, "admission_date": claim.admission, "discharge_date": discharge, "diagnosis": claim.diagnosis,
            "total_billed": number(sum((l.amount for l in claim.lines), Decimal(0)))}


def number(value: Decimal):
    return int(value) if value == int(value) else float(value)


# ---------- saving pages for the duplicate check ----------

def to_evidence(c: ClaimPages) -> dict:
    return asdict(c)


def from_evidence(d: dict) -> ClaimPages:
    day = lambda t: date.fromisoformat(t) if t else None
    money = lambda t: Decimal(t) if t is not None else None
    m = d["member"]
    pages = [Page(**(p | {k: day(p[k]) for k in ("date_of_birth", "admission", "discharge", "page_date")}
                     | {k: money(p[k]) for k in ("room_rate", "printed_total")} | {"lines": [(l, Decimal(a)) for l, a in p["lines"]]})) for p in d["pages"]]
    return ClaimPages(d["claim_id"], Member(**(m | {k: day(m[k]) for k in ("date_of_birth", "policy_start")})), pages)


# ---------- the pipeline ----------

class Pipeline:
    def __init__(self, store: Store, reader, core, get=download, today=lambda: datetime.now(INDIA).date()):
        self.store, self.reader, self.core, self.get, self.today = store, reader, core, get, today
        self.wake, self.stopping = threading.Event(), False

    def get_policy(self, policy_number) -> tuple[dict | None, str]:
        try:
            return self.core.policy(policy_number), ""
        except PolicyNotFound:
            return None, f"Policy {policy_number} is not in the core system"
        except CoreError as error:
            return None, str(error)

    def get_pages(self, claim, request, problems) -> list[Path]:
        uploads = self.store.folder / "uploads"
        jobs = [(url, lambda url=url: self.get(url)) for url in request.get("files", [])]
        jobs += [(name.split("/", 1)[1], lambda name=name: (uploads / name).read_bytes()) for name in request.get("uploads", [])]
        folder, images, used = self.store.folder / "claims" / str(claim["number"]), [], set()
        total = 0
        with ThreadPoolExecutor(4) as pool:
            for start in range(0, len(jobs), 4):  # four files at a time, so a claim with many large files cannot fill the memory
                waiting = [(start + k, name, pool.submit(job)) for k, (name, job) in enumerate(jobs[start:start + 4], 1)]
                while waiting:
                    n, url, job = waiting.pop(0)
                    name = file_name(url, n)
                    if Path(name).stem in used:
                        name = f"{Path(name).stem}-{n}{Path(name).suffix}"
                    used.add(Path(name).stem)
                    try:
                        data = job.result()
                        total += len(data)
                        if total > MAX_CLAIM_BYTES:
                            raise FileProblem("the files of this claim are too large together")
                        images += to_images(data, name, folder, MAX_PAGES - len(images))
                    except FileProblem as problem:
                        problems.append(f"File {name} could not be used: {problem}")
                    except OSError:
                        problems.append(f"File {name} could not be used: it is not on the server")
        return images

    def process(self, claim) -> tuple[dict, dict]:
        request, problems, notes, seconds = json.loads(claim["request"]), [], [], {}
        clock = time.perf_counter()

        def done(step):
            nonlocal clock
            seconds[step] = round(time.perf_counter() - clock, 2)
            clock = time.perf_counter()

        with ThreadPoolExecutor(1) as pool:
            policy_job = pool.submit(self.get_policy, claim["policy_number"])  # slow, so it runs during the reading
            self.store.progress(claim, "getting the files")
            images = self.get_pages(claim, request, problems)
            done("files")
            words = {}
            for n, image in enumerate(images, 1):
                self.store.progress(claim, f"reading page {n} of {len(images)}")
                try:
                    words[image.stem] = read_upright(self.reader, image)
                except ReaderError as error:
                    problems.append(f"Page {image.stem} could not be read: {error}")
                    words[image.stem] = []
                if not words[image.stem]:
                    notes.append(f"No text was found on page {image.stem}")
            reads = join_bills([(read_page(name, w), w) for name, w in words.items()])
            done("reading")
            self.store.progress(claim, "waiting for the core system")
            policy, problem = policy_job.result()
            if problem:
                problems.append(problem)
            done("core system")

        self.store.progress(claim, "checking")
        member = member_of(policy, claim["policy_number"], reads)
        earlier = [from_evidence(e) for e in self.store.earlier(claim)]
        today = self.today()
        pages = ClaimPages(claim["claim_id"], member, [r.page for r in reads])
        signals = fraud.check(pages, earlier, today)
        doubtful = {f for s in signals if s.level == "red" and s.flag != "duplicate_bill" for f in s.files}
        doubtful |= {l.page for r in reads if r.page.file in doubtful for l in r.lines}  # all pages of a long bill
        if doubtful:  # before we call it a problem of the claim, read these pages again
            self.store.progress(claim, "reading doubtful pages again")
            by_name = {i.stem: i for i in images}
            try:
                again = words | {name: read_again(self.reader, by_name[name]) for name in doubtful}
                second = {r.page.file: r for r in join_bills([(read_page(name, w), w) for name, w in again.items()])}
                reads = [settle(r, second[r.page.file], problems, notes) if r.page.file in doubtful else r for r in reads]
                pages = ClaimPages(claim["claim_id"], member, [r.page for r in reads])
                signals = fraud.check(pages, earlier, today, {name: second[name].page for name in doubtful})
            except ReaderError as error:
                notes.append(f"The second reading failed: {error}")
        done("fraud checks")

        our = build_claim(policy, request.get("network"), reads, fraud.flags(signals), problems)
        result = calculate(our)
        done("money rules")
        answer = {"decision": result.decision, "payable_amount": result.payable, "fields": fields_of(our, pages), "fraud_flags": our.fraud_flags,
                  "lines": [asdict(l) for l in result.lines], "steps": [asdict(s) for s in result.steps], "clauses": result.clauses,
                  "notes": result.notes + notes, "signals": [asdict(s) for s in signals], "policy": policy, "seconds": seconds,
                  "pages": [{"file": r.page.file, "kind": r.page.kind, "fields": {k: v for k, v in asdict(r.page).items() if k not in ("file", "kind", "lines")}
                             | {"diagnosis": r.diagnosis, "icd": r.icd, "procedure": r.procedure}, "lines": [asdict(l) for l in r.lines], "boxes": r.boxes} for r in reads]}
        return answer, to_evidence(pages)

    def one(self) -> bool:
        """Take one claim from the queue. Returns False when the queue is empty."""
        claim = self.store.take()
        if claim is None:
            return False
        claim_id = claim["claim_id"]
        self.store.log(claim_id, "system", "processing started", attempt=claim["attempts"])
        try:
            result, evidence = self.process(claim)
        except Exception as error:  # an error in our program: try again, then tell the officer
            self.store.log(claim_id, "system", "processing error", error=f"{type(error).__name__}: {error}", attempt=claim["attempts"])
            if claim["attempts"] < MAX_ATTEMPTS:
                self.store.retry(claim)
            else:
                self.store.finish(claim, "failed", {"error": f"{type(error).__name__}: {error}"})
            return True
        self.store.finish(claim, "ready", result, evidence)
        self.store.log(claim_id, "system", "decision proposed", decision=result["decision"], payable=result["payable_amount"],
                       fraud_flags=result["fraud_flags"], clauses=result["clauses"], notes=result["notes"], seconds=result["seconds"])
        return True

    def run(self):
        self.store.recover()
        while not self.stopping:
            self.wake.clear()
            if not self.one():
                self.wake.wait(5)
