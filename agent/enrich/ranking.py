"""Which job titles can buy development work, best first."""

import re

TITLE_TIERS = [
    re.compile(r"\b(co-?founder|founder|ceo|chief executive|owner|managing director)\b", re.I),
    re.compile(r"\b(cto|chief technology|chief product|cpo|coo|president)\b", re.I),
    re.compile(
        r"\b(vp|vice president|head|director)\b.*\b(engineering|product|tech|digital)", re.I
    ),
]


def title_tier(title: str) -> int:
    """0 for founders / CEOs, then CTO-level, then engineering heads; the
    number of tiers for every other title."""
    return next((i for i, rx in enumerate(TITLE_TIERS) if rx.search(title)), len(TITLE_TIERS))


def is_buyer(role: str | None) -> bool:
    return bool(role) and title_tier(role or "") < len(TITLE_TIERS)
