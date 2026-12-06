"""Pure-Python audio metadata reader for MP3 (ID3v2/v1), FLAC, and M4A/MP4.

Zero external dependencies: reads embedded BPM, key, title, artist, genre,
duration, comment, rating, and energy tags directly from binary audio files.
"""

import os
import re
import struct
from dataclasses import dataclass
from typing import Dict, Optional, Tuple

SUPPORTED_AUDIO_EXTENSIONS = (".mp3", ".flac", ".m4a", ".mp4")

_ID3_GENRE_PREFIX_RE = re.compile(r"^\(\d+\)\s*")


@dataclass
class AudioTags:
    """Raw tags extracted from an audio file on disk."""

    path: str
    container: str
    title: Optional[str] = None
    artist: Optional[str] = None
    key: Optional[str] = None
    bpm: Optional[float] = None
    energy: Optional[float] = None
    duration: Optional[float] = None
    genre: Optional[str] = None
    comment: Optional[str] = None
    rating: Optional[float] = None


def _synchsafe_to_int(data: bytes) -> int:
    return (
        ((data[0] & 0x7F) << 21)
        | ((data[1] & 0x7F) << 14)
        | ((data[2] & 0x7F) << 7)
        | (data[3] & 0x7F)
    )


def _decode_id3_text(encoding: int, payload: bytes) -> str:
    if not payload:
        return ""
    if encoding == 0:
        text = payload.decode("latin-1", errors="replace")
    elif encoding == 1:
        if payload.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = payload.decode("utf-16", errors="replace")
        else:
            text = payload.decode("utf-16-le", errors="replace")
    elif encoding == 2:
        text = payload.decode("utf-16-be", errors="replace")
    elif encoding == 3:
        text = payload.decode("utf-8", errors="replace")
    else:
        text = payload.decode("latin-1", errors="replace")
    return text.rstrip("\x00").strip()


def _split_id3_null(encoding: int, payload: bytes) -> Tuple[bytes, bytes]:
    """Split a null-terminated ID3 string into ``(head, tail)``."""
    if encoding in (1, 2):
        # UTF-16 null terminator is two 0x00 bytes on a 2-byte boundary.
        i = 0
        limit = len(payload) - 1
        while i < limit:
            if payload[i] == 0 and payload[i + 1] == 0:
                return payload[:i], payload[i + 2 :]
            i += 2
        return payload, b""
    idx = payload.find(b"\x00")
    if idx < 0:
        return payload, b""
    return payload[:idx], payload[idx + 1 :]


def _parse_float_maybe(text: Optional[str]) -> Optional[float]:
    if not text:
        return None
    cleaned = str(text).strip().replace(",", ".")
    if not cleaned:
        return None
    try:
        return float(cleaned)
    except ValueError:
        m = re.search(r"(\d+(?:\.\d+)?)", cleaned)
        return float(m.group(1)) if m else None


