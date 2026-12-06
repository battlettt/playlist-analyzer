"""Real-world playlist and audio library connectors (Rekordbox, M3U8/audio tags, Spotify)."""

import os
from typing import Optional

from ..models import Playlist
from ..parsers import PlaylistParseError, load as load_tabular
from ._common import build_metadata_index, estimate_energy, parse_dj_key
from .audio_tags import SUPPORTED_AUDIO_EXTENSIONS, AudioTags, read_audio_tags
from .m3u import build_m3u8, load_m3u, parse_m3u, scan_audio_folder, write_m3u8
from .rekordbox import (
    build_rekordbox_xml,
    list_rekordbox_playlists,
    load_rekordbox_xml,
    parse_rekordbox_xml,
    write_rekordbox_xml,
)
from .spotify import (
    SpotifyAudioFeaturesRestrictedError,
    SpotifyError,
    apply_spotify_reorder,
    authenticate_pkce,
    build_authorize_url,
    compute_reorder_moves,
    exchange_pkce_code,
    generate_pkce_pair,
    is_spotify_source,
    load_spotify_playlist,
    parse_spotify_playlist_id,
)


def load_metadata_index(path: str, rekordbox_playlist: Optional[str] = None) -> dict:
    """Load a local Rekordbox XML, CSV, JSON, or text file as a metadata lookup index."""
    playlist = load_any(
        path,
        fmt="auto",
        lenient=True,
        rekordbox_playlist=rekordbox_playlist,
    )
    return build_metadata_index(playlist.tracks)


def _sniff_file_format(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    if ext == ".xml":
        return "rekordbox"
    if ext in (".m3u", ".m3u8"):
        return "m3u8"
    if ext in (".csv", ".tsv", ".json", ".txt"):
        return "auto"
    try:
        with open(path, encoding="utf-8-sig") as handle:
            head = handle.read(512).lstrip()
    except (OSError, UnicodeDecodeError):
        return "auto"
    if head.startswith("<?xml") or "<DJ_PLAYLISTS" in head:
        return "rekordbox"
    if head.startswith("#EXTM3U"):
        return "m3u8"
    return "auto"


def load_any(
    source: str,
    fmt: str = "auto",
    name: Optional[str] = None,
    lenient: bool = False,
    rekordbox_playlist: Optional[str] = None,
    spotify_token: Optional[str] = None,
    metadata_file: Optional[str] = None,
    recursive: bool = True,
    http_client=None,
) -> Playlist:
    """Load a playlist from any supported source: file, audio directory, or Spotify URL/URI."""
    metadata_index = (
        load_metadata_index(metadata_file) if metadata_file else None
    )

    if fmt == "spotify" or (fmt == "auto" and is_spotify_source(source)):
        return load_spotify_playlist(
            source,
            token=spotify_token,
            name=name,
            lenient=lenient,
            metadata_index=metadata_index,
            http_client=http_client,
        )

    if fmt == "folder" or (fmt == "auto" and os.path.isdir(source)):
        return scan_audio_folder(
            source,
            recursive=recursive,
            name=name,
            lenient=lenient,
            metadata_index=metadata_index,
        )

    detected = fmt
    if detected == "auto":
        if not os.path.exists(source):
            # Let open() raise FileNotFoundError cleanly as before
            return load_tabular(source, fmt="auto", lenient=lenient)
        detected = _sniff_file_format(source)

    if detected == "rekordbox":
        return load_rekordbox_xml(
            source,
            playlist_name=rekordbox_playlist,
            name=name,
            lenient=lenient,
        )
    if detected in ("m3u", "m3u8"):
        return load_m3u(
            source,
            name=name,
            lenient=lenient,
            metadata_index=metadata_index,
        )

    playlist = load_tabular(source, fmt=detected, lenient=lenient)
    if name:
        playlist.name = name
    return playlist


__all__ = [
    "AudioTags",
    "SUPPORTED_AUDIO_EXTENSIONS",
    "SpotifyAudioFeaturesRestrictedError",
    "SpotifyError",
    "apply_spotify_reorder",
    "authenticate_pkce",
    "build_authorize_url",
    "build_m3u8",
    "build_metadata_index",
    "build_rekordbox_xml",
    "compute_reorder_moves",
    "estimate_energy",
    "exchange_pkce_code",
    "generate_pkce_pair",
    "is_spotify_source",
    "list_rekordbox_playlists",
    "load_any",
    "load_m3u",
    "load_metadata_index",
    "load_rekordbox_xml",
    "load_spotify_playlist",
    "parse_dj_key",
    "parse_m3u",
    "parse_rekordbox_xml",
    "parse_spotify_playlist_id",
    "read_audio_tags",
    "scan_audio_folder",
    "write_m3u8",
    "write_rekordbox_xml",
]
