"""One claim from the queue to a result: files, reading, core system, fraud checks, money rules.

A file or page that cannot be read becomes a problem for the officer. It never becomes a fraud flag.
"""
import json
import re
import statistics
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from itertools import combinations
from pathlib import Path

from PIL import Image

from starr import fraud
from starr.core_system import CoreError, PolicyNotFound
from starr.files import MAX_PAGES, FileProblem, download, file_name, to_images
from starr.fraud import ClaimPages, Member, Page
from starr.handwriting import DOUBT, Handwriting, unsure
from starr.local_model import CARD
from starr.pages import Line, PageRead, date_parts, join_bills, read_page, row_texts
from starr.reader import ReaderError
from starr.rules import CHANGED_FROM, SETTINGS as RULES, VERSIONS, VERSIONS_2027, BillLine, Claim, calculate, line_group, rupees
from starr.store import MAX_ATTEMPTS, Store, now

INDIA = timezone(timedelta(hours=5, minutes=30))
MAX_CLAIM_BYTES = 300_000_000


# ---------- reading ----------

def is_upright(words) -> bool:
    if len(words) < 3:
        return True
    tall = [w for w in words if abs(w["box"][2][1] - w["box"][0][1]) > 1.5 * abs(w["box"][1][0] - w["box"][0][0]) and len(w["text"]) > 3]
    return len(tall) < len(words) / 2 and statistics.mean(w["score"] for w in words) > 0.7


def is_wide(words) -> bool:
    """The rows run from left to right, also when the letters are not known."""
    return sum(abs(w["box"][1][0] - w["box"][0][0]) >= abs(w["box"][2][1] - w["box"][0][1]) for w in words) > len(words) / 2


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


@dataclass
class Trouble:
    """Something that could not be read. It makes the claim a query until new pages come or an officer corrects that field."""
    text: str
    page: str = ""
    field: str = ""


def no_total(read: PageRead) -> bool:
    return read.page.kind == "bill" and bool(read.lines) and read.page.printed_total is None


def settle(first: PageRead, second: PageRead, problems: list[Trouble], notes: list[str]) -> PageRead:
    """Compare two readings of one page. A value that changes between readings is not used as proof."""
    a, b = first.page, second.page
    changes = {}
    if a.kind == "bill" and b.kind == "bill" and (a.lines, a.printed_total) != (b.lines, b.printed_total) and a.printed_total != total_of(a):
        if b.lines and b.printed_total == total_of(b):
            notes.append(f"{a.file}: the second reading of the bill adds up to {rupees(b.printed_total)}, and it was used")
            first = replace(first, lines=second.lines)
            changes.update(lines=b.lines, printed_total=b.printed_total)
        elif [x for _, x in a.lines] != [x for _, x in b.lines] or a.printed_total != b.printed_total:
            problems.append(Trouble(f"{a.file}: two readings of the bill give different amounts. Look at the page", a.file, "printed_total"))
            changes.update(printed_total=None)
    bad = dict(a.bad_dates)
    for name, text in a.bad_dates.items():
        what = name.replace("_", " ")
        if getattr(b, name):
            notes.append(f"{a.file}: the {what} '{text}' was read again as {getattr(b, name)}, and that was used")
            changes[name] = getattr(b, name)
            del bad[name]
        elif date_parts(b.bad_dates.get(name)) != date_parts(text):
            problems.append(Trouble(f"{a.file}: the {what} cannot be read with certainty. Look at the page", a.file, name))
            del bad[name]
    if bad != a.bad_dates:
        changes["bad_dates"] = bad
    for name in ("admission", "discharge", "page_date", "room_days", "room_rate"):
        x, y = getattr(a, name), getattr(b, name)
        if x is not None and y is not None and x != y:
            problems.append(Trouble(f"{a.file}: two readings of the {name.replace('_', ' ')} differ: {x} and {y}. Look at the page", a.file, name))
            changes[name] = None
    return replace(first, page=replace(a, **changes)) if changes else first


