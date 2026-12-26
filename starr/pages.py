"""Turn the text boxes that OCR found on a page into fields and bill lines. No AI in this file.

It looks for labels ("Date of admission") and not for positions, so a new hospital layout can work too.
A value that cannot be read becomes None. It is never guessed.
"""
import math
import re
from itertools import combinations
import statistics
import unicodedata
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal

from starr.diseases import read_code, split_joined
from starr.fraud import Page
from starr.rules import SETTINGS, is_item, line_group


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
    rooms: list = field(default_factory=list)  # (label, rate, days) of each room line that proves its rate


# ---------- rows ----------

def clean(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.replace("₹", "Rs ").replace("×", "x").replace("：", ":"))
    text = text.encode("ascii", "ignore").decode().strip()
    text = re.sub(r"(?<=[a-z])(?=[A-Z][a-z]+\s*:)", " ", text)  # "NaiduCollected:" is a name joined to the next label
    text = re.sub(r"(?<=[A-Za-z])0{1,2}(?=[a-z])", lambda m: "o" * len(m[0]), text)  # "R00m"
    text = re.sub(r"\bSTH[\dOoIl]{7}\b", lambda m: "STH" + re.sub("[Oo]", "0", re.sub("[Il]", "1", m[0][3:])), text)  # a policy number ends with 7 digits
    text = re.sub(r"^((?:age\W*)?\d)/$", r"\g<1>1", text, flags=re.I) if re.match("age", text, re.I) else text  # "Age 3/" is 31, written by hand
    text = re.sub(r"(?<=[-/.])(20\d\d|\d\d)(?=\d\d:\d\d)", r"\1 ", text)  # "14-JUL-2621:05" is 14 July 26 at 21:05
    return ones_by_hand(text)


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

ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7, "viii": 8, "ix": 9, "x": 10, "xi": 11, "xii": 12}
MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()


def ones_by_hand(text: str) -> str:
    """A 1 written by hand often looks like a slash: "/5/6/2026" is 15/6/2026. A date has two separators, so the other slashes are 1.
    When more than one real date is possible, the text stays as it is."""
    def repair(match):
        found, places = set(), [i for i, c in enumerate(match[0]) if c == "/"]
        for a, b in combinations(places, 2):
            whole = "".join("/" if i in (a, b) else "1" if c == "/" else c for i, c in enumerate(match[0]))
            if m := re.fullmatch(r"(\d{1,2})/(\d{1,2})/(20\d{2})", whole):
                try:
                    date(int(m[3]), int(m[2]), int(m[1]))
                    found.add(whole)
                except ValueError:
                    pass
        return found.pop() if len(found) == 1 else match[0]
    return re.sub(r"(?<![\d/])[\d/]*/[\d/]*(?![\d/])", lambda m: repair(m) if m[0].count("/") in (3, 4, 5) else m[0], text)


