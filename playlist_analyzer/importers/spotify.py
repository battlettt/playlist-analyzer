"""Spotify Web API connector: URL/URI parsing, OAuth PKCE, analysis, and live reorder.

Uses only the Python standard library (``urllib.request``, ``hashlib``,
``base64``, ``secrets``, ``http.server``). Supports:

- Parsing ``https://open.spotify.com/playlist/<id>`` URLs and
  ``spotify:playlist:<id>`` URIs.
- OAuth 2.0 PKCE authentication (no client secret required) or a bearer token
  passed via ``--spotify-token`` / ``SPOTIFY_ACCESS_TOKEN``.
- Fetching paginated playlist tracks and batched ``/v1/audio-features``.
- Explicit handling when Spotify's ``/v1/audio-features`` endpoint is
  restricted (HTTP 403), including seamless fallback to a local
  ``--metadata-file`` (Rekordbox XML, CSV, or JSON).
- Applying the optimal reorder directly to a live Spotify playlist via
  ``PUT /v1/playlists/{id}/tracks`` with ``snapshot_id`` chaining.
"""

import base64
import hashlib
import http.server
import json
import os
import re
import secrets
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from ..analysis import round_half_up
from ..keys import from_pitch_class
from ..models import Playlist, Track
from ..parsers import MAX_BPM, MIN_BPM, PlaylistParseError, RowError
from ._common import lookup_metadata

SPOTIFY_API_BASE = "https://api.spotify.com/v1"
SPOTIFY_AUTH_URL = "https://accounts.spotify.com/authorize"
SPOTIFY_TOKEN_URL = "https://accounts.spotify.com/api/token"
DEFAULT_REDIRECT_URI = "http://127.0.0.1:8765/callback"
DEFAULT_SCOPES = (
    "playlist-read-private",
    "playlist-read-collaborative",
    "playlist-modify-public",
    "playlist-modify-private",
)

_SPOTIFY_URL_RE = re.compile(
    r"^https?://(?:open|play)\.spotify\.com/(?:user/[^/]+/)?playlist/([A-Za-z0-9]+)"
)
_SPOTIFY_URI_RE = re.compile(r"^spotify:(?:user:[^:]+:)?playlist:([A-Za-z0-9]+)$")

HttpClient = Callable[
    [str, str, Dict[str, str], Optional[bytes]],
    Tuple[int, Dict[str, str], bytes],
]


class SpotifyError(PlaylistParseError):
    """Raised when a Spotify API or authentication step fails."""


class SpotifyAudioFeaturesRestrictedError(SpotifyError):
    """Raised when Spotify returns 403/404 for /v1/audio-features."""


def is_spotify_source(value: str) -> bool:
    """Return True if ``value`` looks like a Spotify playlist URL or URI."""
    text = (value or "").strip()
    return bool(_SPOTIFY_URL_RE.match(text) or _SPOTIFY_URI_RE.match(text))


def parse_spotify_playlist_id(source: str) -> str:
    """Extract the Spotify playlist ID from a URL, URI, or raw 22-char ID."""
    text = (source or "").strip()
    if not text:
        raise SpotifyError("Spotify playlist URL or URI is empty")
    m = _SPOTIFY_URL_RE.match(text)
    if m:
        return m.group(1)
    m = _SPOTIFY_URI_RE.match(text)
    if m:
        return m.group(1)
    if re.fullmatch(r"[A-Za-z0-9]{10,40}", text):
        return text
    raise SpotifyError(
        f"not a valid Spotify playlist URL or URI: {source!r} "
        "(expected https://open.spotify.com/playlist/<id> or spotify:playlist:<id>)"
    )


def default_http_client(
    method: str,
    url: str,
    headers: Dict[str, str],
    body: Optional[bytes] = None,
) -> Tuple[int, Dict[str, str], bytes]:
    """Minimal stdlib HTTP client returning ``(status, headers, body_bytes)``."""
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            return resp.status, resp_headers, resp.read()
    except urllib.error.HTTPError as exc:
        resp_headers = {k.lower(): v for k, v in (exc.headers.items() if exc.headers else [])}
        return exc.code, resp_headers, exc.read()
    except urllib.error.URLError as exc:
        raise SpotifyError(f"network error talking to Spotify API: {exc.reason}") from None