def sound(name: str) -> list[str]:
    """The consonants of each word. Hindi vowels have many English spellings: Gita, Geeta. Consonants have few."""
    out = []
    for word in re.findall(r"[a-z]+", name.lower()):
        word = re.sub(r"(?<=[bcdgjkpstz])h", "", word).replace("w", "v").replace("ck", "k").replace("q", "k").replace("x", "ks").replace("z", "j")
        out.append(re.sub(r"(.)\1+", r"\1", word[0] + re.sub(r"[aeiouyh]", "", word[1:])))
    return sorted(out)


def hindi_name(read: PageRead, member: Member, notes) -> PageRead:
    """A name in Hindi letters has more than one spelling in English. A small difference is the same name, a large one goes to the officer."""
    name = read.page.patient
    if not name or not member.name:
        return read
    if sound(name) != sound(member.name):
        far = read.page.age is not None and member.date_of_birth and read.page.page_date and abs(read.page.age - fraud.age_on(member.date_of_birth, read.page.page_date)) > fraud.SETTINGS["age_years_allowed"]
        if far:
            return read  # the name and the age both belong to another person: that is no spelling question
        notes.append(f"The Hindi name on page {read.page.file} sounds like '{name}'. The policy is for '{member.name}'. Compare them")
        return replace(read, page=replace(read.page, patient=None))
    return replace(read, page=replace(read.page, patient=member.name))


ADDS_UP = "The lines add up to"
SAYS = {"The name is": "patient", "The age is": "age", "The sex is": "sex", "The policy number is": "policy", "The date of birth is": "date_of_birth",
        "The admission dates differ": "admission", "The discharge dates differ": "discharge", "Discharge ": "stay"}
DATE_SURE = 0.99  # half of the dates in clear print score 1.0; the pen dates that were misread scored 0.94 to 0.986
LOOK_ALIKE = [set(pair) for pair in ("17", "79", "49", "14", "38", "56", "35", "06", "08", "89")]


def one_digit_apart(a: date | None, b: date | None) -> bool:
    """11/9/2026 and 11/7/2026: the two dates differ in one digit, and a reader can mix up these two digits."""
    if not a or not b:
        return False
    different = [{x, y} for x, y in zip(a.strftime("%d%m%Y"), b.strftime("%d%m%Y")) if x != y]
    return len(different) == 1 and different[0] in LOOK_ALIKE


def dates_in_doubt(reads: list[PageRead], words: dict) -> list[str]:
    """'page|admission' when another page has the same date with one look-alike digit, and the reader was not fully sure of
    one of the two. Then it can be our own misreading. Two dates in clear print stay a real difference."""
    sure = {(name, str(w["box"])): w["score"] for name, found in words.items() for w in found}
    pages, out = [r for r in reads if r.page.kind in ("bill", "discharge")], set()
    for p, q in combinations(pages, 2):
        for field in ("admission", "discharge"):
            least = min(sure.get((r.page.file, str(r.boxes.get(field))), 1) for r in (p, q))
            if least < DATE_SURE and one_digit_apart(getattr(p.page, field), getattr(q.page, field)):
                out |= {f"{r.page.file}|{what}" for r in (p, q) for what in (field, "stay")}
    return sorted(out)


def faint_fields(reads: list[PageRead], words: dict) -> list[str]:
    """'page|field' for each value that stands in a box the reader was not sure of."""
    sure = {(name, str(w["box"])): w["score"] for name, found in words.items() for w in found}
    return sorted(f"{r.page.file}|{field}" for r in reads for field, box in r.boxes.items() if sure.get((r.page.file, str(box)), 1) < DOUBT)


