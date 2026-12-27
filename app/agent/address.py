"""Local address parser. Addresses never go to the LLM."""
from __future__ import annotations

import re

LANDMARK_PATTERNS = [
    r"(?:landmark|land mark|lm)\s*(?:is|:|-)?\s*(?P<lm>[^,.\n]+)",
    r"\b(?:near|nr\.?|opp\.?|opposite|behind|beside|next to|in front of|across)\s+(?P<lm>[^,.\n]+)",
    r"(?P<lm>[^,.\n]+?)\s+(?:ke paas|ke pass|ke saamne|ke samne|ke peeche|ke piche|ke bagal)",
    r"(?P<lm>[^,.\n]+?)\s+(?:के पास|के सामने|के पीछे|के बगल)",
    r"(?P<lm>[^,.\n]+?)\s*(?:அருகில்|அருகே|பக்கத்தில்|எதிரில்|பின்புறம்)",
]
PIN_PATTERN = re.compile(
    r"(?:pin\s*code|pincode|pin|zip|postal code|पिनकोड|पिन कोड|पिन|பின்கோடு|பின் கோடு|அஞ்சல் குறியீடு)?\s*[:\-#]?\s*"
    r"(?<!\d)(\d{3}\s?\d{2,4})(?!\d)",
    re.I,
)
STREET_WORDS = [
    "road", "rd", "street", "st", "lane", "ln", "nagar", "colony", "sector", "block", "apartment", "apartments",
    "apts", "apt", "society", "soc", "tower", "floor", "marg", "gali", "chowk", "layout", "cross", "main",
    "phase", "enclave", "vihar", "puram", "palayam", "salai", "theru", "village", "flat", "house", "h.no", "hno",
    "plot", "door", "building", "bldg", "residency", "heights", "complex", "wing", "avenue", "extension", "ext",
    "nagara", "halli", "pet", "bazaar", "bazar", "mohalla", "basti", "chawl", "niwas", "bhawan", "bhavan", "villa",
    "मकान", "फ्लैट", "नगर", "मार्ग", "गली", "कॉलोनी", "सेक्टर", "रोड", "ब्लॉक", "मोहल्ला", "अपार्टमेंट", "नंबर", "सोसाइटी",
    "தெரு", "நகர்", "சாலை", "வீடு", "எண்", "காலனி", "அடுக்குமாடி", "பிளாட்", "குடியிருப்பு", "ரோடு",
]
LEAD_INS = [
    r"^(?:my\s+)?(?:new\s+|correct\s+|full\s+|complete\s+|updated\s+)?address\s*(?:is|:|-)?\s*",
    r"^(?:mera\s+)?(?:naya\s+|sahi\s+)?(?:address|pata)\s*(?:hai|:|-)?\s*",
    r"^(?:please\s+)?(?:deliver|send|bhej\w*)\s+(?:it\s+)?(?:to|at|pe|par)\s+",
    r"^(?:मेरा\s+)?(?:नया\s+|सही\s+)?पता\s*(?:है|:|-)?\s*",
    r"^(?:என்\s+)?(?:புதிய\s+)?முகவரி\s*[:\-]?\s*",
    r"^(?:it'?s|its|it is)\s+",
]


def _has_street_word(s: str) -> bool:
    low = s.lower()
    for w in STREET_WORDS:
        if re.search(r"[a-z]", w):
            if re.search(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", low):
                return True
        elif w in s:
            return True
    return False


def find_pincode(text: str) -> tuple[str | None, str | None]:
    """Return (pincode_if_6_digits, raw_digits_found). Ignores phone numbers."""
    cleaned = re.sub(r"(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}", " ", text)  # drop phones
    cands = []
    for m in PIN_PATTERN.finditer(cleaned):
        digits = m.group(1).replace(" ", "")
        labelled = bool(re.search(r"pin|zip|postal|पिन|பின்|குறியீடு", m.group(0), re.I))
        cands.append((labelled, digits, m.start(1)))
    if not cands:
        return None, None
    labelled = [c for c in cands if c[0]]
    pick = (labelled or [c for c in cands if 5 <= len(c[1]) <= 7] or cands)[-1]
    digits = pick[1]
    if len(digits) == 6 and digits[0] != "0":
        return digits, digits
    return None, digits


def _strip_lead(s: str) -> str:
    s = s.strip(" ,.-:;\n")
    for p in LEAD_INS:
        s = re.sub(p, "", s, flags=re.I).strip(" ,.-:;")
    return s


def parse_address(text: str) -> dict:
    """Extract line1 / landmark / pincode. Missing parts are simply absent."""
    out: dict = {}
    pin, raw = find_pincode(text)
    if pin:
        out["pincode"] = pin
    elif raw and 4 <= len(raw) <= 7:
        out["pincode_bad"] = raw

    work = text
    # landmark
    for p in LANDMARK_PATTERNS:
        m = re.search(p, work, flags=re.I)
        if m:
            lm = m.group("lm").strip(" ,.-:")
            lm = re.split(r"\b(?:pin|pincode|zip)\b|पिन|பின்|\d{5,}", lm, flags=re.I)[0].strip(" ,.-:")
            lm = re.sub(r"^(?:is|hai)\s+", "", lm, flags=re.I)
            if 2 <= len(lm) <= 80:
                out["landmark"] = lm
                work = work[: m.start()] + " , " + work[m.end():]
            break

    # remove pincode phrase from what remains
    if raw:
        work = re.sub(r"(?:pin\s*code|pincode|pin|zip|पिनकोड|पिन कोड|पिन|பின்கோடு|பின் கோடு)?\s*[:\-#]?\s*" + re.escape(raw[:3]) + r"\s?" + re.escape(raw[3:]),
                      " , ", work, flags=re.I)

    # Drop chat sentences ("House no is missing.", "पता गलत है।") that carry no address digits.
    sentences = [s for s in re.split(r"(?<=[.।!?])\s+", work) if s.strip()]
    with_digits = [s for s in sentences if re.search(r"\d", s)]
    if with_digits and len(with_digits) < len(sentences):
        work = " , ".join(with_digits)
    # "Full address: B-17, ..." -> keep what follows the colon
    work = re.sub(r"^.*?\b(?:address|addr|pata)\b\s*(?:is|hai)?\s*:\s*", "", work, flags=re.I)
    work = re.sub(r"^.*?(?:पता|முகவரி)\s*(?:है)?\s*:\s*", "", work)
    clauses = [_strip_lead(c) for c in re.split(r"[,\n;]|\.(?=\s)|\s+and\s+|\s+aur\s+", work)]
    parts = []
    for c in clauses:
        if not c or len(c) < 2:
            continue
        if re.search(r"\d", c) or _has_street_word(c):
            # drop clauses that are clearly chat, not address
            if re.search(r"\b(tomorrow|today|kal|aaj|parso|morning|evening|afternoon|subah|shaam|deliver|slot|am|pm|baje)\b", c, re.I) \
                    and not _has_street_word(c):
                continue
            parts.append(c)
    if parts:
        line1 = ", ".join(parts)
        if re.search(r"\d", line1) or len(parts) >= 2:
            out["line1"] = line1[:160]
    return out


def has_house_number(line1: str | None) -> bool:
    return bool(line1 and re.search(r"\d", line1))
