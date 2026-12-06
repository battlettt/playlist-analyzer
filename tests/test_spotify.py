"""Mocked HTTP tests for the Spotify Web API connector (URLs, PKCE, fetch, 403 handling, live reorder)."""

import base64
import hashlib
import json
import unittest
import urllib.parse

from playlist_analyzer.analysis import analyze
from playlist_analyzer.importers import load_metadata_index
from playlist_analyzer.importers.spotify import (
    SpotifyAudioFeaturesRestrictedError,
    SpotifyError,
    apply_spotify_reorder,
    build_authorize_url,
    compute_reorder_moves,
    exchange_pkce_code,
    generate_pkce_pair,
    is_spotify_source,
    load_spotify_playlist,
    parse_spotify_playlist_id,
)
from tests.helpers import example


def _json_response(status: int, obj: dict, headers: dict = None):
    return status, (headers or {}), json.dumps(obj).encode("utf-8")


class SpotifyUrlAndPkceTest(unittest.TestCase):
    def test_url_and_uri_parsing(self):
        self.assertTrue(is_spotify_source("https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M?si=abc"))
        self.assertTrue(is_spotify_source("spotify:playlist:37i9dQZF1DXcBWIGoYBM5M"))
        self.assertFalse(is_spotify_source("examples/sunset-drive.csv"))

        self.assertEqual(
            parse_spotify_playlist_id("https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M?si=123"),
            "37i9dQZF1DXcBWIGoYBM5M",
        )
        self.assertEqual(
            parse_spotify_playlist_id("https://open.spotify.com/user/dj/playlist/AbCdEf123456"),
            "AbCdEf123456",
        )
        self.assertEqual(
            parse_spotify_playlist_id("spotify:playlist:AbCdEf123456"),
            "AbCdEf123456",
        )
        with self.assertRaises(SpotifyError):
            parse_spotify_playlist_id("https://example.com/not-spotify")

    def test_pkce_challenge_and_token_exchange(self):
        verifier, challenge = generate_pkce_pair()
        expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")
        self.assertEqual(challenge, expected)

        auth_url = build_authorize_url("client123", challenge, state="st42")
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(auth_url).query)
        self.assertEqual(qs["client_id"], ["client123"])
        self.assertEqual(qs["code_challenge_method"], ["S256"])
        self.assertEqual(qs["code_challenge"], [challenge])
        self.assertEqual(qs["state"], ["st42"])

        seen = {}

        def fake_http(method, url, headers, body):
            seen["method"] = method
            seen["url"] = url
            seen["form"] = urllib.parse.parse_qs(body.decode("utf-8"))
            return _json_response(200, {"access_token": "tok_pkce_999", "token_type": "Bearer"})

        tok = exchange_pkce_code("client123", "authcode1", verifier, http_client=fake_http)
        self.assertEqual(tok["access_token"], "tok_pkce_999")
        self.assertEqual(seen["form"]["code_verifier"], [verifier])
        self.assertEqual(seen["form"]["grant_type"], ["authorization_code"])


