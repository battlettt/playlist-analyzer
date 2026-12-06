"""M3U / M3U8 playlist reader & writer, plus local audio folder scanner.

Reads ``.m3u``/``.m3u8`` playlists and local directories of MP3/FLAC/M4A audio
files, extracts embedded ID3v2 / Vorbis / MP4 tags using pure Python, and
writes reordered ``.m3u8`` playlists preserving track file paths.
"""

import os
import re
import urllib.parse
from typing import Dict, List, Optional, Sequence, Tuple

from ..keys import KeyParseError
from ..models import Playlist, Track
from ..parsers import MAX_BPM, MIN_BPM, PlaylistParseError, RowError, normalise_energy
from ._common import estimate_energy, lookup_metadata, parse_dj_key
from .audio_tags import SUPPORTED_AUDIO_EXTENSIONS, read_audio_tags

_EXTINF_RE = re.compile(r"^#EXTINF:\s*([+-]?\d+(?:\.\d+)?)\s*,(.*)$")
_EXTPA_KV_RE = re.compile(r"([a-zA-Z_]+)\s*=\s*([^,;]+)")


def _decode_file_uri(entry: str) -> str:
    if entry.startswith("file://"):
        parsed = urllib.parse.urlparse(entry)
        return urllib.parse.unquote(parsed.path)
    return entry


def _resolve_audio_path(raw_entry: str, base_dir: Optional[str]) -> str:
    decoded = _decode_file_uri(raw_entry)
    if os.path.isabs(decoded) or not base_dir:
        return decoded
    return os.path.normpath(os.path.join(base_dir, decoded))


def _split_extinf_label(label: str) -> Tuple[str, str]:
    text = label.strip()
    if " - " in text:
        artist, title = text.split(" - ", 1)
        return artist.strip(), title.strip()
    return "", text


def _build_track_from_audio(
    file_path: str,
    raw_path: str,
    row_num: int,
    extinf_artist: str = "",
    extinf_title: str = "",
    extinf_duration: Optional[float] = None,
    extpa: Optional[Dict[str, str]] = None,
    metadata_index: Optional[dict] = None,
):
    extpa = extpa or {}
    tags = read_audio_tags(file_path) if os.path.isfile(file_path) else None

    title = (tags.title if tags and tags.title else "") or extinf_title
    artist = (tags.artist if tags and tags.artist else "") or extinf_artist
    if not title:
        stem = os.path.splitext(os.path.basename(raw_path))[0]
        if " - " in stem and not artist:
            artist, title = (s.strip() for s in stem.split(" - ", 1))
        else:
            title = stem

    key_raw = (tags.key if tags and tags.key else None) or extpa.get("key")
    bpm_val = tags.bpm if tags and tags.bpm is not None else None
    if bpm_val is None and "bpm" in extpa:
        try:
            bpm_val = float(extpa["bpm"].replace(",", "."))
        except ValueError:
            bpm_val = None

    energy_val = tags.energy if tags and tags.energy is not None else None
    if energy_val is None and "energy" in extpa:
        try:
            energy_val = float(extpa["energy"].replace(",", "."))
        except ValueError:
            energy_val = None

    duration = tags.duration if tags and tags.duration is not None else extinf_duration
    genre = (tags.genre if tags and tags.genre else None) or extpa.get("genre")
    comment = tags.comment if tags else None
    rating = tags.rating if tags else None

    # Optional metadata overlay (e.g. --metadata-file)
    if metadata_index and (key_raw is None or bpm_val is None or energy_val is None):
        matched = lookup_metadata(metadata_index, artist, title)
        if matched is not None:
            if key_raw is None:
                key_raw = matched.key.code
            if bpm_val is None:
                bpm_val = matched.bpm
            if energy_val is None:
                energy_val = matched.energy
            if genre is None:
                genre = matched.genre

    problems = []
    if not title:
        problems.append("title is missing")

    key = None
    if not key_raw:
        problems.append("missing key tag (TKEY / INITIALKEY)")
    else:
        try:
            key = parse_dj_key(key_raw)
        except KeyParseError as exc:
            problems.append(str(exc))

    if bpm_val is None:
        problems.append("missing BPM tag (TBPM / BPM / tmpo)")
    elif not MIN_BPM <= bpm_val <= MAX_BPM:
        problems.append(f"bpm {bpm_val:g} is outside {MIN_BPM:g}-{MAX_BPM:g}")

    if problems:
        label = os.path.basename(raw_path) or title or f"entry {row_num}"
        raise ValueError(f"{label}: " + "; ".join(problems))

    energy, energy_source = estimate_energy(
        explicit_energy=energy_val,
        comment=comment,
        rating=rating,
        bpm=bpm_val,
    )

    track = Track(
        title=title,
        artist=artist,
        key=key,
        bpm=bpm_val,
        energy=energy,
        key_raw=str(key_raw).strip(),
        duration=duration,
        genre=genre,
        file_path=raw_path,
    )
    return track, energy_source