# ---------------------------------------------------------------- OAuth PKCE

def generate_pkce_pair() -> Tuple[str, str]:
    """Generate a ``(code_verifier, code_challenge)`` pair for OAuth 2.0 PKCE (S256)."""
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(48)).decode("ascii").rstrip("=")
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return verifier, challenge


def build_authorize_url(
    client_id: str,
    code_challenge: str,
    redirect_uri: str = DEFAULT_REDIRECT_URI,
    scopes: Sequence[str] = DEFAULT_SCOPES,
    state: Optional[str] = None,
) -> str:
    """Build the Spotify OAuth 2.0 PKCE authorization URL."""
    params = {
        "client_id": client_id,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "scope": " ".join(scopes),
        "code_challenge_method": "S256",
        "code_challenge": code_challenge,
    }
    if state:
        params["state"] = state
    return f"{SPOTIFY_AUTH_URL}?{urllib.parse.urlencode(params)}"


def exchange_pkce_code(
    client_id: str,
    code: str,
    code_verifier: str,
    redirect_uri: str = DEFAULT_REDIRECT_URI,
    http_client: Optional[HttpClient] = None,
) -> Dict[str, Any]:
    """Exchange an authorization code + PKCE verifier for a Spotify token payload."""
    client = http_client or default_http_client
    form = urllib.parse.urlencode(
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "code_verifier": code_verifier,
        }
    ).encode("utf-8")
    status, _headers, body = client(
        "POST",
        SPOTIFY_TOKEN_URL,
        {"Content-Type": "application/x-www-form-urlencoded"},
        form,
    )
    try:
        payload = json.loads(body.decode("utf-8")) if body else {}
    except json.JSONDecodeError:
        payload = {}
    if status != 200 or "access_token" not in payload:
        desc = payload.get("error_description") or payload.get("error") or f"HTTP {status}"
        raise SpotifyError(f"Spotify PKCE token exchange failed: {desc}")
    return payload


def authenticate_pkce(
    client_id: str,
    redirect_uri: str = DEFAULT_REDIRECT_URI,
    scopes: Sequence[str] = DEFAULT_SCOPES,
    open_browser: bool = True,
    http_client: Optional[HttpClient] = None,
) -> str:
    """Run an interactive local OAuth 2.0 PKCE flow and return an access token."""
    verifier, challenge = generate_pkce_pair()
    state = secrets.token_urlsafe(16)
    auth_url = build_authorize_url(
        client_id=client_id,
        code_challenge=challenge,
        redirect_uri=redirect_uri,
        scopes=scopes,
        state=state,
    )
    parsed = urllib.parse.urlparse(redirect_uri)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 8765
    result: Dict[str, Optional[str]] = {"code": None, "error": None, "state": None}

    class _CallbackHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            result["code"] = (qs.get("code") or [None])[0]
            result["error"] = (qs.get("error") or [None])[0]
            result["state"] = (qs.get("state") or [None])[0]
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(
                b"<html><body><h2>playlist-analyzer connected to Spotify.</h2>"
                b"<p>You can close this tab and return to your terminal.</p></body></html>"
            )

        def log_message(self, format, *args):  # noqa: A002
            return

    server = http.server.HTTPServer((host, port), _CallbackHandler)
    try:
        if open_browser:
            webbrowser.open(auth_url)
        server.handle_request()
    finally:
        server.server_close()

    if result["error"]:
        raise SpotifyError(f"Spotify authorization denied: {result['error']}")
    if not result["code"] or result["state"] != state:
        raise SpotifyError("Spotify authorization did not return a valid code/state")
    token_payload = exchange_pkce_code(
        client_id=client_id,
        code=result["code"],
        code_verifier=verifier,
        redirect_uri=redirect_uri,
        http_client=http_client,
    )
    return str(token_payload["access_token"])


# --------------------------------------------------------------- API helpers

def _api_request(
    method: str,
    url: str,
    token: str,
    payload: Optional[dict] = None,
    http_client: Optional[HttpClient] = None,
) -> Tuple[int, Dict[str, str], Dict[str, Any]]:
    client = http_client or default_http_client
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload).encode("utf-8")
    status, resp_headers, raw = client(method, url, headers, body)
    data: Dict[str, Any] = {}
    if raw:
        try:
            data = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError:
            data = {"raw": raw.decode("utf-8", errors="replace")}
    return status, resp_headers, data


