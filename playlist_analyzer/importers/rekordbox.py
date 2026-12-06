"""Rekordbox DJ_PLAYLISTS XML reader and writer.

Reads real Rekordbox XML library exports (``File -> Export Collection in xml
format``), extracts track metadata (Name, Artist, AverageBpm, Tonality,
TotalTime, Genre, Rating, Comments, Location), and writes back a valid
reordered Rekordbox XML ready to import into Rekordbox.
"""

import os
import urllib.parse
import xml.etree.ElementTree as ET
from typing import List, Optional, Sequence

from .. import __version__
from ..keys import KeyParseError
from ..models import Playlist, Track
from ..parsers import MAX_BPM, MIN_BPM, PlaylistParseError, RowError
from ._common import estimate_energy, parse_dj_key


def _decode_location(location: Optional[str]) -> Optional[str]:
    if not location:
        return None
    raw = location.strip()
    if not raw:
        return None
    if raw.startswith("file://"):
        parsed = urllib.parse.urlparse(raw)
        path = urllib.parse.unquote(parsed.path)
        if parsed.netloc and parsed.netloc.lower() != "localhost":
            path = f"//{parsed.netloc}{path}"
        return path
    return raw


def _encode_location(path: str) -> str:
    abs_path = os.path.abspath(path)
    return "file://localhost" + urllib.parse.quote(abs_path, safe="/:")


def _iter_playlist_nodes(node: ET.Element, prefix: str = ""):
    """Yield ``(display_name, element)`` for every Type='1' playlist node."""
    node_type = node.attrib.get("Type")
    node_name = node.attrib.get("Name", "")
    if node_type == "1":
        full_name = f"{prefix}/{node_name}" if prefix else node_name
        yield node_name, full_name, node
        return
    next_prefix = prefix
    if node_name and node_name.upper() != "ROOT":
        next_prefix = f"{prefix}/{node_name}" if prefix else node_name
    for child in node.findall("NODE"):
        yield from _iter_playlist_nodes(child, next_prefix)


def list_rekordbox_playlists(source: str, is_path: bool = True) -> List[str]:
    """Return all playlist names present in a Rekordbox XML file or string."""
    if is_path:
        with open(source, encoding="utf-8-sig") as handle:
            xml_text = handle.read()
    else:
        xml_text = source
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise PlaylistParseError(f"invalid Rekordbox XML: {exc}") from None
    playlists_el = root.find("PLAYLISTS")
    if playlists_el is None:
        return []
    names = []
    for child in playlists_el.findall("NODE"):
        for short_name, _full_name, _node in _iter_playlist_nodes(child):
            names.append(short_name)
    return names


def _parse_float(raw: Optional[str], what: str) -> float:
    text = (raw or "").strip().replace(",", ".")
    if not text:
        raise ValueError(f"{what} is missing")
    try:
        return float(text)
    except ValueError:
        raise ValueError(f"{what} {raw!r} is not a number") from None


def _track_from_element(elem: ET.Element, row_num: int):
    attrib = elem.attrib
    problems = []

    title = (attrib.get("Name") or "").strip()
    artist = (attrib.get("Artist") or "").strip()
    if not title:
        problems.append("Name is missing")

    key = None
    tonality = (attrib.get("Tonality") or "").strip()
    try:
        key = parse_dj_key(tonality)
    except KeyParseError as exc:
        problems.append(f"Tonality: {exc}")

    bpm = None
    try:
        bpm = _parse_float(attrib.get("AverageBpm"), "AverageBpm")
        if not MIN_BPM <= bpm <= MAX_BPM:
            problems.append(f"AverageBpm {bpm:g} is outside {MIN_BPM:g}-{MAX_BPM:g}")
    except ValueError as exc:
        problems.append(str(exc))

    duration = None
    total_time = (attrib.get("TotalTime") or "").strip()
    if total_time:
        try:
            duration = float(total_time)
            if duration < 0:
                problems.append(f"TotalTime {total_time!r} is negative")
        except ValueError:
            problems.append(f"TotalTime {total_time!r} is not a number")

    if problems:
        raise ValueError("; ".join(problems))

    rating_val = None
    rating_raw = (attrib.get("Rating") or "").strip()
    if rating_raw:
        try:
            rating_val = float(rating_raw)
        except ValueError:
            rating_val = None

    comments = attrib.get("Comments") or ""
    energy, energy_source = estimate_energy(
        explicit_energy=None,
        comment=comments,
        rating=rating_val,
        bpm=bpm,
    )

    genre = (attrib.get("Genre") or "").strip() or None
    track_id = (attrib.get("TrackID") or "").strip() or str(row_num)
    location_raw = attrib.get("Location")
    file_path = _decode_location(location_raw)

    track = Track(
        title=title,
        artist=artist,
        key=key,
        bpm=bpm,
        energy=energy,
        key_raw=tonality,
        duration=duration,
        genre=genre,
        file_path=file_path,
        source_id=track_id,
    )
    return track, energy_source, location_raw


