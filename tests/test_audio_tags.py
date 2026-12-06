"""Pure-Python binary fixture tests for ID3v2/v1 (MP3), FLAC, and M4A/MP4 tag reading."""

import os
import struct
import tempfile
import unittest

from playlist_analyzer.importers.audio_tags import read_audio_tags


def _to_synchsafe(value: int) -> bytes:
    return bytes(
        [
            (value >> 21) & 0x7F,
            (value >> 14) & 0x7F,
            (value >> 7) & 0x7F,
            value & 0x7F,
        ]
    )


def make_mp3_id3v23(frames: list) -> bytes:
    """Build a spec-compliant ID3v2.3 binary header + frames."""
    body = bytearray()
    for frame_id, payload in frames:
        body.extend(frame_id.encode("latin-1"))
        body.extend(struct.pack(">I", len(payload)))
        body.extend(b"\x00\x00")
        body.extend(payload)
    header = b"ID3" + bytes([3, 0, 0]) + _to_synchsafe(len(body))
    return header + bytes(body) + b"\xff\xfb\x90\x00" + b"\x00" * 32


def make_mp3_id3v24(frames: list) -> bytes:
    """Build a spec-compliant ID3v2.4 binary header + synchsafe-sized frames."""
    body = bytearray()
    for frame_id, payload in frames:
        body.extend(frame_id.encode("latin-1"))
        body.extend(_to_synchsafe(len(payload)))
        body.extend(b"\x00\x00")
        body.extend(payload)
    header = b"ID3" + bytes([4, 0, 0]) + _to_synchsafe(len(body))
    return header + bytes(body) + b"\xff\xfb\x90\x00" + b"\x00" * 16


def make_flac(comments: dict, sample_rate: int = 44100, total_samples: int = 44100 * 210) -> bytes:
    """Build a spec-compliant FLAC file with STREAMINFO and VORBIS_COMMENT blocks."""
    # STREAMINFO is 34 bytes: bytes 10..18 pack sample_rate(20)|channels-1(3)|bps-1(5)|total_samples(36)
    packed = ((sample_rate & 0xFFFFF) << 44) | ((1 & 0x7) << 41) | ((15 & 0x1F) << 36) | (total_samples & 0xFFFFFFFFF)
    streaminfo = b"\x00" * 10 + struct.pack(">Q", packed) + b"\x00" * 16
    si_header = bytes([0x00]) + len(streaminfo).to_bytes(3, "big")

    vendor = b"playlist-analyzer-test"
    vc = bytearray(struct.pack("<I", len(vendor)) + vendor)
    vc.extend(struct.pack("<I", len(comments)))
    for k, v in comments.items():
        item = f"{k}={v}".encode("utf-8")
        vc.extend(struct.pack("<I", len(item)) + item)
    vc_header = bytes([0x84]) + len(vc).to_bytes(3, "big")  # is_last=1, type=4 (VORBIS_COMMENT)
    return b"fLaC" + si_header + streaminfo + vc_header + bytes(vc)


