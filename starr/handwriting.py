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
import unicodedata
from pathlib import Path

from starr.local_model import LocalModel, ModelError
from starr.pages import rows_of

SURE = 0.85
HINDI = json.loads((Path(__file__).parent / "settings" / "hindi.json").read_text(encoding="utf-8"))
ASK_INDIC = "Transcribe the text in this image. Write any mathematical expressions in LaTeX, using $...$ for inline math and $$...$$ for display equations."  # the prompt of its authors


# ---------- Hindi words to the words our page reader knows ----------

def same_form(text: str) -> str:
    """One spelling for letters that can be written in two ways, and Indian digits to 0-9."""
    text = unicodedata.normalize("NFD", text).replace("ँ", "ं").replace("़", "").replace("\u200c", "").replace("\u200d", "").replace("।", ".")
    return "".join(str(unicodedata.digit(c)) if "०" <= c <= "९" else c for c in text)


TABLES = {name: sorted(((same_form(k), v) for k, v in HINDI[name].items()), key=lambda x: -len(x[0])) for name in ("labels", "headings", "items", "words", "diseases")}
CONSONANTS = dict(zip("कखगघङचछजझञटठडढणतथदधनपफबभमयरलवशषसह", "k kh g gh n ch chh j jh n t th d dh n t th d dh n p ph b bh m y r l v sh sh s h".split()))
VOWELS = dict(zip("अआइईउऊऋएऐओऔऑ", "a a i i u u ri e ai o au o".split()))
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
        return text
    if known := exactly(text, "headings") or exactly(text, "items"):
        return known
    text, label = same_form(text), ""
    for k, v in TABLES["labels"]:
        if m := re.match(rf"\s*{re.escape(k)}\s*\.?\s*[:\-;]\s*", text):
            label, text = f"{v}: ", text[m.end():]
            break
    if label.startswith("Diagnosis"):
        text = next((v for k, v in TABLES["diseases"] if k in text), text)
    for k, v in TABLES["words"]:
        text = re.sub(rf"(?<![\u0900-\u097f]){re.escape(k)}(?![\u0900-\u097f])\.?", v, text)
    return label + in_latin(text)


# ---------- text to words with a place on the page ----------

def cells_of(text: str) -> list[list[str]]:
    """The rows of a model's answer. Tables can come as HTML, with | or with wide spaces."""
    text = re.sub(r"</t[dh]>\s*<t[dh][^>]*>", " | ", text, flags=re.I)
    text = re.sub(r"</tr>|<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]{1,80}>|\$+|^#+\s*|\*\*", "", text, flags=re.M)
    rows = []
    for line in text.splitlines():
        if re.fullmatch(r"[\s|:\-]*", line):
            continue
        cells = [c.strip() for c in re.split(r"\s*\|\s*|\t+|\s{3,}", line.strip().strip("|")) if c.strip()]
        if len(cells) == 1 and (m := re.fullmatch(r"([^\d:]*[^\d\s:/.\-])[\s:.\-]+((?:Rs\.?|रु\.?|₹)?\s*[\d०-९][\d०-९,]*(?:\.\d+)?(?:/-)?)", cells[0])) and not any(
                same_form(cells[0]).lstrip().startswith(k) and re.match(rf"\s*{re.escape(k)}\s*\.?\s*[:\-;]", same_form(cells[0])) for k, _ in TABLES["labels"]):
            cells = [m[1], m[2]]  # "नर्सिंग शुल्क 3200" is an item and its amount
        rows.append(cells)
    return rows


def with_places(text: str, seen: list[dict]) -> list[dict]:
    """Give every row of the text the place of the row that the usual reader saw there."""
    rows, places, out = cells_of(text), rows_of(seen, clean=str), []
    if not places:
        return []
    for n, cells in enumerate(rows):
        row = places[min(len(places) - 1, n if len(rows) == len(places) else round(n * (len(places) - 1) / max(1, len(rows) - 1)))]
        for k, cell in enumerate(cells):
            if len(cells) == len(row):
                box = row[k].box
            else:  # one box for the row, cut into parts from left to right
                (ax, ay), (bx, by), (cx, cy), (dx, dy) = row[0].box[0], row[-1].box[1], row[-1].box[2], row[0].box[3]
                at = lambda p, q, part: p + (q - p) * part
                a, b = k / len(cells), (k + 0.98) / len(cells)
                box = [[at(ax, bx, a), at(ay, by, a)], [at(ax, bx, b), at(ay, by, b)], [at(dx, cx, b), at(dy, cy, b)], [at(dx, cx, a), at(dy, cy, a)]]
            out.append({"text": cell, "score": SURE, "box": box} | ({"english": to_english(cell)} if HAS_HINDI.search(cell) else {}))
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


class Handwriting:
    def __init__(self, hindi: LocalModel | None = None, latin: LocalModel | None = None):
        setting = lambda name: os.environ.get(name, "")
        self.hindi = hindi or LocalModel(setting("STARR_HINDI_MODEL"), setting("STARR_HINDI_EYES") or "missing", context=4096)
        self.latin = latin or LocalModel(setting("STARR_HANDWRITING_MODEL"), setting("STARR_HANDWRITING_EYES") or "missing", context=4096)

    def stop(self):
        for model in (self.hindi, self.latin):
            model.stop()

    def ask(self, model: LocalModel, question: str, image: Path) -> str:
        picture = f"data:image/png;base64,{base64.b64encode(Path(image).read_bytes()).decode()}"
        return model.chat([{"role": "user", "content": [{"type": "image_url", "image_url": {"url": picture}}, {"type": "text", "text": question}]}], 1500)

    def read(self, image: Path, seen: list[dict]) -> tuple[list[dict], str]:
        """Returns the words and 'hindi', 'handwriting' or '' (no better reading)."""
        try:
            if self.hindi.ready:
                text = self.ask(self.hindi, ASK_INDIC, image)
                if len(re.findall(r"[\u0900-\u097f]", text)) >= 0.2 * len(re.findall(r"\w", text)) > 0:
                    return with_places(text, seen), "hindi"
            return self.read_latin(image, seen)
        except ModelError:
            return seen, ""

    def read_latin(self, image: Path, seen: list[dict]) -> tuple[list[dict], str]:
        if not self.latin.ready:
            return seen, ""
        words = with_places(self.ask(self.latin, "OCR:", image), seen)
        return (words, "handwriting") if words else (seen, "")
