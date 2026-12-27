"""PII masking for anything that leaves the process (LLM) or lands in logs."""
from __future__ import annotations

import hashlib
import re

from app.agent.address import parse_address

PHONE_RE = re.compile(r"(?:\+?91[\s-]?)?(?<!\d)[6-9]\d{4}[\s-]?\d{5}(?!\d)")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
PIN_RE = re.compile(r"(?<!\d)\d{3}\s?\d{2,3}(?!\d)")
HOUSE_RE = re.compile(r"\b(?:flat|house|h\.?\s?no\.?|plot|door|room|apt|#|no\.?)\s*[:\-]?\s*[\w/-]*\d[\w/-]*", re.I)


def mask(text: str, known: dict | None = None) -> str:
    """Replace phone, name, address and pincode with tokens. `known` holds values from the shipment."""
    out = text
    known = known or {}
    # known values first (exact, case-insensitive)
    for token, vals in (("[PHONE]", known.get("phones", [])), ("[ADDRESS]", known.get("addresses", [])),
                        ("[PINCODE]", known.get("pincodes", [])), ("[NAME]", known.get("names", []))):
        for v in sorted({str(x) for x in vals if x and len(str(x)) >= 3}, key=len, reverse=True):
            out = re.sub(re.escape(v), token, out, flags=re.I)
    # parsed address parts from the message itself
    parsed = parse_address(out)
    for k in ("line1", "landmark"):
        v = parsed.get(k)
        if v and len(v) >= 3:
            out = out.replace(v, "[ADDRESS]")
    out = PHONE_RE.sub("[PHONE]", out)
    out = EMAIL_RE.sub("[EMAIL]", out)
    out = HOUSE_RE.sub("[ADDRESS]", out)
    out = PIN_RE.sub("[PINCODE]", out)
    return out


def known_values(shipment: dict) -> dict:
    cust = shipment.get("customer") or {}
    addr = shipment.get("address") or {}
    names = []
    name = cust.get("name") or ""
    if name:
        names.append(name)
        names.extend(p for p in name.split() if len(p) >= 3)
    phones = [cust.get("phone"), cust.get("alt_phone")]
    phones += [re.sub(r"\D", "", p)[-10:] for p in phones if p]
    addresses = [addr.get(k) for k in ("line1", "line2", "landmark", "address")]
    return {"names": names, "phones": phones, "addresses": addresses, "pincodes": [addr.get("pincode")]}


def phone_hash(phone: str | None) -> str | None:
    if not phone:
        return None
    digits = re.sub(r"\D", "", phone)[-10:]
    if not digits:
        return None
    return hashlib.sha256(("ndr-optout:" + digits).encode()).hexdigest()
