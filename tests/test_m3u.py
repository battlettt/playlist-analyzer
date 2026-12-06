"""Tests for M3U/M3U8 reader & writer and local audio folder scanner."""

import os
import tempfile
import unittest

from playlist_analyzer.analysis import analyze
from playlist_analyzer.importers.m3u import (
    load_m3u,
    parse_m3u,
    scan_audio_folder,
    write_m3u8,
)
from playlist_analyzer.parsers import PlaylistParseError
from tests.test_audio_tags import make_flac, make_m4a, make_mp3_id3v23, make_mp3_id3v24


def _populate_audio_library(root_dir):
    """Create a mixed MP3/FLAC/M4A library in a clashy initial order."""
    sub = os.path.join(root_dir, "crate")
    os.makedirs(sub, exist_ok=True)

    f1 = os.path.join(root_dir, "01_clash.mp3")
    with open(f1, "wb") as f:
        f.write(
            make_mp3_id3v23(
                [
                    ("TIT2", b"\x00Voltage Drift"),
                    ("TPE1", b"\x00Kite Orchard"),
                    ("TBPM", b"\x00138"),
                    ("TKEY", b"\x003B"),
                    ("TLEN", b"\x00232000"),
                    ("COMM", b"\x00eng\x00Energy 9"),
                ]
            )
        )

    f2 = os.path.join(root_dir, "02_warm.flac")
    with open(f2, "wb") as f:
        f.write(
            make_flac(
                {
                    "TITLE": "Harbor Pulse",
                    "ARTIST": "Velvet Arcade",
                    "BPM": "120",
                    "INITIALKEY": "8A",
                    "ENERGY": "4",
                },
                sample_rate=44100,
                total_samples=44100 * 240,
            )
        )

    f3 = os.path.join(sub, "03_build.m4a")
    with open(f3, "wb") as f:
        f.write(
            make_m4a(
                title="Neon Breakwater",
                artist="Halcyon Freight",
                bpm=123,
                key="9A",
                energy="6",
                duration_sec=241,
            )
        )

    f4 = os.path.join(sub, "04_lift.mp3")
    with open(f4, "wb") as f:
        f.write(
            make_mp3_id3v24(
                [
                    ("TIT2", b"\x03Amber Horizon"),
                    ("TPE1", b"\x03Juniper Atlas"),
                    ("TBPM", b"\x03125"),
                    ("TKEY", b"\x0310A"),
                    ("TXXX", b"\x03ENERGY\x008"),
                ]
            )
        )

    return [f1, f2, f3, f4]


class M3uAndFolderTest(unittest.TestCase):
    def test_m3u8_round_trip_preserves_exact_relative_paths_and_improves_flow(self):
        with tempfile.TemporaryDirectory() as tmp:
            _populate_audio_library(tmp)
            rel_paths = [
                "01_clash.mp3",
                "02_warm.flac",
                os.path.join("crate", "03_build.m4a"),
                os.path.join("crate", "04_lift.mp3"),
            ]
            m3u_in = os.path.join(tmp, "set.m3u8")
            with open(m3u_in, "w", encoding="utf-8") as f:
                f.write("#EXTM3U\n#PLAYLIST:Club Draft\n")
                for p in rel_paths:
                    f.write(f"#EXTINF:240,Track\n{p}\n")

            pl = load_m3u(m3u_in)
            self.assertEqual(pl.name, "Club Draft")
            self.assertEqual(pl.source_format, "m3u8")
            self.assertEqual(len(pl.tracks), 4)
            self.assertEqual([t.key.code for t in pl.tracks], ["3B", "8A", "9A", "10A"])

            result = analyze(pl)
            so = result["suggested_order"]
            self.assertGreater(so["flow_after"], so["flow_before"])
            order_indices = [pos - 1 for pos in so["order"]]

            m3u_out = os.path.join(tmp, "set-reordered.m3u8")
            write_m3u8(pl, m3u_out, order_indices=order_indices)
            with open(m3u_out, encoding="utf-8") as f:
                out_lines = [line.strip() for line in f if line.strip() and not line.startswith("#")]

            expected_paths = [rel_paths[i] for i in order_indices]
            self.assertEqual(out_lines, expected_paths)

            reloaded = load_m3u(m3u_out)
            self.assertEqual([t.title for t in reloaded.tracks], [pl.tracks[i].title for i in order_indices])
            self.assertEqual(analyze(reloaded)["flow_score"], so["flow_after"])

    def test_audio_folder_scanner_recursive_and_non_recursive(self):
        with tempfile.TemporaryDirectory() as tmp:
            _populate_audio_library(tmp)
            # Non-audio file should be ignored cleanly
            with open(os.path.join(tmp, "notes.txt"), "w", encoding="utf-8") as f:
                f.write("not audio")

            pl_all = scan_audio_folder(tmp, recursive=True)
            self.assertEqual(pl_all.source_format, "audio_folder")
            self.assertEqual(len(pl_all.tracks), 4)

            pl_top = scan_audio_folder(tmp, recursive=False)
            self.assertEqual(len(pl_top.tracks), 2)

            out_m3u = os.path.join(tmp, "crate.m3u8")
            write_m3u8(pl_all, out_m3u)
            reloaded = load_m3u(out_m3u)
            self.assertEqual(len(reloaded.tracks), 4)

    def test_missing_tags_strict_and_lenient(self):
        with tempfile.TemporaryDirectory() as tmp:
            _populate_audio_library(tmp)
            untagged = os.path.join(tmp, "99_untagged.mp3")
            with open(untagged, "wb") as f:
                f.write(b"\xff\xfb\x90\x00" + b"\x00" * 64)

            with self.assertRaises(PlaylistParseError) as ctx:
                scan_audio_folder(tmp, lenient=False)
            self.assertIn("99_untagged.mp3", str(ctx.exception))
            self.assertIn("missing key tag", str(ctx.exception))

            pl = scan_audio_folder(tmp, lenient=True)
            self.assertEqual(len(pl.tracks), 4)
            self.assertTrue(any("99_untagged.mp3" in w for w in pl.warnings))

    def test_extpa_self_contained_m3u8(self):
        text = (
            "#EXTM3U\n"
            "#PLAYLIST:Inline M3U\n"
            "#EXTINF:210,Mara Vey - Coastline Static\n"
            "#EXTPA:key=8A,bpm=120,energy=4\n"
            "tracks/coastline.mp3\n"
            "#EXTINF:225,Juniper Atlas - Paper Lanterns\n"
            "#EXTPA:key=9A,bpm=122,energy=5\n"
            "tracks/lanterns.mp3\n"
        )
        pl = parse_m3u(text)
        self.assertEqual(pl.name, "Inline M3U")
        self.assertEqual(len(pl.tracks), 2)
        self.assertEqual(pl.tracks[0].file_path, "tracks/coastline.mp3")
        self.assertEqual(analyze(pl)["flow_score"], 100)


if __name__ == "__main__":
    unittest.main()
