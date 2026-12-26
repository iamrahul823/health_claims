"""A second pair of eyes for pages that the usual reader cannot read: Hindi, and difficult handwriting.

The usual reader (PaddleOCR) is sure of at least 0.95 on a readable page and gets about 0.55 to 0.75 on a Hindi page.
Below SURE we ask IndicOCR. When the page is not Hindi we ask PaddleOCR-VL. Both give only text, so the places on the
page come from the usual reader, which finds the rows also when it cannot read them.
"""
import base64
import json
import os
import re
import statistics
import time
import unicodedata
from pathlib import Path

from PIL import Image

from starr.local_model import LocalModel, ModelError
from starr.pages import rows_of

SURE = 0.85
DOUBT = 0.87  # one box, on a page that is sure as a whole
CLEAR = 0.93  # one box, on a page that is not sure
SHEET = 12  # so many boxes are read in one question
QUESTIONS, SECONDS = 10, 90  # at most for one page, so that one difficult page cannot hold up the claim
HINDI = json.loads((Path(__file__).parent / "settings" / "hindi.json").read_text(encoding="utf-8"))
ASK_INDIC = "Transcribe the text in this image. Write any mathematical expressions in LaTeX, using $...$ for inline math and $$...$$ for display equations."  # the prompt of its authors


# ---------- Hindi words to the words our page reader knows ----------

def same_form(text: str) -> str:
    """One spelling for letters that can be written in two ways, and Indian digits to 0-9."""
    text = unicodedata.normalize("NFD", text).replace("ँ", "ं").replace("़", "").replace("\u200c", "").replace("\u200d", "").replace("।", ".").replace("–", "-").replace("—", "-")
    return "".join(str(unicodedata.digit(c)) if "०" <= c <= "९" else c for c in text)


TABLES = {name: sorted(((same_form(k), v) for k, v in HINDI[name].items()), key=lambda x: -len(x[0])) for name in ("labels", "headings", "items", "words", "diseases")}
CONSONANTS = dict(zip("कखगघङचछजझञटठडढणतथदधनपफबभमयरलवशषसह", "k kh g gh n ch chh j jh n t th d dh n t th d dh n p ph b bh m y r l v sh sh s h".split()))
VOWELS = dict(zip("अआइईउऊऋएऐओऔऑ", "a a i i u u ri e ai o au o".split()))
HEADING_PATTERNS = [(re.compile(same_form(k)), v) for k, v in HINDI["heading_patterns"].items()]
# These labels often stand before their value without a colon: "नाम गीता चौहान", "भर्ती 8/12/26". What the value must look like:
NO_COLON = {"Patient name": r"[^\d]+$", "Name": r"[^\d]+$", "Age": r"\d", "Policy No": r"STH|\d", "Bill No": r"\S*\d", "Bill Date": r"\d", "Date of admission": r"\d", "Admitted": r"\d",
            "Date of discharge": r"\d", "Discharged": r"\d", "Date of birth": r"\d", "Diagnosis": r"\S"}
SIGNS = dict(zip("ािीुूृेैोौॉ", "a i i u u ri e ai o au o".split()))
HAS_HINDI = re.compile(r"[\u0904-\u0939]")


def in_latin(text: str) -> str:
    """'ललिता भट्ट' becomes 'Lalita Bhatt'. Good enough to compare a name, not a translation."""
    def word(match):
        letters, out = match[0], ""
        for i, c in enumerate(letters):
            after = letters[i + 1] if i + 1 < len(letters) else ""
            if c in CONSONANTS:
                out += CONSONANTS[c]
                ending = i > 0 and not after  # the last "a" is written but not spoken
                middle = i > 0 and after in CONSONANTS and letters[i + 2:i + 3] in SIGNS and letters[i - 1] != "्"
                if after not in SIGNS and after != "्" and not ending and not middle:
                    out += "a"
            elif c in "ंः":
                out += "n" if c == "ं" else "h"
            else:
                out += VOWELS.get(c) or SIGNS.get(c) or ""
        return out.capitalize()
    return re.sub(r"[\u0900-\u0963\u0970-\u097f]+", word, same_form(text))


