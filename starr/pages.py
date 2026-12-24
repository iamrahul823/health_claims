"""Turn the text boxes that OCR found on a page into fields and bill lines. No AI in this file.

It looks for labels ("Date of admission") and not for positions, so a new hospital layout can work too.
A value that cannot be read becomes None. It is never guessed.
"""
import math
import re
import statistics
import unicodedata
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal

from starr.diseases import read_code
from starr.fraud import Page
from starr.rules import SETTINGS


@dataclass
class Item:
    """One text box."""
    text: str
    x: float
    y: float
    right: float
    height: float
    box: list  # four corners on the page image, for the highlight on the officer's screen


@dataclass
class Line:
    """One line of a bill."""
    label: str
    amount: Decimal
    page: str
    box: list


@dataclass
class PageRead:
    page: Page
    diagnosis: str | None = None
    icd: str = ""
    procedure: str = ""
    is_icu: bool = False
    lines: list[Line] = field(default_factory=list)
    boxes: dict[str, list] = field(default_factory=dict)  # field name -> where it is on the page
    text: str = ""
    day_care: bool = False  # a discharge summary with the words "day care"


# ---------- rows ----------

def clean(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.replace("₹", "Rs ").replace("：", ":"))
    text = text.encode("ascii", "ignore").decode().strip()
    return re.sub(r"(?<=[a-z])(?=[A-Z][a-z]+\s*:)", " ", text)  # "NaiduCollected:" is a name joined to the next label


def rows_of(words: list[dict], clean=clean) -> list[list[Item]]:
    """Remove the tilt of the page, then put the boxes into rows, from left to right."""
    if not words:
        return []
    angle = statistics.median(math.atan2(w["box"][1][1] - w["box"][0][1], w["box"][1][0] - w["box"][0][0]) for w in words)
    c, s = math.cos(-angle), math.sin(-angle)
    items = []
    for w in words:
        xs = [x * c - y * s for x, y in w["box"]]
        ys = [x * s + y * c for x, y in w["box"]]
        items.append(Item(clean(w["text"]), min(xs), sum(ys) / 4, max(xs), max(ys) - min(ys), w["box"]))
    usual = statistics.median(i.height for i in items) or 10
    rows: list[list[Item]] = []
    for item in sorted(items, key=lambda i: i.y):
        if rows and abs(item.y - sum(i.y for i in rows[-1]) / len(rows[-1])) < 0.55 * usual:
            rows[-1].append(item)
        else:
            rows.append([item])
    return [sorted(r, key=lambda i: i.x) for r in rows]


def row_texts(words: list[dict]) -> list[tuple[str, list]]:
    """Every row of the page as it was read, with one box around the row."""
    out = []
    for row in rows_of(words, clean=str.strip):
        first, last = row[0].box, row[-1].box
        out.append(("  ".join(i.text for i in row), [first[0], last[1], last[2], first[3]]))
    return out


# ---------- values ----------

MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()


def date_parts(text) -> tuple[int, int, int] | None:
    """(year, month, day) as printed, also when that day does not exist. Indian order: 05/11/2026 is 5 November."""
    text = str(text or "").lower()
    digits = re.sub(r"(?<=[\d\-/. ])[oq](?=[\d\-/. ])|(?<=\d)[oq]|[oq](?=\d)", "0", text)
    if m := re.search(r"(?<!\d)(\d{4})\s*[-/.]\s*(\d{1,2})\s*[-/.]\s*(\d{1,2})(?!\d)", digits):
        y, mo, d = map(int, m.groups())
    elif m := re.search(r"(?<!\d)(\d{1,2})\s*[-/.]\s*(\d{1,2})\s*[-/.]\s*(\d{4}|\d{2})(?!\d)", digits):
        d, mo, y = map(int, m.groups())
    elif m := re.search(rf"(?<!\d)(\d{{1,2}})\s*(?:st|nd|rd|th)?[\s\-/.,]*({'|'.join(MONTHS)})[a-z]*[\s\-/.,']*(\d{{4}}|\d{{2}})(?!\d)", text):
        d, mo, y = int(m[1]), MONTHS.index(m[2]) + 1, int(m[3])
    elif m := re.search(rf"({'|'.join(MONTHS)})[a-z]*[\s\-/.]*(\d{{1,2}})(?:st|nd|rd|th)?[\s,\-/.]+(\d{{4}})(?!\d)", text):
        mo, d, y = MONTHS.index(m[1]) + 1, int(m[2]), int(m[3])
    else:
        return None
    return y + 2000 if y < 100 else y, mo, d


