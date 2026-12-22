"""Métadonnées publiques des filtres vidéo, sans accès à TMDB."""
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import export_web as web


class ExclusionsTest(unittest.TestCase):
    def test_keywords_and_legacy_cache(self):
        def request(url, params):
            self.assertIn("keywords", params["append_to_response"])
            key = "results" if "/tv/" in url else "keywords"
            return Mock(json=lambda: {"keywords": {key: [{"id": 9716}]}})

        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "titles.json"
            cache.write_text(json.dumps({"movie:1": {"ts": time.time()}}))
            pairs = [("movie", 1), ("tv", 1)]
            with patch.object(web, "TITLES_CACHE_FILE", cache), patch.object(web, "CACHE_DIR", cache.parent), \
                    patch.object(web, "request_get", side_effect=request) as get:
                titles = web.load_titles(pairs)
                self.assertEqual(web.load_titles(pairs), titles)
                self.assertEqual(get.call_count, 2)
            for mt, mid in pairs:
                self.assertEqual(web.video_genres(mt, {"id": mid, "genre_ids": [35]}, {35: "Comédie"}, titles),
                                 ["Comédie", "Stand-up"])

    def test_special_and_documentary(self):
        item = {"id": 367735, "genre_ids": [35, 99]}  # The Comeback Kid
        genres = web.serialize_movie(item, 1, {35: "Comédie", 99: "Documentaire"}, {})["genres"]
        self.assertEqual(genres, ["Comédie", "Documentaire", "Stand-up"])
        self.assertIn("Stand-up", web.serialize_series({"id": 91252}, 1, {}, {}, {})["genres"])

    def test_fiction_and_improv(self):
        for mt, mid in [("movie", 416477), ("movie", 703), ("tv", 1400), ("tv", 70796), ("tv", 102349)]:
            tags = {f"{mt}:{mid}": {"standUp": True}}
            genres = web.video_genres(mt, {"id": mid, "genre_ids": [35]}, {35: "Comédie"}, tags)
            self.assertEqual(genres, ["Comédie"])
        self.assertFalse(web.has_stand_up_keyword({"keywords": {"keywords": [{"name": "stand-up comedian"}]}}))
