"""Bonus: outbound voice call for customers who don't reply (behind VOICE_ENABLED).

Flow: reminder sent -> still no reply -> one call via Twilio -> keypad:
  1 = deliver on the next valid day (morning)   2 = return to brand   9 = stop all messages
The keypress goes through the same engine + outbox as chat (idempotency key, timeline, ops queue).

Safety: Twilio trial accounts can only call verified numbers, and the feed holds real-looking numbers,
so we NEVER dial the feed number: every call goes to TWILIO_VERIFIED_TO_NUMBER.
Webhooks from Twilio are checked with X-Twilio-Signature.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
from datetime import date
from html import escape

import httpx

from app.agent.rules import day_error, now_ist, valid_days, valid_slots
from app.config import settings

log = logging.getLogger("voice")

SID = os.getenv("TWILIO_ACCOUNT_SID", "")
TOKEN = os.getenv("TWILIO_AUTH_TOKEN", "")
FROM = os.getenv("TWILIO_FROM_NUMBER", "")
TO_VERIFIED = os.getenv("TWILIO_VERIFIED_TO_NUMBER", "")
COST_PER_CALL_INR = float(os.getenv("VOICE_COST_PER_CALL_INR", "2.5"))

VOICES = {
    "en": ("en-IN", "Polly.Aditi"),
    "hinglish": ("hi-IN", "Polly.Aditi"),
    "hi": ("hi-IN", "Polly.Aditi"),
    "ta": ("ta-IN", "Google.ta-IN-Standard-A"),
}
WEEKDAY_SPOKEN = {
    "en": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
    "hi": ["सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार"],
    "ta": ["திங்கள்", "செவ்வாய்", "புதன்", "வியாழன்", "வெள்ளி", "சனி", "ஞாயிறு"],
}
SLOT_SPOKEN = {
    "en": {"morning": "morning", "afternoon": "afternoon", "evening": "evening"},
    "hi": {"morning": "सुबह", "afternoon": "दोपहर", "evening": "शाम"},
    "ta": {"morning": "காலை", "afternoon": "மதியம்", "evening": "மாலை"},
}
V = {
    "prompt": {
        "en": "Hello, this is {brand} delivery support about your {item}. We could not deliver it. Press 1 to get it delivered on {day}, {slot}. Press 2 to return it. Press 9 to stop all messages and calls.",
        "hi": "नमस्ते, यह {brand} डिलीवरी सहायता है, आपके {item} के बारे में। हम इसे डिलीवर नहीं कर पाए। {day} {slot} डिलीवरी के लिए 1 दबाएं। वापस भेजने के लिए 2 दबाएं। सभी संदेश और कॉल बंद करने के लिए 9 दबाएं।",
        "ta": "வணக்கம், இது {brand} டெலிவரி உதவி, உங்கள் {item} பற்றி. அதை டெலிவரி செய்ய முடியவில்லை. {day} {slot} டெலிவரிக்கு 1 அழுத்தவும். திருப்பி அனுப்ப 2 அழுத்தவும். அனைத்து செய்திகளையும் அழைப்புகளையும் நிறுத்த 9 அழுத்தவும்.",
    },
    "done_reattempt": {
        "en": "Done. Your delivery is booked for {day}, {slot}. Thank you.",
        "hi": "हो गया। आपकी डिलीवरी {day} {slot} के लिए बुक है। धन्यवाद।",
        "ta": "முடிந்தது. உங்கள் டெலிவரி {day} {slot} க்கு பதிவு செய்யப்பட்டது. நன்றி.",
    },
    "done_rto": {
        "en": "Done. Your order will be returned to {brand}. Thank you.",
        "hi": "हो गया। आपका ऑर्डर {brand} को वापस भेज दिया जाएगा। धन्यवाद।",
        "ta": "முடிந்தது. உங்கள் ஆர்டர் {brand} க்கு திருப்பி அனுப்பப்படும். நன்றி.",
    },
    "done_stop": {
        "en": "You will not be contacted again about this order. Goodbye.",
        "hi": "इस ऑर्डर के बारे में आपसे दोबारा संपर्क नहीं किया जाएगा। नमस्ते।",
        "ta": "இந்த ஆர்டர் பற்றி மீண்டும் தொடர்பு கொள்ள மாட்டோம். நன்றி.",
    },
    "pending": {
        "en": "Your request is noted and is being confirmed. We will message you. Thank you.",
        "hi": "आपका अनुरोध दर्ज हो गया है और पुष्टि हो रही है। हम आपको संदेश भेजेंगे। धन्यवाद।",
        "ta": "உங்கள் கோரிக்கை பதிவு செய்யப்பட்டது. உறுதியானதும் செய்தி அனுப்புவோம். நன்றி.",
    },
    "failed": {
        "en": "Sorry, we could not complete that. Our team will contact you. Goodbye.",
        "hi": "क्षमा करें, यह पूरा नहीं हो पाया। हमारी टीम आपसे संपर्क करेगी।",
        "ta": "மன்னிக்கவும், இதை முடிக்க முடியவில்லை. எங்கள் குழு தொடர்பு கொள்ளும்.",
    },
    "no_input": {
        "en": "We did not receive a response. Our team will contact you. Goodbye.",
        "hi": "हमें कोई जवाब नहीं मिला। हमारी टीम आपसे संपर्क करेगी।",
        "ta": "பதில் கிடைக்கவில்லை. எங்கள் குழு தொடர்பு கொள்ளும்.",
    },
}


def enabled() -> bool:
    return settings.voice_enabled and bool(SID and TOKEN and FROM and TO_VERIFIED and settings.public_base_url)


def vlang(lang: str | None) -> str:
    return "hi" if lang in ("hi", "hinglish") else ("ta" if lang == "ta" else "en")


def offer(now=None) -> tuple[date, str] | None:
    """Option 1: the next valid day after today, earliest open slot."""
    now = now or now_ist()
    for d in valid_days(now):
        if d == now.date():
            continue
        slots = valid_slots(d, now)
        if slots:
            return d, slots[0]
    return None


def say(key: str, lang: str | None, **kw) -> str:
    lg = vlang(lang)
    return V[key][lg].format(**kw)


def spoken_day(d: date, lang: str | None) -> str:
    lg = vlang(lang)
    if lg == "en":
        return f"{WEEKDAY_SPOKEN['en'][d.weekday()]} {d.day} {d.strftime('%B')}"
    return f"{WEEKDAY_SPOKEN[lg][d.weekday()]} {d.day}"


def twiml_say(text: str, lang: str | None) -> str:
    language, voice = VOICES.get(vlang(lang), VOICES["en"])
    return f'<Say language="{language}" voice="{voice}">{escape(text)}</Say>'


def twiml(body: str) -> str:
    return f'<?xml version="1.0" encoding="UTF-8"?><Response>{body}</Response>'


def valid_signature(url: str, params: dict, signature: str) -> bool:
    """Twilio: base64(HMAC-SHA1(auth_token, url + concat(sorted key+value)))."""
    if not TOKEN:
        return False
    data = url + "".join(k + params[k] for k in sorted(params))
    mac = hmac.new(TOKEN.encode(), data.encode(), hashlib.sha1).digest()
    return hmac.compare_digest(base64.b64encode(mac).decode(), signature or "")


async def place_call(token: str) -> str:
    """Start the call. Always to the verified test number, never to the feed number."""
    url = f"{settings.public_base_url}/voice/twiml/{token}"
    async with httpx.AsyncClient(timeout=15) as http:
        r = await http.post(f"https://api.twilio.com/2010-04-01/Accounts/{SID}/Calls.json",
                            auth=(SID, TOKEN), data={"To": TO_VERIFIED, "From": FROM, "Url": url, "Method": "POST"})
    r.raise_for_status()
    return r.json().get("sid", "")


def is_due_day_ok(d: date, slot: str) -> bool:
    return day_error(d, slot=slot) is None