def by_hand_is_no_proof(signals, by_hand: dict, problems, faint=()) -> list:
    """Handwriting is often read wrongly. A problem seen only there makes the claim a query, and never a fraud flag."""
    out, two_facts = [], {f for s in signals for f in s.files if s.level == "red" and s.message.startswith("The name is")
                          and any(o.level == "red" and o.message.startswith("The age is") and f in o.files for o in signals) and by_hand.get(f) == "hindi"}
    for s in signals:
        field = next((v for k, v in SAYS.items() if s.message.startswith(k)), "")
        if s.level == "red" and field and not any(f in two_facts for f in s.files) and any(f"{f}|{field}" in faint for f in s.files):
            problems.append(f"{s.message}. This place is hard to read. Look at the page")
            s = replace(s, level="amber", flag="")
        if s.level == "amber" and s.message.startswith(ADDS_UP):  # not sure enough for a fraud flag, but nobody may pay on a bill that does not add up
            problems.append(f"{s.message}. Look at the page")
        if any(f in two_facts for f in s.files):  # another name and another age on one page
            out.append(s)
            continue
        if s.level == "red" and s.flag != "duplicate_bill" and any(f in by_hand for f in s.files):
            text = f"{s.message}. This was read from handwriting. Look at the page"
            if text not in problems:
                problems.append(text)
            s = replace(s, level="amber")
        out.append(s)
    return out


# ---------- putting the pages together ----------

def first(values):
    return next((v for v in values if v), None)


def member_of(policy: dict | None, number: str, reads: list[PageRead]) -> Member:
    if policy:
        return Member(policy["name"], policy["date_of_birth"], policy["sex"], number, policy["policy_start"])
    pages = [r.page for r in reads]  # no answer from the core system: the pages are compared with each other
    return Member(first(p.patient for p in pages) or "", first(p.date_of_birth for p in pages), first(p.sex for p in pages), number, date.min)


MEDICINES = re.compile(r"pharmac|medic|drug|tablet|\btab\b|capsule|\bcap\b|inject|\binj\b|syrup", re.I)
TESTS = re.compile(r"\blab|path|diagnos|investig|\btests?\b|scan|x-?\s?ray|radiol|imaging|sonogra|ultraso|blood|urine|\becg|\becho", re.I)


def bill_sorts(read: PageRead) -> set[str]:
    return {"medicines" if MEDICINES.search(l.label) else "tests" if TESTS.search(l.label) else fraud.code(l.label) for l in read.lines}


def is_separate(main: PageRead, other: PageRead, admission: date | None, discharge: date | None) -> bool:
    """A pharmacy or laboratory bill that is surely not inside the main bill: the main bill has no such item at all.
    When the main bill also has medicines, nobody can tell from the paper, and an officer decides."""
    adds_up = all(r.page.printed_total == total_of(r.page) for r in (main, other))
    simple = all(line_group(l.label) in ("paid_in_full", "not_payable") and l.amount > 0 for l in other.lines)
    day = other.page.page_date
    in_stay = bool(admission and discharge and day and admission <= day <= discharge)
    return adds_up and simple and in_stay and any(line_group(l.label) == "room" for l in main.lines) and not bill_sorts(main) & bill_sorts(other)


