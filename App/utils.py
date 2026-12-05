import re


def normalize_kenyan_phone(raw):
    """Return a Kenyan mobile number as 2547XXXXXXXX (or 2541XXXXXXXX),
    or None if it isn't a valid one. Accepts 0712 345 678, +254 712 345 678,
    254712345678, 712345678 and similar."""
    digits = re.sub(r'\D', '', raw or '')          # drop spaces, dashes, plus signs, brackets

    if digits.startswith('00254'):                 # international prefix, e.g. 00254712...
        digits = digits[2:]

    if digits.startswith('254'):
        national = digits[3:]
    elif digits.startswith('0'):
        national = digits[1:]
    else:
        national = digits

    if re.fullmatch(r'[17]\d{8}', national):       # 7XXXXXXXX or 1XXXXXXXX
        return '254' + national
    return None