def parse_rekordbox_xml(
    text: str,
    playlist_name: Optional[str] = None,
    name: Optional[str] = None,
    lenient: bool = False,
) -> Playlist:
    """Parse a Rekordbox ``DJ_PLAYLISTS`` XML string into a :class:`Playlist`."""
    cleaned = text.lstrip("\ufeff")
    if not cleaned.strip():
        raise PlaylistParseError("Rekordbox XML input is empty")
    try:
        root = ET.fromstring(cleaned)
    except ET.ParseError as exc:
        raise PlaylistParseError(f"invalid Rekordbox XML: {exc}") from None

    if root.tag != "DJ_PLAYLISTS":
        raise PlaylistParseError(
            f"expected root element <DJ_PLAYLISTS>, found <{root.tag}>"
        )

    collection = root.find("COLLECTION")
    if collection is None:
        raise PlaylistParseError("Rekordbox XML is missing <COLLECTION>")

    by_id = {}
    by_location = {}
    collection_elems = []
    for elem in collection.findall("TRACK"):
        collection_elems.append(elem)
        tid = elem.attrib.get("TrackID")
        if tid:
            by_id[tid] = elem
        loc = elem.attrib.get("Location")
        if loc:
            by_location[loc] = elem
            decoded = _decode_location(loc)
            if decoded:
                by_location[decoded] = elem

    playlists_el = root.find("PLAYLISTS")
    playlist_entries = []
    if playlists_el is not None:
        for child in playlists_el.findall("NODE"):
            playlist_entries.extend(_iter_playlist_nodes(child))

    selected_node = None
    selected_name = None
    if playlist_name is not None:
        target_lower = playlist_name.strip().lower()
        for short_name, full_name, node in playlist_entries:
            if short_name == playlist_name or full_name == playlist_name:
                selected_node = node
                selected_name = short_name
                break
        if selected_node is None:
            for short_name, full_name, node in playlist_entries:
                if short_name.lower() == target_lower or full_name.lower() == target_lower:
                    selected_node = node
                    selected_name = short_name
                    break
        if selected_node is None:
            available = ", ".join(s for s, _, _ in playlist_entries) or "none"
            raise PlaylistParseError(
                f"Rekordbox playlist {playlist_name!r} not found (available: {available})"
            )
    elif playlist_entries:
        for short_name, _full_name, node in playlist_entries:
            if node.findall("TRACK"):
                selected_node = node
                selected_name = short_name
                break

    key_type = "0"
    ordered_pairs = []  # list of (ref_key, elem)
    errors = []

    if selected_node is not None:
        key_type = selected_node.attrib.get("KeyType", "0")
        for idx, ref in enumerate(selected_node.findall("TRACK"), start=1):
            ref_key = ref.attrib.get("Key", "")
            elem = by_location.get(ref_key) if key_type == "1" else by_id.get(ref_key)
            if elem is None and key_type == "1":
                elem = by_location.get(_decode_location(ref_key) or "")
            if elem is None:
                errors.append(
                    RowError(idx, f"playlist references missing Track Key={ref_key!r}")
                )
                continue
            ordered_pairs.append((idx, ref_key, elem))
    else:
        for idx, elem in enumerate(collection_elems, start=1):
            ref_key = elem.attrib.get("TrackID") or str(idx)
            ordered_pairs.append((idx, ref_key, elem))

    tracks = []
    track_keys = []
    locations = {}
    energy_sources = {"comment": 0, "rating": 0, "bpm": 0}

    for row_num, ref_key, elem in ordered_pairs:
        try:
            track, esrc, loc_raw = _track_from_element(elem, row_num)
        except ValueError as exc:
            errors.append(RowError(row_num, str(exc)))
            continue
        tracks.append(track)
        track_keys.append(ref_key)
        if loc_raw and track.source_id:
            locations[track.source_id] = loc_raw
        if esrc in energy_sources:
            energy_sources[esrc] += 1

    if errors and not lenient:
        raise PlaylistParseError(
            f"{len(errors)} invalid track(s) in rekordbox XML", errors
        )
    if not tracks:
        raise PlaylistParseError("Rekordbox XML contains no valid tracks", errors)

    warnings = [f"skipped {e}" for e in errors]
    est_parts = []
    if energy_sources["rating"]:
        est_parts.append(f"{energy_sources['rating']} from Rating")
    if energy_sources["bpm"]:
        est_parts.append(f"{energy_sources['bpm']} from BPM heuristic")
    if est_parts:
        warnings.append(
            "energy estimated where Comments had no explicit energy tag ("
            + ", ".join(est_parts)
            + ")"
        )

    resolved_name = name or selected_name or "Rekordbox Collection"
    return Playlist(
        tracks=tracks,
        name=resolved_name,
        source_format="rekordbox",
        energy_scale="0-10",
        warnings=warnings,
        source_meta={
            "rekordbox_xml": cleaned,
            "rekordbox_playlist_name": selected_name,
            "rekordbox_key_type": key_type,
            "rekordbox_track_keys": track_keys,
            "rekordbox_locations": locations,
        },
    )