def date_parts(text) -> tuple[int, int, int] | None:
    """(year, month, day) as printed, also when that day does not exist. Indian order: 05/11/2026 is 5 November."""
    text = re.sub(r"(?<=\W)0(?=ct\b)|(?<=\Wn)0(?=v\b)", "o", str(text or "").lower())  # "21-0CT-26"
    # "13-VII-26" is July. The reader often sees V11 for VII
    text = re.sub(r"(?<=\d)(\s*[-/.]\s*)([ivxl1]{1,4})(\s*[-/.]\s*)(?=\d)", lambda m: f"{m[1]}{ROMAN.get(re.sub('[1l]', 'i', m[2]), m[2]) if re.search('[ivxl]', m[2]) else m[2]}{m[3]}", text)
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
    """A date that does not exist, such as 31 February, is None. So is a year that cannot be on a claim: 2621 is a misread 2026."""
    try:
        found = date(*(date_parts(text) or (0, 0, 0)))
    except ValueError:
        return None
    return found if 1900 <= found.year <= 2100 else None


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
    "bill_no": r"(?:final |tax )?(?:bill|invoice|receipt|inv|statement) (?:no|number|num|#)|bill(?= ?:)|inv(?= ?[.:])",
    "bill_date": r"(?:bill|invoice|receipt) (?:date|dt)|date of (?:bill|invoice)",
    "collected": r"(?:sample )?collect(?:ed|ion)(?: on| date)?|sample date|report(?:ed|ing)? (?:on|date)",
    "not_used": r"(?:(?:treating|attending|referring|consulting) )?(?:hospital|doctor|consultant|surgeon|physician|father|husband|guardian|nominee|"
                r"attendant|relative|company|insurer|tpa|ref) ?(?:'?s)? ?(?:name|no)?|(?:treating|attending|ref(?:erred)? by) ?(?:doctor)?|"
                r"ip no|ipd no|uhid|mrn?(?: no)?|reg(?:istration)? no|mobile|phone|contact|address|bed(?: no)?|gstin|claim no|valid (?:from|to|upto|till)|"
                r"doctor in charge|story|follow ?up|department|course in hospital|history|advice|payer|time",
    "patient": r"(?:name of (?:the )?)?(?:patient|member|insured|insured person|beneficiary)(?:'?s)?(?: name)?|name",
    "age_sex": r"age ?[/&,] ?(?:sex|gender)|(?:sex|gender) ?/ ?age",
    "age": r"age(?: in years)?",
    "sex": r"sex|gender",
    "policy": r"(?:insurance )?policy(?: (?:no|number|num|id|#))?",
    "admission": r"(?:date (?:and time )?of )?(?:admission|admitted)(?: (?:date|dt|on))?(?: ?(?:&|and) ?time)?|doa|d\.o\.a",
    "discharge": r"(?:date (?:and time )?of )?(?:discharge|discharged)(?: (?:date|dt|on))?(?: ?(?:&|and) ?time)?|dod|d\.o\.d",
    "room": r"(?:room|ward|bed)(?: ?/ ?ward)?(?: (?:type|category|class))?",
    "diagnosis": r"(?:final |primary |provisional |principal |clinical )?diagnosis(?: ?\(?icd(?:[- ]?10)?\)?)?|(?:nature of )?(?:illness|ailment)|dx|we found|impression",
    "procedure": r"(?:procedure|operation|surgery|treatment)(?:\(?s\)?)?(?: (?:done|performed|given))?|operative procedure|what was done|(?:operation|procedure|surgery) ?[/&] ?treatment|management|rx(?= ?:)",
    "icd": r"icd(?:[- ]?10)?(?: code)?",
    "plan": r"plan(?: name)?|product(?: name)?",
    "date_of_birth": r"dob|born|d\.o\.b|date of birth|birth date",
    "sum_insured": r"sum insured|sum assured|cover(?:age)? amount",
    "date": r"date|dt",
}


def flexible(pattern: str) -> str:
    return re.sub(r" (?!\?)", r"\\s*", pattern.replace(" ?", r"\s*"))


ANY = "|".join(f"(?P<{k}>{flexible(v)})" for k, v in LABELS.items())
WITH_COLON = re.compile(rf"(?<![A-Za-z])(?:{ANY})\s*\.?\s*[:;]", re.I)
WHOLE_BOX = re.compile(rf"(?:{ANY})\s*[.:;\-]*", re.I)
BOTH_LANGUAGES = re.compile(r"\W*(?:\w\W*)?[(/]\s*([A-Za-z][A-Za-z ]+)\)?\s*[:\-]*")  # "रोग (Diagnosis)": of the Hindi word the reader leaves one letter or none


LOOKS_RIGHT = {  # a value that cannot belong to its label is the next heading. The value then stands below: "Illness | What was done"
    "policy": re.compile(r"(?:\d\D?){5}"),
    "bill_no": re.compile(r".*\d"),
    "age_sex": re.compile(r"\D{0,8}\d{1,3}(?![\d,.]*\d)|\s*(?:male|female|[mf])\b", re.I),
    "age": re.compile(r"\D{0,8}\d{1,3}(?![\d,.]*\d)"),
    "patient": re.compile(r"[^\d:]*[A-Za-z]{2}"),
}


GLUED = {"diagnosis": re.compile(r"\s*(?:(?i:final|provisional|primary|clinical)\s*)?(?:Diagnosis|DIAGNOSIS)\s*(?=[A-Z])(.{4,})"),
         "procedure": re.compile(r"\s*(?i:operation|procedure|surgery)\s*/\s*(?i:treatment)\s*(?=[A-Z])(.{4,})"),
         "bill_no": re.compile(r"\s*(?:(?i:final|tax)\s+)?(?:Bill|BILL|Invoice)\s+([A-Z][A-Z0-9/-]*\d[A-Z0-9/-]*)")}


