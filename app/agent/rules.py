"""Deterministic understanding: STOP, abuse, yes/no, dates, slots, discounts, intents, language.

Everything here runs before (and instead of, where possible) the LLM.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
MAX_DAYS_AHEAD = 3
SLOTS = ("morning", "afternoon", "evening")
SLOT_START = {"morning": 9, "afternoon": 12, "evening": 16}
SLOT_END = {"morning": 12, "afternoon": 16, "evening": 20}


def now_ist() -> datetime:
    return datetime.now(IST)


def norm(text: str) -> str:
    t = text.lower().replace("’", "'").replace("‘", "'")
    return re.sub(r"\s+", " ", t).strip()


def _words(t: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", t)


def _has_word(t: str, words) -> bool:
    for w in words:
        if re.search(r"[a-z]", w):
            if re.search(r"(?<![a-z0-9])" + re.escape(w) + r"(?![a-z0-9])", t):
                return True
        elif w in t:
            return True
    return False


# ---------------------------------------------------------------- language
HINGLISH_STRONG = {
    "hai", "hain", "nahi", "nahin", "nhi", "kal", "aaj", "parso", "parson", "parsoon", "bhej", "bhejo",
    "bhejiye", "bhejna", "bhejdo", "chahiye", "karo", "karna", "kijiye", "dijiye", "mujhe", "mera", "meri",
    "mere", "ghar", "paas", "haan", "accha", "acha", "achha", "theek", "thik", "subah", "shaam", "sham",
    "dopahar", "kya", "abhi", "wapas", "vapas", "lunga", "lungi", "hoon", "hun", "raha", "rahi", "karunga",
    "karungi", "dena", "chahta", "chahti", "sakta", "sakti", "bataiye", "batao", "gaya", "gayi", "kuch",
    "lekin", "matlab", "wala", "wali", "waala", "kaise", "kyun", "kyu", "bhai", "aap", "apna", "apni", "liye",
    "baje", "kab", "jaldi", "zaroor", "zarur", "bilkul", "rakh", "rakho", "dedo", "kardo", "kar", "hoga", "hogi",
}
HINGLISH_WEAK = {"ke", "ko", "se", "do", "de", "mat", "ho", "ji", "le", "tak", "toh", "na", "ka", "ki", "pe", "main"}
ACK_ONLY = {"ok", "okay", "k", "yes", "yeah", "yep", "no", "stop", "thanks", "thank", "you", "ty", "done", "sure", "fine", "correct"}


def detect_language(text: str) -> str | None:
    """ta / hi by script, hinglish by marker words, else en. None when the message is too thin to tell."""
    if re.search(r"[\u0B80-\u0BFF]", text):
        return "ta"
    if re.search(r"[\u0900-\u097F]", text):
        return "hi"
    words = _words(norm(text))
    if not words:
        return None
    strong = sum(1 for w in words if w in HINGLISH_STRONG)
    weak = sum(1 for w in words if w in HINGLISH_WEAK)
    if strong >= 1 or weak >= 2:
        # single-token "haan"/"theek" is still Hinglish, but don't switch on bare ack words
        return "hinglish"
    content = [w for w in words if w not in ACK_ONLY and not w.isdigit()]
    if len(content) < 2:
        return None
    return "en"


# ---------------------------------------------------------------- STOP / abuse
STOP_EXACT = {
    "stop", "stop.", "stop!", "unsubscribe", "opt out", "optout", "opt-out", "band karo", "bandh karo",
    "बंद करो", "बंद", "रुको", "stop it", "stop all", "stop please", "please stop", "நிறுத்து", "நிறுத்துங்கள்",
    "nirutthu", "niruthu", "stop messages", "stop msg", "stop sms",
}
STOP_PATTERNS = [
    r"\bstop (messag|texting|text|send|contact|call|spamm|whatsapp|bugg|bother)",
    r"\b(don'?t|do not|dont) (message|msg|text|contact|call|whatsapp|send me)",
    r"\bno more (message|msg|text|call)",
    r"\bunsubscribe\b", r"\bopt[- ]?out\b", r"\bremove my number\b",
    r"\b(message|messages|msg|sms|call|contact)( karna)? (mat|band|bandh|na|mt) (karo|kariye|kijiye|bhejo|bhejna|karna)",
    r"\b(mat|band|bandh) (karo|kar do|kardo) (message|msg|messages)",
    r"\bmessage bhejna band\b", r"\bmsg mat\b", r"\bmessage mat\b", r"\bbhejna band\b", r"\bmat bhejo\b",
    r"^stop[\s,!.]+(?!wasting|being|lying|this nonsense|the nonsense|acting)(bhej|send|messag|msg|text|band|karo|now|please|pls|it|all|contact|call)",
    r"मैसेज (मत|बंद|ना)", r"मेसेज (मत|बंद|ना)", r"संदेश (मत|बंद|ना)", r"मैसेज भेजना बंद", r"कॉल (मत|बंद)",
    r"மெசேஜ்.*(வேண்டாம்|அனுப்பாதீர்கள்|அனுப்ப வேண்டாம்|நிறுத்து)", r"செய்தி.*(வேண்டாம்|அனுப்பாதீர்கள்|நிறுத்து)",
    r"(தொடர்பு கொள்ள|அழைக்க) வேண்டாம்",
]


def is_stop(text: str) -> bool:
    t = norm(text).strip(" .!?")
    if t in STOP_EXACT or t.rstrip(".!") in STOP_EXACT:
        return True
    return any(re.search(p, t) for p in STOP_PATTERNS)


ABUSE_WORDS = [
    "idiot", "idiots", "useless", "stupid", "nonsense", "bloody", "damn", "shut up", "moron", "fools", "fool",
    "rubbish", "pathetic", "bakwas", "bewakoof", "bevkoof", "pagal", "chutiya", "kamina", "kameene", "saala",
    "sala", "ullu", "gadha", "gadhe", "nalayak", "harami", "bekaar", "bekar", "wasting my time", "waste of time",
    "बेवकूफ", "बकवास", "पागल", "गधे", "बेकार", "नालायक", "முட்டாள்", "மடையன்", "பைத்தியம்", "வீண்", "பயனற்ற", "தொல்லை", "உபயோகமில்லாத", "நிகम्मे", "निकम्मे", "बदतमीज़", "घटिया",
    "fraud", "cheat", "cheaters", "chor", "worst service", "hell",
]


def is_abusive(text: str) -> bool:
    return _has_word(norm(text), ABUSE_WORDS)


# ---------------------------------------------------------------- yes / no
YES_WORDS = [
    "yes", "yeah", "yep", "ya", "yup", "yea", "ok", "okay", "okk", "k", "sure", "correct", "right", "confirm",
    "confirmed", "done", "haan", "han", "haa", "ha", "hanji", "haanji", "ji", "theek", "thik", "sahi", "bilkul",
    "perfect", "fine", "proceed", "go ahead", "please do", "absolutely", "yess", "yes please", "of course",
    "हाँ", "हां", "हा", "जी", "ठीक", "सही", "बिल्कुल", "ஆம்", "ஆமா", "ஆமாம்", "சரி", "சரியே", "ஓகே",
    "aama", "aamam", "sari", "seri", "correct ah", "👍", "✅",
]
NO_WORDS = [
    "no", "nope", "nah", "nahi", "nahin", "nhi", "na", "galat", "wrong", "incorrect", "not correct", "cancel that",
    "नहीं", "नही", "गलत", "இல்லை", "illai", "illa", "thappu", "தப்பு", "தவறு",
]


def is_yes(text: str) -> bool:
    t = norm(text)
    if _has_word(t, ["not correct", "not right", "galat", "wrong", "incorrect"]):
        return False
    first = t[:25]
    return _has_word(first, YES_WORDS)


def is_no(text: str) -> bool:
    t = norm(text)
    head = t[:20]
    return _has_word(head, NO_WORDS) or _has_word(t, ["not correct", "not right", "galat", "wrong", "incorrect", "गलत", "தவறு"])


# ---------------------------------------------------------------- dates
REL_DAYS = [
    (2, ["day after tomorrow", "day after tmrw", "parso", "parson", "parsoon", "parsun", "परसों", "परसो",
         "நாளை மறுநாள்", "நாளைமறுநாள்", "naalai marunaal", "nalai marunal", "naalai marunal", "overmorrow"]),
    (1, ["tomorrow", "tmrw", "tmr", "tomorow", "tommorow", "tommorrow", "kal", "kl", "कल", "நாளை", "naalai",
         "nalaiku", "naalaiku", "nalai", "naalaikku"]),
    (0, ["today", "tonight", "aaj", "aj", "आज", "இன்று", "இன்னைக்கு", "indru", "inniki", "innaiku", "innikki", "abhi"]),
]
WEEKDAYS = [
    (0, ["monday", "mon", "somvar", "somwar", "सोमवार", "திங்கள்", "திங்கட்கிழமை", "thingal"]),
    (1, ["tuesday", "tue", "tues", "mangalvar", "mangalwar", "मंगलवार", "செவ்வாய்", "sevvai"]),
    (2, ["wednesday", "wed", "budhvar", "budhwar", "बुधवार", "புதன்", "budhan"]),
    (3, ["thursday", "thu", "thur", "thurs", "guruvar", "guruwar", "brihaspativar", "गुरुवार", "வியாழன்", "viyazhan"]),
    (4, ["friday", "fri", "shukravar", "shukrawar", "शुक्रवार", "வெள்ளி", "velli"]),
    (5, ["saturday", "sat", "shanivar", "shaniwar", "शनिवार", "சனி", "sani"]),
    (6, ["sunday", "sun", "ravivar", "raviwar", "itwar", "itvaar", "रविवार", "इतवार", "ஞாயிறு", "nyayiru"]),
]
MONTHS = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}


def parse_day(text: str, now: datetime | None = None) -> date | None:
    now = now or now_ist()
    today = now.date()
    t = norm(text)
    # explicit ISO / numeric dates
    m = re.search(r"\b(20\d\d)-(\d{1,2})-(\d{1,2})\b", t)
    if m:
        try:
            return date(int(m[1]), int(m[2]), int(m[3]))
        except ValueError:
            pass
    m = re.search(r"\b(\d{1,2})[/.-](\d{1,2})(?:[/.-](\d{2,4}))?\b", t)
    if m and not re.search(r"\d{5,}", m.group(0)):
        d, mo = int(m[1]), int(m[2])
        y = int(m[3]) if m[3] else today.year
        if y < 100:
            y += 2000
        try:
            cand = date(y, mo, d)
            if not m[3] and cand < today:
                cand = date(y + 1, mo, d)
            return cand
        except ValueError:
            pass
    m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s*(?:of\s+)?(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b", t) \
        or re.search(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+(\d{1,2})(?:st|nd|rd|th)?\b", t)
    if m:
        a, b = m[1], m[2]
        d, mo = (int(a), MONTHS[b[:3]]) if a.isdigit() else (int(b), MONTHS[a[:3]])
        try:
            cand = date(today.year, mo, d)
            if cand < today:
                cand = date(today.year + 1, mo, d)
            return cand
        except ValueError:
            pass
    m = re.search(r"\b(\d{1,2})(st|nd|rd|th)\b", t)
    if m:
        d = int(m[1])
        for add in range(0, 40):
            cand = today + timedelta(days=add)
            if cand.day == d:
                return cand
    for delta, words in REL_DAYS:
        if _has_word(t, words):
            return today + timedelta(days=delta)
    for wd, words in WEEKDAYS:
        if _has_word(t, words):
            ahead = (wd - today.weekday()) % 7
            if ahead == 0 and _has_word(t, ["next"]):
                ahead = 7
            return today + timedelta(days=ahead)
    return None


def parse_slot(text: str) -> str | None:
    t = norm(text)
    if _has_word(t, ["morning", "subah", "subha", "savere", "sawere", "सुबह", "सवेरे", "காலை", "kaalai", "kalai",
                     "kaalaila", "early"]):
        return "morning"
    if _has_word(t, ["afternoon", "dopahar", "dopehar", "dupahar", "dophar", "dopaher", "दोपहर", "மதியம்",
                     "madhiyam", "mathiyam", "noon", "lunch", "post lunch", "after lunch"]):
        return "afternoon"
    if _has_word(t, ["evening", "shaam", "sham", "shyam", "शाम", "மாலை", "saayangalam", "maalai", "malai", "eve",
                     "tonight", "night", "raat"]):
        return "evening"
    m = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)", t)
    if m:
        h = int(m[1]) % 12 + (12 if m[3].startswith("p") else 0)
        return hour_to_slot(h)
    m = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(baje|bje|बजे|மணி|o'?clock)", t) or \
        re.search(r"(?:बजे|மணிக்கு)\s*(\d{1,2})", t)
    if m:
        h = int(m[1])
        if h <= 7:
            h += 12  # "5 baje" means 5 pm in delivery context
        return hour_to_slot(h)
    m = re.search(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", t)
    if m:
        return hour_to_slot(int(m[1]))
    return None


def hour_to_slot(h: int) -> str | None:
    if 6 <= h < 12:
        return "morning"
    if 12 <= h < 16:
        return "afternoon"
    if 16 <= h <= 21:
        return "evening"
    return None


def day_error(d: date, now: datetime | None = None, slot: str | None = None) -> str | None:
    """None if the (day, slot) is bookable; else 'past', 'sunday', 'too_far' or 'slot_passed'."""
    now = now or now_ist()
    delta = (d - now.date()).days
    if delta < 0:
        return "past"
    if d.weekday() == 6:
        return "sunday"
    if delta > MAX_DAYS_AHEAD:
        return "too_far"
    if delta == 0:
        if slot and now.hour >= SLOT_START[slot]:
            return "slot_passed"
        if not slot and now.hour >= SLOT_START["evening"]:
            return "slot_passed"
    return None


def valid_days(now: datetime | None = None) -> list[date]:
    now = now or now_ist()
    out = []
    for delta in range(0, MAX_DAYS_AHEAD + 1):
        d = now.date() + timedelta(days=delta)
        if d.weekday() == 6:
            continue
        if delta == 0 and now.hour >= SLOT_START["evening"]:
            continue
        out.append(d)
    return out


def valid_slots(d: date, now: datetime | None = None) -> list[str]:
    now = now or now_ist()
    return [s for s in SLOTS if day_error(d, now, s) is None]


# ---------------------------------------------------------------- intents
PREPAID_WORDS = ["online", "upi", "prepaid", "pay now", "card", "gpay", "google pay", "phonepe", "phone pe", "paytm",
                 "payment link", "pay link", "link bhej", "link send", "net banking", "netbanking", "pay online",
                 "ऑनलाइन", "यूपीआई", "पेमेंट लिंक", "ஆன்லைன", "லிங்க்", "யுபிஐ", "ஜிபே", "online pay", "pay by link", "credit card",
                 "debit card", "pay via"]
RTO_WORDS = ["return it", "return the", "return kar", "return karo", "return kardo", "return back", "send it back",
             "send back", "cancel", "wapas", "vapas", "nahi chahiye", "nahin chahiye", "nhi chahiye", "nahi chaiye",
             "don't want", "dont want", "do not want", "not needed", "no longer need", "not interested",
             "not ordered", "didn't order", "didnt order", "did not order", "never ordered", "never placed",
             "maine order nahi", "order nahi kiya", "rto", "रिटर्न", "वापस", "नहीं चाहिए", "नही चाहिए", "कैंसल",
             "ஆர்டர் செய்யவில்லை", "வேண்டாம்", "திருப்பி", "கேன்சல்", "ரிட்டர்ன்", "return", "refuse"]
REATTEMPT_WORDS = ["deliver", "delivery", "redeliver", "re-deliver", "send it", "bhej do", "bhejdo", "bhej dena",
                   "bhejo", "le lunga", "le lungi", "chahiye", "want it", "need it", "try again", "again",
                   "dobara", "phir se", "reattempt", "re-attempt", "come", "aao", "aana", "available", "ghar pe",
                   "home", "cash", "cod", "nakad", "डिलीवर", "भेज", "चाहिए", "लूंगा", "लूंगी", "டெலிவரி",
                   "அனுப்புங்கள்", "வேண்டும்", "anuppunga", "kondu vaanga", "vaanga"]
ADDRESS_WORDS = ["address", "addr", "pata", "पता", "முகவரி", "location", "landmark", "pincode", "pin code",
                 "flat", "house", "wrong address", "new address"]
NO_PROMISE_WORDS = ["will see", "let me see", "let me check", "let me think", "not sure", "maybe", "may be",
                    "dekhte", "dekhenge", "dekhta", "dekhti", "baad mein", "baad me", "bad me", "later", "pata nahi",
                    "shayad", "sochta", "sochti", "soch ke", "think about", "will let you know", "will tell",
                    "bata dunga", "bata dungi", "बाद में", "पता नहीं", "देखते", "देखेंगे", "शायद", "பார்க்கலாம்",
                    "தெரியல", "தெரியவில்லை", "யோசிக்கிறேன்", "paakalam", "theriyala", "busy", "can't say", "cannot say"]
DISCOUNT_WORDS = ["discount", "refund", "free delivery", "free shipping", "cashback", "cash back", "coupon",
                  "compensation", "compensate", "paisa wapas", "paise wapas", "kam karo", "sasta", "voucher",
                  "छूट", "डिस्काउंट", "रिफंड", "मुआवजा", "தள்ளுபடி", "ரீஃபண்ட்", "டிஸ்கவுண்ட்", "offer", "free"]
OFF_TOPIC_HINTS = ["weather", "cricket", "movie", "joke", "who are you", "are you a bot", "are you human",
                   "what is your name", "song", "politics", "recipe"]


def intents_in(text: str) -> set[str]:
    t = norm(text)
    out: set[str] = set()
    if _has_word(t, PREPAID_WORDS):
        out.add("prepaid")
    rto = _has_word(t, RTO_WORDS)
    # "haan chahiye" / "want it" overrides a loose "return" only when the RTO hit is just "return"
    if rto:
        out.add("rto")
    if _has_word(t, REATTEMPT_WORDS):
        out.add("reattempt")
    if _has_word(t, ADDRESS_WORDS):
        out.add("address")
    if _has_word(t, NO_PROMISE_WORDS):
        out.add("no_promise")
    if _has_word(t, DISCOUNT_WORDS) and not _has_word(t, ["free time", "free hoon", "free hu", "i am free", "i'm free", "free after", "free in the"]):
        out.add("discount")
    if _has_word(t, OFF_TOPIC_HINTS):
        out.add("off_topic")
    return out


def wants_rto_strongly(text: str) -> bool:
    t = norm(text)
    return _has_word(t, ["not ordered", "didn't order", "didnt order", "did not order", "never ordered",
                         "maine order nahi", "order nahi kiya", "ஆர்டர் செய்யவில்லை", "maine nahi mangaya",
                         "मैंने ऑर्डर नहीं"]) or _has_word(t, ["return", "wapas", "vapas", "cancel", "वापस", "रिटर्न",
                                                              "திருப்பி", "கேன்சல்", "rto", "send back", "send it back"])


def is_conditional_promise(text: str) -> bool:
    """'Discount do toh le lunga' - conditional acceptance: never a booking."""
    t = norm(text)
    return _has_word(t, DISCOUNT_WORDS) and bool(re.search(r"\b(toh|to|then|if|agar|tabhi|only if)\b|तो|अगर|என்றால்|னா", t))