def read_date(text) -> date | None:
    """A date that does not exist, such as 31 February, is None."""
    try:
        return date(*(date_parts(text) or (0, 0, 0)))
    except ValueError:
        return None


NUMBER = r"\d{1,3}(?:,\d{2,3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?"


def read_amount(text) -> Decimal | None:
    """The whole text must be one amount: 'Rs 30,000.00', '1,200/-', '(500.00)' for a discount."""
    text = str(text or "").replace(" ", "")
    text = re.sub(r"^(?:rs\.?|inr)", "", text, flags=re.I).removesuffix("/-")
    minus = bool(re.match(r"-|\(.*\)$", text))
    text = text.strip("-()")
    text = re.sub(r"^(?:rs\.?|inr)", "", text, flags=re.I)
    text = re.sub(r"[,.](\d{2})$", r".\1", text)  # OCR can read the decimal point as a comma: 1,200,00
    if not re.fullmatch(NUMBER, text):
        return None
    value = Decimal(text.replace(",", ""))
    return -value if minus else value


KNOWN_ITEMS = {name.replace(" ", ""): name for names in SETTINGS["line_items"].values() for name in names}


def with_spaces(label: str) -> str:
    """The reader sometimes joins words: "OTcharges". Put the spaces back when the letters are exactly a known item name."""
    letters = label.replace(" ", "")
    name = KNOWN_ITEMS.get(letters.lower())
    if name is None:
        return label
    rest = iter(letters)
    return "".join(" " if c == " " else next(rest) for c in name)


# ---------- labels ----------

LABELS = {  # spaces are optional everywhere, because OCR often drops them
    "bill_no": r"(?:final |tax )?(?:bill|invoice|receipt) (?:no|number|num|#)",
    "bill_date": r"(?:bill|invoice|receipt) (?:date|dt)|date of (?:bill|invoice)",
    "collected": r"(?:sample )?collect(?:ed|ion)(?: on| date)?|sample date|report(?:ed|ing)? (?:on|date)",
    "not_used": r"(?:(?:treating|attending|referring|consulting) )?(?:hospital|doctor|consultant|surgeon|physician|father|husband|guardian|nominee|"
                r"attendant|relative|company|insurer|tpa|ref) ?(?:'?s)? ?(?:name|no)?|(?:treating|attending|ref(?:erred)? by) ?(?:doctor)?|"
                r"ip no|ipd no|uhid|mrn?(?: no)?|reg(?:istration)? no|mobile|phone|contact|address|bed(?: no)?|gstin|claim no|valid (?:from|to|upto|till)|"
                r"department|course in hospital|history|advice|payer|time",
    "patient": r"(?:name of (?:the )?)?(?:patient|member|insured|insured person|beneficiary)(?:'?s)?(?: name)?|name",
    "age_sex": r"age ?[/&,] ?(?:sex|gender)|(?:sex|gender) ?/ ?age",
    "age": r"age(?: in years)?",
    "sex": r"sex|gender",
    "policy": r"(?:insurance )?policy(?: (?:no|number|num|id|#))?",
    "admission": r"(?:date (?:and time )?of )?(?:admission|admitted)(?: (?:date|dt|on))?(?: ?(?:&|and) ?time)?|doa|d\.o\.a",
    "discharge": r"(?:date (?:and time )?of )?(?:discharge|discharged)(?: (?:date|dt|on))?(?: ?(?:&|and) ?time)?|dod|d\.o\.d",
    "room": r"(?:room|ward|bed)(?: ?/ ?ward)?(?: (?:type|category|class))?",
    "diagnosis": r"(?:final |primary |provisional |principal |clinical )?diagnosis(?: ?\(?icd(?:[- ]?10)?\)?)?|(?:nature of )?(?:illness|ailment)",
    "procedure": r"(?:procedure|operation|surgery|treatment)(?:\(?s\)?)?(?: (?:done|performed|given))?|operative procedure",
    "icd": r"icd(?:[- ]?10)?(?: code)?",
    "plan": r"plan(?: name)?|product(?: name)?",
    "date_of_birth": r"dob|d\.o\.b|date of birth|birth date",
    "sum_insured": r"sum insured|sum assured|cover(?:age)? amount",
    "date": r"date|dt",
}