def parse_m3u(
    text: str,
    base_dir: Optional[str] = None,
    name: str = "Playlist",
    lenient: bool = False,
    metadata_index: Optional[dict] = None,
) -> Playlist:
    """Parse an ``.m3u`` or ``.m3u8`` playlist string and read embedded file tags."""
    cleaned = text.lstrip("\ufeff")
    if not cleaned.strip():
        raise PlaylistParseError("M3U input is empty")

    playlist_name = name
    entries = []  # (line_num, raw_path, extinf_artist, extinf_title, extinf_dur, extpa)
    pending_artist = ""
    pending_title = ""
    pending_duration = None
    pending_extpa: Dict[str, str] = {}

    for line_num, raw_line in enumerate(cleaned.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#PLAYLIST:"):
            found_name = line[len("#PLAYLIST:") :].strip()
            if found_name:
                playlist_name = found_name
            continue
        if line.startswith("#EXTINF:"):
            m = _EXTINF_RE.match(line)
            if m:
                dur = float(m.group(1))
                pending_duration = dur if dur > 0 else None
                pending_artist, pending_title = _split_extinf_label(m.group(2))
            continue
        if line.startswith("#EXTPA:"):
            for k, v in _EXTPA_KV_RE.findall(line[len("#EXTPA:") :]):
                pending_extpa[k.strip().lower()] = v.strip()
            continue
        if line.startswith("#"):
            continue
        entries.append(
            (line_num, line, pending_artist, pending_title, pending_duration, pending_extpa)
        )
        pending_artist = ""
        pending_title = ""
        pending_duration = None
        pending_extpa = {}

    if not entries:
        raise PlaylistParseError("M3U input contains no track entries")

    tracks = []
    m3u_paths = []
    errors = []
    energy_sources = {"rating": 0, "bpm": 0}

    for line_num, raw_path, ext_artist, ext_title, ext_dur, extpa in entries:
        resolved = _resolve_audio_path(raw_path, base_dir)
        try:
            track, esrc = _build_track_from_audio(
                file_path=resolved,
                raw_path=raw_path,
                row_num=line_num,
                extinf_artist=ext_artist,
                extinf_title=ext_title,
                extinf_duration=ext_dur,
                extpa=extpa,
                metadata_index=metadata_index,
            )
        except ValueError as exc:
            errors.append(RowError(line_num, str(exc)))
            continue
        tracks.append(track)
        m3u_paths.append(raw_path)
        if esrc in energy_sources:
            energy_sources[esrc] += 1

    if errors and not lenient:
        raise PlaylistParseError(
            f"{len(errors)} invalid track(s) in m3u8 playlist", errors
        )
    if not tracks:
        raise PlaylistParseError("M3U playlist contains no valid tracks", errors)

    scale = normalise_energy(tracks)
    warnings = [f"skipped {e}" for e in errors]
    if scale != "0-10":
        warnings.append(f"energy values looked like a {scale} scale and were rescaled to 0-10")
    est_parts = []
    if energy_sources["rating"]:
        est_parts.append(f"{energy_sources['rating']} from rating")
    if energy_sources["bpm"]:
        est_parts.append(f"{energy_sources['bpm']} from BPM heuristic")
    if est_parts:
        warnings.append(
            "energy estimated where audio tags had no explicit energy ("
            + ", ".join(est_parts)
            + ")"
        )

    return Playlist(
        tracks=tracks,
        name=playlist_name,
        source_format="m3u8",
        energy_scale=scale,
        warnings=warnings,
        source_meta={
            "m3u_base_dir": base_dir,
            "m3u_paths": m3u_paths,
        },
    )


def load_m3u(
    path: str,
    name: Optional[str] = None,
    lenient: bool = False,
    metadata_index: Optional[dict] = None,
) -> Playlist:
    """Read and parse an ``.m3u`` or ``.m3u8`` file from disk."""
    try:
        with open(path, encoding="utf-8-sig") as handle:
            text = handle.read()
    except UnicodeDecodeError:
        with open(path, encoding="latin-1") as handle:
            text = handle.read()
    base = os.path.splitext(os.path.basename(path))[0]
    default_name = name or re.sub(r"[-_]+", " ", base).strip().title() or "Playlist"
    base_dir = os.path.dirname(os.path.abspath(path))
    playlist = parse_m3u(
        text,
        base_dir=base_dir,
        name=default_name,
        lenient=lenient,
        metadata_index=metadata_index,
    )
    if name:
        playlist.name = name
    return playlist


def scan_audio_folder(
    directory: str,
    recursive: bool = True,
    name: Optional[str] = None,
    lenient: bool = False,
    metadata_index: Optional[dict] = None,
) -> Playlist:
    """Scan a directory of MP3/FLAC/M4A files, reading embedded audio tags."""
    abs_dir = os.path.abspath(directory)
    if not os.path.isdir(abs_dir):
        raise FileNotFoundError(f"audio directory not found: {directory}")

    audio_files: List[str] = []
    if recursive:
        for root_dir, dirnames, filenames in os.walk(abs_dir):
            dirnames.sort()
            for fname in sorted(filenames):
                if fname.startswith("."):
                    continue
                if os.path.splitext(fname)[1].lower() in SUPPORTED_AUDIO_EXTENSIONS:
                    audio_files.append(os.path.join(root_dir, fname))
    else:
        for fname in sorted(os.listdir(abs_dir)):
            if fname.startswith("."):
                continue
            full = os.path.join(abs_dir, fname)
            if os.path.isfile(full) and os.path.splitext(fname)[1].lower() in SUPPORTED_AUDIO_EXTENSIONS:
                audio_files.append(full)

    if not audio_files:
        raise PlaylistParseError(
            f"no supported audio files ({', '.join(SUPPORTED_AUDIO_EXTENSIONS)}) found in {directory}"
        )

    tracks = []
    rel_paths = []
    errors = []
    energy_sources = {"rating": 0, "bpm": 0}

    for idx, full_path in enumerate(audio_files, start=1):
        rel = os.path.relpath(full_path, abs_dir)
        try:
            track, esrc = _build_track_from_audio(
                file_path=full_path,
                raw_path=full_path,
                row_num=idx,
                metadata_index=metadata_index,
            )
        except ValueError as exc:
            errors.append(RowError(idx, str(exc)))
            continue
        tracks.append(track)
        rel_paths.append(rel)
        if esrc in energy_sources:
            energy_sources[esrc] += 1

    if errors and not lenient:
        raise PlaylistParseError(
            f"{len(errors)} audio file(s) missing required tags in {directory}", errors
        )
    if not tracks:
        raise PlaylistParseError(
            f"no valid tagged audio files found in {directory}", errors
        )

    scale = normalise_energy(tracks)
    warnings = [f"skipped {e}" for e in errors]
    if scale != "0-10":
        warnings.append(f"energy values looked like a {scale} scale and were rescaled to 0-10")
    est_parts = []
    if energy_sources["rating"]:
        est_parts.append(f"{energy_sources['rating']} from rating")
    if energy_sources["bpm"]:
        est_parts.append(f"{energy_sources['bpm']} from BPM heuristic")
    if est_parts:
        warnings.append(
            "energy estimated where audio tags had no explicit energy ("
            + ", ".join(est_parts)
            + ")"
        )

    folder_name = os.path.basename(abs_dir.rstrip(os.sep)) or "Audio Folder"
    resolved_name = name or re.sub(r"[-_]+", " ", folder_name).strip().title() or "Audio Folder"
    return Playlist(
        tracks=tracks,
        name=resolved_name,
        source_format="audio_folder",
        energy_scale=scale,
        warnings=warnings,
        source_meta={
            "audio_folder": abs_dir,
            "m3u_paths": [t.file_path for t in tracks],
            "relative_paths": rel_paths,
        },
    )


def build_m3u8(
    playlist: Playlist,
    order_indices: Optional[Sequence[int]] = None,
    relative_to: Optional[str] = None,
) -> str:
    """Render a playlist in ``order_indices`` as a UTF-8 ``.m3u8`` string."""
    indices = list(range(len(playlist.tracks))) if order_indices is None else list(order_indices)
    preserved_paths = playlist.source_meta.get("m3u_paths")

    lines = ["#EXTM3U", f"#PLAYLIST:{playlist.name}"]
    for idx in indices:
        track = playlist.tracks[idx]
        dur = int(round(track.duration)) if track.duration is not None else -1
        lines.append(f"#EXTINF:{dur},{track.label}")

        path_str = None
        if preserved_paths and idx < len(preserved_paths) and preserved_paths[idx]:
            path_str = preserved_paths[idx]
        elif track.file_path:
            path_str = track.file_path

        if path_str and relative_to and os.path.isabs(path_str):
            try:
                path_str = os.path.relpath(path_str, relative_to)
            except ValueError:
                pass

        if not path_str:
            # Non-file playlist (e.g. CSV/JSON/Spotify): include #EXTPA metadata so round-trips work.
            lines.append(
                f"#EXTPA:key={track.key.code},bpm={track.bpm:g},energy={track.energy:g}"
            )
            safe_name = re.sub(r"[^\w\-. ]+", "_", track.label).strip() or f"track_{idx + 1}"
            path_str = f"{safe_name}.mp3"

        lines.append(path_str)

    return "\n".join(lines) + "\n"


def write_m3u8(
    playlist: Playlist,
    output_path: str,
    order_indices: Optional[Sequence[int]] = None,
    relative_to: Optional[str] = None,
) -> str:
    """Write a reordered ``.m3u8`` file to ``output_path`` preserving track paths."""
    content = build_m3u8(
        playlist, order_indices=order_indices, relative_to=relative_to
    )
    with open(output_path, "w", encoding="utf-8") as handle:
        handle.write(content)
    return output_path