def looks_right(name: str, text: str) -> bool:
    if name in ("admission", "discharge", "bill_date", "date_of_birth"):
        return bool(date_parts(text))
    if name == "patient":
        text = re.split(r"[\d,/(]", text)[0]  # "Anita Menon 37 years / Female, sample of ..."
    if name == "patient" and (OPERATION.search(text) or len(text.split()) > 8 or re.search(r"\b(?:amount|rate|charges?|qty|particulars)\b", text, re.I)):  # the heading of a table beside it
        return False
    if name in ("patient", "diagnosis") and WHOLE_BOX.fullmatch(text) or name == "patient" and line_group(text):
        return False
    return name not in LOOKS_RIGHT or bool(LOOKS_RIGHT[name].match(text) if name != "policy" else LOOKS_RIGHT[name].search(text))


def fields_of(rows: list[list[Item]]) -> tuple[dict[str, str], dict[str, list]]:
    """Find every label and the value beside it, or below it when nothing is beside it."""
    values, boxes = {}, {}
    for n, row in enumerate(rows):
        found = []  # (item number, start in the item, end in the item, name)
        for i, item in enumerate(row):
            whole = WHOLE_BOX.fullmatch(item.text)
            both = None if whole else BOTH_LANGUAGES.fullmatch(item.text)
            other = both and WHOLE_BOX.fullmatch(both[1])
            if other:
                found.append((i, 0, len(item.text), other.lastgroup))
                continue
            matches = [whole] if whole else WITH_COLON.finditer(item.text)
            found += [(i, m.start(), m.end(), m.lastgroup) for m in matches]
        for k, (i, _, end, name) in enumerate(found):
            stop_item, stop_at = found[k + 1][:2] if k + 1 < len(found) else (len(row), 0)
            parts = []
            for j in range(i, min(stop_item + 1, len(row))):
                if j > i and parts and re.match(r"[A-Za-z][A-Za-z ./&']{1,25}:", row[j].text):
                    break  # the next field, also when we do not know its name
                text = row[j].text[end if j == i else 0: stop_at if j == stop_item else None].strip(" :;-")
                if text:
                    parts.append((text, row[j].box))
            if not parts and n + 1 < len(rows) and not any(WHOLE_BOX.fullmatch(x.text) or WITH_COLON.search(x.text) for x in rows[n + 1]):
                # The row below has only values. Take the one that is closer to this label than to the other labels.
                near = [x for x in rows[n + 1] if min(row, key=lambda label: abs(label.x - x.x)) is row[i] and abs(x.x - row[i].x) < 6 * row[i].height]
                parts = [(near[0].text, near[0].box)] if near else []
            if name != "not_used" and n + 1 < len(rows) and not (parts and looks_right(name, " ".join(t for t, _ in parts))):
                below = [x for x in rows[n + 1] if abs(x.x - row[i].x) < 3 * row[i].height and looks_right(name, x.text) and not WHOLE_BOX.fullmatch(x.text) and not WITH_COLON.search(x.text)]
                parts = [(below[0].text, below[0].box)] if parts and below else parts
            if not parts and name in ("diagnosis", "patient"):  # beside a column with other text: the value can stand two rows lower
                below = [x for r in rows[n + 1:n + 4] for x in r if abs(x.x - row[i].x) < 2 * row[i].height]
                if below and looks_right(name, below[0].text) and not WHOLE_BOX.fullmatch(below[0].text) and not WITH_COLON.search(below[0].text):
                    parts = [(below[0].text, below[0].box)]
            if parts and name not in values and name != "not_used":
                values[name], boxes[name] = " ".join(t for t, _ in parts), parts[0][1]
    return values, boxes


# ---------- page type ----------