def _read_id3v2(data: bytes) -> Dict[str, object]:
    """Parse ID3v2.2 / v2.3 / v2.4 header and frames from file bytes."""
    out: Dict[str, object] = {}
    if len(data) < 10 or data[:3] != b"ID3":
        return out

    major, _minor, flags = data[3], data[4], data[5]
    if major not in (2, 3, 4):
        return out
    tag_size = _synchsafe_to_int(data[6:10])
    tag_end = min(len(data), 10 + tag_size)
    tag_body = data[10:tag_end]

    if major == 3 and (flags & 0x80):
        tag_body = tag_body.replace(b"\xff\x00", b"\xff")

    pos = 0
    # Extended header
    if (flags & 0x40) and len(tag_body) >= 4:
        if major == 3:
            ext_size = struct.unpack(">I", tag_body[0:4])[0]
            pos = 4 + ext_size
        elif major == 4:
            ext_size = _synchsafe_to_int(tag_body[0:4])
            pos = ext_size

    comments = []
    txxx: Dict[str, str] = {}

    while pos < len(tag_body):
        if tag_body[pos] == 0:
            break  # padding
        if major == 2:
            if pos + 6 > len(tag_body):
                break
            frame_id = tag_body[pos : pos + 3].decode("latin-1", errors="ignore")
            frame_size = (
                (tag_body[pos + 3] << 16)
                | (tag_body[pos + 4] << 8)
                | tag_body[pos + 5]
            )
            frame_flags = 0
            pos += 6
        else:
            if pos + 10 > len(tag_body):
                break
            frame_id = tag_body[pos : pos + 4].decode("latin-1", errors="ignore")
            if major == 4:
                frame_size = _synchsafe_to_int(tag_body[pos + 4 : pos + 8])
            else:
                frame_size = struct.unpack(">I", tag_body[pos + 4 : pos + 8])[0]
            frame_flags = struct.unpack(">H", tag_body[pos + 8 : pos + 10])[0]
            pos += 10

        if frame_size <= 0 or pos + frame_size > len(tag_body):
            break
        raw_frame = tag_body[pos : pos + frame_size]
        pos += frame_size

        if major == 4:
            if frame_flags & 0x0002:
                raw_frame = raw_frame.replace(b"\xff\x00", b"\xff")
            if (frame_flags & 0x0001) and len(raw_frame) >= 4:
                raw_frame = raw_frame[4:]

        if frame_id in ("TIT2", "TT2") and raw_frame:
            out.setdefault("title", _decode_id3_text(raw_frame[0], raw_frame[1:]))
        elif frame_id in ("TPE1", "TP1") and raw_frame:
            out.setdefault("artist", _decode_id3_text(raw_frame[0], raw_frame[1:]))
        elif frame_id in ("TBPM", "TBP") and raw_frame:
            bpm_val = _parse_float_maybe(_decode_id3_text(raw_frame[0], raw_frame[1:]))
            if bpm_val is not None:
                out.setdefault("bpm", bpm_val)
        elif frame_id in ("TKEY", "TKE") and raw_frame:
            key_val = _decode_id3_text(raw_frame[0], raw_frame[1:])
            if key_val:
                out.setdefault("key", key_val)
        elif frame_id in ("TCON", "TCO") and raw_frame:
            genre_raw = _decode_id3_text(raw_frame[0], raw_frame[1:])
            genre_clean = _ID3_GENRE_PREFIX_RE.sub("", genre_raw).strip()
            if genre_clean:
                out.setdefault("genre", genre_clean)
        elif frame_id in ("TLEN", "TLN") and raw_frame:
            ms_val = _parse_float_maybe(_decode_id3_text(raw_frame[0], raw_frame[1:]))
            if ms_val is not None and ms_val > 0:
                out.setdefault("duration", ms_val / 1000.0)
        elif frame_id in ("COMM", "COM") and len(raw_frame) >= 4:
            enc = raw_frame[0]
            # raw_frame[1:4] is 3-byte language code
            _desc, body = _split_id3_null(enc, raw_frame[4:])
            text = _decode_id3_text(enc, body)
            if text:
                comments.append(text)
        elif frame_id in ("TXXX", "TXX") and len(raw_frame) >= 2:
            enc = raw_frame[0]
            desc_b, val_b = _split_id3_null(enc, raw_frame[1:])
            desc = _decode_id3_text(enc, desc_b).lower().replace(" ", "").replace("_", "")
            val = _decode_id3_text(enc, val_b)
            if desc and val:
                txxx[desc] = val
        elif frame_id == "POPM":
            null_idx = raw_frame.find(b"\x00")
            if null_idx >= 0 and null_idx + 1 < len(raw_frame):
                rating_byte = raw_frame[null_idx + 1]
                if rating_byte > 0:
                    out.setdefault("rating", float(rating_byte))

    if comments:
        out["comment"] = " | ".join(comments)

    # User-defined TXXX fallbacks (Mixed In Key, Rekordbox, Serato, Traktor)
    for k in ("energy", "energylevel", "energyscore"):
        if k in txxx:
            val = _parse_float_maybe(txxx[k])
            if val is not None:
                out.setdefault("energy", val)
                break
    for k in ("initialkey", "key", "camelot", "tonality"):
        if k in txxx and "key" not in out:
            out["key"] = txxx[k]
            break
    for k in ("bpm", "tempo"):
        if k in txxx and "bpm" not in out:
            val = _parse_float_maybe(txxx[k])
            if val is not None:
                out["bpm"] = val
                break

    return out