class SpotifyConnectorTest(unittest.TestCase):
    def _mock_playlist_and_features(self, audio_features_status=200):
        page1 = {
            "id": "pl1234567890",
            "name": "Night Run",
            "snapshot_id": "snap_v1",
            "tracks": {
                "items": [
                    {
                        "track": {
                            "id": "t1",
                            "uri": "spotify:track:t1",
                            "name": "Static Bloom",
                            "artists": [{"name": "Velvet Arcade"}],
                            "duration_ms": 214000,
                        }
                    },
                    {
                        "track": {
                            "id": "t2",
                            "uri": "spotify:track:t2",
                            "name": "Lullaby for Robots",
                            "artists": [{"name": "Nina Okafor-Lind"}],
                            "duration_ms": 262000,
                        }
                    },
                ],
                "next": "https://api.spotify.com/v1/playlists/pl1234567890/tracks?offset=2",
            },
        }
        page2 = {
            "items": [
                {
                    "track": {
                        "id": "t3",
                        "uri": "spotify:track:t3",
                        "name": "Thunder in Aisle Five",
                        "artists": [{"name": "The Cardboard Kings"}],
                        "duration_ms": 187000,
                    }
                },
                {
                    "track": {
                        "id": "t4",
                        "uri": "spotify:track:t4",
                        "name": "Night Bus Anthem",
                        "artists": [{"name": "Velvet Arcade"}],
                        "duration_ms": 254000,
                    }
                },
            ],
            "next": None,
        }
        features = {
            "audio_features": [
                # t1: A minor (pc=9, mode=0 -> 8A), 124 BPM, energy 0.6
                {"id": "t1", "key": 9, "mode": 0, "tempo": 124.0, "energy": 0.6},
                # t2: F# minor (pc=6, mode=0 -> 11A), 88 BPM, energy 0.2 (hard clash & tempo jump!)
                {"id": "t2", "key": 6, "mode": 0, "tempo": 88.0, "energy": 0.2},
                # t3: B minor (pc=11, mode=0 -> 10A), 130 BPM, energy 0.8
                {"id": "t3", "key": 11, "mode": 0, "tempo": 130.0, "energy": 0.8},
                # t4: E minor (pc=4, mode=0 -> 9A), 126 BPM, energy 0.7
                {"id": "t4", "key": 4, "mode": 0, "tempo": 126.0, "energy": 0.7},
            ]
        }

        live_order = ["t1", "t2", "t3", "t4"]
        put_calls = []

        def http_client(method, url, headers, body):
            self.assertEqual(headers.get("Authorization"), "Bearer test_tok")
            if method == "GET" and url.endswith("/v1/playlists/pl1234567890"):
                return _json_response(200, page1)
            if method == "GET" and "offset=2" in url:
                return _json_response(200, page2)
            if method == "GET" and "/v1/audio-features" in url:
                if audio_features_status != 200:
                    return _json_response(
                        audio_features_status,
                        {"error": {"status": audio_features_status, "message": "Forbidden"}},
                    )
                return _json_response(200, features)
            if method == "PUT" and url.endswith("/v1/playlists/pl1234567890/tracks"):
                payload = json.loads(body.decode("utf-8"))
                put_calls.append(payload)
                rs = payload["range_start"]
                ib = payload["insert_before"]
                item = live_order.pop(rs)
                live_order.insert(ib, item)
                return _json_response(200, {"snapshot_id": f"snap_v{len(put_calls) + 1}"})
            raise AssertionError(f"unexpected HTTP call: {method} {url}")

        return http_client, live_order, put_calls

    def test_fetch_paginated_playlist_analyze_and_apply_live_reorder(self):
        http_client, live_order, put_calls = self._mock_playlist_and_features()
        pl = load_spotify_playlist(
            "https://open.spotify.com/playlist/pl1234567890?si=xyz",
            token="test_tok",
            http_client=http_client,
        )
        self.assertEqual(pl.name, "Night Run")
        self.assertEqual(pl.source_format, "spotify")
        self.assertEqual([t.key.code for t in pl.tracks], ["8A", "11A", "10A", "9A"])
        self.assertEqual([t.energy for t in pl.tracks], [6.0, 2.0, 8.0, 7.0])

        result = analyze(pl)
        so = result["suggested_order"]
        self.assertGreater(so["flow_after"], so["flow_before"])
        order_indices = [pos - 1 for pos in so["order"]]

        outcome = apply_spotify_reorder(pl, order_indices, token="test_tok", http_client=http_client)
        self.assertTrue(outcome["changed"])
        self.assertEqual(len(put_calls), len(outcome["moves"]))
        # Verify snapshot chaining
        self.assertEqual(put_calls[0]["snapshot_id"], "snap_v1")
        if len(put_calls) > 1:
            self.assertEqual(put_calls[1]["snapshot_id"], "snap_v2")
        # Verify simulated Spotify playlist order matches suggested order exactly!
        expected_ids = [["t1", "t2", "t3", "t4"][i] for i in order_indices]
        self.assertEqual(live_order, expected_ids)

    def test_audio_features_403_raises_helpful_error_without_metadata_file(self):
        http_client, _, _ = self._mock_playlist_and_features(audio_features_status=403)
        with self.assertRaises(SpotifyAudioFeaturesRestrictedError) as ctx:
            load_spotify_playlist(
                "spotify:playlist:pl1234567890",
                token="test_tok",
                http_client=http_client,
            )
        msg = str(ctx.exception)
        self.assertIn("--metadata-file", msg)
        self.assertIn("extension/", msg)

    def test_audio_features_403_succeeds_with_local_metadata_file(self):
        http_client, _, _ = self._mock_playlist_and_features(audio_features_status=403)
        metadata_index = load_metadata_index(example("mixed-bag.json"))
        pl = load_spotify_playlist(
            "spotify:playlist:pl1234567890",
            token="test_tok",
            metadata_index=metadata_index,
            http_client=http_client,
        )
        self.assertEqual(len(pl.tracks), 4)
        self.assertTrue(any("HTTP 403" in w for w in pl.warnings))
        self.assertEqual(pl.tracks[0].key.code, "8A")
        self.assertEqual(pl.tracks[2].key.code, "10A")

    def test_compute_reorder_moves_exact_for_arbitrary_permutations(self):
        for target in ([0, 1, 2, 3], [3, 2, 1, 0], [2, 0, 3, 1], [1, 4, 0, 3, 2]):
            moves = compute_reorder_moves(target)
            arr = list(range(len(target)))
            for rs, ib in moves:
                self.assertGreater(rs, ib)
                arr.insert(ib, arr.pop(rs))
            self.assertEqual(arr, target)


if __name__ == "__main__":
    unittest.main()