def kind_of(text: str) -> str:
    t = re.sub(r"\s+", "", text.lower())  # OCR often drops spaces: "DISCHARGESUMMARY"
    top = "".join(re.sub(r"\s+", "", x) for x in text.lower().split("\n")[:8])
    if re.search(r"discharge(?:summary|card|note|report|certificate)|summary(?:at|on|of)(?:discharge|hospitalstay)|relievingsummary|going-?homesheet", top):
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
BROUGHT = re.compile(r"brought|\bb/f", re.I)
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
        label = re.sub(r"^[A-Z]{2,5}[-/]?\d{2,6}\s+(?=[A-Za-z])", "", label)  # the hospital's own item code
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


def room_in_form(rows, lines: list[Line]) -> tuple[Decimal, int] | None:
    """A form with "Room rate per day: 6,500" and "No. of days: 5" in their own places. The room line must prove them: 5 x 6,500 = 32,500.
    When only the days can be read, the rate is the room line divided by the days."""
    text = "\n".join("  ".join(i.text for i in row) for row in rows)
    rate = re.search(r"(?:room|bed|ward)\s*(?:rate|rent|charges?)\s*(?:per|/)\s*day\W*(?:rs\.?|inr)?\W*(\d[\d,]*)", text, re.I)
    days = re.search(r"(?:no\.?|number)\s*of\s*(?:room\s*)?days\W*(\d{1,2})(?![\d,])", text, re.I)
    room = [l.amount for l in lines if line_group(l.label) == "room"]
    if not days or not int(days[1]) or len(room) != 1:
        return None
    each = room[0] / int(days[1])
    said = Decimal(rate[1].replace(",", "")) if rate and rate[1].strip(",") else None
    return (each, int(days[1])) if each == said or each % 50 == 0 and (said is None or said < 100) else None


def room_of(text: str) -> tuple[Decimal | None, int | None]:
    """'Single room @Rs 5,000/day x 6' gives (5000, 6)."""
    rate = re.search(r"(\d[\d,]*)(?:\.\d+)?\s*(?:/-)?\s*(?:/|per)\s*day", text, re.I)
    rest = text[rate.end():] if rate else text
    days = re.search(r"[xX*]\s*(\d{1,3})\b|(\d{1,3})\s*days", rest) or (re.search(r"(\d{1,3})\s*$", rest) if rate else None)
    return (Decimal(rate[1].replace(",", "")) if rate else None, int(next(g for g in days.groups() if g)) if days else None)


ICU = re.compile(r"\bi\.?c\.?c?\.?u\b|intensive|\bccu\b", re.I)


def rooms_in_text(text: str, lines: list[Line]) -> list[tuple[str, Decimal, int]]:
    """'ICU @ Rs 12,500/day x 2 + Single room @ Rs 6,250/day x 4', for two room lines of the bill. Rate x days must be exactly the
    amount of its line, and ICU goes with ICU. Otherwise nothing is returned."""
    stated = [(p, *room_of(p)) for p in re.split(r"\s\+\s|;|\s(?:and|&)\s|(?<=\d),\s*(?=[A-Za-z])", text)]
    left, out = [l for l in lines if line_group(l.label) == "room"], []
    if len(stated) < 2 or len(stated) != len(left) or not all(rate and days for _, rate, days in stated):
        return []
    for name, rate, days in stated:
        fits = [l for l in left if l.amount == rate * days and bool(ICU.search(l.label)) == bool(ICU.search(name))]
        if not fits:
            return []
        out.append((fits[0].label, rate, days))
        left.remove(fits[0])
    return out


# ---------- the whole page ----------

HOSPITAL = re.compile(r"hospital|clinic|nursing\s*home|medical|health\s*care|healthcare|centre|center|institute", re.I)

DAY_CARE = re.compile(r"day\s*-?\s*care", re.I)
NOT_DAY_CARE = re.compile(r"\b(?:not|non|no)\b[\w\s-]{0,12}day\s*-?\s*care|day\s*-?\s*care\s*[:\-]?\s*no\b", re.I)


