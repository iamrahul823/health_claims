"""Money rules. No AI in this file: the same input always gives the same answer.

Order: check the claim, then policy sections 3 to 6: waiting period, non-payable items, room limit,
proportionate deduction, disease limit, co-pay, sum insured, rounding.
Missing or conflicting information always gives "query". It is never paid without an officer.
"""
import hashlib
import json
import re
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from difflib import SequenceMatcher
from pathlib import Path

from starr.diseases import Disease, identify, squash

FOLDER = Path(__file__).parent / "settings"
SETTINGS = json.loads((FOLDER / "policy_rules.json").read_text(encoding="utf-8"))


def versions() -> dict[str, str]:
    """Which rules made a result. The letters after the date come from the file itself, so a change is visible even when nobody changed the date."""
    out = {}
    for name in ("policy_rules", "fraud_rules", "diseases"):
        data = (FOLDER / f"{name}.json").read_bytes().replace(b"\r\n", b"\n")
        out[name] = f"{json.loads(data).get('version', '')} {hashlib.sha256(data).hexdigest()[:8]}".strip()
    return out


VERSIONS = versions()  # read once, together with the rules, so both always belong together


@dataclass
class BillLine:
    label: str
    amount: Decimal
    page: str = ""  # the scan this line was read from


@dataclass
class Claim:
    """None means that the value was not found on the pages."""
    plan: str | None
    sum_insured: int | None
    date_of_birth: date | None
    policy_start: date | None
    admission: date | None
    diagnosis: str | None
    room_rate: Decimal | None
    room_days: int | None
    is_icu: bool
    lines: list[BillLine]
    fraud_flags: list[str] = field(default_factory=list)
    icd: str = ""
    procedure: str = ""
    discharge: date | None = None
    claim_type: str = "hospitalisation"
    network: bool | None = None
    problems: list[str] = field(default_factory=list)  # found while reading the pages, for example a missing file


@dataclass
class LineResult:
    label: str
    billed: Decimal
    payable: Decimal
    reason: str
    clause: str
    page: str


@dataclass
class Step:
    """A deduction made on the whole claim, after the lines."""
    reason: str
    clause: str
    deducted: Decimal


@dataclass
class Result:
    decision: str
    payable: int
    billed: Decimal
    lines: list[LineResult]
    steps: list[Step]
    clauses: list[str]
    notes: list[str]  # things the officer must look at


def rupees(value) -> str:
    return f"₹{Decimal(value).quantize(Decimal('0.01')):,}".removesuffix(".00")


def round_rupee(value: Decimal) -> Decimal:
    return value.quantize(Decimal(1), ROUND_HALF_UP)


def full_years(start: date, end: date) -> int:
    return end.year - start.year - ((end.month, end.day) < (start.month, start.day))


def full_months(start: date, end: date) -> int:
    return (end.year - start.year) * 12 + end.month - start.month - (end.day < start.day)


def core_words(text: str, settings) -> str:
    """The part of a bill item that tells it apart: 'OT charges' gives 'ot'."""
    text = squash(text)
    for word in settings["label_common_words"]:
        text = text.removesuffix(word)
    return text


def line_group(label: str, settings=SETTINGS) -> str | None:
    """Find which group a bill line belongs to. Allows small OCR spelling errors, but not another item:
    'Other charges' is not 'OT charges', and 'Non-consumables' is not 'Consumables'."""
    best, best_score = None, 0.0
    full, core = squash(label), core_words(label, settings)
    for group, names in settings["line_items"].items():
        for name in names:
            name_core = core_words(name, settings)
            if len(name_core) <= 3 and core != name_core or core.startswith("non") != name_core.startswith("non"):
                continue
            score = SequenceMatcher(None, full, squash(name)).ratio()
            core_score = SequenceMatcher(None, core, name_core).ratio()
            if score > best_score and core_score >= settings["label_core_similarity"]:
                best, best_score = group, score
    return best if best_score >= settings["label_similarity"] else None


def room_limit(claim: Claim, settings=SETTINGS) -> Decimal:
    rule, kind = settings["plans"][claim.plan]["room_limit"], "icu" if claim.is_icu else "normal"
    if "rupees" in rule:
        return Decimal(rule["rupees"][kind])
    return Decimal(claim.sum_insured) * rule["percent_of_sum_insured"][kind] / 100


def money_groups(settings) -> set[str]:
    """The diseases that change the amount in this policy."""
    groups = {"accident"} | set(settings["excluded"]["for"]) | {s["for"] for s in settings["sub_limits"]}
    for wait in settings["waits"]:
        groups |= set(wait["for"]) if isinstance(wait["for"], list) else set()
    return groups


