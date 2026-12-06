"""Command-line interface: ``playlist-analyzer`` / ``python3 -m playlist_analyzer``."""

import argparse
import sys

from . import __version__
from .analysis import analyze
from .importers import (
    apply_spotify_reorder,
    load_any,
    load_metadata_index,
    parse_m3u,
    parse_rekordbox_xml,
    write_m3u8,
    write_rekordbox_xml,
)
from .keys import KeyParseError, all_keys, classify_keys, compatible_keys, parse_key
from .parsers import PlaylistParseError, parse
from .reports import RENDERERS, render_json

COMMANDS = ("analyze", "reorder", "key")
INPUT_FORMATS = ("auto", "csv", "json", "text", "rekordbox", "m3u", "m3u8", "folder", "spotify")


def build_parser():
    parser = argparse.ArgumentParser(
        prog="playlist-analyzer",
        description="Analyse the keys, tempos, energy curve and harmonic flow of a playlist or library.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    def add_input(p):
        p.add_argument(
            "file",
            help="playlist file (.xml, .m3u8, .m3u, .csv, .json, .txt), audio folder, Spotify URL/URI, or '-' for stdin",
        )
        p.add_argument(
            "-f", "--format", default="auto", choices=list(INPUT_FORMATS),
            help="input format (default: guess from path, URL, extension, or content)",
        )
        p.add_argument("--name", help="playlist name to show in reports")
        p.add_argument(
            "--lenient", action="store_true",
            help="skip invalid rows/tracks (each one is listed as a warning) instead of failing",
        )
        p.add_argument(
            "--rekordbox-playlist", metavar="NAME",
            help="playlist name to select inside a Rekordbox XML export",
        )
        p.add_argument(
            "--spotify-token", metavar="TOKEN",
            help="Spotify OAuth bearer token (or set SPOTIFY_ACCESS_TOKEN)",
        )
        p.add_argument(
            "--metadata-file", metavar="FILE",
            help="local Rekordbox XML, CSV, or JSON metadata file to fill missing key/BPM/energy tags",
        )
        p.add_argument(
            "--no-recursive", action="store_true",
            help="when scanning an audio folder, only read top-level audio files",
        )

    def add_export_flags(p):
        p.add_argument(
            "--write-rekordbox", metavar="FILE",
            help="write the reordered playlist to a Rekordbox DJ_PLAYLISTS XML file",
        )
        p.add_argument(
            "--write-m3u8", metavar="FILE",
            help="write the reordered playlist to an .m3u8 file preserving track file paths",
        )
        p.add_argument(
            "--apply-spotify", action="store_true",
            help="apply the reordered track order directly to the live Spotify playlist via API",
        )

    a = sub.add_parser("analyze", help="full analysis report (default command)")
    add_input(a)
    a.add_argument(
        "-r", "--report", default="text", choices=sorted(RENDERERS),
        help="report type: text, json or html (default: text)",
    )
    a.add_argument("--json", action="store_true", help="shorthand for --report json")
    a.add_argument("-o", "--output", help="write the report to this file instead of stdout")
    a.add_argument("--no-reorder", action="store_true", help="skip the suggested-order step")
    add_export_flags(a)

    r = sub.add_parser("reorder", help="print only the suggested track order")
    add_input(r)
    r.add_argument("--json", action="store_true", help="output JSON")
    add_export_flags(r)

    k = sub.add_parser("key", help="explain a key: Camelot code and safe moves")
    k.add_argument(
        "key", nargs="+",
        help="a key such as 8A, 'A minor', Am, C; give two keys to classify a move",
    )
    return parser


def _read(args, http_client=None):
    if args.file == "-":
        raw = sys.stdin.read()
        fmt = args.format
        if fmt == "auto":
            head = raw.lstrip("\ufeff").lstrip()
            if head.startswith("<?xml") or "<DJ_PLAYLISTS" in head[:512]:
                fmt = "rekordbox"
            elif head.startswith("#EXTM3U"):
                fmt = "m3u8"
        if fmt == "rekordbox":
            return parse_rekordbox_xml(
                raw,
                playlist_name=args.rekordbox_playlist,
                name=args.name,
                lenient=args.lenient,
            )
        if fmt in ("m3u", "m3u8"):
            metadata_index = (
                load_metadata_index(args.metadata_file) if args.metadata_file else None
            )
            return parse_m3u(
                raw,
                name=args.name or "Playlist",
                lenient=args.lenient,
                metadata_index=metadata_index,
            )
        return parse(raw, fmt=fmt, name=args.name or "Playlist", lenient=args.lenient)

    return load_any(
        args.file,
        fmt=args.format,
        name=args.name,
        lenient=args.lenient,
        rekordbox_playlist=args.rekordbox_playlist,
        spotify_token=args.spotify_token,
        metadata_file=args.metadata_file,
        recursive=not args.no_recursive,
        http_client=http_client,
    )


def _apply_exports(args, playlist, order_indices, http_client=None):
    if args.write_rekordbox:
        write_rekordbox_xml(playlist, args.write_rekordbox, order_indices=order_indices)
        print(f"wrote reordered Rekordbox XML to {args.write_rekordbox}", file=sys.stderr)
    if args.write_m3u8:
        write_m3u8(playlist, args.write_m3u8, order_indices=order_indices)
        print(f"wrote reordered M3U8 playlist to {args.write_m3u8}", file=sys.stderr)
    if args.apply_spotify:
        outcome = apply_spotify_reorder(
            playlist,
            order_indices=order_indices,
            token=args.spotify_token,
            http_client=http_client,
        )
        if outcome["changed"]:
            print(
                f"reordered Spotify playlist {outcome['playlist_id']} "
                f"({len(outcome['moves'])} move(s), snapshot {outcome['snapshot_id']})",
                file=sys.stderr,
            )
        else:
            print(
                f"Spotify playlist {outcome['playlist_id']} is already in optimal order; no changes applied",
                file=sys.stderr,
            )


def _cmd_analyze(args, http_client=None):
    playlist = _read(args, http_client=http_client)
    result = analyze(playlist, reorder=not args.no_reorder)
    if "suggested_order" in result:
        order_indices = [pos - 1 for pos in result["suggested_order"]["order"]]
    else:
        order_indices = list(range(len(playlist.tracks)))

    _apply_exports(args, playlist, order_indices, http_client=http_client)

    report_fmt = "json" if args.json else args.report
    report = RENDERERS[report_fmt](result)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as handle:
            handle.write(report)
        print(f"wrote {report_fmt} report to {args.output}", file=sys.stderr)
    else:
        sys.stdout.write(report)
    return 0


def _cmd_reorder(args, http_client=None):
    playlist = _read(args, http_client=http_client)
    so = analyze(playlist)["suggested_order"]
    order_indices = [pos - 1 for pos in so["order"]]
    _apply_exports(args, playlist, order_indices, http_client=http_client)

    if args.json:
        sys.stdout.write(render_json(so))
        return 0
    print(f"Flow score: {so['flow_before']} -> {so['flow_after']} ({so['improvement']:+d})")
    if so["kept_original"]:
        print("The current order already scores best; no change suggested.")
    for t in so["tracks"]:
        print(
            f"{t['new_position']:>3}. {t['artist']} - {t['title']}  "
            f"[{t['key']}, {t['bpm']:g} BPM, energy {t['energy']:g}]  (was #{t['original_position']})"
        )
    return 0


def _cmd_key(args, http_client=None):
    if len(args.key) == 2 and all(_looks_like_single_key(k) for k in args.key):
        a, b = parse_key(args.key[0]), parse_key(args.key[1])
        category, rule = classify_keys(a, b)
        print(f"{a.code} ({a.name}) -> {b.code} ({b.name}): {category.replace('_', ' ')} ({rule})")
        return 0
    key = parse_key(" ".join(args.key))
    print(f"{' '.join(args.key)} = {key.code} ({key.name})")
    print("Compatible: " + ", ".join(f"{k.code} {k.name}" for k in compatible_keys(key)))
    print(f"Energy boost (+2): {key.shifted(2).code} {key.shifted(2).name}")
    print(f"Energy drop (-2):  {key.shifted(-2).code} {key.shifted(-2).name}")
    clashes = [k.code for k in all_keys() if classify_keys(key, k)[0] == "clash"]
    print(f"Clashes ({len(clashes)}): " + ", ".join(clashes))
    return 0


def _looks_like_single_key(text):
    try:
        parse_key(text)
        return True
    except KeyParseError:
        return False


def main(argv=None, http_client=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    # Allow the short form `playlist-analyzer FILE [options]`.
    if argv and argv[0] not in COMMANDS and not argv[0].startswith("-"):
        argv.insert(0, "analyze")
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 1
    handler = {"analyze": _cmd_analyze, "reorder": _cmd_reorder, "key": _cmd_key}[args.command]
    try:
        return handler(args, http_client=http_client)
    except PlaylistParseError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except KeyParseError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