def read_page(file: str, words: list[dict]) -> PageRead:
    from starr import any_layout  # it uses this file too
    rows = rows_of([w | {"text": w.get("english", w["text"])} for w in words])
    texts = [" ".join(i.text for i in r) for r in rows]
    text = "\n".join(texts)
    kind = kind_of(text)
    table = any_layout.read_bill(rows, file)
    proved = bool(table) and (table.part or bool(table.total) and table.total == sum(l.amount for l in table.lines))
    if re.search(r"\bestimate\b|quotation|pro\s*-?\s*forma", "\n".join(texts[:8]), re.I):
        kind, table, proved = "other", None, False  # what the hospital expected is not a bill
    if table and (proved or CARRIED.search(text)) and sum(line_group(l.label) is not None for l in table.lines) >= 3:
        kind = "bill"  # its items add up to its total, whatever else the page mentions
    f, boxes = fields_of(rows)
    for name, label in GLUED.items():  # "DiagnosisCellulitis of left leg"
        for item in (i for r in rows for i in r if name not in f):
            if m := label.match(item.text):
                f[name], boxes[name] = m[1].strip(), item.box
                break
    if exact := re.match(r"STH\d{7}\b", f.get("policy") or ""):  # "STH2402183 Page 1 of 2"
        f["policy"] = exact[0]
    if "bill_no" in f:  # "SK/1983 PRINTED 24-OCT-26": the number ends before the next word
        f["bill_no"] = re.split(r"\s+(?=[A-Za-z]{3})", f["bill_no"])[0]

    # Fields without a label that we know: "Naveen Menon, 46 years", "Came in on 16 Oct 2026"
    seen, seen_dates = any_layout.person_of(rows), any_layout.dates_of(rows)
    if f.get("patient") and re.search(r"summary|\bbill\b|report|prescription|statement|\bcard\b|\buhid\b", f["patient"], re.I):  # the heading of the page stands beside the label
        del f["patient"]
    if f.get("patient") and re.search(r"[\d:(/,]|^for\b", f["patient"], re.I):  # the name and the next field in one text
        name = any_layout.plain_name(f["patient"])
        f["patient"] = name if any_layout.looks_like_name(name) else f["patient"]
    if re.fullmatch(r"(?:[A-Za-z]{1,2}|mrs|mirs|shri|smt)[.,]?", f.get("patient") or "", re.I):  # a title alone ("Mirs" is a badly read "Mrs") is not a name
        del f["patient"]
    for name in ("patient", "policy"):
        if name in seen and not (f.get(name) and looks_right(name, f[name])):
            f[name], boxes[name] = seen[name]
    if kind == "prescription" and len(seen_dates) == 2 and re.search(r"summary|certif|diagnosis|\badmitted\b|\bDX\b", text, re.I):
        kind = "discharge"
    for name, (value, box) in seen_dates.items():
        if not date_parts(f.get(name)):
            f[name], boxes[name] = value, box

    lines, total, room, rooms, sure = [], None, None, [], True
    if kind in ("bill", "other"):
        lines, total, total_box, room = bill_table(rows, file) if kind == "bill" else ([], None, None, None)
        sure = all(is_item(l.label) for l in lines)
        if lines and total and total == sum(l.amount for l in lines) and sum(line_group(l.label) == "room" for l in lines) < 2:
            if room is None and proved and len(table.rooms) == 1 and table.rooms[0][2] > 1:  # 1 x the amount can be the number of the row
                room = table.rooms[0][1:]
            table = None  # the usual reader has a bill that adds up
        kind = any_layout.kind_from_content(text, table, seen_dates) if kind == "other" else kind
        if table and kind == "bill":
            rooms = table.rooms if proved else []
            if proved or not lines or not total and (table.total or len(table.lines) >= len(lines)):
                lines, total, total_box, sure = table.lines, table.total, table.total_box, table.sure
                room = table.rooms[0][1:] if len(table.rooms) == 1 else room if proved else None
        if kind == "bill" and not rooms and (stated := rooms_in_text(f.get("room", ""), lines)):
            rooms = stated
        if total_box and kind == "bill":
            boxes["printed_total"] = total_box
        if kind != "bill":
            lines, total, room = [], None, None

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
        if name in seen:
            boxes.setdefault(name, seen[name][1])
    years = seen["age"][0] if years is None and "age" in seen else years
    sex = sex or [seen["sex"][0]] if "sex" in seen else sex
    when = {"bill": "bill_date", "prescription": "date", "lab": "collected"}.get(kind, "")
    when = when if when in f else "date"
    if when in boxes:
        boxes["page_date"] = boxes[when]

    rate = days = None
    if kind == "bill":
        rate, days = room_of(f.get("room", ""))
        if room and not (rate and days):
            rate, days = room
        if not (rate and days):
            rate, days = room_in_form(rows, lines) or (rate, days)
        if len({(r, bool(ICU.search(label))) for label, r, _ in rooms}) > 1:  # two kinds of room: each has its own rate and days
            rate, days = None, sum(d for _, _, d in rooms)
    dates = {"admission": f.get("admission"), "discharge": f.get("discharge"), "page_date": f.get(when) if kind in ("bill", "prescription", "lab") else None}
    if kind not in ("bill", "discharge"):  # "from" and "to" on a card or a lab report are not the stay
        dates = {k: v if k == "page_date" or k not in seen_dates or v != seen_dates[k][0] else None for k, v in dates.items()}
    bad_dates = {name: value for name, value in dates.items() if date_parts(value) and not read_date(value)}
    born = read_date(f.get("date_of_birth")) or seen.get("date_of_birth", (None,))[0]
    page = Page(file=file, kind=kind, hospital=hospital, patient=f.get("patient"), age=years,
                sex=sex[-1][0].upper() if sex else None, date_of_birth=born, policy=f.get("policy"),
                **{name: read_date(value) for name, value in dates.items()}, bad_dates=bad_dates, procedure=f.get("procedure"),
                bill_no=f.get("bill_no"), room_rate=rate, room_days=days, lines=[(l.label, l.amount) for l in lines], printed_total=total, sure_lines=sure)
    diagnosis = f.get("diagnosis")
    # The name of the hospital does not count ("Lotus Day Care Centre"), and "Day care: No" does not either.
    day_care = kind == "discharge" and any(DAY_CARE.search(t) and not NOT_DAY_CARE.search(t) for t in texts if t != hospital)
    icu = re.search(r"\bicu|intensive|\bccu", f.get("room", "") + (" " + rooms[0][0] if len(rooms) == 1 else ""), re.I)
    return PageRead(page, split_joined(re.sub(r"\s*\(.*", "", diagnosis.lstrip(" (")).strip(" )")) if diagnosis else None,
                    read_code(f.get("icd")) or read_code(diagnosis), f.get("procedure", ""), bool(icu), lines, boxes, text, day_care, rooms)