def exactly(text: str, table: str) -> str | None:
    plain = re.sub(r"[\s:.\-]+", " ", same_form(text)).strip()
    return next((v for k, v in TABLES[table] if k == plain), None)


def to_english(text: str) -> str:
    """Translate the labels, headings and items that we know. Names are written in Latin letters."""
    if not HAS_HINDI.search(text):
        return same_form(text) if re.search("[०-९]", text) else text
    text = re.sub(r"^\s*[\d०-९]{1,2}\s*[.)]\s*(?=[\u0904-\u0939])", "", text)  # "२. रोगी का नाम" is number 2 of a form
    if two := re.fullmatch(r"\s*([A-Za-z][A-Za-z .&'()-]*?)\s*/\s*([^\dA-Za-z]+)", text) or re.fullmatch(r"\s*([^\dA-Za-z]+?)\s*/\s*([A-Za-z][A-Za-z .&'()-]*)", text):
        return next(part for part in two.groups() if re.match("[A-Za-z]", part))  # "Diagnosis / रोग का नाम" says it twice
    if known := exactly(text, "headings") or exactly(text, "items") or exactly(text, "labels"):
        return known
    text, label = same_form(text), ""
    if (twice := re.match(r"\s*([\u0904-\u094d ]+?)\s*\([^()\d]{2,25}\)+\s*(?=[:\-]|$)", text)) and exactly(twice[1], "labels"):
        text = f"{twice[1]}: " + text[twice.end():].lstrip(" :-")  # "रोग का नाम (निदान): ..."
        if text.endswith(": "):
            return exactly(twice[1], "labels")
    if any(v == "Total" and re.fullmatch(rf"\s*{re.escape(k)}(?![\u0900-\u097f])\D*", text) for k, v in TABLES["items"]):
        return "Total"  # "सकल योग (रुपये)", "कुल रकम पचासी हज़ार पचास रु."
    if len(text.split()) <= 5 and not re.search(r"[\d:]", text):
        if heading := next((v for k, v in HEADING_PATTERNS if k.search(text)), ""):
            return heading
    for k, v in TABLES["labels"]:
        if m := re.match(rf"\s*{re.escape(k)}\s*\.?\s*[:\-;]\s*", text):
            label, text = f"{v}: ", text[m.end():]
            break
        if v in NO_COLON and k != same_form("रोग") and (m := re.match(rf"\s*{re.escape(k)}\s+(?={NO_COLON[v]})", text)):
            label, text = f"{v}: ", text[m.end():]
            break
    if disease := next((v for k, v in TABLES["diseases"] if k in text), "") if label.startswith(("Diagnosis", "Procedure")) or len(text.split()) <= 14 and not re.search(r"\d,\d|₹", text) else "":
        return label + disease if label.startswith("Diagnosis") else f"{label}{disease} ({in_latin(text)})"
    for k, v in TABLES["words"]:
        text = re.sub(rf"(?<![\u0900-\u097f]){re.escape(k)}(?![\u0900-\u097f])\.?", v, text)
    return label + in_latin(text)


# ---------- text to words with a place on the page ----------