def _mp4_box(fourcc: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", 8 + len(payload)) + fourcc + payload


def _mp4_data(type_ind: int, value: bytes) -> bytes:
    return _mp4_box(b"data", struct.pack(">II", type_ind, 0) + value)


def make_m4a(
    title: str,
    artist: str,
    bpm: int,
    key: str,
    energy: str = "",
    genre: str = "House",
    duration_sec: int = 200,
) -> bytes:
    """Build a spec-compliant M4A/MP4 container with mvhd + udta/meta/ilst atoms."""
    ftyp = _mp4_box(b"ftyp", b"M4A \x00\x00\x00\x00M4A isom")
    timescale = 1000
    mvhd_payload = (
        b"\x00\x00\x00\x00"  # version 0 + flags
        + struct.pack(">IIII", 0, 0, timescale, duration_sec * timescale)
        + b"\x00" * 80
    )
    mvhd = _mp4_box(b"mvhd", mvhd_payload)

    ilst_items = bytearray()
    ilst_items.extend(_mp4_box(b"\xa9nam", _mp4_data(1, title.encode("utf-8"))))
    ilst_items.extend(_mp4_box(b"\xa9ART", _mp4_data(1, artist.encode("utf-8"))))
    ilst_items.extend(_mp4_box(b"\xa9gen", _mp4_data(1, genre.encode("utf-8"))))
    ilst_items.extend(_mp4_box(b"tmpo", _mp4_data(21, struct.pack(">H", bpm))))

    def freeform(name: str, val: str) -> bytes:
        mean = _mp4_box(b"mean", b"\x00\x00\x00\x00com.apple.iTunes")
        nm = _mp4_box(b"name", b"\x00\x00\x00\x00" + name.encode("utf-8"))
        dt = _mp4_data(1, val.encode("utf-8"))
        return _mp4_box(b"----", mean + nm + dt)

    if key:
        ilst_items.extend(freeform("initialkey", key))
    if energy:
        ilst_items.extend(freeform("ENERGY", energy))

    ilst = _mp4_box(b"ilst", bytes(ilst_items))
    meta = _mp4_box(b"meta", b"\x00\x00\x00\x00" + ilst)
    udta = _mp4_box(b"udta", meta)
    moov = _mp4_box(b"moov", mvhd + udta)
    return ftyp + moov


class AudioTagsTest(unittest.TestCase):
    def test_id3v23_latin1_and_utf16_frames(self):
        utf16_title = b"\x01" + "Coastline Static".encode("utf-16")
        frames = [
            ("TIT2", utf16_title),
            ("TPE1", b"\x00Mara Vey"),
            ("TBPM", b"\x00124.5"),
            ("TKEY", b"\x008A"),
            ("TCON", b"\x00(18)Deep House"),
            ("TLEN", b"\x00245000"),
            ("COMM", b"\x00eng\x00Energy 7 - Peak set"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "track.mp3")
            with open(path, "wb") as f:
                f.write(make_mp3_id3v23(frames))
            tags = read_audio_tags(path)

        self.assertEqual(tags.container, "mp3")
        self.assertEqual(tags.title, "Coastline Static")
        self.assertEqual(tags.artist, "Mara Vey")
        self.assertEqual(tags.bpm, 124.5)
        self.assertEqual(tags.key, "8A")
        self.assertEqual(tags.genre, "Deep House")
        self.assertAlmostEqual(tags.duration, 245.0)
        self.assertIn("Energy 7", tags.comment)

    def test_id3v24_utf8_txxx_and_popm(self):
        frames = [
            ("TIT2", b"\x03Neon Gulls"),
            ("TPE1", b"\x03Pocket Satellites"),
            ("TBPM", b"\x03118"),
            ("TKEY", b"\x03F#m"),
            ("TXXX", b"\x03ENERGYLEVEL\x008.5"),
            ("POPM", b"dj@example.com\x00\xcc\x00\x00\x00\x01"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "v24.mp3")
            with open(path, "wb") as f:
                f.write(make_mp3_id3v24(frames))
            tags = read_audio_tags(path)

        self.assertEqual(tags.title, "Neon Gulls")
        self.assertEqual(tags.artist, "Pocket Satellites")
        self.assertEqual(tags.bpm, 118.0)
        self.assertEqual(tags.key, "F#m")
        self.assertEqual(tags.energy, 8.5)
        self.assertEqual(tags.rating, 204.0)

    def test_id3v1_and_filename_fallback(self):
        tag = bytearray(b"TAG" + b"\x00" * 125)
        tag[3:15] = b"Late Signal "
        tag[33:43] = b"Kite Band "
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "02 - Ignored - File.mp3")
            with open(path, "wb") as f:
                f.write(b"\x00" * 64 + bytes(tag))
            tags = read_audio_tags(path)
        self.assertEqual(tags.title, "Late Signal")
        self.assertEqual(tags.artist, "Kite Band")
        self.assertIsNone(tags.key)
        self.assertIsNone(tags.bpm)

    def test_flac_streaminfo_and_vorbis_comments(self):
        raw = make_flac(
            {
                "TITLE": "Amber Horizon",
                "ARTIST": "Juniper Atlas",
                "BPM": "126",
                "INITIALKEY": "10A",
                "ENERGY": "8",
                "GENRE": "Progressive House",
            },
            sample_rate=48000,
            total_samples=48000 * 274,
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "amber.flac")
            with open(path, "wb") as f:
                f.write(raw)
            tags = read_audio_tags(path)

        self.assertEqual(tags.container, "flac")
        self.assertEqual(tags.title, "Amber Horizon")
        self.assertEqual(tags.artist, "Juniper Atlas")
        self.assertEqual(tags.bpm, 126.0)
        self.assertEqual(tags.key, "10A")
        self.assertEqual(tags.energy, 8.0)
        self.assertEqual(tags.genre, "Progressive House")
        self.assertAlmostEqual(tags.duration, 274.0)

    def test_m4a_mp4_atoms_and_freeform_key_energy(self):
        raw = make_m4a(
            title="Neon Breakwater",
            artist="Halcyon Freight",
            bpm=124,
            key="9A",
            energy="7",
            genre="House",
            duration_sec=241,
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "neon.m4a")
            with open(path, "wb") as f:
                f.write(raw)
            tags = read_audio_tags(path)

        self.assertEqual(tags.container, "m4a")
        self.assertEqual(tags.title, "Neon Breakwater")
        self.assertEqual(tags.artist, "Halcyon Freight")
        self.assertEqual(tags.bpm, 124.0)
        self.assertEqual(tags.key, "9A")
        self.assertEqual(tags.energy, 7.0)
        self.assertEqual(tags.genre, "House")
        self.assertAlmostEqual(tags.duration, 241.0)


if __name__ == "__main__":
    unittest.main()