def _error_message(status: int, data: Dict[str, Any]) -> str:
    err = data.get("error")
    if isinstance(err, dict):
        return f"HTTP {status}: {err.get('message') or err}"
    if err:
        return f"HTTP {status}: {err}"
    return f"HTTP {status}"


def resolve_spotify_token(token: Optional[str] = None) -> str:
    resolved = (token or os.environ.get("SPOTIFY_ACCESS_TOKEN") or "").strip()
    if not resolved:
        raise SpotifyError(
            "Spotify access token is required. Pass --spotify-token TOKEN, set "
            "SPOTIFY_ACCESS_TOKEN, or use the Chrome/Edge extension directly on open.spotify.com."
        )
    return resolved


# ---------------------------------------------------------- playlist loading

def load_spotify_playlist(
    source: str,
    token: Optional[str] = None,
    name: Optional[str] = None,
    lenient: bool = False,
    metadata_index: Optional[dict] = None,
    http_client: Optional[HttpClient] = None,
) -> Playlist:
    """Fetch a Spotify playlist and its audio features into a :class:`Playlist`.

    If Spotify returns HTTP 403/404 for ``/v1/audio-features`` (restricted for
    newer Spotify apps since late 2024), ``metadata_index`` is used when
    provided; otherwise :class:`SpotifyAudioFeaturesRestrictedError` is raised
    with actionable alternatives.
    """
    playlist_id = parse_spotify_playlist_id(source)
    access_token = resolve_spotify_token(token)

    status, headers, playlist_data = _api_request(
        "GET", f"{SPOTIFY_API_BASE}/playlists/{playlist_id}", access_token, http_client=http_client
    )
    if status == 401:
        raise SpotifyError("Spotify token is invalid or expired (HTTP 401)")
    if status == 429:
        retry = headers.get("retry-after", "a few")
        raise SpotifyError(f"Spotify API rate-limited this request (HTTP 429; retry after {retry}s)")
    if status != 200:
        raise SpotifyError(f"failed to load Spotify playlist {playlist_id}: {_error_message(status, playlist_data)}")

    playlist_name = name or str(playlist_data.get("name") or f"Spotify Playlist {playlist_id}")
    snapshot_id = playlist_data.get("snapshot_id")

    # Collect all playlist items across pagination
    tracks_page = playlist_data.get("tracks") or {}
    raw_items: List[Dict[str, Any]] = list(tracks_page.get("items") or [])
    next_url = tracks_page.get("next")
    while next_url:
        p_status, p_headers, page = _api_request("GET", next_url, access_token, http_client=http_client)
        if p_status == 429:
            retry = p_headers.get("retry-after", "a few")
            raise SpotifyError(f"Spotify API rate-limited pagination (HTTP 429; retry after {retry}s)")
        if p_status != 200:
            raise SpotifyError(f"failed to fetch Spotify playlist page: {_error_message(p_status, page)}")
        raw_items.extend(page.get("items") or [])
        next_url = page.get("next")

    if not raw_items:
        raise SpotifyError(f"Spotify playlist {playlist_name!r} has no tracks")

    # Extract track descriptors
    entries = []
    errors: List[RowError] = []
    for pos, item in enumerate(raw_items, start=1):
        track_obj = (item or {}).get("track") if isinstance(item, dict) else None
        if not isinstance(track_obj, dict) or not track_obj.get("name"):
            errors.append(RowError(pos, "playlist item is unavailable or not a track"))
            continue
        artists = ", ".join(
            str(a.get("name") or "").strip()
            for a in (track_obj.get("artists") or [])
            if isinstance(a, dict) and a.get("name")
        )
        duration_ms = track_obj.get("duration_ms")
        duration = (float(duration_ms) / 1000.0) if duration_ms is not None else None
        entries.append(
            {
                "pos": pos,
                "id": track_obj.get("id"),
                "uri": track_obj.get("uri"),
                "title": str(track_obj["name"]).strip(),
                "artist": artists,
                "duration": duration,
            }
        )

    # Fetch audio features in batches of 100
    features_by_id: Dict[str, Dict[str, Any]] = {}
    audio_features_restricted = False
    track_ids = [e["id"] for e in entries if e["id"]]
    for start in range(0, len(track_ids), 100):
        batch = track_ids[start : start + 100]
        url = f"{SPOTIFY_API_BASE}/audio-features?ids={','.join(batch)}"
        f_status, f_headers, f_data = _api_request("GET", url, access_token, http_client=http_client)
        if f_status in (403, 404):
            audio_features_restricted = True
            break
        if f_status == 401:
            raise SpotifyError("Spotify token is invalid or expired while fetching audio features (HTTP 401)")
        if f_status == 429:
            retry = f_headers.get("retry-after", "a few")
            raise SpotifyError(f"Spotify API rate-limited audio features (HTTP 429; retry after {retry}s)")
        if f_status != 200:
            raise SpotifyError(f"failed to fetch Spotify audio features: {_error_message(f_status, f_data)}")
        for feat in f_data.get("audio_features") or []:
            if isinstance(feat, dict) and feat.get("id"):
                features_by_id[feat["id"]] = feat

    if audio_features_restricted and not metadata_index:
        raise SpotifyAudioFeaturesRestrictedError(
            "Spotify restricted /v1/audio-features for this token (HTTP 403). "
            "Supply local key/BPM/energy tags via --metadata-file <rekordbox.xml|tracks.csv|tracks.json>, "
            "or analyze the playlist directly in Chrome/Edge using the browser extension in extension/."
        )

    tracks: List[Track] = []
    kept_uris: List[Optional[str]] = []
    kept_positions: List[int] = []
    warnings: List[str] = []

    if audio_features_restricted:
        warnings.append(
            "Spotify /v1/audio-features returned HTTP 403; matched key/BPM/energy from --metadata-file"
        )

    for entry in entries:
        pos = entry["pos"]
        feat = features_by_id.get(entry["id"]) if entry["id"] else None
        key = None
        key_raw = ""
        bpm = None
        energy = None
        genre = None

        if feat is not None:
            pc = feat.get("key")
            mode = feat.get("mode")
            if isinstance(pc, int) and 0 <= pc <= 11 and mode in (0, 1):
                key = from_pitch_class(pc, minor=(mode == 0))
                key_raw = key.name
            tempo = feat.get("tempo")
            if isinstance(tempo, (int, float)) and MIN_BPM <= float(tempo) <= MAX_BPM:
                bpm = round_half_up(float(tempo), 2)
            raw_energy = feat.get("energy")
            if isinstance(raw_energy, (int, float)) and 0.0 <= float(raw_energy) <= 1.0:
                energy = round_half_up(float(raw_energy) * 10.0, 2)

        if (key is None or bpm is None or energy is None) and metadata_index:
            matched = lookup_metadata(metadata_index, entry["artist"], entry["title"])
            if matched is not None:
                if key is None:
                    key = matched.key
                    key_raw = matched.key_raw or matched.key.code
                if bpm is None:
                    bpm = matched.bpm
                if energy is None:
                    energy = matched.energy
                if genre is None:
                    genre = matched.genre

        problems = []
        if key is None:
            problems.append("musical key unavailable")
        if bpm is None:
            problems.append("BPM unavailable")
        if energy is None:
            problems.append("energy unavailable")

        if problems:
            errors.append(
                RowError(pos, f"{entry['artist']} - {entry['title']}: " + "; ".join(problems))
            )
            continue

        tracks.append(
            Track(
                title=entry["title"],
                artist=entry["artist"],
                key=key,
                bpm=bpm,
                energy=energy,
                key_raw=key_raw,
                duration=entry["duration"],
                genre=genre,
                source_id=entry["uri"] or entry["id"],
            )
        )
        kept_uris.append(entry["uri"])
        kept_positions.append(pos - 1)

    if errors and not lenient:
        raise PlaylistParseError(
            f"{len(errors)} track(s) in Spotify playlist {playlist_name!r} lacked audio features",
            errors,
        )
    if not tracks:
        raise PlaylistParseError(
            f"Spotify playlist {playlist_name!r} contains no tracks with usable key/BPM/energy",
            errors,
        )

    warnings.extend(f"skipped {e}" for e in errors)
    return Playlist(
        tracks=tracks,
        name=playlist_name,
        source_format="spotify",
        energy_scale="0-10",
        warnings=warnings,
        source_meta={
            "spotify_playlist_id": playlist_id,
            "spotify_snapshot_id": snapshot_id,
            "spotify_track_uris": kept_uris,
            "spotify_total_items": len(raw_items),
            "spotify_kept_positions": kept_positions,
        },
    )