def flexible(pattern: str) -> str:
    return re.sub(r" (?!\?)", r"\\s*", pattern.replace(" ?", r"\s*"))


ANY = "|".join(f"(?P<{k}>{flexible(v)})" for k, v in LABELS.items())
WITH_COLON = re.compile(rf"(?<![A-Za-z])(?:{ANY})\s*\.?\s*[:;]", re.I)
WHOLE_BOX = re.compile(rf"(?:{ANY})\s*[.:;\-]*", re.I)


def fields_of(rows: list[list[Item]]) -> tuple[dict[str, str], dict[str, list]]:
    """Find every label and the value beside it, or below it when nothing is beside it."""
    values, boxes = {}, {}
    for n, row in enumerate(rows):
        found = []  # (item number, start in the item, end in the item, name)
        for i, item in enumerate(row):
            whole = WHOLE_BOX.fullmatch(item.text)
            matches = [whole] if whole else WITH_COLON.finditer(item.text)
            found += [(i, m.start(), m.end(), m.lastgroup) for m in matches]
        for k, (i, _, end, name) in enumerate(found):
            stop_item, stop_at = found[k + 1][:2] if k + 1 < len(found) else (len(row), 0)
            parts = []
            for j in range(i, min(stop_item + 1, len(row))):
                text = row[j].text[end if j == i else 0: stop_at if j == stop_item else None].strip(" :;-")
                if text:
                    parts.append((text, row[j].box))
            if not parts and n + 1 < len(rows) and not any(WHOLE_BOX.fullmatch(x.text) or WITH_COLON.search(x.text) for x in rows[n + 1]):
                # The row below has only values. Take the one that is closer to this label than to the other labels.
                near = [x for x in rows[n + 1] if min(row, key=lambda label: abs(label.x - x.x)) is row[i] and abs(x.x - row[i].x) < 6 * row[i].height]
                parts = [(near[0].text, near[0].box)] if near else []
            if parts and name not in values and name != "not_used":
                values[name], boxes[name] = " ".join(t for t, _ in parts), parts[0][1]
    return values, boxes


# ---------- page type ----------

def kind_of(text: str) -> str:
    t = re.sub(r"\s+", "", text.lower())  # OCR often drops spaces: "DISCHARGESUMMARY"
    top = "".join(re.sub(r"\s+", "", x) for x in text.lower().split("\n")[:8])
    if re.search(r"discharge(?:summary|card|note|report|certificate)", top):
        return "discharge"
    if re.search(r"finalbill|invoice|hospitalbill|in-?patientbill|billofsupply|ipbill|billsummary|detailedbill|bill(?:no|number|date)", t):
        return "bill"
    if "dischargesummary" in t:
        return "discharge"
    if re.search(r"healthinsurance|suminsured|healthcard|membercard|insurancecard", t):
        return "id"
    if re.search(r"haemoglobin|hemoglobin|diagnosticslab|creatinine|pathology|labreport|laboratoryreport|testreport|referencerange", t):
        return "lab"
    if TABLE_HEAD.search(text) and re.search(r"total", t):
        return "bill"
    if re.search(r"\bRx|mbbs|prescription|\bTab\b|\bCap\b|\bSyp\b", text, re.I):
        return "prescription"
    return "other"


# ---------- bill table ----------

TABLE_HEAD = re.compile(r"particulars|description|(?:charge|item|service)s?\s*(?:head|name|details)?\b.*\b(?:amount|amt|total|rs)", re.I)
PART_TOTAL = re.compile(r"sub\s*-?\s*total|gross", re.I)  # used as the total only when no final total is printed
CARRIED = re.compile(r"page\s*total|carried|brought|\bc/f|\bb/f", re.I)  # the bill goes on, on another page
END_TOTAL = re.compile(r"(?:grand|net|bill|final)?\s*(?:total|amount\s*payable|payable\s*amount|bill\s*amount)\b|net\s*(?:amount|payable|bill)", re.I)
LAST_TOTAL = re.compile(r"grand|net|final|(?:total\s*)?(?:bill\s*amount|amount\s*payable|payable)", re.I)  # can follow a first "Total"
OPERATION = re.compile(r"knee|hip\b|shoulder|elbow|joint|replacement|abdominal|laparoscopic|parenteral|\w(?:ectomy|plasty|otomy|scopy)\b", re.I)  # "Total knee replacement" is an item
PAID = re.compile(r"advance|deposit|paid|payment|received|receipt|balance|refund|\bdue\b|insurer|insurance|\btpa\b|patient|co-?pay", re.I)  # who paid what: after the bill itself
DISCOUNT = re.compile(r"\b(?:discount|concession|waiver|rebate)|^less\b", re.I)