def build_claim(policy: dict | None, facts: dict, reads: list[PageRead], flags: list[str], problems: list[str]) -> Claim:
    bills = [r for r in reads if r.page.kind == "bill" and r.lines]
    summaries = [r for r in reads if r.page.kind == "discharge"]
    bill = bills[0] if bills else PageRead(Page("", "bill"))
    numbers = {fraud.code(r.page.bill_no) for r in bills} - {""}
    admission = first(r.page.admission for r in [bill] + summaries)
    discharge = first(r.page.discharge for r in summaries + [bill])
    others = [r for r in bills[1:] if fraud.different_bills(bill.page, r.page)]
    lines = list(bill.lines)
    if len(others) == 1 and len(bills) == 2 and is_separate(bill, others[0], admission, discharge):
        lines += others[0].lines
    elif len(numbers) > 1:
        problems = problems + [f"The claim has {len(numbers)} different bills. Only bill {bill.page.bill_no} was calculated"]
    elif others:
        problems = problems + [f"The claim has {len(bills)} different bills. Only the first one was calculated"]
    medical = first(r for r in summaries + bills + reads if r.diagnosis) or PageRead(Page("", ""))
    p, policy = bill.page, policy or {}
    return Claim(plan=policy.get("plan"), sum_insured=policy.get("sum_insured"), date_of_birth=policy.get("date_of_birth"), policy_start=policy.get("policy_start"),
                 admission=admission, discharge=discharge, diagnosis=medical.diagnosis, icd=medical.icd, procedure=medical.procedure,
                 room_rate=p.room_rate, room_days=p.room_days, is_icu=bill.is_icu, network=facts["network"], claim_type=facts["claim_type"], says_day_care=any(r.day_care for r in summaries), fraud_flags=flags, problems=problems,
                 lines=[BillLine(l.label, l.amount, l.page) for l in lines], rooms=[(label, Decimal(rate), days) for label, rate, days in bill.rooms])


def fields_of(claim: Claim, pages: ClaimPages) -> dict:
    """The five fields of the test API."""
    name = fraud.patient(pages) if any(p.patient for p in pages.pages) else None
    names = [name] + [p.patient for p in pages.pages if p.kind in ("bill", "discharge")]
    if name and pages.member.name and any(n and fraud.compare_name(n, pages.member.name, fraud.SETTINGS) == "" for n in names):
        name = pages.member.name  # the spelling of the core system ("lyer" is "Iyer"). A page of another person does not change whose claim it is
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


def day(text) -> date | None:
    return date.fromisoformat(text) if text else None


def page_from(p: dict) -> Page:
    money = lambda t: Decimal(t) if t is not None else None
    return Page(**(p | {k: day(p[k]) for k in ("date_of_birth", "admission", "discharge", "page_date")}
                   | {k: money(p[k]) for k in ("room_rate", "printed_total")} | {"lines": [(l, Decimal(a)) for l, a in p["lines"]]}))


def from_evidence(d: dict) -> ClaimPages:
    m = d["member"]
    return ClaimPages(d["claim_id"], Member(**(m | {k: day(m[k]) for k in ("date_of_birth", "policy_start")})), [page_from(p) for p in d["pages"]])


# ---------- pages that were read before ----------

@dataclass
class Work:
    """Everything that was read for one claim. A correction and a hospital's reply start from here, so nothing is read twice."""
    reads: list[PageRead]
    by_hand: dict[str, str]      # page -> 'hindi' or 'handwriting'
    second: dict[str, Page]      # the second reading of a doubtful page
    problems: list[Trouble]
    notes: list[str]
    facts: dict                  # what no page shows: network hospital and claim type
    corrections: list[dict]
    first: dict | None = None    # the proposal before any correction


def page_out(r: PageRead, by_hand="") -> dict:
    return {"file": r.page.file, "kind": r.page.kind, "fields": {k: v for k, v in asdict(r.page).items() if k not in ("file", "kind", "lines")}
            | {"diagnosis": r.diagnosis, "icd": r.icd, "procedure": r.procedure}, "lines": [asdict(l) for l in r.lines], "boxes": r.boxes, "is_icu": r.is_icu, "day_care": r.day_care, "rooms": [[label, str(rate), days] for label, rate, days in r.rooms], "by_hand": by_hand}


def work_from(result: dict) -> Work:
    """The opposite of what 'judge' saves."""
    reads, saved = [], result["work"]
    for p in result["pages"]:
        lines = [Line(l["label"], Decimal(l["amount"]), l["page"], l["box"]) for l in p["lines"]]
        fields = {k: v for k, v in p["fields"].items() if k not in ("diagnosis", "icd")}
        page = page_from(fields | {"file": p["file"], "kind": p["kind"], "lines": [(l.label, l.amount) for l in lines] if p["kind"] == "bill" else []})
        reads.append(PageRead(page, p["fields"]["diagnosis"], p["fields"]["icd"], p["fields"]["procedure"] or "", p["is_icu"], lines, p["boxes"], day_care=p.get("day_care", False), rooms=p.get("rooms", [])))
    return Work(reads, {p["file"]: p["by_hand"] for p in result["pages"] if p["by_hand"]}, {k: page_from(p) for k, p in saved["second"].items()},
                [Trouble(**x) for x in saved["problems"]], saved["notes"], saved["facts"], saved["corrections"], saved["first"])


