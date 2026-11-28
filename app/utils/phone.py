import re
import pandas as pd


def normalize_phone(raw_phone):
    """
    Normalizes Brazilian phone numbers to digits with country code 55.
    Examples:
      '(11) 99419-2730' -> '5511994192730'
      '+55 11 4123-4567' -> '551141234567'
    Returns None if invalid.
    """
    if raw_phone is None or pd.isna(raw_phone):
        return None

    text = str(raw_phone).strip()
    if not text or "in progress" in text.lower():
        return None

    # If multiple phones separated by comma/slash, grab first
    first_part = re.split(r"[,;/|]", text)[0]
    digits = re.sub(r"\D", "", first_part)

    if not digits:
        return None

    # Strip leading zeros (e.g., 011999998888 -> 11999998888)
    digits = digits.lstrip("0")

    # Add 55 if local DDD + number (10 or 11 digits)
    if len(digits) in (10, 11):
        digits = "55" + digits

    # Valid BR phone with DDI 55 has 12 (landline) or 13 (mobile) digits
    if digits.startswith("55") and len(digits) in (12, 13):
        return digits

    # Fallback if international or unusual format >= 10 digits
    if len(digits) >= 10:
        return digits

    return None


def format_phone_display(phone_digits):
    if not phone_digits:
        return "-"
    d = re.sub(r"\D", "", str(phone_digits))
    if d.startswith("55") and len(d) == 13:
        return f"({d[2:4]}) {d[4:9]}-{d[9:]}"
    if d.startswith("55") and len(d) == 12:
        return f"({d[2:4]}) {d[4:8]}-{d[8:]}"
    return str(phone_digits)


def is_mobile_phone(phone_digits):
    if not phone_digits:
        return False
    d = re.sub(r"\D", "", str(phone_digits))
    return d.startswith("55") and len(d) == 13 and d[4] == "9"
