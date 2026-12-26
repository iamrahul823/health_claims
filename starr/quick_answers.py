"""Answers the usual questions about one claim at once, in English and Hindi. No AI in this file.

It answers only when it understands every word of the question. One word that it does not know, or two subjects in one
question, and the question goes to the AI model. So a wrong guess is not possible for 'which items were NOT cut?'.
Every value comes from the result of the claim, and every answer names the lines it came from.
"""
import re
import unicodedata
from datetime import date
from decimal import Decimal

from starr.letters import TEXT, day, rupees


def plain(text: str) -> str:
    """Small letters, and Hindi without the dot under a letter, because people type both forms."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFD", text.lower()).replace("\u093c", "")).strip()


H = r"[\u0900-\u097f]*"  # the rest of a Hindi word
SUBJECTS = {name: re.compile(plain(pattern)) for name, pattern in {
    "copay": r"\bco-?\s?pay(?:ment)?s?\b|सह-?\s?भुगतान",  # first, because it has the word "pay" in it
    "clause": r"\bclause \d{1,4}\.\d\b|धारा \d{1,4}\.\d",
    "cut": rf"\bnot (?:fully |completely )?(?:paid|payable)\b|\b(?:cuts?|reduced?|reductions?|deduct(?:ed|ions?)|lower(?:ed)?|changes)\b|कट{H}|काट{H}|कम\b",
    "payable": rf"\bhow much\b|\b(?:payable|paid|pay)\b|कितन{H}|देय|भुगतान|राशि|पैस{H}",
    "missing": rf"\b(?:missing|documents?|papers?)\b|कागज{H}|दस्तावेज{H}|बाकी",
    "diagnosis": rf"\b(?:diagnosis|disease|illness|treatment|operation|procedure|surgery)\b|बीमारी|इलाज|निदान|रोग\b|ऑपरेशन",
    "stay": rf"\b(?:admitted|admission|discharged?|dates?|stay)\b|भर्ती|छुट्टी|डिस्चार्ज|तारीख{H}",
    "problem": rf"\b(?:problems?|warnings?|fraud|suspicious|issues?)\b|समस्या{H}|धोखा{H}|गडबडी|चेतावनी|शक\b",
    "decision": rf"\b(?:decision|proposed|proposal|query|partial|approved?|reject(?:ed)?)\b|निर्णय|फैसला|स्वीक{H}|अस्वीक{H}|मंजूर",
    "medicines": rf"\b(?:medicines?|drugs?|tablets?|prescribed|prescription)\b|दवा{H}|पर्च{H}",
    "same": r"\b(?:same (?:patient|person|name)|(?:patient|person|name) (?:is )?the same)\b|एक ही (?:मरीज|नाम)",
}.items()}
FILLERS = set(plain("""a an the this that these those is are was were be been do does did has have had will would should can could may i we you me it its
 of in on at for to from by with and or what which why who when where how show shows tell give explain list please taken any all total amount amounts claim claims bill
 patient patients item items charge charges fee fees line lines there our my your hospital pages page name number money reason because here still so
 क्या क्यों कौन कौनसा कौनसी कौनसे सा सी से कब कहाँ कैसे है हैं था थी थे हुआ हुई हुए हो होगा होगी गया गई गए की का के को में पर ने यह ये इस इन वह और या कुल दावा दावे बिल
 मरीज अस्पताल मद मदें लिए बताइए बताओ बताएं कृपया मुझे हमें कोई सभी सब पृष्ठ पृष्ठों पन्ने मिलेगा मिलेगी मिला मिली दी दिया दिए रही रहा रहे कर करें किया करना लिखी लिखा जाएगा जाएगी नाम""").split())
ITEMS = {plain(k): v for k, v in {"नर्सिंग": "nursing", "कमरा": "room", "कमरे": "room", "किराया": "rent", "किराए": "rent", "दस्ताने": "gloves", "दस्तानों": "gloves",
                                  "सर्जन": "surgeon", "डॉक्टर": "doctor", "जाँच": "diagnostics", "जांच": "diagnostics", "फार्मेसी": "pharmacy", "फीस": "fees", "शुल्क": "charges", "चार्ज": "charges"}.items()}
COMMON = {"charge", "fee", "final", "of", "and", "for", "day", "x"}


def tokens(text: str) -> list[str]:
    return re.findall(r"[a-z]+|[\u0900-\u097f]+|\d+(?:\.\d+)?", plain(text))


def one(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") else word


def understand(question: str, labels: list[str]) -> tuple[str, list[str], str] | None:
    """(subject, bill items, clause), or None when anything in the question is not clear."""
    text = " ".join(ITEMS.get(t, t) for t in tokens(question))
    asked, items = {one(t) for t in text.split()}, []
    for label in labels:
        core = {one(t) for t in tokens(label) if not t.isdigit()} - COMMON
        if core and core <= asked and label not in items:
            items.append(label)
    known = {one(t) for label in items for t in tokens(label)}
    if clause := re.search(r"(?:clause|धारा) (\d{1,4}\.\d)", text):
        text = text.replace(clause[0], " ")
        if not items:
            left = [t for t in text.split() if t not in FILLERS and t not in ("say", "says", "mean", "means")]
            return None if left else ("clause", [], clause[1])
    if items:
        text = " ".join(t for t in text.split() if one(t) not in known)
    found = {}
    for name, pattern in SUBJECTS.items():
        if pattern.search(text):
            found[name] = pattern
    rest = text
    for pattern in found.values():
        rest = pattern.sub(" ", rest)
    if [t for t in rest.split() if t not in FILLERS and not (items and one(t) in COMMON)]:
        return None
    names = set(found)
    if names & {"cut", "copay"}:
        names.discard("payable")  # 'how much was cut', and the word 'pay' in 'co-pay'
    if "copay" in names:
        names.discard("cut")
    if names == {"diagnosis", "stay"} or len(names) != 1:
        return None
    subject = names.pop()
    if items and subject not in ("cut", "payable"):
        return None
    return subject, items, clause[1] if clause else ""


def answer(question: str, result: dict, lines: dict[str, dict]) -> dict | None:
    """The same form as the AI's answer. None: ask the AI."""
    hindi = bool(re.search(r"[\u0904-\u0939]", question))
    say = lambda en, hi: hi if hindi else en
    language = "hi" if hindi else "en"
    button = re.fullmatch(r'Explain why clause (\S+) changes "(.+)" in this claim\.', question)
    step = button and next((s for s in result.get("steps", []) if s["clause"] == button[1] and s["reason"] == button[2]), None)
    wanted = ("step", [], "") if step else understand(question, list(dict.fromkeys(l["label"] for l in result.get("lines", []))))
    if wanted is None:
        return None
    subject, items, clause = wanted
    f, policy = result["fields"], result.get("policy")
    billed, payable = Decimal(str(f.get("total_billed") or 0)), Decimal(str(result.get("payable_amount") or 0))
    find = lambda *starts, kind="result": [k for k, s in lines.items() if s["kind"] == kind and s["text"].startswith(starts)]
    of_clauses = lambda numbers: [f"C{n}" for n in dict.fromkeys(numbers) if f"C{n}" in lines]
    reds = [s["message"] for s in result.get("signals", []) if s["level"] == "red"]
    held = say(" An officer must check the claim before it is paid.", " भुगतान से पहले अधिकारी को दावा जाँचना होगा।") if result["decision"] == "query" else ""

    def why(x) -> str:
        words = (TEXT["clauses"].get(x["clause"]) or {}).get("hi") if hindi else x["reason"]
        words = words or say(x["reason"], "यह मद अधिकारी की जाँच के लिए रोकी गई है")
        return words.rstrip(".") + (say(f" (clause {x['clause']})", f" (धारा {x['clause']})") if x["clause"] else "")

    def done(text, ids):
        ids = list(dict.fromkeys(ids))[:8]
        return {"found": True, "answer": text, "sources": [{"id": k} | lines[k] for k in ids], "by": "program"} if ids else None

    if subject == "clause":
        return done(say(f"These are the words of clause {clause}.", f"ये धारा {clause} के शब्द हैं (मूल अंग्रेज़ी में)।"), of_clauses([clause]))

    if subject in ("cut", "payable") and policy is None:
        return None  # nothing was calculated
    if subject in ("cut", "payable") and items:
        rows, out, ids = [l for l in result["lines"] if l["label"] in items], [], []
        for l in rows:
            b, p = Decimal(str(l["billed"])), Decimal(str(l["payable"]))
            if p == b:
                out.append(say(f"{l['label']} was not cut. All of {rupees(b)} is payable.", f"{l['label']} में कोई कटौती नहीं हुई। पूरे {rupees(b)} देय हैं।"))
            else:
                out.append(say(f"{l['label']}: {rupees(p)} of {rupees(b)} is payable, so {rupees(b - p)} was cut. Reason: {why(l)}.",
                               f"{l['label']}: {rupees(b)} में से {rupees(p)} देय हैं, यानी {rupees(b - p)} की कटौती हुई। कारण: {why(l)}।"))
            ids += find(f"{l['label']}: billed") + of_clauses([l["clause"]] if p != b else [])
        if result["steps"]:
            out.append(say("There is also a deduction on the whole claim.", "पूरे दावे पर भी एक कटौती है।"))
            ids += find("On the whole claim")
        return done(" ".join(out) + held, ids)
    if subject in ("step", "copay") and policy is not None:
        steps = [step] if step else [s for s in result["steps"] if s["clause"] in ("6.1", "2027.2")]
        if not steps:
            return done(say("No co-pay was taken from this claim.", "इस दावे से कोई सह-भुगतान नहीं काटा गया।") + held, of_clauses(["6.1"]) + find("Proposed decision"))
        text = " ".join(say(f"{rupees(s['deducted'])} was deducted from the whole claim. Reason: {why(s)}.", f"पूरे दावे से {rupees(s['deducted'])} काटे गए। कारण: {why(s)}।") for s in steps)
        return done(text + held, find("On the whole claim") + of_clauses(s["clause"] for s in steps))
    if subject == "cut":
        cuts = [l for l in result["lines"] if Decimal(str(l["payable"])) != Decimal(str(l["billed"]))]
        parts = [f"{l['label']} {rupees(Decimal(str(l['billed'])) - Decimal(str(l['payable'])))}: {why(l)}" for l in cuts]
        parts += [say("Whole claim", "पूरा दावा") + f" {rupees(s['deducted'])}: {why(s)}" for s in result["steps"]]
        if not parts:
            return done(say(f"Nothing was cut. All of {rupees(billed)} is payable.", f"कोई कटौती नहीं हुई। पूरे {rupees(billed)} देय हैं।") + held, find("Proposed decision"))
        text = say(f"{rupees(billed - payable)} of {rupees(billed)} was cut.\n", f"{rupees(billed)} में से {rupees(billed - payable)} की कटौती हुई।\n") + "\n".join(parts)
        return done(text + ("\n" + held.strip() if held else ""), find("Proposed decision") + [k for l in cuts for k in find(f"{l['label']}: billed")] + find("On the whole claim"))
    if subject == "payable":
        return done(say(f"{rupees(payable)} of the bill of {rupees(billed)} is payable.", f"{rupees(billed)} के बिल में से {rupees(payable)} देय हैं।") + held, find("Proposed decision", "Why:"))

    if subject == "missing":
        papers = result.get("missing", [])
        names = lambda sure: ", ".join(TEXT["documents"][m["kind"]][language] for m in papers if m["sure"] == sure)
        out = []
        if names(True):
            out.append(say(f"Missing: {names(True)}.", f"ये कागज़ात नहीं मिले: {names(True)}।"))
        if names(False):
            out.append(say(f"Not found, and perhaps needed: {names(False)}.", f"ये नहीं मिले, और शायद ज़रूरी हैं: {names(False)}।"))
        return done(" ".join(out) or say("No paper is missing. The bill, discharge summary, prescription and member ID are here.", "कोई कागज़ बाकी नहीं है। बिल, डिस्चार्ज समरी, पर्चा और सदस्य पहचान पत्र मौजूद हैं।"), of_clauses(["7.1"]) or find("Proposed decision"))

    if subject == "diagnosis":
        treatment = next((p["fields"]["procedure"] for p in result["pages"] if p["fields"].get("procedure")), None)
        if not f.get("diagnosis"):
            return None
        text = say(f"Diagnosis: {f['diagnosis']}.", f"बीमारी: {f['diagnosis']}।")
        text += say(f" Treatment: {treatment}.", f" इलाज: {treatment}।") if treatment else say(" The pages do not name a treatment.", " पृष्ठों पर इलाज का नाम नहीं मिला।")
        on_paper = [k for k, s in lines.items() if s["kind"] == "page" and any(plain(x) in plain(s["text"]) for x in (f["diagnosis"], treatment) if x)]
        return done(text, on_paper[:4] or find("Patient "))

    if subject == "stay":
        a, b = f.get("admission_date"), f.get("discharge_date")
        if not (a and b):
            return None
        nights = (date.fromisoformat(b) - date.fromisoformat(a)).days
        return done(say(f"Admitted on {day(a, 'en')} and discharged on {day(b, 'en')}: {nights} night{'' if nights == 1 else 's'}.", f"भर्ती {day(a, 'hi')} को और छुट्टी {day(b, 'hi')} को हुई: {nights} रात।"),
                    find("The admission date", "The discharge date") or find("Patient "))

    if subject == "problem":
        if reds:
            return done(say(f"Yes, {len(reds)} warning{'' if len(reds) == 1 else 's'}: {' '.join(r.rstrip('.') + '.' for r in reds)}", f"हाँ, {len(reds)} चेतावनी मिली। विवरण नीचे की पंक्तियों में है।") + held, find("WARNING"))
        notes = find("Note: ")
        text = say("The fraud checks found no problem.", "धोखाधड़ी की जाँच में कोई समस्या नहीं मिली।")
        if notes:
            text += say(f" There {'is 1 other point' if len(notes) == 1 else f'are {len(notes)} other points'} to check, shown below.", f" जाँचने के लिए {len(notes)} और बातें नीचे दी गई हैं।")
        return done(text, find("No problem was found") + notes)

    if subject == "decision":
        name = {"approve": ("approve", "स्वीकृत"), "partial": ("approve in part", "आंशिक रूप से स्वीकृत"), "query": ("query", "और जानकारी चाहिए"), "reject": ("reject", "अस्वीकृत")}[result["decision"]]
        text = say(f"The program proposes: {name[0]}. {result.get('reason') or ''}".strip(), f"प्रोग्राम का सुझाव: {name[1]}। {rupees(billed)} में से {rupees(payable)} देय हैं। कारण नीचे की पंक्ति में है।")
        return done(text + say(" The officer decides.", " अंतिम निर्णय अधिकारी का है।"), find("Proposed decision", "Why:", "WARNING"))

    if subject == "medicines":
        ids = [k for k, s in lines.items() if s["kind"] == "page" and s["title"] == "Prescription" and re.match(r"\W*(?:\d+\W+)?(?:rx|tab|cap|syp|syrup|syr|inj|drops?|oint|gel|cream|susp)\b", s["text"], re.I)][:8]
        if not ids:
            return None
        return done(say("The prescription has:\n", "पर्चे में ये दवाएँ हैं:\n") + "\n".join(lines[k]["text"] for k in ids), ids)

    if subject == "same":
        ids = find("The patient name is")
        if not ids:
            return None
        if "not the same" in lines[ids[0]]["text"]:
            return done(say("No, the name is written in different ways. ", "नहीं, नाम अलग-अलग लिखा है। ") + say("The line below shows each page.", "नीचे की पंक्ति में हर पृष्ठ का नाम है।") + held, ids + find("WARNING"))
        return done(say(f"The name is the same on all pages that show it: {f.get('patient_name')}.", f"जिन पृष्ठों पर नाम है, उन सब पर एक ही नाम है: {f.get('patient_name')}।") + held, ids + find("WARNING"))
    return None