def _read_id3v1(data: bytes) -> Dict[str, object]:
    """Read trailing 128-byte ID3v1 tag if present."""
    if len(data) < 128 or data[-128:-125] != b"TAG":
        return {}
    block = data[-128:]
    title = block[3:33].rstrip(b"\x00 ").decode("latin-1", errors="replace").strip()
    artist = block[33:63].rstrip(b"\x00 ").decode("latin-1", errors="replace").strip()
    comment = block[97:125].rstrip(b"\x00 ").decode("latin-1", errors="replace").strip()
    out: Dict[str, object] = {}
    if title:
        out["title"] = title
    if artist:
        out["artist"] = artist
    if comment:
        out["comment"] = comment
    return out


def _read_flac(data: bytes) -> Dict[str, object]:
    """Parse FLAC STREAMINFO and VORBIS_COMMENT metadata blocks."""
    out: Dict[str, object] = {}
    if len(data) < 8 or data[:4] != b"fLaC":
        return out

    pos = 4
    while pos + 4 <= len(data):
        header_byte = data[pos]
        is_last = bool(header_byte & 0x80)
        block_type = header_byte & 0x7F
        block_len = (data[pos + 1] << 16) | (data[pos + 2] << 8) | data[pos + 3]
        pos += 4
        if pos + block_len > len(data):
            break
        block = data[pos : pos + block_len]
        pos += block_len

        if block_type == 0 and len(block) >= 18:
            # STREAMINFO: bytes 10..18 pack sample_rate(20) | channels(3) | bps(5) | total_samples(36)
            packed = struct.unpack(">Q", block[10:18])[0]
            sample_rate = (packed >> 44) & 0xFFFFF
            total_samples = packed & 0xFFFFFFFFF
            if sample_rate > 0 and total_samples > 0:
                out["duration"] = total_samples / float(sample_rate)

        elif block_type == 4 and len(block) >= 8:
            # VORBIS_COMMENT
            vpos = 0
            vendor_len = struct.unpack("<I", block[vpos : vpos + 4])[0]
            vpos += 4 + vendor_len
            if vpos + 4 > len(block):
                continue
            comment_count = struct.unpack("<I", block[vpos : vpos + 4])[0]
            vpos += 4
            comments: Dict[str, list] = {}
            for _ in range(comment_count):
                if vpos + 4 > len(block):
                    break
                clen = struct.unpack("<I", block[vpos : vpos + 4])[0]
                vpos += 4
                if vpos + clen > len(block):
                    break
                entry = block[vpos : vpos + clen].decode("utf-8", errors="replace")
                vpos += clen
                if "=" in entry:
                    k, v = entry.split("=", 1)
                    norm_k = k.strip().lower().replace(" ", "").replace("_", "")
                    comments.setdefault(norm_k, []).append(v.strip())

            def first(*keys):
                for k in keys:
                    vals = comments.get(k)
                    if vals and vals[0]:
                        return vals[0]
                return None

            title = first("title")
            artist = first("artist", "albumartist")
            key = first("initialkey", "key", "tonality", "camelot", "musicalkey")
            bpm = _parse_float_maybe(first("bpm", "tempo", "tbpm"))
            energy = _parse_float_maybe(first("energy", "energylevel", "energyscore"))
            genre = first("genre")
            comment = first("comment", "description")
            rating = _parse_float_maybe(first("rating", "fmpsrating"))

            if title:
                out["title"] = title
            if artist:
                out["artist"] = artist
            if key:
                out["key"] = key
            if bpm is not None:
                out["bpm"] = bpm
            if energy is not None:
                out["energy"] = energy
            if genre:
                out["genre"] = genre
            if comment:
                out["comment"] = comment
            if rating is not None:
                out["rating"] = rating

        if is_last:
            break

    return out


