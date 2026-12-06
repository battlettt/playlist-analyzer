"""Tests for Rekordbox DJ_PLAYLISTS XML reader and writer."""

import os
import tempfile
import unittest
import xml.etree.ElementTree as ET

from playlist_analyzer.analysis import analyze
from playlist_analyzer.importers.rekordbox import (
    build_rekordbox_xml,
    list_rekordbox_playlists,
    load_rekordbox_xml,
    parse_rekordbox_xml,
    write_rekordbox_xml,
)
from playlist_analyzer.parsers import PlaylistParseError, load
from tests.helpers import example


MULTI_PLAYLIST_XML = """<?xml version="1.0" encoding="UTF-8"?>
<DJ_PLAYLISTS Version="1.0.0">
  <PRODUCT Name="rekordbox" Version="6.8.0" Company="AlphaTheta"/>
  <COLLECTION Entries="5">
    <TRACK TrackID="1" Name="Warm Opening" Artist="Artist A" Genre="Deep House" TotalTime="240" AverageBpm="118.00" Tonality="Am" Rating="102" Comments="Energy 4" Location="file://localhost/music/01.mp3"/>
    <TRACK TrackID="2" Name="Clash Peak" Artist="Artist B" Genre="Techno" TotalTime="215" AverageBpm="136.00" Tonality="1d" Rating="255" Comments="Peak banger" Location="file://localhost/music/02.mp3"/>
    <TRACK TrackID="3" Name="Smooth Middle" Artist="Artist C" Genre="House" TotalTime="230" AverageBpm="121.00" Tonality="2m" Rating="0" Comments="" Location="file://localhost/music/03.mp3"/>
    <TRACK TrackID="4" Name="Lift Up" Artist="Artist D" Genre="House" TotalTime="245" AverageBpm="124.00" Tonality="10A" Rating="204" Comments="E8" Location="file://localhost/music/04.mp3"/>
    <TRACK TrackID="5" Name="Bad Track" Artist="Artist E" AverageBpm="0" Tonality="" />
  </COLLECTION>
  <PLAYLISTS>
    <NODE Type="0" Name="ROOT" Count="2">
      <NODE Type="0" Name="Club" Count="1">
        <NODE Name="Main Floor" Type="1" KeyType="0" Entries="4">
          <TRACK Key="2"/>
          <TRACK Key="1"/>
          <TRACK Key="4"/>
          <TRACK Key="3"/>
        </NODE>
      </NODE>
      <NODE Name="By Location" Type="1" KeyType="1" Entries="2">
        <TRACK Key="file://localhost/music/01.mp3"/>
        <TRACK Key="file://localhost/music/04.mp3"/>
      </NODE>
    </NODE>
  </PLAYLISTS>
</DJ_PLAYLISTS>
"""


