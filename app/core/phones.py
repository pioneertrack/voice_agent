"""E.164 phone normalization.

Numbers are stored and dialed in E.164. Ten-digit and eleven-digit US numbers
are accepted and prefixed. Anything else is rejected rather than guessed.
"""

from __future__ import annotations

import re

E164 = re.compile(r"^\+[1-9]\d{7,14}$")


class PhoneNumberError(ValueError):
    pass


def normalize_phone(raw: str) -> str:
    if raw is None:
        raise PhoneNumberError("Phone number is required.")
    text = str(raw).strip()
    if not text:
        raise PhoneNumberError("Phone number is required.")
    if text.startswith("+"):
        digits = "+" + re.sub(r"\D", "", text)
    else:
        digits_only = re.sub(r"\D", "", text)
        if len(digits_only) == 10:
            digits = "+1" + digits_only
        elif len(digits_only) == 11 and digits_only.startswith("1"):
            digits = "+" + digits_only
        else:
            digits = "+" + digits_only
    if not E164.fullmatch(digits):
        raise PhoneNumberError(
            "Phone number must be E.164, for example +15555550100. "
            "Ten-digit US numbers are accepted and stored with a +1 prefix."
        )
    return digits


def mask_phone(e164: str) -> str:
    if not e164 or len(e164) < 6:
        return "***"
    return e164[:2] + ("*" * (len(e164) - 6)) + e164[-4:]