def _iter_mp4_boxes(data: bytes, start: int, end: int):
    pos = start
    while pos + 8 <= end:
        size = struct.unpack(">I", data[pos : pos + 4])[0]
        box_type = data[pos + 4 : pos + 8]
        header = 8
        if size == 1:
            if pos + 16 > end:
                break
            size = struct.unpack(">Q", data[pos + 8 : pos + 16])[0]
            header = 16
        elif size == 0:
            size = end - pos
        if size < header or pos + size > end:
            break
        yield box_type, pos + header, pos + size
        pos += size


def _extract_mp4_data_payload(data: bytes, start: int, end: int) -> Optional[Tuple[int, bytes]]:
    for box_type, bstart, bend in _iter_mp4_boxes(data, start, end):
        if box_type == b"data" and bend - bstart >= 8:
            type_indicator = struct.unpack(">I", data[bstart : bstart + 4])[0]
            return type_indicator, data[bstart + 8 : bend]
    return None


def _read_mp4(data: bytes) -> Dict[str, object]:
    """Parse M4A/MP4 moov/mvhd duration and udta/meta/ilst tags."""
    out: Dict[str, object] = {}
    if len(data) < 12 or data[4:8] != b"ftyp":
        return out

    moov_range = None
    for btype, bstart, bend in _iter_mp4_boxes(data, 0, len(data)):
        if btype == b"moov":
            moov_range = (bstart, bend)
            break
    if moov_range is None:
        return out

    udta_range = None
    for btype, bstart, bend in _iter_mp4_boxes(data, moov_range[0], moov_range[1]):
        if btype == b"mvhd" and bend - bstart >= 20:
            version = data[bstart]
            if version == 0 and bend - bstart >= 20:
                timescale, duration = struct.unpack(">II", data[bstart + 12 : bstart + 20])
            elif version == 1 and bend - bstart >= 32:
                timescale = struct.unpack(">I", data[bstart + 20 : bstart + 24])[0]
                duration = struct.unpack(">Q", data[bstart + 24 : bstart + 32])[0]
            else:
                timescale, duration = 0, 0
            if timescale > 0 and duration > 0:
                out["duration"] = duration / float(timescale)
        elif btype == b"udta":
            udta_range = (bstart, bend)

    if udta_range is None:
        return out

    meta_range = None
    for btype, bstart, bend in _iter_mp4_boxes(data, udta_range[0], udta_range[1]):
        if btype == b"meta" and bend - bstart >= 4:
            # meta is a FullBox: 4-byte version/flags before child boxes
            meta_range = (bstart + 4, bend)
            break
    if meta_range is None:
        return out

    ilst_range = None
    for btype, bstart, bend in _iter_mp4_boxes(data, meta_range[0], meta_range[1]):
        if btype == b"ilst":
            ilst_range = (bstart, bend)
            break
    if ilst_range is None:
        return out

    for btype, bstart, bend in _iter_mp4_boxes(data, ilst_range[0], ilst_range[1]):
        if btype == b"\xa9nam":
            res = _extract_mp4_data_payload(data, bstart, bend)
            if res:
                out["title"] = res[1].decode("utf-8", errors="replace").strip()
        elif btype == b"\xa9ART":
            res = _extract_mp4_data_payload(data, bstart, bend)
            if res:
                out["artist"] = res[1].decode("utf-8", errors="replace").strip()
        elif btype == b"\xa9gen":
            res = _extract_mp4_data_payload(data, bstart, bend)
            if res:
                out["genre"] = res[1].decode("utf-8", errors="replace").strip()
        elif btype == b"\xa9cmt":
            res = _extract_mp4_data_payload(data, bstart, bend)
            if res:
                out["comment"] = res[1].decode("utf-8", errors="replace").strip()
        elif btype == b"tmpo":
            res = _extract_mp4_data_payload(data, bstart, bend)
            if res:
                raw = res[1]
                if len(raw) == 2:
                    out["bpm"] = float(struct.unpack(">H", raw)[0])
                elif len(raw) == 4:
                    out["bpm"] = float(struct.unpack(">I", raw)[0])
                elif len(raw) == 1:
                    out["bpm"] = float(raw[0])
                else:
                    val = _parse_float_maybe(raw.decode("utf-8", errors="replace"))
                    if val is not None:
                        out["bpm"] = val
        elif btype == b"----":
            atom_name = None
            atom_val = None
            for sub_type, sstart, send in _iter_mp4_boxes(data, bstart, bend):
                if sub_type == b"name" and send - sstart >= 4:
                    atom_name = (
                        data[sstart + 4 : send]
                        .decode("utf-8", errors="replace")
                        .strip()
                        .lower()
                        .replace(" ", "")
                        .replace("_", "")
                    )
                elif sub_type == b"data" and send - sstart >= 8:
                    atom_val = data[sstart + 8 : send].decode("utf-8", errors="replace").strip()
            if atom_name and atom_val:
                if atom_name in ("initialkey", "key", "tonality", "camelot", "musicalkey"):
                    out.setdefault("key", atom_val)
                elif atom_name in ("bpm", "tempo"):
                    val = _parse_float_maybe(atom_val)
                    if val is not None:
                        out.setdefault("bpm", val)
                elif atom_name in ("energy", "energylevel", "energyscore"):
                    val = _parse_float_maybe(atom_val)
                    if val is not None:
                        out.setdefault("energy", val)
                elif atom_name == "comment":
                    out.setdefault("comment", atom_val)

    return out


