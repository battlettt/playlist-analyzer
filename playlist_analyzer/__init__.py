"""playlist-analyzer: keys, tempo, energy and harmonic flow of a playlist or DJ library."""

__version__ = "1.1.0"

from .analysis import analyze, flow_score
from .importers import (
    apply_spotify_reorder,
    load_any,
    load_m3u,
    load_rekordbox_xml,
    load_spotify_playlist,
    read_audio_tags,
    scan_audio_folder,
    write_m3u8,
    write_rekordbox_xml,
)
from .keys import CamelotKey, KeyParseError, classify_keys, parse_key
from .parsers import PlaylistParseError, load, parse
from .reorder import suggest_order
from .reports import render_html, render_json, render_text

__all__ = [
    "analyze", "flow_score", "CamelotKey", "KeyParseError", "classify_keys",
    "parse_key", "PlaylistParseError", "load", "load_any", "parse",
    "load_rekordbox_xml", "write_rekordbox_xml",
    "load_m3u", "write_m3u8", "scan_audio_folder", "read_audio_tags",
    "load_spotify_playlist", "apply_spotify_reorder",
    "suggest_order", "render_html", "render_json", "render_text", "__version__",
]