def bill_table(rows: list[list[Item]], file: str, started=False) -> tuple[list[Line], Decimal | None, list | None, tuple | None]:
    """Return the lines, the printed total with its place, and (rate, days) when the room line shows them."""
    lines, part_total, end, room = [], None, None, None  # end: (number of lines, total, its place) at the last total so far
    for row in rows:
        text = " ".join(i.text for i in row)
        if not started:
            started = bool(TABLE_HEAD.search(text))
            continue
        amounts = [(i, read_amount(i.text)) for i in row]
        numbers = [(i, a) for i, a in amounts if a is not None]
        label = re.sub(r"^\d+\s*[.)]?\s+(?=\D)|^\d+[.)]\s*", "", " ".join(i.text for i, a in amounts if a is None)).strip(" :;-")
        value, box = (numbers[-1][1], numbers[-1][0].box) if numbers else (None, None)
        joined = re.fullmatch(rf"(.*[A-Za-z)].*?)[\s:]+(?:Rs\.?\s*)?((?:{NUMBER}))(?:/-)?", label) if value is None else None
        if joined and re.search(r"[,.]", joined[2]):  # "Room rent 30,000.00" in one box
            label, value, box = joined[1].strip(" :;-"), read_amount(joined[2]), row[-1].box
        if CARRIED.search(label):
            continue
        if PART_TOTAL.search(label) and value is not None:
            part_total = (value, box)
            continue
        if end and PAID.search(label):
            break
        if END_TOTAL.match(label.strip()) and not OPERATION.search(label):
            if end is None or value is not None and (end[1] is None or LAST_TOTAL.match(label.strip())):
                end = len(lines), value, box
            continue
        if value is None or not re.search(r"[A-Za-z]", label):
            continue
        if DISCOUNT.search(label):
            value = -abs(value)
        if re.search(r"room|icu|ward|bed", label, re.I) and len(numbers) >= 3:
            (first, a), (_, b) = numbers[-3:-1]
            in_table = first.x > min(i.x for i, x in amounts if x is None)  # not the row number before the name
            if a * b == value or in_table and max(a, b) >= 100 and 1 <= min(a, b) <= 90 and min(a, b) % 1 == 0:
                room = (max(a, b), int(min(a, b)))  # also when the product is wrong: the fraud check must see it
        lines.append(Line(with_spaces(label), value, file, box))
    if end:
        return lines[:end[0]], end[1], end[2], room
    return (lines, *(part_total or (None, None)), room)


def room_of(text: str) -> tuple[Decimal | None, int | None]:
    """'Single room @Rs 5,000/day x 6' gives (5000, 6)."""
    rate = re.search(r"(\d[\d,]*)(?:\.\d+)?\s*(?:/-)?\s*(?:/|per)\s*day", text, re.I)
    rest = text[rate.end():] if rate else text
    days = re.search(r"[xX*]\s*(\d{1,3})\b|(\d{1,3})\s*days", rest) or (re.search(r"(\d{1,3})\s*$", rest) if rate else None)
    return (Decimal(rate[1].replace(",", "")) if rate else None, int(next(g for g in days.groups() if g)) if days else None)


# ---------- the whole page ----------

HOSPITAL = re.compile(r"hospital|clinic|nursing\s*home|medical|health\s*care|healthcare|centre|center|institute", re.I)

DAY_CARE = re.compile(r"day\s*-?\s*care", re.I)
NOT_DAY_CARE = re.compile(r"\b(?:not|non|no)\b[\w\s-]{0,12}day\s*-?\s*care|day\s*-?\s*care\s*[:\-]?\s*no\b", re.I)


