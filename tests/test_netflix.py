"""Tests hors réseau du catalogue public. python -m unittest discover -s tests"""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import export_web as web
import tmdb_top50 as tmdb


class NetflixTest(unittest.TestCase):
    def setUp(self):
        self.cache = {"movie:1:BG": {"imdb_id": "obsolete", "flatrate": [[8, "Netflix"]]}}
        self.details = []
        self.discovered = set()
        self.offers = {
            1: ([8], []),            # Netflix BG uniquement
            2: ([8], [8]),           # commun
            3: ([119, 8], [350]),    # seule l'offre Prime BG reste en vue France
            4: ([350], [8, 119]),    # Apple BG et Netflix FR
            5: ([], [8]),            # Netflix FR uniquement, premier au classement
            6: ([], [119]),          # faux positif Discover
            7: ([8], [8]),           # absent du fichier de notes éligibles
            8: ([8], []),            # sous la limite du classement BG
        }
        self.ratings = {f"tt{i}": (9.9 if i == 5 else 9.5 - i / 10, 5000) for i in self.offers if i != 7}
        for target, name, value in [
            (web, "KEY", "test"), (web, "SID", "test"),
            (web, "get_account", Mock(return_value={"id": 42})),
            (web, "load_tmdb_cache", Mock(return_value=self.cache)),
            (web, "load_imdb_ratings", Mock(return_value=self.ratings)),
            (web, "fetch_genres_map", Mock(return_value={})),
            (web, "enrich_episode_titles_for_shows", Mock(return_value={})),
            (web, "load_titles", Mock(return_value={})),
            (tmdb, "get_rated_ids", Mock(return_value={2})),
            (tmdb, "get_rated_tv_episodes", Mock(return_value={})),
            (tmdb, "request_get", self.request),
            (tmdb, "save_tmdb_cache", Mock()),
            (tmdb, "load_imdb_seasons_for_shows", Mock(return_value={
                key: [[1, 1, 8, 400, "tt01"], [2, 1, 7, 500, "tt02"]] for key in self.ratings
            })),
            (tmdb, "DISCOVER_CONFIG", {k: {"min_tmdb_votes": 50, "pages": 1, "vote_count_pages": 1}
                                      for k in ("movie", "tv")}),
        ]:
            self.enterContext(patch.object(target, name, value))

    def request(self, url, params):
        mt, key = url.split("/")[-2:]
        if mt == "discover":
            country = params["watch_region"]
            self.discovered.add((key, country, params["with_watch_providers"]))
            ids = [1, 2, 3, 4, 7, 8] if country == "BG" else [5, 2, 4, 6, 7]
            data = {"results": [{"id": i, "title": f"Film {i}", "name": f"Série {i}"} for i in ids]}
        else:
            i = int(key)
            self.details.append((mt, i))
            names = {8: "Netflix", 119: "Amazon Prime Video", 350: "Apple TV"}
            countries = {
                country: {
                    "link": f"https://www.themoviedb.org/{mt}/{i}/watch?locale=BG",
                    "flatrate": [{"provider_id": n, "provider_name": names[n]} for n in ids],
                    "rent": [{"provider_id": 8, "provider_name": "Netflix"}],
                } for country, ids in zip(("BG", "FR"), self.offers[i])
            }
            data = {"imdb_id": f"tt{i}", "external_ids": {"imdb_id": f"tt{i}"},
                    "seasons": [{"season_number": n, "episode_count": 1, "air_date": "2020-01-01"} for n in (1, 2)],
                    "watch/providers": {"results": countries}}
        return Mock(json=lambda: data)

    def export(self, out):
        with patch.object(sys, "argv", ["export_web.py", "--out", str(out), "--limit", "4"]):
            web.main()
        return json.loads(out.read_text())

    def test_views(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = self.export(Path(tmp) / "data.json")
        self.assertEqual(self.discovered, {(mt, country, p) for mt in ("movie", "tv")
                                          for country, p in (("BG", "8|119|350"), ("FR", "8"))})
        self.assertCountEqual(self.details, [(mt, i) for mt in ("movie", "tv") for i in self.offers])
        for key, extra in (("movies", "extraMovies"), ("series", "extraSeries")):
            bg = data[key]
            self.assertEqual([x["id"] for x in bg], [1, 2, 3, 4])
            self.assertEqual([x["rankAll"] for x in bg], [1, 2, 3, 4])
            self.assertEqual([x["id"] for x in data["netflixFR"][extra]], [5])
            fr = sorted([x for x in bg + data["netflixFR"][extra] if x.get("rankFR")], key=lambda x: x["rankFR"])
            self.assertEqual([x["id"] for x in fr], [5, 2, 3, 4])
            self.assertEqual([x["id"] for x in fr if x["netflixFrUrl"]], [5, 2, 4])
            self.assertTrue(all(x["watchUrl"].endswith("=BG") for x in bg))
            self.assertTrue(all(x["netflixFrUrl"].endswith("=FR") for x in fr if x["netflixFrUrl"]))
            self.assertFalse(any("vu" in x or "watched_seasons" in x for x in bg + fr))
        self.assertEqual(len(data["netflixFR"]["extraSeries"][0]["episodes"]), 2)

    def test_failure_leaves_previous_export_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "data.json"
            out.write_text("previous")
            self.offers = {i: (bg, []) for i, (bg, _) in self.offers.items()}
            with self.assertRaises(RuntimeError):
                self.export(out)
            self.assertEqual(out.read_text(), "previous")

    def test_partial_discovery_error(self):
        with patch.object(tmdb, "request_get", side_effect=TimeoutError), self.assertRaises(RuntimeError):
            tmdb.fetch_discover("movie", "FR", "8", 1, 100, strict=True)