def missing_documents(reads: list[PageRead]) -> list[dict]:
    """The policy (clause 7.1) lists what must be sent. A missing page does not change the decision: the officer can ask for it."""
    rule, kinds = RULES["documents"], {r.page.kind for r in reads}
    tests = any("diagnostic" in l.label.lower() or "investigation" in l.label.lower() or "laborator" in l.label.lower() for r in reads for l in r.lines)
    out = [{"kind": k, "sure": True} for k in rule["always"] if k not in kinds]
    return out + [{"kind": k, "sure": False} for k in rule["when_tests_are_billed"] if tests and k not in kinds]


def policy_notes(claim, facts: dict, discharge: date | None) -> list[str]:
    """Two conditions of the policy that need a person. They change no amount and no decision."""
    out = [f"Page {page} shows '{word}'. The treatment may be outside India, which the policy excludes (clause 5.2)" for page, word in facts.get("abroad", {}).items()]
    most = fraud.SETTINGS["papers_within_days"]
    if discharge and claim["source"] == "upload":  # the test API sends old claims again, so its day of arrival says nothing
        days = (datetime.fromisoformat(claim["received_at"]).astimezone(INDIA).date() - discharge).days
        if days > most:
            out.append(f"The papers came {days} days after the discharge. The policy asks for them within {most} days (clause 7.1)")
    return out


def hospital_name(result: dict) -> str | None:
    return next((p["fields"]["hospital"] for p in result["pages"] if p["kind"] in ("bill", "discharge") and p["fields"].get("hospital")), None)


# ---------- the pipeline ----------

