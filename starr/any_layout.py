"""A second way to read a page, for hospital designs that nobody showed us. No AI in this file.

The usual reader (pages.py) looks for a table with a known heading. When that gives no bill that adds up, this one looks
at the shape: which amounts stand below each other, and which text belongs to each amount. It tries whole columns, never
a choice of single lines, and it prefers the column that adds up to the printed total. So the bill proves its own reading.
"""
import re
from dataclasses import dataclass, replace
from decimal import Decimal
from itertools import combinations

from starr import pages
from starr.rules import is_item, line_group


@dataclass
class Cell:
    text: str
    x: float
    right: float
    height: float
    box: list
    kind: str                      # 'amount', 'count' (3 x 4,500), 'date' or 'text'
    amount: Decimal | None = None


@dataclass
class Bill:
    lines: list                    # pages.Line
    total: Decimal | None
    total_box: list | None
    rooms: list                    # (label, rate, days) of every room line where the numbers prove it
    sure: bool                     # every line was understood, so a wrong sum is on the paper and not in our reading
    part: bool = False             # one page of a longer bill, and its items add up to the total of this page


# ---------- cells ----------

# Words that stand beside a number of days or pieces. A text with only these words is not the name of an item.
COUNT_WORDS = set("x a an at per each of for rs inr day days night nights no nos num number unit units pc pcs piece pieces visit visits hr hrs hour hours time times "
                  "qty rate lump sum ls as annexure list encl nil na only session sessions test tests trip trips month months".split())
MONEY_AT_END = re.compile(rf"(.*?[A-Za-z)].*?)[\s.:\-=]*?(?:\b(?:rs|inr)\b\.?\s*(?P<a>{pages.NUMBER})|\s(?P<b>\d{{1,3}}(?:,\d{{2,3}})+(?:\.\d\d)?|\d+\.\d\d|{pages.NUMBER}(?=\s*/-)))\s*(?:/-)?\s*(?:only)?[\s.]*", re.I)
SMALL = re.compile(r"\d\d")


REWRITTEN = re.compile(rf"({pages.NUMBER})\s+({pages.NUMBER})\s*(?:/-)?\s*[A-Za-z.]{{0,5}}")  # "3980 2980 VKR": struck out, written again and signed


EQUATION = re.compile(rf"(.*[A-Za-z]{{2}}.*?)\s*=\s*(?:rs\.?\s*)?({pages.NUMBER})\s*(?:/-)?", re.I)
NUMBER_WORDS = set("one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty thirty forty fourty "
                   "fifty sixty seventy eighty ninety hundred thousand lakh lakhs lac crore and rupees only".split())


def number_in_words(text: str) -> Decimal | None:
    """'Rupees Five Thousand Four Hundred Ten Only' is 5410, also when the reader lost the spaces."""
    letters = re.sub(r"[^a-z]", "", text.lower())
    said = re.findall("|".join(sorted(VALUES, key=len, reverse=True)), letters)
    if len(said) < 3 or len("".join(said)) < 0.9 * len(re.sub("rupees|only|and|rs", "", letters)):
        return None
    whole = part = 0
    for word in said:
        value = VALUES[word]
        if value == 100:
            part = (part or 1) * 100
        elif value > 100:
            whole, part = whole + (part or 1) * value, 0
        else:
            part += value
    return Decimal(whole + part)