class RekordboxImporterTest(unittest.TestCase):
    def test_sample_file_parses_and_round_trips(self):
        pl = load_rekordbox_xml(example("rekordbox-sample.xml"))
        self.assertEqual(pl.name, "Friday Club Set")
        self.assertEqual(pl.source_format, "rekordbox")
        self.assertEqual(len(pl.tracks), 6)
        self.assertEqual(pl.tracks[0].key.code, "8A")
        self.assertEqual(pl.tracks[0].bpm, 122.0)
        self.assertEqual(pl.tracks[0].energy, 6.0)
        # Rating=102 (2 stars) -> energy 4.0 where Comments had no explicit energy
        self.assertEqual(pl.tracks[2].energy, 4.0)
        self.assertTrue(any("Rating" in w for w in pl.warnings))

        result = analyze(pl)
        so = result["suggested_order"]
        self.assertGreaterEqual(so["flow_after"], so["flow_before"])
        order_indices = [pos - 1 for pos in so["order"]]

        with tempfile.TemporaryDirectory() as tmp:
            out_path = os.path.join(tmp, "reordered.xml")
            write_rekordbox_xml(pl, out_path, order_indices=order_indices)
            playlists = list_rekordbox_playlists(out_path)
            self.assertIn("Friday Club Set", playlists)
            self.assertIn("Friday Club Set (Reordered)", playlists)

            reloaded = load_rekordbox_xml(out_path, playlist_name="Friday Club Set (Reordered)")
            self.assertEqual(len(reloaded.tracks), 6)
            self.assertEqual(
                [t.title for t in reloaded.tracks],
                [pl.tracks[i].title for i in order_indices],
            )
            reloaded_result = analyze(reloaded)
            self.assertEqual(reloaded_result["flow_score"], so["flow_after"])

    def test_open_key_and_musical_tonality_and_energy_heuristics(self):
        pl = parse_rekordbox_xml(MULTI_PLAYLIST_XML, playlist_name="Main Floor")
        self.assertEqual(len(pl.tracks), 4)
        # Track 2: Tonality="1d" (Open Key C major = 8B), Rating=255 (5 stars -> 10.0)
        self.assertEqual(pl.tracks[0].title, "Clash Peak")
        self.assertEqual(pl.tracks[0].key.code, "8B")
        self.assertEqual(pl.tracks[0].energy, 10.0)
        # Track 1: Tonality="Am" -> 8A, Comments="Energy 4" -> 4.0
        self.assertEqual(pl.tracks[1].key.code, "8A")
        self.assertEqual(pl.tracks[1].energy, 4.0)
        # Track 4: Comments="E8" -> 8.0
        self.assertEqual(pl.tracks[2].key.code, "10A")
        self.assertEqual(pl.tracks[2].energy, 8.0)
        # Track 3: Tonality="2m" (Open Key E minor = 9A), Rating=0, Comments="" -> BPM heuristic
        self.assertEqual(pl.tracks[3].key.code, "9A")
        self.assertGreater(pl.tracks[3].energy, 5.0)
        self.assertTrue(any("BPM heuristic" in w for w in pl.warnings))

    def test_key_type_1_location_references(self):
        pl = parse_rekordbox_xml(MULTI_PLAYLIST_XML, playlist_name="By Location")
        self.assertEqual([t.title for t in pl.tracks], ["Warm Opening", "Lift Up"])
        self.assertEqual(pl.tracks[0].file_path, "/music/01.mp3")

    def test_missing_playlist_name_lists_available(self):
        with self.assertRaises(PlaylistParseError) as ctx:
            parse_rekordbox_xml(MULTI_PLAYLIST_XML, playlist_name="Nonexistent")
        self.assertIn("Main Floor", str(ctx.exception))
        self.assertIn("By Location", str(ctx.exception))

    def test_collection_fallback_strict_vs_lenient(self):
        xml_no_playlists = MULTI_PLAYLIST_XML.split("<PLAYLISTS>")[0] + "</DJ_PLAYLISTS>"
        with self.assertRaises(PlaylistParseError) as ctx:
            parse_rekordbox_xml(xml_no_playlists)
        self.assertIn("row 5", str(ctx.exception))

        pl = parse_rekordbox_xml(xml_no_playlists, lenient=True)
        self.assertEqual(len(pl.tracks), 4)
        self.assertTrue(any("skipped row 5" in w for w in pl.warnings))

    def test_synthesize_rekordbox_xml_from_csv_playlist(self):
        csv_pl = load(example("sunset-drive.csv"))
        order = list(reversed(range(len(csv_pl.tracks))))
        xml_text = build_rekordbox_xml(csv_pl, order_indices=order, new_playlist_name="Sunset Export")
        root = ET.fromstring(xml_text)
        self.assertEqual(root.tag, "DJ_PLAYLISTS")
        reloaded = parse_rekordbox_xml(xml_text, playlist_name="Sunset Export")
        self.assertEqual(len(reloaded.tracks), len(csv_pl.tracks))
        self.assertEqual(reloaded.tracks[0].title, csv_pl.tracks[-1].title)
        self.assertEqual(reloaded.tracks[0].key.code, csv_pl.tracks[-1].key.code)


if __name__ == "__main__":
    unittest.main()