def join_bills(reads: list[tuple[PageRead, list[dict]]]) -> list[PageRead]:
    """A long bill can run over two pages. The first page then has no final total. Put the lines together."""
    out, open_bill = [], None
    reads = sorted(reads, key=lambda r: bool(BROUGHT.search(r[0].text) or r[0].page.kind == "bill" and re.search(r"page\s*2\s*(?:of|/)", r[0].text, re.I)))  # the second page of a bill can be the first file
    for read, words in reads:
        p = read.page
        same_file = open_bill and p.file.rsplit("_p", 1)[0] == open_bill.page.file.rsplit("_p", 1)[0]
        same_number = open_bill and (p.bill_no and p.bill_no == open_bill.page.bill_no or BROUGHT.search(read.text) and CARRIED.search(open_bill.text))
        if open_bill and (same_number or same_file and p.kind in ("bill", "other") and not p.bill_no):
            lines, total, box = read.lines, p.printed_total, read.boxes.get("printed_total")
            if not lines:
                lines, total, box, _ = bill_table(rows_of(words), p.file, started=True)
            if lines or total is not None:
                open_bill.lines += lines
                open_bill.page = replace(open_bill.page, lines=[(l.label, l.amount) for l in open_bill.lines], printed_total=total, sure_lines=all(is_item(l.label) for l in open_bill.lines))
                read.page = replace(p, kind="bill_continued", lines=[], printed_total=None)
                read.boxes["printed_total"] = box
                out.append(read)
                open_bill = None if total is not None else open_bill
                continue
        out.append(read)
        if p.kind == "bill" and p.lines:
            open_bill = read if p.printed_total is None else None
    for part in out:  # a pharmacy bill that is already one line of the main bill, "Medicines: separate bill 8,765"
        for main in out:
            if part is not main and part.page.kind == main.page.kind == "bill" and part.page.printed_total and len(main.lines) > 1 \
                    and main.page.printed_total == sum(l.amount for l in main.lines) and part.page.printed_total in [l.amount for l in main.lines]:
                part.page = replace(part.page, kind="bill_part", lines=[], printed_total=None)
                part.lines = []
    return out