VALUES = dict(zip("one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split(), range(1, 20))) | dict(
    zip("twenty thirty forty fifty sixty seventy eighty ninety".split(), range(20, 100, 10))) | {"hundred": 100, "thousand": 1000, "lakh": 100000, "lac": 100000, "crore": 10000000}


def in_words(text: str) -> bool:
    """'Twenty Six Thousand Nine Hundred' is an amount in words, not the name of an item."""
    said = re.findall(r"[a-z]+", text.lower())
    return len(said) >= 2 and not re.search(r"\d", text) and all(w in NUMBER_WORDS for w in said)


def is_count(text: str) -> bool:
    return bool(re.search(r"[A-Za-z@*]", text)) and all(w in COUNT_WORDS for w in re.findall(r"[a-z]+", text.lower()))


def cells_of(row) -> list[Cell]:
    out = []
    for i in row:
        text = re.sub(r"^[\s.|_]+|[\s.|_]+$", "", i.text)
        text = re.sub(r"(?<=\d/-)\s*[1Il|]$", "", text)  # "2400/-1": the line of the table looks like a 1
        if not text or in_words(text):
            continue
        digits = re.sub(r"(?<![a-z])[oO](?=[\d,])|(?<=[\d,])[oO]", "0", re.sub(r"[Il](?=[\d,])|(?<=[\d,])[Il]", "1", text))
        digits = re.sub(r"(?<=\d)[1l]?-$", "", digits) if re.search(r"\d{2}[1l]?-$", digits) else digits  # "12,0001-" is 12,000/-
        amount = pages.read_amount(digits)
        if amount is None and (again := REWRITTEN.fullmatch(text)):
            amount = pages.read_amount(again[2])
        if amount is not None:
            out.append(Cell(text, i.x, i.right, i.height, i.box, "amount", amount))
        elif pages.date_parts(text):
            out.append(Cell(text, i.x, i.right, i.height, i.box, "date"))
        elif m := EQUATION.fullmatch(text):  # "Room 4 days x 1800 = 7200/-"
            cut = i.x + (i.right - i.x) * len(m[1]) / len(text)
            out.append(Cell(m[1], i.x, cut, i.height, i.box, "text"))
            out.append(Cell(m[2], cut, i.right, i.height, i.box, "amount", pages.read_amount(m[2])))
        elif is_count(text):
            out.append(Cell(text, i.x, i.right, i.height, i.box, "count"))
        elif (m := MONEY_AT_END.fullmatch(re.sub(r"(?<=\d)[1l]-$", "/-", text))) and not re.search(r"(?:@|\bat|\bx|\bper day)\s*$", m[1], re.I):  # "Bill amount: Rs. 1,49,240/-" in one box
            cut = i.x + (i.right - i.x) * len(m[1]) / len(text)
            out.append(Cell(m[1], i.x, cut, i.height, i.box, "text"))
            out.append(Cell(m["a"] or m["b"], cut, i.right, i.height, i.box, "amount", pages.read_amount(m["a"] or m["b"])))
        else:
            out.append(Cell(text, i.x, i.right, i.height, i.box, "text"))
    return out


def words(row: list[Cell]) -> str:
    return " ".join(c.text for c in row if c.kind == "text")


def with_paise(rows: list[list[Cell]]) -> list[list[Cell]]:
    """Rupees and paise in two columns: '15,000 | 00' is one amount."""
    ends = [r for r in rows if len([c for c in r if c.amount is not None]) >= 2]
    small = lambda r: r[-1].amount is not None and r[-2].amount is not None and SMALL.fullmatch(r[-1].text) and r[-2].amount >= 100
    if len(ends) < 3 or sum(bool(small(r)) for r in ends) < 0.7 * len(ends):
        return rows
    return [r[:-2] + [Cell(r[-2].text, r[-2].x, r[-2].right, r[-2].height, r[-2].box, "amount", r[-2].amount + r[-1].amount / 100)] if r in ends and small(r) else r for r in rows]


def with_next_line(rows: list[list[Cell]]) -> list[list[Cell]]:
    """An amount that stands alone, a little below its item, belongs to that item."""
    out: list[list[Cell]] = []
    for row in rows:
        before = out[-1] if out else []
        alone = [c for c in row if c.kind != "count"]
        if (len(alone) == 1 and alone[0].kind == "amount" and any(c.kind == "text" for c in before) and not any(c.kind == "date" or c.kind == "amount" and not serial(c, before) and c.right > alone[0].x for c in before)
                and alone[0].x > min(c.x for c in before if c.kind == "text") + 2 * alone[0].height):
            out[-1] = sorted(before + row, key=lambda c: c.x)
        elif (len(alone) == 2 and all(c.kind == "amount" for c in alone) and any(c.kind == "text" for c in before) and not any(c.kind == "date" for c in before)
                and all(c.right <= alone[0].x for c in before) and not TOTAL.search(words(before))):  # the rate and the amount both stand a little lower
            out[-1] = sorted(before + row, key=lambda c: c.x)
        else:
            out.append(row)
    return out


def serial(cell: Cell, row: list[Cell]) -> bool:
    """The number of the row, before the name of the item."""
    after = [c for c in row if c.x > cell.x]
    return cell.amount is not None and cell.amount < 100 and cell.amount % 1 == 0 and len(cell.text) <= 3 and bool(after) and after[0].kind == "text"


# ---------- columns ----------

def columns(rows: list[list[Cell]]) -> list[list[tuple[int, Cell]]]:
    """Amounts that stand below each other, from left to right."""
    groups: list[list[tuple[int, Cell]]] = []
    for n, row in enumerate(rows):
        for c in row:
            if c.amount is None or serial(c, row) and c is row[0]:
                continue
            near = [g for g in groups if g[-1][0] != n and any(min(c.right, o.right) - max(c.x, o.x) > 0.4 * min(c.right - c.x, o.right - o.x) for _, o in g[-3:])]
            if near:
                best = max(near, key=lambda g: min(c.right, g[-1][1].right) - max(c.x, g[-1][1].x))
                best.append((n, c))
            else:
                groups.append([(n, c)])
    groups = [g for g in groups if len(g) < 3 or [c.amount for _, c in g] != list(range(int(g[0][1].amount), int(g[0][1].amount) + len(g)))]  # 1, 2, 3 are the numbers of the rows
    return sorted(groups, key=lambda g: sorted(c.x for _, c in g)[len(g) // 2])


def name_of(texts: list[Cell], nearest_last=True) -> str:
    """The name of the item among the texts beside an amount. A name that the rules know comes first."""
    texts = [t for t in texts if re.search(r"[A-Za-z]{2}", t.text)]
    if not texts:
        return ""
    known = [t for t in texts if line_group(tidy(t.text))]
    return tidy((known or texts)[-1 if nearest_last else 0].text)


def tidy(text: str) -> str:
    text = re.sub(r"\([^)]*\d[^)]*\)?", " ", text)                    # "(2 nights, 6000 each)"
    text = re.sub(r"^\W*(?:\d{1,2}\s*[.)]?\s*)?[A-Z]{2,5}[-/]?\d{2,6}\s+(?=[A-Za-z])|\s*(?:\d+\s*(?:days?|nos?)?\s*)?(?:[x@]|\bat\b)\s*\d[\d,.]*$", "", text)  # an item code, "4 @ 500"
    text = re.sub(r"^\W*\d{1,2}\s*[.)\]:]?\s*(?=[A-Za-z])|\W*\.{2,}.*$", "", text)  # "7. " and the dots before the amount
    text = re.sub(r",?\s*\d+\s*(?:days?|nights?|visits?|nos?)?\s*(?:@|\bat\b)?\s*$", "", text)  # "Ward bed, 5 days at"
    return pages.with_spaces(re.sub(r"\s+", " ", text).strip(" :;-.,*"))


SECTION = re.compile(r"^\W*total\s*\(?[a-h1-9]\)?\W*$", re.I)  # "Total A", before "Total A + B"
SKIP = re.compile(r"sub\s*-?\s*total|page\s*total|carried|brought|\bc/f|\bb/f|total\s*(?:of\s*)?(?:section|part|page)", re.I)
TOTAL = re.compile(r"\btotal\b|(?:grand|net|invoice|bill|in)total|(?:amount|sum)\s*(?:payable|due)|payable\s*amount|net\s*(?:payable|amount|bill)|(?:bill|invoice|final|full)\s*(?:amount|value)|\bto\s*pay\b|gross\s*(?:bill|amount)?\b", re.I)


def total_rows(rows, sections=False) -> list[tuple[int, Cell]]:
    out = []
    for n, row in enumerate(rows):
        for c in row:
            before = [t for t in row if t.x < c.x]
            if c.amount is None or before and before[-1].amount is not None:
                continue  # only the text just before this amount can name it
            text = next((t.text for t in reversed(before) if t.kind == "text"), "") or words(row)
            if sum(t.amount is not None for t in row) == 1 and not line_group(tidy(text)):
                text = words(row)  # "GRAND TOTAL Rs. | CASH COUNTER | 71,550"
            last = c  # "TOTAL | 57,650.00 | 0.00 | 57,650.00": the last amount before the next text
            for t in row[row.index(c) + 1:]:
                if t.kind == "text":
                    break
                last = t if t.amount else last
            if TOTAL.search(text) and not SKIP.search(text) and (sections or not SECTION.search(text)) and not pages.OPERATION.search(text) and not re.search(r"in\s*words", text, re.I):
                out.append((n, last))
    return out if out or sections else total_rows(rows, True)


CORRECTED = re.compile(r"correct|revised|amended", re.I)


def the_total(billed: Decimal, rows, totals: list[tuple[int, Cell]]) -> tuple[Decimal | None, list | None]:
    """The printed total of the items. A later, smaller amount to pay is allowed only when the rows between explain it: advance, discount."""
    for k, (n, cell) in enumerate(totals):
        if cell.amount != billed:
            continue
        at, explained = n, True
        value = cell.amount
        for m, later in totals[k + 1:]:
            between = [max(abs(c.amount) for c in r if c.amount is not None) for r in rows[at + 1:m] if any(c.amount is not None for c in r) and (pages.PAID.search(words(r)) or pages.DISCOUNT.search(words(r)))]
            explained = explained and (later.amount == cell.amount or later.amount == value - sum(between, Decimal(0)))
            at, value = m, later.amount
        if explained:
            return cell.amount, cell.box
    after = [r for r in rows[totals[0][0]:]] if totals else []  # a wrong total that was struck out and corrected by hand
    if any(CORRECTED.search(words(r)) for r in after):
        for c in (c for r in after for c in r if c.amount == billed):
            return c.amount, c.box
    unexplained = [c for _, c in totals]
    return (unexplained[0].amount, unexplained[0].box) if len(unexplained) == 1 else (unexplained[-1].amount, unexplained[-1].box) if unexplained else (None, None)


HEAD_WORDS = re.compile(r"\b(?:amount|amt|rs|rupees|rate|qty|quantity|particulars|description|head|service|item|items|towards|days|units?|value|charges|ps|paise|total)\b", re.I)


def starts(rows, first_total: int) -> list[int]:
    """Where the items can begin: after the heading, at the first item that the rules know, or at the top."""
    head = [n for n, r in enumerate(rows[:first_total]) if not any(c.amount is not None for c in r) and len(HEAD_WORDS.findall(" ".join(c.text for c in r))) >= 2]
    known = [n for n, r in enumerate(rows[:first_total]) if any(c.amount is not None for c in r) and any(line_group(tidy(c.text)) for c in r if c.kind == "text")]
    top = [n for n in head if not known or n < known[0]]
    return list(dict.fromkeys(([top[-1] + 1] if top else []) + known[:1] + [0]))


def read_columns(rows, start, end, chosen, file) -> tuple[list, bool]:
    """The lines when these columns hold the amounts. False when an amount of the column has no name."""
    lines, complete = [], True
    cells = {}
    for k, column in enumerate(chosen):
        for n, c in column:
            if start <= n < end:
                cells.setdefault(n, {})[k] = c
    # The names stand left of the amounts, or right of them when most rows have nothing on the left.
    left = sum(any(t.kind == "text" and t.x < min(c.x for c in row.values()) for t in rows[n]) for n, row in cells.items())
    on_left = left >= len(cells) / 2
    edges = [max(c.right for _, c in column) for column in chosen]
    for k in range(len(chosen)):
        for n, row in sorted(cells.items()):
            if k not in row:
                continue
            c = row[k]
            if on_left:
                texts = [t for t in rows[n] if t.kind == "text" and t.x < c.x and (not any(j in row for j in range(k)) or t.x > edges[k - 1] - 2 * t.height)]
            else:
                texts = [t for t in rows[n] if t.kind == "text" and t.x > c.x]
            if any(SKIP.search(t.text) or SECTION.search(t.text) for t in (texts[-1:] if on_left else texts[:1])):
                continue
            label = name_of(texts, on_left)
            if line_group(label) is None and (label or not any(t.kind == "text" for t in rows[n])):  # "Professional fee for angioplasty" stands one or two lines above "Dr. X, 06-May ... 85,000"
                for above in (rows[m] for m in range(n - 1, max(n - 3, start - 1), -1)):
                    if any(t.kind != "text" for t in above):
                        break
                    if line_group(name_of(above)):
                        label = name_of(above)
                        break
            if not label:
                complete = False
                continue
            value = -abs(c.amount) if pages.DISCOUNT.search(label) else c.amount
            if len(lines) >= 2 and line_group(label) is None and value == sum((l.amount for _, l in lines), Decimal(0)):
                continue  # "(A) This hospital bill 25,230" is the sum of the lines above it
            lines.append((n, pages.Line(label, value, file, c.box)))
    return lines, complete


def without_amount(rows, start, end) -> bool:
    """A numbered item with no amount beside it: blank on the paper, or an amount that we did not see. Then a wrong sum proves nothing."""
    return any(re.match(r"\W*\d{1,2}\s*[.)]", c.text) and line_group(tidy(c.text)) for r in rows[start:end] if not any(c.amount is not None for c in r) for c in r if c.kind == "text")


def same_code(column) -> bool:
    """A column with the same number in most rows is a tax code (999312), not money."""
    values = [c.amount for _, c in column]
    return len(values) >= 3 and max(values.count(v) for v in values) > 0.6 * len(values)


def rooms_of(rows, lines) -> list[tuple[str, Decimal, int]]:
    """Rate and days of each room line, only when rate x days is exactly its amount."""
    out = []
    for n, line in lines:
        if line_group(line.label) != "room":
            continue
        near = " ".join(c.text for r in rows[n:n + 2] for c in r if r is rows[n] or c.kind == "count")
        numbers = [Decimal(x.replace(",", "")) for x in re.findall(r"\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?", near)]
        proof = [(rate, int(days)) for rate in numbers for days in numbers if rate >= 100 and 1 <= days <= 90 and days % 1 == 0 and rate * days == line.amount]
        a_day = re.search(r"(\d[\d,]*)\s*(?:/-)?\s*(?:/\s*day|per\b|a\s+day)", near, re.I)  # "(rate 25,000 per day)" on a bill with one line for each day
        if not proof and a_day and (rate := Decimal(a_day[1].replace(",", ""))) >= 100 and line.amount % rate == 0 and 1 <= line.amount / rate <= 90:
            proof = [(rate, int(line.amount / rate))]
        if proof:
            out.append((line.label, *min(proof, key=lambda p: p[1] == 1)))  # 5 x 4,000 says more than 1 x 20,000
    return out


def digit_boxes(rows: list[list[Cell]]) -> list[list[Cell]]:
    """A form with one box for each digit: 1 | 0 | 5 | 0 | 0 is 10,500."""
    def last_digits(row):
        run = []
        for c in reversed(row):
            if not re.fullmatch(r"\d{1,2}", c.text):
                break
            run.insert(0, c)
        return run
    runs = [last_digits(r) for r in rows]
    if sum(len(run) >= 3 for run in runs) < 3:
        return rows
    return [r[:-len(run)] + [replace(run[0], text="".join(c.text for c in run), right=run[-1].right, kind="amount", amount=Decimal("".join(c.text for c in run)))] if len(run) >= 3 else r
            for r, run in zip(rows, runs)]


ALL = re.compile(r"all\s*together|altogether|\bin\s*all\b", re.I)


def read_tiles(rows: list[list[Cell]], file: str) -> Bill | None:
    """The names stand in one row and their amounts in the row below. Used only when the items add up to the total."""
    lines, rooms, total = [], [], None
    for n, (names, below) in enumerate(zip(rows, rows[1:])):
        if len(below) < 2 or any(c.kind != "text" for c in names) or any(c.kind != "amount" for c in below) or len(names) != len(below):
            continue
        for name, c in zip(names, below):
            if TOTAL.search(name.text) or ALL.search(name.text):
                total = c
                continue
            lines.append(pages.Line(tidy(name.text), c.amount, file, c.box))
            if line_group(lines[-1].label) == "room":
                near = name.text + " " + " ".join(t.text for t in (rows[n + 2] if n + 2 < len(rows) else []))
                numbers = [Decimal(x.replace(",", "")) for x in re.findall(r"\d[\d,]*", near) if x.strip(",")]
                rooms += [(lines[-1].label, rate, int(days)) for rate in numbers for days in numbers if rate >= 100 and 1 <= days <= 90 and rate * days == c.amount][:1]
    if total and len(lines) >= 3 and sum((l.amount for l in lines), Decimal(0)) == total.amount:
        return Bill(lines, total.amount, total.box, rooms, True)
    return None


def total_without_name(rows) -> list[tuple[int, Cell]]:
    """The word "total" could not be read, but one amount is exactly the sum of all amounts above it in its column.
    "Carried forward" is also such a sum, but there the bill goes on, on another page."""
    for column in columns(rows):
        above = Decimal(0)
        for i, (n, c) in enumerate(column):
            if i >= 3 and c.amount == above and not any(line_group(t.text) or SKIP.search(t.text) for t in rows[n] if t.kind == "text"):
                return [(n, c)]
            above += c.amount
    return []


def page_sums(rows) -> tuple[set, Decimal]:
    """A bill over two pages: the amounts at "Page total" or "Carried forward", and the amount that was brought forward."""
    ends, brought = set(), Decimal(0)
    for row in rows:
        amounts = [c.amount for c in row if c.amount]
        if amounts and pages.BROUGHT.search(words(row)):
            brought = amounts[-1]
        elif amounts and pages.CARRIED.search(words(row)):
            ends.add(amounts[-1])
    return ends, brought


def read_bill(rows, file: str) -> Bill | None:
    letter = rows
    said = [(value, i.box) for r in rows for i in r if (value := number_in_words(i.text))]
    rows = digit_boxes([cells_of(r) for r in rows])
    if tiles := read_tiles(rows, file):
        return tiles
    rows = with_next_line(with_paise(rows))
    totals = total_rows(rows) or total_without_name(rows)
    end = totals[0][0] if totals else len(rows)
    page_ends, brought = page_sums(rows)
    best, best_rank = None, None
    for start in starts(rows, end):
        found = [c for c in ([(n, x) for n, x in column if start <= n < end] for column in columns(rows)) if c and not same_code(c)]
        choices = [[c] for c in found if len(c) >= 2] + [list(p) for p in combinations(found, 2) if min(map(len, p)) >= 2 or min(map(len, p)) == 1 and max(map(len, p)) >= 3]
        for chosen in choices:
            lines, complete = read_columns(rows, start, end, chosen, file)
            if len(lines) < 2 or len({(n, l.label) for n, l in lines}) < len(lines):  # one name cannot have two amounts
                continue
            billed = sum((l.amount for _, l in lines), Decimal(0))
            total, box = the_total(billed, rows, totals)
            if total is None:  # the total in figures could not be read, but it is also there in words
                total, box = next(((value, place) for value, place in said if value == billed), (None, None))
            known = sum(is_item(l.label) for _, l in lines)
            adds_up = complete and total and billed == total  # a column of zeros proves nothing
            if adds_up and known >= len(lines) / 2:
                return Bill([l for _, l in lines], total, box, rooms_of(rows, lines), True)
            if complete and known >= len(lines) / 2 and len(lines) >= 3 and (billed in page_ends or brought and billed + brought in page_ends | {total}):
                return Bill([l for _, l in lines], total, box, rooms_of(rows, lines), True, part=True)
            nearness = -abs(1 - float(billed / total)) if total else 0
            rank = (known, nearness)
            if best is None or rank > best_rank:
                best, best_rank = Bill([l for _, l in lines], total, box, rooms_of(rows, lines), complete and known == len(lines) and not without_amount(rows, start, end)), rank
    return read_letter(letter, file) or best


IN_SENTENCE = re.compile(rf"\brs\.?\s*({pages.NUMBER})(?![\d,]*\d)\s*(?:/?-)?(?!\s*(?:/-)?\s*(?:per|each|a)\b)", re.I)


def read_letter(rows, file: str) -> Bill | None:
    """A bill without a table: 'nursing Rs. 1,350/-; medicines Rs. 8,725/-. The whole bill comes to Rs. 29,880'. Used only when it adds up."""
    text, places, lines, rooms, start = "", [], [], [], 0
    for row in rows:
        for item in row:
            places.append((len(text), item.box))
            text += item.text + " "
    for m in IN_SENTENCE.finditer(text):
        name, value = re.split(r"[:;]|\.\s", re.sub(r"\brs\.\s*", "Rs ", text[start:m.start()], flags=re.I))[-1], pages.read_amount(m[1])
        box, start = [box for at, box in places if at <= m.start()][-1], m.end()
        if TOTAL.search(name) or re.search(r"whole|\bcomes?\s*to\b|in\s*all|altogether", name, re.I):
            if len(lines) >= 3 and value == sum((l.amount for l in lines), Decimal(0)):
                return Bill(lines, value, box, rooms, True)
            return None
        name = re.sub(r"^\W*(?:and\b)?\s*(?:(?:one|two|three|four|five|six|seven|eight|nine|ten)\b)?\s*", "", name)
        numbers = [Decimal(x.replace(",", "")) for x in re.findall(r"\d[\d,]*", name)]
        lines.append(pages.Line(re.sub(r"\s*\b(?:for|at)\s+(?:rs\s*)?\d.*$", "", name, flags=re.I).strip(" ,.-"), value, file, box))
        if line_group(lines[-1].label) == "room":
            rooms += [(lines[-1].label, rate, int(days)) for rate in numbers for days in numbers if rate >= 100 and 1 <= days <= 90 and rate * days == value][:1]
    return None


# ---------- dates, person and numbers without a known label ----------

CAME = r"admi\w*|adm\.?|doa|came\s*in(?:\s*on)?|check(?:ed)?[\s-]*in|arriv\w*|entered|in(?:\s*on)?|from|joined"
LEFT = r"disch\w*|dis\.?|dod|went\s*home(?:\s*on)?|check(?:ed)?[\s-]*out|depart\w*|left(?:\s*on)?|out(?:\s*on)?|to|relieved|home|sent\s*home|going\s*home|till|upto"
WHO = r"(?:(?:rogi|marij)(?:\s*ka\s*nam)?|guest\s*patient|patient|received\s*from|who\s*stayed\s*with\s*us|bill(?:ed)?\s*to|prepared\s*for|dear|insured|member|name)"
BY_SENTENCE = ((("admission"), re.compile(r"\badmitted\b[^\d;]{0,70}$", re.I)), ("discharge", re.compile(r"\b(?:discharged|went\s*home|sent\s*home|relieved)\b[^\d;]{0,40}$", re.I)))
AFTER_IT = re.compile(r"\s*,?\s*ko\b.{0,60}?\b(admitted|discharged)\b", re.I)
DATE_TEXT = re.compile(rf"\d{{1,2}}\s*(?:st|nd|rd|th)?\s*[-/. ]?\s*(?:{'|'.join(pages.MONTHS)})[a-z]*[\s\-/.,']*\d{{2,4}}|(?:{'|'.join(pages.MONTHS)})[a-z]*\.?\s*\d{{1,2}}(?:st|nd|rd|th)?[\s,]+\d{{4}}|\d{{1,4}}\s*[-/.]\s*(?:\d{{1,2}}|[ivxl1]+)\s*[-/.]\s*\d{{2,4}}", re.I)
FROM_TO = re.compile(rf"\s*from\s*({DATE_TEXT.pattern})\s*to\b", re.I)  # Hindi word order: "date from date to"
AGE = re.compile(r"\b(?:aged?|age\s*/?\s*sex)\s*[:.]?\s*(\d{1,3})\b|\b(\d{1,3})\s*(?:years?|yrs?|y)\b|(?<![\d,./-])(\d{1,3})\s*[/,(]?\s*(?=(?:male|female|(?-i:[MF]))\b)", re.I)
SEX = re.compile(r"\b(male|female)\b|(?<=\d)\s*(?:years?|yrs?|y)?[\s,/(]*\b([mf])\b", re.I)
POLICY = re.compile(r"STH[\dOIl]{7}(?![\dA-Za-z]*\d)")  # the form of a Starr policy number
TITLE = re.compile(r"^(?:(?:for|pt\.?)\s+)?(?:name(?=\s*[A-Z]))?\s*(?:(?:mr|mrs|mirs|ms|miss|master|smt|sri|shri|kum|dr|baby)\b[.,/\s]*)*", re.I)


def which_date(before: str) -> str | None:
    """'admission' or 'discharge', from the words just before a date."""
    before = before.strip(" :.-,(")
    found = re.search(rf"(?:.*\b)?(?:(?P<came>{CAME})|(?P<left>{LEFT}))(?:\s*(?:date|time|dt|on|of|with|us|&|and|/))*[\s:.]*$", before, re.I)
    return None if not found else "admission" if found["came"] else "discharge"


def dates_of(rows) -> dict[str, tuple[str, list]]:
    """The words before a date say what it is. When nothing stands before it, the words above it do."""
    out: dict[str, tuple[str, list]] = {}
    for n, row in enumerate(rows):
        for k, item in enumerate(row):
            for m in DATE_TEXT.finditer(item.text):
                before = item.text[:m.start()]
                before = re.sub(r"\b(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?,?\s*$", "", before, flags=re.I)
                if not re.search(r"[A-Za-z]", before) and k:
                    before = row[k - 1].text
                name = which_date(before)
                if name is None and not re.search(r"[A-Za-z]", item.text[:m.start()]) and n:
                    above = [a for a in rows[n - 1] if abs(a.x - item.x) < 3 * item.height]
                    name = which_date(above[0].text) if above else None
                if name:
                    out.setdefault(name, (m[0], item.box))
    # A letter: "was admitted under Dr. X on 30/05/2026 and discharged on 01/06/2026", also over two lines
    text, places = "", []
    for row in rows:
        for item in row:
            places.append((len(text), item.box))
            text += item.text + " "
    for m in DATE_TEXT.finditer(text):
        for name, said in BY_SENTENCE:
            if name not in out and said.search(text[:m.start()]):
                out[name] = (m[0], [box for at, box in places if at <= m.start()][-1])
        if (last := FROM_TO.match(text[m.end():])) and re.search(r"\badmitted\b", text[m.end():m.end() + 90]):  # "8 फरवरी से 11 फरवरी तक ... भर्ती रहे"
            box = [box for at, box in places if at <= m.start()][-1]
            out |= {"admission": (m[0], box), "discharge": (last[1], box)}
        if after := AFTER_IT.match(text[m.end():]):  # in Hindi the verb comes after the date: "12 सितम्बर 2026 को भर्ती"
            out.setdefault("admission" if after[1].lower() == "admitted" else "discharge", (m[0], [box for at, box in places if at <= m.start()][-1]))
    return out


def plain_name(text: str) -> str:
    """'Sri/Smt. Mohan Pillai Age 31 Policy' gives 'Mohan Pillai'."""
    text = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text.strip(" :,-"))  # "ShriNaveenIyer"
    text = TITLE.sub("", text)
    text = re.split(r"\s*(?:[,(/|]|\d|\b(?:aged?|sex|policy|uhid|ip|i\.\s*p\.?|regd?|bill|male|female|yrs?|years?|admitted|kramank|putr|patni|[swd]/o|hospital no)\b|\s-\s)", text, maxsplit=1, flags=re.I)[0]
    return text.strip(" :,.-")


def looks_like_name(text: str) -> bool:
    return bool(re.fullmatch(r"(?:[A-Z][A-Za-z.']*\s*){1,5}", text)) and len(text) > 3 and not pages.HOSPITAL.search(text) and not re.search(r"\b(?:bill|final|summary|details?|copy|invoice|card|age|sex|address|normal|report|id|no|uhid|episode|since|from|cover|health|policy|ka|nam)\b", text, re.I)


def person_of(rows) -> dict:
    out: dict = {}
    for n, row in enumerate(rows):
        for k, item in enumerate(row):
            text = item.text
            if "patient" not in out:
                said = re.match(rf"\s*{WHO}\b(?:'?s)?\s*(?:name)?\s*[:.\-]?\s*(.*)", text, re.I)
                if said:
                    below = next((b.text for b in rows[n + 1] if abs(b.x - item.x) < 3 * item.height), "") if n + 1 < len(rows) else ""
                    beside = row[k + 1].text if k + 1 < len(row) else ""
                    after = said[1] or (beside if pages.looks_right("patient", beside) else below)
                    if looks_like_name(name := plain_name(after)):
                        out["patient"] = (name, item.box)
            if "patient" not in out and AGE.search(text) and not re.search(r"\bdr\b", text, re.I):  # "Naveen Menon, 46 years, Male"
                if looks_like_name(name := plain_name(text)) and " " in name:
                    out["patient"] = (name, item.box)
            if "age" not in out and (m := AGE.search(text)) and 0 < int(next(g for g in m.groups() if g)) < 111 and (SEX.search(text) or re.search(r"age|y(?:ea)?rs?", text, re.I)):
                out["age"] = (int(next(g for g in m.groups() if g)), item.box)
                if s := SEX.search(text):
                    out["sex"] = ((s[1] or s[2])[0].upper(), item.box)
            if "policy" not in out and (m := POLICY.search(text.replace(" ", ""))):
                out["policy"] = ("STH" + re.sub(r"[Il]", "1", m[0][3:].replace("O", "0")), item.box)
            if "date_of_birth" not in out and (m := re.search(r"\bborn\b(?:\s*on)?\s*", text, re.I)) and pages.read_date(text[m.end():]):
                out["date_of_birth"] = (pages.read_date(text[m.end():]), item.box)
    return out


def kind_from_content(text: str, bill: Bill | None, dates: dict) -> str:
    """The kind of a page that does not say what it is."""
    if re.search(r"\bcover\b|insured since|member slip|e-?card", text, re.I) and re.search(r"health", text, re.I) and not (bill and len(bill.lines) >= 3):
        return "id"
    if bill and (bill.total is not None or pages.CARRIED.search(text)) and sum(line_group(l.label) is not None for l in bill.lines) >= 3:
        return "bill"
    if len(re.findall(r"mg\s*/\s*dl|g\s*/\s*dl|/\s*ul\b|/cumm|mmol|iu/l|u/l|\bnormal\b|reference|specimen|sample", text, re.I)) >= 2:
        return "lab"
    if dates and re.search(r"diagnosis|summary|condition|treatment|procedure|complaint", text, re.I):
        return "discharge"
    if len(re.findall(r"\b(?:tab|cap|inj|syp|syrup)\b|\b[01]\s*-\s*[01]\s*-\s*[01]\b|\bx\s*\d+\s*days?\b|\b\d+\s*mg\b|^(?:tab|cap|inj|syp)", text, re.I | re.M)) >= 2:
        return "prescription"
    return "other"

