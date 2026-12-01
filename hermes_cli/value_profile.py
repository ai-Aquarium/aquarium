"""Value-level column profiling shared by the study paths (auto-ontology Phase 2).

``describe_entity`` and ``_sync_describe`` already count filled and distinct
values per column and list the commonest ones; these helpers derive the two
extra attributes the data dictionary wants from that same data: how unique a
column is (``distinct_ratio``) and which date format its values follow
(``infer_date_format`` — deterministic, no LLM, ported from auto-ontology's
``semantic/date_format.py``).
"""

from __future__ import annotations

import re
from typing import Any, List, Optional


def distinct_ratio(filled: Any, distinct: Any) -> Optional[float]:
    """``distinct / filled`` — near 1.0 marks a key candidate. ``None`` when the
    sample has no filled rows (or the stats query could not run)."""
    try:
        if not filled:
            return None
        return round(float(distinct) / float(filled), 4)
    except (TypeError, ValueError):
        return None


_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_TIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2})?(\.\d+)?(Z|[+-]\d{2}:?\d{2})?$"
)
_SLASH_RE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{2}|\d{4})$")
_DIGITS_RE = re.compile(r"^\d+$")


def _int_str(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and _DIGITS_RE.fullmatch(value.strip()):
        return int(value.strip())
    return None


def infer_date_format(values: List[Any]) -> Optional[str]:
    """The one format every sampled value follows, or ``None``.

    Samples are the column's commonest values, so a unanimous match is good
    evidence. Ambiguous ``d/m/Y`` vs ``m/d/Y`` samples (every part ≤ 12) yield
    ``%d/%m/%Y`` — the day-first convention the ported patterns adopt.
    """
    seen = [v for v in values if v is not None]
    if not seen:
        return None
    texts = [v if isinstance(v, str) else None for v in seen]
    if all(t is not None and _ISO_DATE_RE.fullmatch(t) for t in texts):
        return "%Y-%m-%d"
    if all(t is not None and _ISO_TIME_RE.fullmatch(t) for t in texts):
        return "%Y-%m-%dT%H:%M:%S"
    parts = [_SLASH_RE.fullmatch(t) if t is not None else None for t in texts]
    if all(parts):
        years = {len(m.group(3)) for m in parts}
        if years == {4}:
            first = [int(m.group(1)) for m in parts]
            second = [int(m.group(2)) for m in parts]
            if any(a > 12 for a in first) or not any(b > 12 for b in second):
                return "%d/%m/%Y"
            return "%m/%d/%Y"
        if years == {2}:
            return "%d/%m/%y"
    ints = [_int_str(v) for v in seen]
    if all(i is not None for i in ints):
        digits = [
            v.strip() if isinstance(v, str) else str(i) for v, i in zip(seen, ints)
        ]
        if all(
            946_684_800 <= i <= 4_102_444_800 for i in ints
        ):  # 2000-01-01 .. 2100-01-01
            return "unix_epoch"
        if all(946_684_800_000 <= i <= 4_102_444_800_000 for i in ints):
            return "unix_epoch_ms"
        if all(len(d) == 8 for d in digits):
            return "%Y%m%d"
        if all(len(d) == 6 for d in digits):
            return "%m%d%y"
    return None