def read_page(file: str, words: list[dict]) -> PageRead:
    rows = rows_of([w | {"text": w.get("english", w["text"])} for w in words])
    texts = [" ".join(i.text for i in r) for r in rows]
    text = "\n".join(texts)
    kind = kind_of(text)
    f, boxes = fields_of(rows)

    hospital = None
    if kind in ("bill", "discharge", "prescription") and texts:
        named = [n for n, t in enumerate(texts[:5]) if HOSPITAL.search(t) and ":" not in t and not re.search(r"summary|\bbill\b", t, re.I)]
        n = named[0] if named else min(1 if kind == "prescription" else 0, len(texts) - 1)
        hospital, boxes["hospital"] = texts[n], rows[n][0].box

    age_text = f.get("age_sex") or f.get("age") or ""
    age = re.search(r"\d+", age_text)
    years = None if not age else 0 if re.match(r"\s*(?:months?|mths?|weeks?|wks?|days?)\b", age_text[age.end():], re.I) else int(age[0])
    sex = re.findall(r"\b(?:male|female|[MF])\b|(?<=\d)[MF]\b", f.get("age_sex") or f.get("sex") or "", re.I)
    for name in ("age", "sex"):
        if "age_sex" in boxes:
            boxes.setdefault(name, boxes["age_sex"])
    when = {"bill": "bill_date", "prescription": "date", "lab": "collected"}.get(kind, "")
    when = when if when in f else "date"
    if when in boxes:
        boxes["page_date"] = boxes[when]

    lines, total, room = [], None, None
    rate = days = None
    if kind == "bill":
        lines, total, total_box, room = bill_table(rows, file)
        if total_box:
            boxes["printed_total"] = total_box
        rate, days = room_of(f.get("room", ""))
        if room and not (rate and days):
            rate, days = room
    dates = {"admission": f.get("admission"), "discharge": f.get("discharge"), "page_date": f.get(when) if kind in ("bill", "prescription", "lab") else None}
    bad_dates = {name: value for name, value in dates.items() if date_parts(value) and not read_date(value)}
    page = Page(file=file, kind=kind, hospital=hospital, patient=f.get("patient"), age=years,
                sex=sex[-1][0].upper() if sex else None, date_of_birth=read_date(f.get("date_of_birth")), policy=f.get("policy"),
                **{name: read_date(value) for name, value in dates.items()}, bad_dates=bad_dates, procedure=f.get("procedure"),
                bill_no=f.get("bill_no"), room_rate=rate, room_days=days, lines=[(l.label, l.amount) for l in lines], printed_total=total)
    diagnosis = f.get("diagnosis")
    # The name of the hospital does not count ("Lotus Day Care Centre"), and "Day care: No" does not either.
    day_care = kind == "discharge" and any(DAY_CARE.search(t) and not NOT_DAY_CARE.search(t) for t in texts if t != hospital)
    return PageRead(page, re.sub(r"\s*\(.*", "", diagnosis).strip() if diagnosis else None,
                    read_code(f.get("icd")) or read_code(diagnosis), f.get("procedure", ""),
                    bool(re.search(r"\bicu|intensive|\bccu", f.get("room", ""), re.I)), lines, boxes, text, day_care)


def join_bills(reads: list[tuple[PageRead, list[dict]]]) -> list[PageRead]:
    """A long bill can run over two pages. The first page then has no final total. Put the lines together."""
    out, open_bill = [], None
    for read, words in reads:
        p = read.page
        same_file = open_bill and p.file.rsplit("_p", 1)[0] == open_bill.page.file.rsplit("_p", 1)[0]
        same_number = open_bill and p.bill_no and p.bill_no == open_bill.page.bill_no
        if open_bill and (same_number or same_file and p.kind in ("bill", "other") and not p.bill_no):
            lines, total, box = read.lines, p.printed_total, read.boxes.get("printed_total")
            if not lines:
                lines, total, box, _ = bill_table(rows_of(words), p.file, started=True)
            if lines or total is not None:
                open_bill.lines += lines
                open_bill.page = replace(open_bill.page, lines=[(l.label, l.amount) for l in open_bill.lines], printed_total=total)
                read.page = replace(p, kind="bill_continued", lines=[], printed_total=None)
                read.boxes["printed_total"] = box
                out.append(read)
                open_bill = None if total is not None else open_bill
                continue
        out.append(read)
        if p.kind == "bill" and p.lines:
            open_bill = read if p.printed_total is None else None
    return out