def waiting_period(claim: Claim, disease: Disease, settings=SETTINGS) -> tuple[str, str, bool] | None:
    """Return (reason, clause, sure) when a disease on the claim is not covered yet."""
    for wait in settings["waits"]:
        if "months" in wait:
            need, age, unit = wait["months"], full_months(claim.policy_start, claim.admission), "months"
        else:
            need, age, unit = wait["days"], (claim.admission - claim.policy_start).days, "days"
        if age >= need:
            continue
        if wait["for"] == "any illness":
            if not disease.main & set(wait["not_for"]):
                return f"Illness in the first {need} {unit}. The policy was {age} {unit} old", wait["clause"], True
            continue
        waiting = disease.groups & set(wait["for"])
        if waiting:
            # Sure only when this disease is the reason for the stay, not one of several diseases.
            sure = bool(disease.main & waiting) and (bool(disease.code) or disease.main == waiting)
            return f"{', '.join(sorted(waiting)).capitalize()} is covered after {need} {unit}. The policy was {age} {unit} old", wait["clause"], sure
    return None


def tidy(claim: Claim, settings) -> tuple[Claim, list[str], list[str], bool]:
    """Check the claim before any calculation. Returns the claim, the problems, the notes, and whether it can be calculated."""
    problems, notes, plan = [], [], str(claim.plan or "").strip().upper()
    known = [p for p in settings["plans"] if p in re.findall(r"[A-Z]+", plan)]
    claim = replace(claim, plan=known[0] if len(known) == 1 else None)
    for name, label in (("plan", "policy plan"), ("sum_insured", "sum insured"), ("policy_start", "policy start date"), ("admission", "admission date")):
        if not getattr(claim, name):
            problems.append(f"The {label} is missing or not readable")
    if not claim.lines:
        problems.append("The bill has no lines")
    if problems:
        return claim, problems, notes, False

    if claim.admission < claim.policy_start:
        return claim, [f"The patient was admitted on {claim.admission}, before the policy started on {claim.policy_start}"], notes, False
    if claim.date_of_birth is None and any("from_age" in c["when"] for c in settings["plans"][claim.plan]["copays"]):
        problems.append("The date of birth is missing. The co-pay depends on the age")
    if claim.claim_type not in settings["claim_types"]:
        problems.append(f"There are no rules for the claim type '{claim.claim_type}'")
    if claim.network is None and any("network" in c["when"] for c in settings["plans"][claim.plan]["copays"]):
        problems.append("It is not known if the hospital is in the network. The co-pay depends on it")
    if claim.discharge and claim.discharge < claim.admission:
        problems.append("The discharge date is before the admission date")

    room = [l for l in claim.lines if line_group(l.label, settings) == "room"]
    rent = sum((l.amount for l in room), Decimal(0))
    if room:
        rate, days = claim.room_rate or None, claim.room_days or None
        nights = (claim.discharge - claim.admission).days if claim.discharge else 0
        from_dates = not (rate and days) and nights > 0 and days in (None, nights) and rent % nights == 0 and rate in (None, rent / nights)
        if from_dates:
            # The bill does not print the rate or the days, but the dates give them.
            rate, days = rent / nights, nights
            notes.append(f"The bill does not show the room rate and days. The dates give {days} days, so the rate is {rupees(rate)} a day")
        elif not rate or not days:
            problems.append("The room rate or the number of room days is missing")
            days = days or (int(rent / rate) if rate and rent >= rate else 1)
            rate = rate or rent / days
        elif abs(rate * days - rent) > 1:
            problems.append(f"Room rent is {rupees(rent)}, but {rupees(rate)} x {days} days is {rupees(rate * days)}. "
                            "There may be two kinds of room")
        if not claim.is_icu and any("icu" in squash(l.label) for l in room):
            problems.append("The bill has an ICU line, but the room is not marked as ICU")
        claim = replace(claim, room_rate=rate, room_days=days)
    return claim, problems, notes, True


def copay_applies(when: dict, claim: Claim) -> bool:
    unknown = set(when) - {"from_age", "claim_type", "network"}
    if unknown:
        raise ValueError(f"Co-pay condition not known: {unknown}")
    if "from_age" in when and (claim.date_of_birth is None or full_years(claim.date_of_birth, claim.admission) < when["from_age"]):
        return False
    return all(getattr(claim, key) == when[key] for key in ("claim_type", "network") if key in when)


