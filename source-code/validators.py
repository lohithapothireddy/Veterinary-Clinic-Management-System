"""Server-side validation helpers (no Flask or database dependency).

Every function either returns a cleaned value or raises ValidationError with a
message that names the field, so the user knows exactly what to correct.
"""
import math
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation


class ValidationError(ValueError):
    """Raised when submitted data is missing or invalid."""


PHONE_RE = re.compile(r'^\+?\d{7,15}$')
EMAIL_RE = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')


def text(value, label, *, required=False, max_len=250):
    value = (value or '').strip()
    if not value:
        if required:
            raise ValidationError(f'{label} is required.')
        return None
    if len(value) > max_len:
        raise ValidationError(f'{label} must be at most {max_len} characters.')
    return value


def phone(value, label='Phone', *, required=True):
    value = text(value, label, required=required, max_len=30)
    if value is None:
        return None
    compact = re.sub(r'[\s\-()]', '', value)
    if not PHONE_RE.match(compact):
        raise ValidationError(f'{label} must contain 7 to 15 digits (a leading + is allowed).')
    return compact


def email(value, label='Email', *, required=False):
    value = text(value, label, required=required, max_len=120)
    if value is None:
        return None
    if not EMAIL_RE.match(value):
        raise ValidationError(f'{label} must be a valid email address.')
    return value.lower()


def integer(value, label, *, minimum=None, maximum=None, required=True, default=None):
    raw = str(value if value is not None else '').strip()
    if raw == '':
        if required:
            raise ValidationError(f'{label} is required.')
        return default
    try:
        number = int(raw)
    except ValueError:
        raise ValidationError(f'{label} must be a whole number.') from None
    if minimum is not None and number < minimum:
        raise ValidationError(f'{label} must be at least {minimum}.')
    if maximum is not None and number > maximum:
        raise ValidationError(f'{label} must be at most {maximum}.')
    return number


def money(value, label, *, minimum=0, maximum=10_000_000, required=True, default=None):
    raw = str(value if value is not None else '').strip()
    if raw == '':
        if required:
            raise ValidationError(f'{label} is required.')
        return default
    try:
        number = Decimal(raw)
    except InvalidOperation:
        raise ValidationError(f'{label} must be a number.') from None
    if not number.is_finite():
        raise ValidationError(f'{label} must be a number.')
    number = round(float(number), 2)
    if math.isnan(number) or number < minimum:
        raise ValidationError(f'{label} must be at least {minimum}.')
    if number > maximum:
        raise ValidationError(f'{label} is too large.')
    return number


def choice(value, label, allowed, *, required=True, default=None):
    value = (value or '').strip()
    if not value:
        if required:
            raise ValidationError(f'{label} is required.')
        return default
    if value not in allowed:
        raise ValidationError(f'{label} must be one of: {", ".join(allowed)}.')
    return value


def parse_date(value, label, *, required=True):
    value = (value or '').strip()
    if not value:
        if required:
            raise ValidationError(f'{label} is required.')
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValidationError(f'{label} must be a valid date.') from None


def parse_datetime(value, label):
    value = (value or '').strip()
    if not value:
        raise ValidationError(f'{label} is required.')
    try:
        return datetime.fromisoformat(value).replace(second=0, microsecond=0)
    except ValueError:
        raise ValidationError(f'{label} must be a valid date and time.') from None


def password(value, label='Password'):
    value = value or ''
    if len(value) < 8:
        raise ValidationError(f'{label} must be at least 8 characters.')
    if len(value) > 128:
        raise ValidationError(f'{label} must be at most 128 characters.')
    if not (re.search(r'[A-Za-z]', value) and re.search(r'\d', value)):
        raise ValidationError(f'{label} must contain at least one letter and one digit.')
    return value
