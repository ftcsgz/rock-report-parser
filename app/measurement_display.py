"""Recover source decimal text for display in the query column's normalized unit."""
from decimal import Decimal, InvalidOperation
import json
import math
import re

from app.field_units import split_heading, unit_info, unit_token
from app.parsing.headings import measurement_pair


_ATOM = r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?'
_MEASUREMENT = re.compile(rf'({_ATOM})(?:\s*(?:[~～至–—-])\s*({_ATOM}))?\s*(.*?)')
_LIMIT = re.compile(rf'(?:<=|>=|[<>≤≥＜＞≦≧~～≈])\s*({_ATOM})')
_SIZE = re.compile(rf'({_ATOM})\s*[*×]\s*({_ATOM})')


def _scaled_text(token, places):
    if places == 0:
        return token
    sign, digits, exponent = Decimal(token).as_tuple()
    if abs(exponent) > 320:
        raise ValueError('exponent outside display bounds')
    # Moving the decimal point directly preserves trailing zeroes and long mantissas.
    scaled = Decimal((sign, digits, exponent + places))
    return str(scaled) if 'e' in token.lower() else format(scaled, 'f')


def converted_expression(text, label, unit, original_unit, factor):
    """Scale the explicit number(s) without interpreting a limit, bin or size as a point."""
    if not text or len(text) > 320 or not original_unit or not unit:
        return text
    match = _LIMIT.fullmatch(text)
    if not match:
        match = _SIZE.fullmatch(text)
        if not match or split_heading(label)[0] not in ('大小', '尺寸') or unit_info(unit)[0] != 'length':
            return text
    source_dim, _, source_factor = unit_info(original_unit)
    target_dim, _, target_factor = unit_info(unit)
    if source_dim.startswith('unknown:') or source_dim != target_dim:
        return text
    try:
        known = Decimal(str(source_factor)) / Decimal(str(target_factor))
        if known == 1 or known != Decimal(str(factor)):
            return text
        scale = known.normalize().as_tuple()
        if scale.sign or scale.digits != (1,) or abs(scale.exponent) > 16:
            return text
        # Replace only captured numeric tokens. Keep the source's actual operator and spacing.
        for index in reversed(range(1, len(match.groups()) + 1)):
            start, end = match.span(index)
            text = text[:start] + _scaled_text(match[index], scale.exponent) + text[end:]
        return text
    except (InvalidOperation, ValueError, OverflowError):
        return match[0]


def source_display(row):
    """Only use a spelling that reproduces the existing, qualified normalized value."""
    source = '' if row.source_text is None else str(row.source_text).strip()
    if not source or len(source) > 320:
        return None
    if '=' in source:
        assignment = measurement_pair(source)
        if not assignment or (assignment[2] and unit_token(assignment[2]) != unit_token(row.source_unit)):
            return None
        source = assignment[1]
    match = _MEASUREMENT.fullmatch(source)
    if not match:
        return None
    low, high, suffix = match.groups()
    if suffix and unit_token(suffix) != unit_token(row.source_unit):
        return None
    if (high is not None) != (row.value_type == 'range'):
        return None
    try:
        factor = Decimal(str(row.source_factor))
        scale = factor.normalize().as_tuple()
        if not factor.is_finite() or scale.sign or scale.digits != (1,) or abs(scale.exponent) > 16:
            return None
        # text_value is the projection's normalized numeric representation, before
        # MySQL FLOAT storage. Compare in the parser's own arithmetic.
        projected = json.loads(row.text_value) if high is not None else row.text_value
        expected = [projected['min'], projected['max']] if high is not None else [projected]
        tokens = [low, high] if high is not None else [low]
        rendered = []
        for token, normalized in zip(tokens, expected):
            canonical = float(token) * float(factor)
            if not math.isfinite(canonical) or canonical != float(normalized):
                return None
            rendered.append(_scaled_text(token, scale.exponent))
        return {'min': rendered[0], 'max': rendered[1]} if high is not None else rendered[0]
    except (InvalidOperation, ValueError, OverflowError, KeyError, TypeError):
        return None
