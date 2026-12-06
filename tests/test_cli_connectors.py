"""CLI integration tests for Rekordbox XML, M3U8/audio folders, Spotify, and pyproject.toml."""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import tomllib
import unittest

from playlist_analyzer import cli
from playlist_analyzer.importers.m3u import load_m3u
from playlist_analyzer.importers.rekordbox import load_rekordbox_xml
from tests.helpers import ROOT, example
from tests.test_m3u import _populate_audio_library


def run_cli(*args, stdin=None):
    return subprocess.run(
        [sys.executable, "-m", "playlist_analyzer", *args],
        cwd=ROOT,
        input=stdin,
        capture_output=True,
        text=True,
        timeout=60,
    )


class CliConnectorsTest(unittest.TestCase):
    def test_pyproject_exposes_playlist_analyzer_console_script(self):
        with open(os.path.join(ROOT, "pyproject.toml"), "rb") as f:
            data = tomllib.load(f)
        self.assertEqual(data["project"]["name"], "playlist-analyzer")
        self.assertEqual(data["project"]["scripts"]["playlist-analyzer"], "playlist_analyzer.cli:main")
        self.assertEqual(data["project"]["dependencies"], [])

    def test_cli_rekordbox_analyze_json_and_write_rekordbox(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_xml = os.path.join(tmp, "out.xml")
            proc = run_cli(
                "analyze",
                example("rekordbox-sample.xml"),
                "--json",
                "--write-rekordbox",
                out_xml,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            report = json.loads(proc.stdout)
            self.assertEqual(report["playlist"]["name"], "Friday Club Set")
            self.assertEqual(report["playlist"]["source_format"], "rekordbox")
            self.assertIn("wrote reordered Rekordbox XML", proc.stderr)

            reloaded = load_rekordbox_xml(out_xml, playlist_name="Friday Club Set (Reordered)")
            self.assertEqual(len(reloaded.tracks), 6)

    def test_cli_audio_folder_and_write_m3u8(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib_dir = os.path.join(tmp, "my_crate")
            os.makedirs(lib_dir)
            _populate_audio_library(lib_dir)
            out_m3u = os.path.join(tmp, "reordered.m3u8")

            proc = run_cli("analyze", lib_dir, "--json", "--write-m3u8", out_m3u)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            report = json.loads(proc.stdout)
            self.assertEqual(report["playlist"]["source_format"], "audio_folder")
            self.assertEqual(report["playlist"]["track_count"], 4)
            self.assertIn("wrote reordered M3U8 playlist", proc.stderr)

            reloaded = load_m3u(out_m3u)
            self.assertEqual(len(reloaded.tracks), 4)
            self.assertEqual(
                [t.title for t in reloaded.tracks],
                [t["title"] for t in report["suggested_order"]["tracks"]],
            )

    def test_cli_spotify_url_and_apply_spotify_mocked(self):
        live_order = ["t1", "t2", "t3"]

        def fake_http(method, url, headers, body):
            if method == "GET" and url.endswith("/v1/playlists/plXYZ1234567"):
                return 200, {}, json.dumps(
                    {
                        "id": "plXYZ1234567",
                        "name": "CLI Spot",
                        "snapshot_id": "s1",
                        "tracks": {
                            "items": [
                                {"track": {"id": "t1", "uri": "spotify:track:t1", "name": "Peak Clash", "artists": [{"name": "A"}], "duration_ms": 200000}},
                                {"track": {"id": "t2", "uri": "spotify:track:t2", "name": "Warm Start", "artists": [{"name": "B"}], "duration_ms": 210000}},
                                {"track": {"id": "t3", "uri": "spotify:track:t3", "name": "Smooth Next", "artists": [{"name": "C"}], "duration_ms": 220000}},
                            ],
                            "next": None,
                        },
                    }
                ).encode("utf-8")
            if method == "GET" and "/v1/audio-features" in url:
                return 200, {}, json.dumps(
                    {
                        "audio_features": [
                            {"id": "t1", "key": 1, "mode": 1, "tempo": 140.0, "energy": 0.9},   # 3B
                            {"id": "t2", "key": 9, "mode": 0, "tempo": 120.0, "energy": 0.4},   # 8A
                            {"id": "t3", "key": 4, "mode": 0, "tempo": 122.0, "energy": 0.6},   # 9A
                        ]
                    }
                ).encode("utf-8")
            if method == "PUT" and url.endswith("/v1/playlists/plXYZ1234567/tracks"):
                payload = json.loads(body.decode("utf-8"))
                item = live_order.pop(payload["range_start"])
                live_order.insert(payload["insert_before"], item)
                return 200, {}, json.dumps({"snapshot_id": "s2"}).encode("utf-8")
            raise AssertionError(f"unexpected {method} {url}")

        stdout_buf, stderr_buf = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
            rc = cli.main(
                [
                    "analyze",
                    "https://open.spotify.com/playlist/plXYZ1234567",
                    "--spotify-token",
                    "tok_cli",
                    "--apply-spotify",
                    "--json",
                ],
                http_client=fake_http,
            )
        self.assertEqual(rc, 0, stderr_buf.getvalue())
        report = json.loads(stdout_buf.getvalue())
        self.assertEqual(report["playlist"]["name"], "CLI Spot")
        self.assertEqual(report["playlist"]["source_format"], "spotify")
        self.assertIn("reordered Spotify playlist plXYZ1234567", stderr_buf.getvalue())
        expected_ids = [["t1", "t2", "t3"][pos - 1] for pos in report["suggested_order"]["order"]]
        self.assertEqual(live_order, expected_ids)

    def test_cli_reorder_command_exports_rekordbox_and_m3u8(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_xml = os.path.join(tmp, "reordered.xml")
            out_m3u = os.path.join(tmp, "reordered.m3u8")
            proc = run_cli(
                "reorder",
                example("rekordbox-sample.xml"),
                "--write-rekordbox",
                out_xml,
                "--write-m3u8",
                out_m3u,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("Flow score:", proc.stdout)
            self.assertTrue(os.path.isfile(out_xml))
            self.assertTrue(os.path.isfile(out_m3u))
            with open(out_m3u, encoding="utf-8") as f:
                m3u_text = f.read()
            self.assertIn("#EXTM3U", m3u_text)
            self.assertIn("Harbor Pulse.mp3", m3u_text)


if __name__ == "__main__":
    unittest.main()