def calculate(claim: Claim, settings=SETTINGS) -> Result:
    billed = sum((l.amount for l in claim.lines), Decimal(0))
    claim, problems, notes, can_calculate = tidy(claim, settings)
    problems += claim.problems
    lines, steps = [], []
    if not can_calculate:
        lines = [LineResult(l.label, l.amount, Decimal(0), "Held for the officer. " + problems[0], "", l.page) for l in claim.lines]
        return finish(claim, billed, Decimal(0), lines, steps, notes, problems, settings)

    disease = identify(claim.diagnosis, claim.icd, claim.procedure, money_groups(settings))
    wait = waiting_period(claim, disease, settings)
    if wait and wait[2] and not disease.doubts:
        lines = [LineResult(l.label, l.amount, Decimal(0), wait[0], wait[1], l.page) for l in claim.lines]
        return finish(claim, billed, Decimal(0), lines, steps, notes, problems, settings)
    if wait:
        problems.append(f"A waiting period may apply (clause {wait[1]}). {wait[0]}")
    # A doubt about the disease stops the claim only while it can change the money. A disease that nobody
    # recognises can always be an excluded treatment.
    in_wait = any(full_months(claim.policy_start, claim.admission) < w.get("months", 0) for w in settings["waits"])
    limited = disease.groups & {s["for"] for s in settings["sub_limits"]}
    unknown = not disease.groups and not disease.code
    (problems if in_wait or limited or unknown else notes).extend(disease.doubts)
    if disease.groups & set(settings["excluded"]["for"]):
        problems.append(f"The treatment may be excluded (clause {settings['excluded']['clause']})")
    if claim.discharge == claim.admission:
        notes.append("The stay is shorter than one day. Clause 1.1 needs 24 hours, except for day care")

    limit = room_limit(claim, settings)
    over_limit = bool(claim.room_rate) and claim.room_rate > limit
    room_left = limit * (claim.room_days or 0)  # shared by all room lines
    for l in claim.lines:
        group = line_group(l.label, settings)
        pay, reason, clause = l.amount, "Payable in full", "2.1"
        if group is None or l.amount < 0:
            pay, reason, clause = Decimal(0), "Item not recognised. Held for the officer", ""
            problems.append(f"Check the bill line '{l.label}' ({rupees(l.amount)})")
        elif group == "not_payable":
            pay, reason, clause = Decimal(0), "Non-payable item", "5.1"
        elif group == "room" and over_limit:
            pay = min(l.amount, room_left)
            room_left -= pay
            reason, clause = f"Room limit is {rupees(limit)} a day, charged {rupees(claim.room_rate)}", "4.1"
        elif group == "reduced_with_room" and over_limit:
            pay = round_rupee(l.amount * limit / claim.room_rate)  # each line is rounded: official answers CLM010 and CLM015 need this
            reason, clause = f"Reduced in proportion to room rent ({rupees(limit)} / {rupees(claim.room_rate)})", "4.2"
        lines.append(LineResult(l.label, l.amount, pay, reason, clause, l.page))
    payable = sum((l.payable for l in lines), Decimal(0))

    def reduce_to(amount, reason, clause):
        nonlocal payable
        if amount < payable:
            steps.append(Step(reason, clause, payable - amount))
            payable = amount

    for rule in settings["sub_limits"]:
        if rule["for"] in disease.groups:
            cap = Decimal(rule["rupees"][claim.plan])
            if rule.get("per") == "eye" and payable > cap and re.search(r"both|bilateral|b/l|\bou\b|right and left|left and right", f"{claim.diagnosis} {claim.procedure}", re.I):
                problems.append(f"Both eyes are mentioned. The limit is {rupees(cap)} per eye, and one eye was used")
            reduce_to(cap, f"{rule['for'].capitalize()} limit {rupees(cap)}", rule["clause"])
    for copay in settings["plans"][claim.plan]["copays"]:
        if copay_applies(copay["when"], claim):
            reduce_to(payable * (100 - copay["percent"]) / 100, f"Co-pay {copay['percent']}%", copay["clause"])
    reduce_to(Decimal(claim.sum_insured), f"Sum insured {rupees(claim.sum_insured)}", "1.3")
    return finish(claim, billed, payable, lines, steps, notes, problems, settings)


def finish(claim, billed, payable, lines, steps, notes, problems, settings) -> Result:
    total = int(round_rupee(min(payable, billed)))  # a discount line can make the bill smaller than its items
    clauses = sorted({x.clause for x in lines + steps if x.clause not in ("", "2.1")})
    if claim.fraud_flags or problems:
        decision = "query"
    elif total == 0:
        decision = "reject"
    elif set(clauses) <= {"5.1"}:
        decision = small_cut_decision(billed - payable, billed, notes, settings)
    else:
        decision = "partial"
    return Result(decision, total, billed, lines, steps, clauses, problems + notes)


def small_cut_decision(cut, billed, notes, settings) -> str:
    """Only non-payable items were removed. The share of the bill decides (see docs, 'Approve or partial')."""
    percent = round(cut * 100 / billed, 2)
    limit, proven = Decimal(str(settings["approve_if_cut_at_most_percent"])), settings["gold_set_proves"]
    sure_approve = cut <= proven["approve_up_to"]["rupees"] and percent <= Decimal(str(proven["approve_up_to"]["percent"]))
    sure_partial = percent >= Decimal(str(proven["partial_from_percent"]))
    if not sure_approve and not sure_partial:
        notes.append(f"{rupees(cut)} ({percent}%) of non-payable items was removed. Our approve limit is {limit}%, "
                     "which is an assumption: the official answers do not cover this size")
    return "approve" if cut * 100 <= limit * billed else "partial"
