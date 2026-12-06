"""Tests for the Chrome/Edge Manifest V3 browser extension (manifest, DOM extraction, parity)."""

import json
import os
import shutil
import subprocess
import unittest

from playlist_analyzer.analysis import analyze
from playlist_analyzer.importers.rekordbox import load_rekordbox_xml
from tests.helpers import ROOT, example

EXT = os.path.join(ROOT, "extension")
DOCS = os.path.join(ROOT, "docs")
NODE = shutil.which("node")


def run_node(script: str) -> str:
    proc = subprocess.run([NODE, "-e", script], cwd=ROOT, capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        raise AssertionError(proc.stderr)
    return proc.stdout


class ExtensionManifestAndAssetsTest(unittest.TestCase):
    def test_manifest_is_valid_mv3_for_spotify_and_youtube_music(self):
        manifest_path = os.path.join(EXT, "manifest.json")
        with open(manifest_path, encoding="utf-8") as f:
            manifest = json.load(f)

        self.assertEqual(manifest["manifest_version"], 3)
        self.assertIn("activeTab", manifest["permissions"])
        self.assertIn("https://open.spotify.com/*", manifest["host_permissions"])
        self.assertIn("https://music.youtube.com/*", manifest["host_permissions"])

        popup_path = os.path.join(EXT, manifest["action"]["default_popup"])
        self.assertTrue(os.path.isfile(popup_path), popup_path)
        with open(popup_path, encoding="utf-8") as f:
            popup_html = f.read()
        for script_ref in ('src="engine.js"', 'src="extractor.js"', 'src="popup.js"'):
            self.assertIn(script_ref, popup_html)

        for _size, icon_rel in manifest["icons"].items():
            icon_path = os.path.join(EXT, icon_rel)
            self.assertTrue(os.path.isfile(icon_path), icon_path)
            with open(icon_path, "rb") as f:
                self.assertEqual(f.read(8), b"\x89PNG\r\n\x1a\n")

        self.assertEqual(len(manifest["content_scripts"]), 1)
        cs = manifest["content_scripts"][0]
        self.assertIn("https://open.spotify.com/playlist/*", cs["matches"])
        self.assertIn("https://music.youtube.com/playlist*", cs["matches"])
        for asset in cs["js"] + cs["css"]:
            self.assertTrue(os.path.isfile(os.path.join(EXT, asset)), asset)

    def test_extension_engine_is_byte_identical_to_docs_app_js(self):
        with open(os.path.join(DOCS, "app.js"), encoding="utf-8") as f:
            docs_js = f.read()
        with open(os.path.join(EXT, "engine.js"), encoding="utf-8") as f:
            ext_js = f.read()
        self.assertEqual(
            ext_js,
            docs_js,
            "extension/engine.js drifted from docs/app.js; run python3 tools/sync_demo.py",
        )


@unittest.skipUnless(NODE, "node is not installed; JS extension checks skipped")
class ExtensionRuntimeTest(unittest.TestCase):
    def test_spotify_and_youtube_music_dom_extractors(self):
        script = r"""
        const EX = require("./extension/extractor.js");

        function node(text, attrs, children) {
          return {
            textContent: text || "",
            attrs: attrs || {},
            children: children || {},
            getAttribute(k) { return this.attrs[k] || null; },
            querySelector(sel) {
              const parts = sel.split(",").map(s => s.trim());
              for (const p of parts) {
                if (this.children[p] && this.children[p].length) return this.children[p][0];
              }
              return null;
            },
            querySelectorAll(sel) {
              const parts = sel.split(",").map(s => s.trim());
              let out = [];
              for (const p of parts) {
                if (this.children[p]) out = out.concat(this.children[p]);
              }
              return out;
            }
          };
        }

        const spotRows = [
          node("", {}, {
            'a[data-testid="internal-track-link"]': [node("Harbor Pulse (Remastered)", { href: "/track/abc123" })],
            'a[href*="/artist/"]': [node("Velvet Arcade")],
            '[data-testid="duration"]': [node("4:08")]
          }),
          node("", {}, {
            'a[data-testid="internal-track-link"]': [node("Voltage Drift", { href: "/track/def456" })],
            'a[href*="/artist/"]': [node("Kite Orchard"), node("Guest DJ")],
            '[data-testid="duration"]': [node("3:52")]
          })
        ];
        const spotDoc = node("", {}, {
          '[data-testid="entityTitle"] h1': [node("Friday Club Set")],
          '[data-testid="playlist-tracklist"] [data-testid="tracklist-row"]': spotRows
        });

        const ytRows = [
          node("", {}, {
            '.title-column a': [node("Midnight Ferry", { href: "watch?v=yt001&list=PL1" })],
            '.secondary-flex-columns a[href*="channel/"]': [node("Mara Vey")],
            '.fixed-columns yt-formatted-string': [node("4:25")]
          }),
          node("", {}, {
            '.title-column a': [node("Neon Breakwater", { href: "watch?v=yt002&list=PL1" })],
            '.secondary-flex-columns a[href*="channel/"]': [node("Halcyon Freight")],
            '.fixed-columns yt-formatted-string': [node("4:01")]
          })
        ];
        const ytDoc = node("", {}, {
          'ytmusic-responsive-header-renderer h1': [node("Late Night YT")],
          'ytmusic-playlist-shelf-renderer ytmusic-responsive-list-item-renderer': ytRows
        });

        const spot = EX.extractFromDocument(spotDoc, "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M");
        const yt = EX.extractFromDocument(ytDoc, "https://music.youtube.com/playlist?list=PL123");
        const bad = EX.detectPlatform("https://example.com/playlist/1");
        process.stdout.write(JSON.stringify({ spot, yt, bad }));
        """
        out = json.loads(run_node(script))
        self.assertIsNone(out["bad"])
        self.assertEqual(out["spot"]["platform"], "spotify")
        self.assertEqual(out["spot"]["playlistName"], "Friday Club Set")
        self.assertEqual(len(out["spot"]["tracks"]), 2)
        self.assertEqual(out["spot"]["tracks"][0]["duration"], 248)
        self.assertEqual(out["spot"]["tracks"][1]["artist"], "Kite Orchard, Guest DJ")

        self.assertEqual(out["yt"]["platform"], "youtube_music")
        self.assertEqual(out["yt"]["playlistName"], "Late Night YT")
        self.assertEqual(out["yt"]["tracks"][0]["title"], "Midnight Ferry")
        self.assertEqual(out["yt"]["tracks"][0]["duration"], 265)
        self.assertEqual(out["yt"]["tracks"][0]["trackId"], "yt001")

    def test_rekordbox_metadata_merge_and_exact_scoring_parity_with_python(self):
        py_playlist = load_rekordbox_xml(example("rekordbox-sample.xml"))
        py_result = analyze(py_playlist)

        with open(example("rekordbox-sample.xml"), encoding="utf-8") as f:
            xml_text = f.read()

        scraped = [
            {
                "position": i + 1,
                "title": t.title + (" (Remastered)" if i == 0 else ""),
                "artist": t.artist,
                "duration": t.duration,
                "key": "",
                "bpm": "",
                "energy": "",
            }
            for i, t in enumerate(py_playlist.tracks)
        ]

        script = (
            'const PA = require("./extension/engine.js");'
            'const EX = require("./extension/extractor.js");'
            f"const xml = {json.dumps(xml_text)};"
            f"const scraped = {json.dumps(scraped)};"
            'const meta = EX.parseMetadataFile(xml, "rekordbox-sample.xml", PA);'
            "const merged = EX.mergeMetadata(scraped, meta);"
            'const res = EX.analyzeTracks(merged.tracks, "Friday Club Set", PA, "spotify");'
            "process.stdout.write(JSON.stringify({ matched: merged.matchedCount, res }));"
        )
        out = json.loads(run_node(script))
        self.assertEqual(out["matched"], 6)
        self.assertEqual(out["res"]["flow_score"], py_result["flow_score"])
        self.assertEqual(
            out["res"]["suggested_order"]["order"],
            py_result["suggested_order"]["order"],
        )
        self.assertEqual(
            out["res"]["suggested_order"]["flow_after"],
            py_result["suggested_order"]["flow_after"],
        )

    def test_content_script_overlay_lifecycle(self):
        script = r"""
        const EX = require("./extension/extractor.js");
        const CT = require("./extension/content.js");
        const nodes = {};
        const doc = {
          body: {
            children: [],
            appendChild(el) { this.children.push(el); nodes[el.id] = el; }
          },
          getElementById(id) { return nodes[id] || null; },
          createElement(tag) {
            return {
              tag, id: "", className: "", innerHTML: "", attrs: {},
              setAttribute(k, v) { this.attrs[k] = v; },
              addEventListener() {},
              remove() { delete nodes[this.id]; }
            };
          }
        };
        const showRes = CT.handleMessage({
          type: "SHOW_REORDERED_OVERLAY",
          payload: {
            playlistName: "Club Set",
            suggested_order: {
              flow_before: 42,
              flow_after: 88,
              improvement: 46,
              tracks: [
                { new_position: 1, original_position: 2, title: "Warm", artist: "A", key: "8A", bpm: 120, energy: 4 },
                { new_position: 2, original_position: 1, title: "Lift", artist: "B", key: "9A", bpm: 123, energy: 6 }
              ],
              transitions: [{ category: "compatible" }]
            }
          }
        }, doc, "https://open.spotify.com/playlist/abc", EX);
        const createdHtml = nodes[CT.OVERLAY_ID] ? nodes[CT.OVERLAY_ID].innerHTML : "";
        const hideRes = CT.handleMessage({ type: "HIDE_REORDERED_OVERLAY" }, doc, "", EX);
        const stillExists = Boolean(nodes[CT.OVERLAY_ID]);
        process.stdout.write(JSON.stringify({ showRes, hideRes, stillExists, createdHtml }));
        """
        out = json.loads(run_node(script))
        self.assertTrue(out["showRes"]["ok"])
        self.assertTrue(out["showRes"]["visible"])
        self.assertIn("Club Set", out["createdHtml"])
        self.assertIn("42 &rarr; 88", out["createdHtml"])
        self.assertTrue(out["hideRes"]["ok"])
        self.assertFalse(out["stillExists"])

    def test_csv_metadata_merge_and_m3u8_export_and_js_syntax(self):
        for fname in ("engine.js", "extractor.js", "content.js", "popup.js"):
            proc = subprocess.run(
                [NODE, "--check", os.path.join(EXT, fname)],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(proc.returncode, 0, f"{fname}: {proc.stderr}")

        with open(example("sunset-drive.csv"), encoding="utf-8") as f:
            csv_text = f.read()

        script = (
            'const PA = require("./extension/engine.js");'
            'const EX = require("./extension/extractor.js");'
            f"const csv = {json.dumps(csv_text)};"
            'const meta = EX.parseMetadataFile(csv, "sunset-drive.csv", PA);'
            'const scraped = ['
            '  { position: 1, title: "Golden Hour Overture", artist: "The Low Tides", key: "", bpm: "", energy: "" },'
            '  { position: 2, title: "Coastline Static (Original Mix)", artist: "Mara Vey", key: "", bpm: "", energy: "" }'
            '];'
            'const merged = EX.mergeMetadata(scraped, meta);'
            'const res = EX.analyzeTracks(merged.tracks, "Sunset Subset", PA, "youtube_music");'
            'const m3u = EX.buildM3u8FromAnalysis(res);'
            'process.stdout.write(JSON.stringify({ matched: merged.matchedCount, flow: res.flow_score, m3u }));'
        )
        out = json.loads(run_node(script))
        self.assertEqual(out["matched"], 2)
        self.assertEqual(out["flow"], 100)
        self.assertIn("#EXTM3U", out["m3u"])
        self.assertIn("#EXTPA:key=8B,bpm=98,energy=3", out["m3u"])


if __name__ == "__main__":
    unittest.main()