def load_rekordbox_xml(
    path: str,
    playlist_name: Optional[str] = None,
    name: Optional[str] = None,
    lenient: bool = False,
) -> Playlist:
    """Read and parse a Rekordbox XML file from disk."""
    with open(path, encoding="utf-8-sig") as handle:
        text = handle.read()
    default_name = name
    playlist = parse_rekordbox_xml(
        text, playlist_name=playlist_name, name=default_name, lenient=lenient
    )
    if default_name is None and not playlist.source_meta.get("rekordbox_playlist_name"):
        base = os.path.splitext(os.path.basename(path))[0]
        playlist.name = base.replace("-", " ").replace("_", " ").strip().title() or playlist.name
    return playlist


def build_rekordbox_xml(
    playlist: Playlist,
    order_indices: Optional[Sequence[int]] = None,
    new_playlist_name: Optional[str] = None,
) -> str:
    """Build a valid Rekordbox ``DJ_PLAYLISTS`` XML document with tracks in ``order_indices``.

    If ``playlist`` was loaded from a Rekordbox XML export, the original
    ``<COLLECTION>`` and existing playlists are preserved verbatim and a new
    reordered playlist node is added (or replaced if the same name exists).
    Otherwise a standalone Rekordbox XML collection + playlist is generated.
    """
    indices = list(range(len(playlist.tracks))) if order_indices is None else list(order_indices)
    target_name = new_playlist_name or f"{playlist.name} (Reordered)"

    source_xml = playlist.source_meta.get("rekordbox_xml")
    source_keys = playlist.source_meta.get("rekordbox_track_keys")
    key_type = playlist.source_meta.get("rekordbox_key_type", "0")

    if source_xml and source_keys and len(source_keys) == len(playlist.tracks):
        root = ET.fromstring(source_xml)
        playlists_el = root.find("PLAYLISTS")
        if playlists_el is None:
            playlists_el = ET.SubElement(root, "PLAYLISTS")
        root_node = playlists_el.find("NODE")
        if root_node is None:
            root_node = ET.SubElement(
                playlists_el, "NODE", {"Type": "0", "Name": "ROOT", "Count": "0"}
            )
        # Replace an existing playlist node with the exact same name if present.
        for child in list(root_node.findall("NODE")):
            if child.attrib.get("Type") == "1" and child.attrib.get("Name") == target_name:
                root_node.remove(child)
        new_node = ET.SubElement(
            root_node,
            "NODE",
            {
                "Name": target_name,
                "Type": "1",
                "KeyType": key_type,
                "Entries": str(len(indices)),
            },
        )
        for idx in indices:
            ET.SubElement(new_node, "TRACK", {"Key": str(source_keys[idx])})
        root_node.set("Count", str(len(root_node.findall("NODE"))))
    else:
        root = ET.Element("DJ_PLAYLISTS", {"Version": "1.0.0"})
        ET.SubElement(
            root,
            "PRODUCT",
            {
                "Name": "playlist-analyzer",
                "Version": __version__,
                "Company": "playlist-analyzer",
            },
        )
        collection = ET.SubElement(
            root, "COLLECTION", {"Entries": str(len(playlist.tracks))}
        )
        track_ids = []
        for idx, track in enumerate(playlist.tracks, start=1):
            tid = str(track.source_id or idx)
            # Ensure unique TrackID in generated collection
            if tid in track_ids:
                tid = str(idx)
            track_ids.append(tid)
            attrs = {
                "TrackID": tid,
                "Name": track.title,
                "Artist": track.artist,
                "AverageBpm": f"{track.bpm:.2f}",
                "Tonality": track.key.code,
                "Comments": f"Energy {track.energy:g}",
            }
            if track.genre:
                attrs["Genre"] = track.genre
            if track.duration is not None:
                attrs["TotalTime"] = str(int(round(track.duration)))
            if track.file_path:
                attrs["Location"] = _encode_location(track.file_path)
            ET.SubElement(collection, "TRACK", attrs)

        playlists_el = ET.SubElement(root, "PLAYLISTS")
        root_node = ET.SubElement(
            playlists_el, "NODE", {"Type": "0", "Name": "ROOT", "Count": "1"}
        )
        new_node = ET.SubElement(
            root_node,
            "NODE",
            {
                "Name": target_name,
                "Type": "1",
                "KeyType": "0",
                "Entries": str(len(indices)),
            },
        )
        for idx in indices:
            ET.SubElement(new_node, "TRACK", {"Key": track_ids[idx]})

    ET.indent(root, space="  ")
    xml_body = ET.tostring(root, encoding="unicode")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + xml_body + "\n"


def write_rekordbox_xml(
    playlist: Playlist,
    output_path: str,
    order_indices: Optional[Sequence[int]] = None,
    new_playlist_name: Optional[str] = None,
) -> str:
    """Write a reordered Rekordbox XML file to ``output_path`` and return the path."""
    xml_text = build_rekordbox_xml(
        playlist, order_indices=order_indices, new_playlist_name=new_playlist_name
    )
    with open(output_path, "w", encoding="utf-8") as handle:
        handle.write(xml_text)
    return output_path
