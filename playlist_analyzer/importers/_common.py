"""Shared helpers for playlist and audio library importers."""

import re
from typing import Dict, Optional, Tuple

from ..analysis import round_half_up
from ..keys import CamelotKey, KeyParseError, parse_key
from ..parsers import MIN_BPM, MAX_BPM

# Open Key notation (Traktor / Rekordbox option): 1m..12m (minor), 1d..12d (major).
# 1d = C major = 8B; 1m = A minor = 8A.
_OPEN_KEY_RE = re.compile(r"^0?(1[0-2]|[1-9])\s*([mMdD])$")

# Explicit energy hints commonly written in DJ Comments / TXXX frames:
# e.g. "Energy 7", "Energy: 8.5", "energy=6", "E7", "7/10".
_COMMENT_ENERGY_PATTERNS = (
    re.compile(r"\benergy\s*[:=\-]?\s*(\d+(?:\.\d+)?)(?:\s*/\s*(10|100))?", re.I),
    re.compile(r"(?:^|[\s|,;\[\(])E(\d(?:\.\d+)?|10)(?:$|[\s|,;\]\)])"),
    re.compile(r"\b(\d+(?:\.\d+)?)\s*/\s*10\b"),
)

_PAREN_NOISE_RE = re.compile(
    r"\s*[\(\[](?:feat\.?|ft\.?|remaster(?:ed)?|radio edit|extended mix|original mix|clean|explicit|deluxe|bonus track)[^\)\]]*[\)\]]",
    re.I,
)
_FEAT_RE = re.compile(r"\s+(?:feat\.?|ft\.?|featuring)\s+.*$", re.I)
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def parse_dj_key(text) -> CamelotKey:
    """Parse Camelot, musical, or Open Key notation into a :class:`CamelotKey`."""
    if text is None:
        raise KeyParseError("key is missing")
    raw = str(text).strip()
    if not raw:
        raise KeyParseError("key is empty")
    match = _OPEN_KEY_RE.match(raw)
    if match:
        num = int(match.group(1))
        letter = match.group(2).lower()
        camelot_num = ((num + 6) % 12) + 1
        return CamelotKey(camelot_num, "A" if letter == "m" else "B")
    return parse_key(raw)


def parse_energy_from_comment(comment: Optional[str]) -> Optional[float]:
    """Extract an explicit energy value (0-10 scale) from a DJ comment string."""
    if not comment:
        return None
    text = str(comment)
    for pattern in _COMMENT_ENERGY_PATTERNS:
        m = pattern.search(text)
        if not m:
            continue
        val = float(m.group(1))
        denom = m.group(2) if m.lastindex and m.lastindex >= 2 else None
        if denom == "100" or val > 10.0:
            if val <= 100.0:
                val = val / 10.0
            else:
                continue
        elif 0.0 < val <= 1.0 and denom is None and "energy" in m.group(0).lower() and "." in m.group(1):
            val = val * 10.0
        if 0.0 <= val <= 10.0:
            return round_half_up(val, 2)
    return None


def estimate_energy(
    explicit_energy: Optional[float] = None,
    comment: Optional[str] = None,
    rating: Optional[float] = None,
    bpm: Optional[float] = None,
) -> Tuple[float, str]:
    """Resolve track energy on a 0-10 scale, returning ``(value, source)``.

    Precedence:
      1. ``explicit_energy`` tag (rescaled if 0-1 or 0-100)
      2. Energy marker in ``comment`` (e.g. ``Energy 7``, ``E8``, ``7/10``)
      3. Track ``rating`` (Rekordbox 0-255 or 0-5 stars -> 2-10)
      4. BPM-based heuristic (70-150 BPM -> 2.0-9.0, clamped to 1.0-10.0)
    """
    if explicit_energy is not None:
        val = float(explicit_energy)
        if 0.0 <= val <= 1.0:
            # Caller may pass raw 0-10; only treat fractional <= 1 with explicit caller knowledge.
            # Keep raw value; playlist-level normalisation handles 0-1 vs 0-10 when uniform,
            # or clamp directly here for mixed metadata sources.
            pass
        if val > 10.0 and val <= 100.0:
            val = val / 10.0
        if 0.0 <= val <= 10.0:
            return round_half_up(val, 2), "tag"

    from_comment = parse_energy_from_comment(comment)
    if from_comment is not None:
        return from_comment, "comment"

    if rating is not None:
        r = float(rating)
        if r > 0:
            stars = (r / 51.0) if r > 5.0 else r
            stars = min(5.0, max(0.5, stars))
            return round_half_up(min(10.0, max(1.0, stars * 2.0)), 2), "rating"

    if bpm is not None and MIN_BPM <= bpm <= MAX_BPM:
        # Linear map: 70 BPM -> 2.0, 150 BPM -> 9.0, clamped 1.0..10.0.
        est = 2.0 + (float(bpm) - 70.0) * (7.0 / 80.0)
        return round_half_up(min(10.0, max(1.0, est)), 1), "bpm"

    return 5.0, "default"


def normalize_text_token(text: str) -> str:
    """Normalize a title or artist string for resilient cross-source matching."""
    cleaned = _PAREN_NOISE_RE.sub("", str(text or ""))
    cleaned = _FEAT_RE.sub("", cleaned)
    return _NON_ALNUM_RE.sub(" ", cleaned.lower()).strip()


def normalize_match_key(artist: str, title: str) -> Tuple[str, str]:
    """Return a normalized ``(artist, title)`` pair for metadata matching."""
    primary_artist = str(artist or "").split(",")[0]
    return normalize_text_token(primary_artist), normalize_text_token(title)


def build_metadata_index(tracks) -> Dict[Tuple[str, str], object]:
    """Index Track objects by normalized (artist, title) and title-only fallback."""
    index = {}
    for track in tracks:
        key = normalize_match_key(track.artist, track.title)
        index.setdefault(key, track)
        full_key = (normalize_text_token(track.artist), normalize_text_token(track.title))
        index.setdefault(full_key, track)
        title_only = ("", normalize_text_token(track.title))
        # Only keep unique title fallback; mark collisions with None
        if title_only not in index:
            index[title_only] = track
        elif index[title_only] is not track:
            index[title_only] = None
    return index


def lookup_metadata(index: Dict[Tuple[str, str], object], artist: str, title: str):
    """Look up a matching Track from an index built by :func:`build_metadata_index`."""
    for key in (
        (normalize_text_token(artist), normalize_text_token(title)),
        normalize_match_key(artist, title),
        ("", normalize_text_token(title)),
    ):
        found = index.get(key)
        if found is not None:
            return found
    return None