def _fallback_from_filename(path: str) -> Tuple[str, str]:
    stem = os.path.splitext(os.path.basename(path))[0]
    # Strip leading track numbers like "01 - " or "01. "
    stem = re.sub(r"^\d{1,3}\s*[\.\-_]\s*", "", stem)
    if " - " in stem:
        artist, title = stem.split(" - ", 1)
        return artist.strip(), title.strip()
    return "", stem.strip()


def read_audio_tags(path: str) -> AudioTags:
    """Read embedded metadata from an MP3, FLAC, or M4A/MP4 audio file."""
    with open(path, "rb") as handle:
        data = handle.read()

    ext = os.path.splitext(path)[1].lower()
    parsed: Dict[str, object] = {}
    container = ext.lstrip(".") or "unknown"

    if data[:4] == b"fLaC" or ext == ".flac":
        container = "flac"
        parsed = _read_flac(data)
    elif (len(data) >= 12 and data[4:8] == b"ftyp") or ext in (".m4a", ".mp4"):
        container = "m4a"
        parsed = _read_mp4(data)
    else:
        container = "mp3"
        parsed = _read_id3v2(data)
        v1 = _read_id3v1(data)
        for k, v in v1.items():
            parsed.setdefault(k, v)

    fallback_artist, fallback_title = _fallback_from_filename(path)
    title = str(parsed.get("title") or "").strip() or fallback_title
    artist = str(parsed.get("artist") or "").strip() or fallback_artist

    return AudioTags(
        path=path,
        container=container,
        title=title,
        artist=artist,
        key=str(parsed["key"]).strip() if parsed.get("key") else None,
        bpm=float(parsed["bpm"]) if parsed.get("bpm") is not None else None,
        energy=float(parsed["energy"]) if parsed.get("energy") is not None else None,
        duration=float(parsed["duration"]) if parsed.get("duration") is not None else None,
        genre=str(parsed["genre"]).strip() if parsed.get("genre") else None,
        comment=str(parsed["comment"]).strip() if parsed.get("comment") else None,
        rating=float(parsed["rating"]) if parsed.get("rating") is not None else None,
    )