def cells_of(text: str) -> list[list[str]]:
    """The rows of a model's answer. Tables can come as HTML, with | or with wide spaces."""
    text = re.sub(r"</t[dh]>\s*<t[dh][^>]*>", " | ", text, flags=re.I)
    text = re.sub(r"</tr>|<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"\s*(?:\.\s?){5,}", " | ", text)  # dots that lead from an item to its amount
    text = re.sub(r"<[^>]{1,80}>|\$+|^#+\s*|\*\*", "", text, flags=re.M)
    text = text.replace("\\times", "×")
    rows = []
    for line in text.splitlines():
        if re.fullmatch(r"[\s|:\-]*", line):
            continue
        cells = [c.strip() for c in re.split(r"\s*\|\s*|\t+|\s{3,}", line.strip().strip("|")) if c.strip()]
        if len(cells) == 1 and (m := re.fullmatch(r"([^\d:]*[^\d\s:/.\-])[\s:.\-]+((?:Rs\.?|रु\.?|₹)?\s*[\d०-९][\d०-९,]*(?:\.\d+)?(?:/-)?)", cells[0])) and not any(
                same_form(cells[0]).lstrip().startswith(k) and re.match(rf"\s*{re.escape(k)}\s*\.?\s*[:\-;]", same_form(cells[0])) for k, _ in TABLES["labels"]):
            cells = [m[1], m[2]]  # "नर्सिंग शुल्क 3200" is an item and its amount
        elif len(cells) == 1 and (m := re.fullmatch(r"([\d०-९]{1,3}(?:,[\d०-९]{2,3})+(?:/-)?)\s+([\u0904-\u0939][^\d०-९]*)", cells[0])):
            cells = [m[1], m[2]]  # "८,००० परामर्श": the amount stands first
        rows.append(cells)
    return rows


def part_of(box, k: int, n: int) -> list:
    """The part number k of a box that is cut into n parts from left to right."""
    (ax, ay), (bx, by), (cx, cy), (dx, dy) = box
    at = lambda p, q, part: p + (q - p) * part
    a, b = k / n, (k + 0.98) / n
    return [[at(ax, bx, a), at(ay, by, a)], [at(ax, bx, b), at(ay, by, b)], [at(dx, cx, b), at(dy, cy, b)], [at(dx, cx, a), at(dy, cy, a)]]


def with_places(text: str, seen: list[dict]) -> list[dict]:
    """Give every row of the text the place of the row that the usual reader saw there."""
    rows, places, out = cells_of(text), rows_of(seen, clean=str), []
    if not places:
        return []
    left, right = min(row[0].box[0][0] for row in places), max(row[-1].box[1][0] for row in places)
    for n, cells in enumerate(rows):
        row = places[min(len(places) - 1, n if len(rows) == len(places) else round(n * (len(places) - 1) / max(1, len(rows) - 1)))]
        for k, cell in enumerate(cells):
            if len(cells) == len(row):
                box = row[k].box
            else:  # the usual reader missed a part of this row: spread its cells over the page, so that the last amounts stand below each other
                a, b, c, d = row[0].box[0], row[-1].box[1], row[-1].box[2], row[0].box[3]
                box = part_of([[left, a[1]], [right, b[1]], [right, c[1]], [left, d[1]]] if len(cells) > 1 else [a, b, c, d], k, len(cells))
            out.append({"text": cell, "score": SURE, "box": box} | ({"english": to_english(cell)} if re.search("[\u0900-\u097f]", cell) else {}))
    if len(rows) != len(places):  # rows must keep their order, also when two of them got the same place
        out = apart(out, rows, places)
    return out


def apart(words, rows, places):
    """The model found another number of rows than the usual reader: spread its rows evenly over the page."""
    top, bottom = min(i.box[0][1] for r in places for i in r), max(i.box[2][1] for r in places for i in r)
    step, n = (bottom - top) / max(1, len(rows)), 0
    for k, cells in enumerate(rows):
        for _ in cells:
            xs = [p[0] for p in words[n]["box"]]
            y, z = top + k * step, top + (k + 0.8) * step
            words[n]["box"] = [[min(xs), y], [max(xs), y], [max(xs), z], [min(xs), z]]
            n += 1
    return words


# ---------- the readers ----------

def unsure(words: list[dict]) -> bool:
    return len(words) >= 2 and statistics.mean(w["score"] for w in words) < SURE


def share_of_hindi(text: str) -> float:
    return len(re.findall(r"[\u0900-\u097f]", text)) / max(1, len(re.findall(r"[\w\u0900-\u097f]", text)))


def says_again(text: str) -> bool:
    """On a dark photo the model sometimes writes the same lines again and again. That is no reading."""
    lines = [line for line in text.splitlines() if line.strip()]
    return len(lines) >= 12 and len(set(lines)) < len(lines) / 3


def is_number(word: dict) -> bool:
    """An amount or a date that was read well enough. Hindi digits look like letters to the usual reader, so they are not here."""
    return bool(re.fullmatch(r"[\d\s.,:/x×₹R()-]*", word["text"])) and word["score"] >= 0.8 and not too_wide(word)


def too_wide(word: dict) -> bool:
    """A box much wider than its few letters: "2." was read, and Hindi text stands behind it."""
    (ax, ay), (bx, by), _, (dx, dy) = word["box"]
    wide, high = ((bx - ax) ** 2 + (by - ay) ** 2) ** 0.5, ((dx - ax) ** 2 + (dy - ay) ** 2) ** 0.5
    return len(word["text"].strip()) <= 6 and wide > high * (1.5 + len(word["text"].strip()))


LOST = re.compile(r"^\s*[:/|]|\s{2,}\S|[:/.]\s*[:/]|\(\s*\)")  # ":  /: 58" was "नाम: प्रमोद  उम्र: 58": the reader leaves out letters that it does not know


def doubtful_here(word: dict) -> bool:
    """On a page that is not sure: read this box again?"""
    strange = re.search(r"[^\x00-\u024f\u2000-\u22ff]", word["text"])  # Chinese letters are misread Hindi
    return word["score"] < CLEAR and not is_number(word) or too_wide(word) or bool(strange or LOST.search(word["text"]))


def same_numbers(usual: str, line: str) -> bool:
    """The usual reader reads long numbers well, also in a Hindi line. They must be in the line that we give to this box.
    The first digit can be a misread rupee sign: "7800" for "₹800"."""
    if re.search("[०-९]", line):
        return True  # the usual reader cannot read Hindi digits
    digits = lambda text: re.sub(r"\D", "", same_form(text))
    return all(number in digits(line) or number[1:] in digits(line) for number in re.findall(r"\d{4,}", usual))


class Handwriting:
    def __init__(self, hindi: LocalModel | None = None, latin: LocalModel | None = None):
        setting = lambda name: os.environ.get(name, "")
        self.hindi = hindi or LocalModel(setting("STARR_HINDI_MODEL"), setting("STARR_HINDI_EYES") or "missing", context=4096)
        self.latin = latin or LocalModel(setting("STARR_HANDWRITING_MODEL"), setting("STARR_HANDWRITING_EYES") or "missing", context=4096)

    def stop(self):
        for model in (self.hindi, self.latin):
            model.stop()

    def ask(self, model: LocalModel, question: str, image: Path, most: int = 1500) -> str:
        picture = f"data:image/png;base64,{base64.b64encode(Path(image).read_bytes()).decode()}"
        return model.chat([{"role": "user", "content": [{"type": "image_url", "image_url": {"url": picture}}, {"type": "text", "text": question}]}], most, stop=[", " * 8, "0" * 12])  # on some pages the model writes commas or zeros without end

    def read(self, image: Path, seen: list[dict]) -> tuple[list[dict], str]:
        """Returns the words and 'hindi', 'handwriting' or '' (no better reading)."""
        try:
            if self.hindi.ready:
                boxes = [w for w in seen if doubtful_here(w)]
                words, hindi, found = self.read_boxes(image, seen, boxes)
                if found < 0.5 and self.heard >= 5 * min(len(boxes), SHEET):  # much Hindi (not only a stamp), but it does not fit the boxes: read the page as a whole
                    text = self.ask(self.hindi, ASK_INDIC, image)
                    if not says_again(text):
                        words, hindi, found = with_places(text, seen), share_of_hindi(text), 1
                if words and hindi >= 0.2 and found >= 0.5:
                    return words, "hindi"
            return self.read_latin(image, seen)
        except ModelError:
            return seen, ""

    def read_parts(self, image: Path, seen: list[dict]) -> list[dict]:
        """An English form with some words in Hindi handwriting: the page as a whole looks sure, so only its doubtful boxes are read again."""
        doubtful = [w for w in seen if w["score"] < DOUBT and not is_number(w)][:SHEET]
        if len(doubtful) < 2 or not self.hindi.ready:
            return seen
        try:
            return self.read_boxes(image, seen, doubtful)[0]
        except ModelError:
            return seen

    def read_boxes(self, image: Path, seen: list[dict], boxes: list[dict]) -> tuple[list[dict], float, float]:
        """Read some boxes of the page again with the Hindi reader. The place of every box stays as it was, so rows and columns stay right.
        Returns all words, which part of the new letters is Hindi, and which part of the boxes was read. When two sheets have no
        Hindi, the rest is not asked."""
        self.left, self.heard, self.until = QUESTIONS, 0, time.monotonic() + SECONDS
        with Image.open(image, formats=["PNG"]) as picture:
            picture = picture.convert("RGB")
            lines, asked = self.read_sheets(image, picture, boxes)
            found, hindi = len(lines) / max(1, asked), share_of_hindi(str(list(lines.values())))
            if re.search("[०-९]", str(list(lines.values()))):
                # The page has Hindi digits. The usual reader is sure of them and wrong: ४,३२० looks like 8,320. So its numbers are read again too.
                self.left, self.until = self.left + QUESTIONS // 2, self.until + SECONDS // 2
                numbers = [w for w in seen if re.search(r"\d", w["text"]) and not any(w is box for box in boxes)]
                lines |= self.read_sheets(image, picture, numbers)[0]
        words = []
        for w in seen:
            cells = lines.get(id(w), [])
            if not re.search("[\u0900-\u097f]", " ".join(cells)):  # no Hindi in it: the usual reader is better
                words.append(w)
                continue
            for k, cell in enumerate(cells):  # an item and its amount in one box become two words
                words.append(w | {"text": cell, "box": part_of(w["box"], k, len(cells))} | ({"english": to_english(cell)} if re.search("[\u0900-\u097f]", cell) else {}))
        return words, hindi, found

    def read_sheets(self, image: Path, picture, boxes: list[dict]) -> tuple[dict[int, list[str]], int]:
        """The new text of the boxes, and how many boxes were asked."""
        lines, asked = {}, 0
        for n in range(0, len(boxes), SHEET):
            part = boxes[n:n + SHEET]
            lines |= self.read_sheet(image, picture, part)
            asked += len(part)
            if n and not re.search("[\u0900-\u097f]", str(list(lines.values()))):  # two sheets without Hindi
                break
            if len(part) > SHEET // 2 and len(lines) < asked / 2 and self.heard >= 5 * asked:  # Hindi, but it does not fit the boxes: the whole page is better
                break
        return lines, asked

    def read_sheet(self, image: Path, picture, boxes: list[dict]) -> dict[int, list[str]]:
        """Cut the boxes out, put them below each other in one small picture and ask once. One line must come back for each box.
        When the number of lines is different, we cannot know which line belongs to which box, so each half is asked again."""
        if not self.left or time.monotonic() > self.until:
            return {}
        self.left -= 1
        cuts = []
        for w in boxes:
            xs, ys = [p[0] for p in w["box"]], [p[1] for p in w["box"]]
            room = 0.25 * (max(ys) - min(ys))
            cut = picture.crop((int(max(0, min(xs) - room)), int(max(0, min(ys) - room)), int(max(xs) + room), int(max(ys) + room)))
            cuts.append(cut.resize((max(1, int(cut.width * 48 / max(1, cut.height))), 48)))
        sheet = Image.new("RGB", (max(c.width for c in cuts) + 40, 80 * len(cuts) + 20), "white")
        for n, cut in enumerate(cuts):
            sheet.paste(cut, (20, 20 + 80 * n))
        path = image.with_name(image.stem + ".parts.png")
        sheet.save(path)
        try:
            most = sum(20 + cut.width // 12 for cut in cuts)  # about three times the length of the text that fits there
            text = self.ask(self.hindi, ASK_INDIC, path, most)
        finally:
            path.unlink()
        lines = cells_of(text)
        self.heard += len(re.findall(r"[\u0900-\u097f]", text))
        if len(boxes) == 1:
            return {id(boxes[0]): sum(lines, [])} if len(lines) in (1, 2) else {}
        if len(lines) == len(boxes) and all(same_numbers(w["text"], " ".join(line)) for w, line in zip(boxes, lines)):
            return {id(w): line for w, line in zip(boxes, lines)}
        if not share_of_hindi(text):  # nothing to win on this sheet
            return {}
        half = len(boxes) // 2
        return self.read_sheet(image, picture, boxes[:half]) | self.read_sheet(image, picture, boxes[half:])

    def read_latin(self, image: Path, seen: list[dict]) -> tuple[list[dict], str]:
        if not self.latin.ready:
            return seen, ""
        words = with_places(self.ask(self.latin, "OCR:", image), seen)
        return (words, "handwriting") if words else (seen, "")