class Pipeline:
    def __init__(self, store: Store, reader, core, get=download, today=lambda: datetime.now(INDIA).date(), hand=None):
        self.hand = hand or Handwriting()
        self.store, self.reader, self.core, self.get, self.today = store, reader, core, get, today
        self.wake, self.stopping = threading.Event(), False

    def get_policy(self, policy_number) -> tuple[dict | None, str]:
        try:
            return self.core.policy(policy_number), ""
        except PolicyNotFound:
            return None, f"Policy {policy_number} is not in the core system"
        except CoreError as error:
            return None, str(error)

    def get_pages(self, claim, request, problems, most=MAX_PAGES) -> list[Path]:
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
                        images += to_images(data, name, folder, most - len(images))
                    except FileProblem as problem:
                        problems.append(Trouble(f"File {name} could not be used: {problem}", field="file"))
                    except OSError:
                        problems.append(Trouble(f"File {name} could not be used: it is not on the server", field="file"))
        return images

    def read_image(self, image, n, of, claim, notes) -> tuple[list[dict], str]:
        """The words, and which second program read them: 'hindi', 'handwriting' or ''."""
        words = self.reader.read(image)
        if not is_upright(words) and is_wide(words) and unsure(words):  # perhaps Hindi: ask before the page is turned
            self.store.progress(claim, f"reading page {n} of {of}, handwriting")
            better, kind = self.hand.read(image, words)
            if kind == "hindi":
                return self.hindi_note(image, better, notes), kind
        words = read_upright(self.reader, image) if not is_upright(words) else words
        if unsure(words):
            self.store.progress(claim, f"reading page {n} of {of}, handwriting")
            better, kind = self.hand.read(image, words)
            if kind == "hindi":
                return self.hindi_note(image, better, notes), kind
            if not kind and (turned := self.upside_down(image, words)):
                return turned, ""
            if kind:
                notes.append(f"Page {image.stem} is hard to read. A second program read the handwriting. Compare it with the page")
                return better, kind
            notes.append(f"Page {image.stem} is hard to read. Compare every value with the page")
        parts = self.hand.read_parts(image, words) if hasattr(self.hand, "read_parts") else words
        if parts != words:
            return self.hindi_note(image, parts, notes), "hindi"
        return words, ""

    def upside_down(self, image, words) -> list[dict] | None:
        """An upside-down page has straight rows, but the letters make no sense. Turn it and keep the reading that is much surer."""
        def sureness(found):
            return statistics.mean(w["score"] for w in found) if found else 0
        first = image.read_bytes()
        with Image.open(image, formats=["PNG"]) as picture:
            picture.rotate(180, expand=True).save(image)
        turned = self.reader.read(image)
        if turned and not unsure(turned) and sureness(turned) > sureness(words) + 0.05:
            return turned
        image.write_bytes(first)
        return None

    @staticmethod
    def hindi_note(image, words, notes):
        notes.append(f"Page {image.stem} is in Hindi. Compare every value with the page")
        return words

    def read_new(self, claim, request, work: Work, done) -> tuple[dict[str, Path], dict[str, list]]:
        """Read the pages that came with this request and add them to the work."""
        kept = {r.page.file for r in work.reads}
        folder = self.store.folder / "claims" / str(claim["number"])
        images = {name: folder / f"{name}.png" for name in kept}
        words = {}
        for name in kept:
            try:
                words[name] = json.loads((folder / f"{name}.words.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                words[name] = []
        self.store.progress(claim, "getting the files")
        new = self.get_pages(claim, request, work.problems, MAX_PAGES - len(kept))
        done("files")
        for n, image in enumerate(new, 1):
            self.store.progress(claim, f"reading page {n} of {len(new)}")
            try:
                words[image.stem], kind = self.read_image(image, n, len(new), claim, work.notes)
                if kind:
                    work.by_hand[image.stem] = kind
            except ReaderError as error:
                work.problems.append(Trouble(f"Page {image.stem} could not be read: {error}", image.stem, "file"))
                words[image.stem] = []
            if not words[image.stem]:
                work.notes.append(f"No text was found on page {image.stem}")
            image.with_suffix(".words.json").write_text(json.dumps(words[image.stem], ensure_ascii=False), encoding="utf-8")  # for the assistant
        images |= {i.stem: i for i in new}
        joined = [r for r in work.reads if r.page.kind in ("bill_continued", "bill_part")]  # their lines are in the first page already
        rest = [(r, words[r.page.file]) for r in work.reads if r not in joined]
        work.reads = join_bills(rest + [(read_page(i.stem, words[i.stem]), words[i.stem]) for i in new]) + joined
        for r in work.reads:
            if word := fraud.outside_india(r.page.kind, [text for text, _ in row_texts(words.get(r.page.file) or [])]):
                work.facts.setdefault("abroad", {})[r.page.file] = word
        work.facts["faint"] = faint_fields(work.reads, words) + dates_in_doubt(work.reads, words)
        done("reading")
        return images, words

    def process(self, claim) -> tuple[dict, dict]:
        request, seconds = json.loads(claim["request"]), {}
        clock = time.perf_counter()

        def done(step):
            nonlocal clock
            seconds[step] = round(time.perf_counter() - clock, 2)
            clock = time.perf_counter()

        if "before" in request:  # new pages for a claim that was read before
            work = work_from(request["before"])
            old, work.problems = work.problems, [p for p in work.problems if p.field != "file"]
            work.notes += [f"Before the reply: {p.text}" for p in old if p.field == "file"]
        else:
            work = Work([], {}, {}, [], [], {"network": request.get("network"), "claim_type": request.get("claim_type", "hospitalisation")}, [])
        with ThreadPoolExecutor(1) as pool:
            policy_job = pool.submit(self.get_policy, claim["policy_number"])  # slow, so it runs during the reading
            images, words = self.read_new(claim, request, work, done)
            self.store.progress(claim, "waiting for the core system")
            policy, problem = policy_job.result()
            done("core system")
        return self.judge(claim, work, policy, problem, seconds, done, images, words)

    def judge(self, claim, work: Work, policy, policy_problem="", seconds=None, done=lambda step: None, images=None, words=None) -> tuple[dict, dict]:
        """Fraud checks and money rules on pages that are read. Without images, nothing is read again."""
        self.store.progress(claim, "checking")
        problems, notes = work.problems, work.notes
        member = member_of(policy, claim["policy_number"], work.reads)
        fixed = {(c["page"], c["field"]) for c in work.corrections}
        reads = [hindi_name(x, member, notes) if work.by_hand.get(x.page.file) == "hindi" and (x.page.file, "patient") not in fixed else x for x in work.reads]
        earlier = [from_evidence(e) for e in self.store.earlier(claim)]
        today, hand_problems = self.today(), []
        test_until = day(fraud.SETTINGS["test_api_accepts_dates_until"]) if claim["source"] in ("api", "sample") else None

        def look():
            pages = ClaimPages(claim["claim_id"], member, [r.page for r in reads])
            hand_problems.clear()
            return pages, by_hand_is_no_proof(fraud.check(pages, earlier, today, work.second, test_until=test_until), work.by_hand, hand_problems, work.facts.get("faint", ()))

        pages, signals = look()
        doubtful = {f for s in signals if s.level == "red" and s.flag != "duplicate_bill" or s.message.startswith(ADDS_UP) for f in s.files}
        doubtful |= {l.page for r in reads if r.page.file in doubtful for l in r.lines}  # all pages of a long bill
        doubtful |= {r.page.file for r in reads if no_total(r)}
        doubtful -= work.second.keys() | {page for page, _ in fixed}  # read twice already, or an officer looked at it
        if doubtful and images:  # before we call it a problem of the claim, read these pages again
            self.store.progress(claim, "reading doubtful pages again")
            try:
                again = words | {name: read_again(self.reader, images[name]) for name in doubtful}
                second = {r.page.file: r for r in join_bills([(read_page(name, w), w) for name, w in again.items()])}
                reads = [settle(r, second[r.page.file], problems, notes) if r.page.file in doubtful else r for r in reads]
                work.second |= {name: second[name].page for name in doubtful}
                pages, signals = look()
            except ReaderError as error:
                notes.append(f"The second reading failed: {error}")
        done("fraud checks")

        texts = [p.text for p in problems] + hand_problems + ([policy_problem] if policy_problem else [])
        for r in reads:
            if no_total(r) and not any(p.page == r.page.file and p.field == "printed_total" for p in problems):
                texts.append(f"The printed total on page {r.page.file} was not found, so the bill lines could not be checked against it")
        network_notes = self.network_of(claim, work.facts, fraud.hospital_of(pages))
        our = build_claim(policy, work.facts, reads, fraud.flags(signals), texts)
        result = calculate(our)
        done("money rules")
        answer = {"decision": result.decision, "payable_amount": result.payable, "fields": fields_of(our, pages), "fraud_flags": our.fraud_flags,
                  "lines": [asdict(l) for l in result.lines], "steps": [asdict(s) for s in result.steps], "clauses": result.clauses,
                  "claim_type": result.claim_type, "reason": result.reason, "notes": result.notes + network_notes + policy_notes(claim, work.facts, our.discharge) + notes, "signals": [asdict(s) for s in signals], "policy": policy, "seconds": seconds or {}, "versions": VERSIONS_2027 if our.admission and our.admission >= CHANGED_FROM else VERSIONS,
                  "missing": missing_documents(reads), "pages": [page_out(r, work.by_hand.get(r.page.file, "")) for r in reads],
                  "work": {"second": {k: asdict(p) for k, p in work.second.items()}, "problems": [asdict(p) for p in problems], "notes": notes, "facts": work.facts,
                           "corrections": work.corrections, "first": work.first}}
        return answer, to_evidence(pages)

    def network_of(self, claim, facts: dict, hospital: str | None) -> list[str]:
        """When the claim does not say it, use what an officer answered before for this hospital. 'network_from' shows whose answer it is."""
        known = self.store.hospital(hospital)
        if facts["network"] is None and known and "network_from" not in facts:
            facts["network"], facts["network_from"] = known["network"], f"{known['officer']}, {known['at'][:10]}"
        elif claim["source"] == "upload" and known and facts["network"] not in (None, known["network"]):
            return [f"{hospital} was recorded as {'a network' if known['network'] else 'a non-network'} hospital by {known['officer']}. This claim says the opposite"]
        return []

    def correct(self, row, change: dict, user: str) -> dict:
        """One correction by an officer. Nothing is read again, so the answer comes at once."""
        from starr.corrections import correct
        before = json.loads(row["result"])
        work = work_from(before)
        work.first = work.first or {k: before[k] for k in ("decision", "payable_amount", "fraud_flags")}
        entry = correct(work, change, self.today())
        entry |= {"reason": change["reason"], "officer": user, "at": now()}
        policy, problem = before["policy"], ""
        if policy:
            policy = policy | {k: day(policy[k]) for k in ("date_of_birth", "policy_start")}
        else:
            policy, problem = self.get_policy(row["policy_number"])
        result, evidence = self.judge(row, work, policy, problem, before["seconds"])
        if not self.store.replace_result(row, result, evidence):
            raise LookupError
        if entry["field"] == "network" and work.facts["network"] is not None:
            self.store.remember_hospital(hospital_name(result), work.facts["network"], user, row["claim_id"])
        self.store.log(row["claim_id"], user, "value corrected", page=entry["page"], field=entry["field"], old=entry["old"], new=entry["new"], reason=entry["reason"],
                       decision=result["decision"], payable=result["payable_amount"], fraud_flags=result["fraud_flags"], rules=result["versions"])
        return entry

    def learn_network(self, claim, request, result):
        """An officer said it during the upload. The test API never teaches anything, and an earlier answer is not replaced here."""
        if claim["source"] == "upload" and request.get("network") is not None and not self.store.hospital(hospital_name(result)):
            officer = next((e["actor"] for e in self.store.events(claim["claim_id"]) if e["action"] == "received"), "an officer")
            self.store.remember_hospital(hospital_name(result), request["network"], officer, claim["claim_id"])

    def one(self) -> bool:
        """Take one claim from the queue. Returns False when the queue is empty."""
        claim = self.store.take()
        if claim is None:
            return False
        claim_id = claim["claim_id"]
        self.store.log(claim_id, "system", "processing started", attempt=claim["attempts"])
        try:
            with CARD.use():  # one claim keeps the graphics card until it is ready
                result, evidence = self.process(claim)
        except Exception as error:  # an error in our program: try again, then tell the officer
            self.store.log(claim_id, "system", "processing error", error=f"{type(error).__name__}: {error}", attempt=claim["attempts"])
            if claim["attempts"] < MAX_ATTEMPTS:
                self.store.retry(claim)
            else:
                self.store.finish(claim, "failed", {"error": f"{type(error).__name__}: {error}"})
            return True
        self.store.finish(claim, "ready", result, evidence)
        self.learn_network(claim, json.loads(claim["request"]), result)
        self.store.log(claim_id, "system", "decision proposed", decision=result["decision"], payable=result["payable_amount"], rules=result["versions"],
                       fraud_flags=result["fraud_flags"], claim_type=result["claim_type"], reason=result["reason"], clauses=result["clauses"], notes=result["notes"], seconds=result["seconds"])
        return True

    def run(self):
        self.store.recover()
        while not self.stopping:
            self.wake.clear()
            if not self.one():
                self.wake.wait(5)