# -------------------------------------------------------------- live reorder

def compute_reorder_moves(order_indices: Sequence[int]) -> List[Tuple[int, int]]:
    """Compute a minimal sequence of ``(range_start, insert_before)`` single-item moves.

    Applying each move sequentially to ``[0, 1, ..., n-1]`` produces
    ``list(order_indices)``. Each move satisfies ``range_start > insert_before``,
    matching Spotify's ``PUT /v1/playlists/{id}/tracks`` semantics.
    """
    target = list(order_indices)
    n = len(target)
    if sorted(target) != list(range(n)):
        raise ValueError("order_indices must be a permutation of 0..n-1")
    working = list(range(n))
    moves: List[Tuple[int, int]] = []
    for dst in range(n):
        want = target[dst]
        src = working.index(want)
        if src != dst:
            moves.append((src, dst))
            item = working.pop(src)
            working.insert(dst, item)
    return moves


def apply_spotify_reorder(
    playlist: Playlist,
    order_indices: Sequence[int],
    token: Optional[str] = None,
    http_client: Optional[HttpClient] = None,
) -> Dict[str, Any]:
    """Reorder a live Spotify playlist in-place via ``PUT /v1/playlists/{id}/tracks``."""
    playlist_id = playlist.source_meta.get("spotify_playlist_id")
    if not playlist_id:
        raise SpotifyError(
            "--apply-spotify requires a Spotify playlist input (URL or URI)"
        )
    total_items = playlist.source_meta.get("spotify_total_items", len(playlist.tracks))
    if total_items != len(playlist.tracks):
        raise SpotifyError(
            f"refusing to reorder live Spotify playlist because {total_items - len(playlist.tracks)} "
            "item(s) were skipped during import; provide complete metadata first"
        )

    moves = compute_reorder_moves(order_indices)
    snapshot_id = playlist.source_meta.get("spotify_snapshot_id")
    if not moves:
        return {
            "playlist_id": playlist_id,
            "moves": [],
            "snapshot_id": snapshot_id,
            "changed": False,
        }

    access_token = resolve_spotify_token(token)
    applied: List[Dict[str, Any]] = []
    for range_start, insert_before in moves:
        payload: Dict[str, Any] = {
            "range_start": range_start,
            "insert_before": insert_before,
            "range_length": 1,
        }
        if snapshot_id:
            payload["snapshot_id"] = snapshot_id
        status, headers, data = _api_request(
            "PUT",
            f"{SPOTIFY_API_BASE}/playlists/{playlist_id}/tracks",
            access_token,
            payload=payload,
            http_client=http_client,
        )
        if status == 401:
            raise SpotifyError("Spotify token is invalid or expired while applying reorder (HTTP 401)")
        if status == 403:
            raise SpotifyError(
                "Spotify denied playlist modification (HTTP 403); ensure the token has "
                "playlist-modify-public / playlist-modify-private scope"
            )
        if status == 429:
            retry = headers.get("retry-after", "a few")
            raise SpotifyError(f"Spotify API rate-limited reorder (HTTP 429; retry after {retry}s)")
        if status not in (200, 201):
            raise SpotifyError(
                f"Spotify reorder move ({range_start} -> {insert_before}) failed: "
                f"{_error_message(status, data)}"
            )
        snapshot_id = data.get("snapshot_id") or snapshot_id
        applied.append(
            {
                "range_start": range_start,
                "insert_before": insert_before,
                "snapshot_id": snapshot_id,
            }
        )

    playlist.source_meta["spotify_snapshot_id"] = snapshot_id
    return {
        "playlist_id": playlist_id,
        "moves": applied,
        "snapshot_id": snapshot_id,
        "changed": True,
    }
