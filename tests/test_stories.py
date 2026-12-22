"""Contrat des rapprochements AniList, sans réseau."""
import json
import unittest
from unittest.mock import patch

from scripts import export_books as books


class StoryTest(unittest.TestCase):
    def setUp(self):
        self.rows = json.loads((books.ROOT_DIR / "data/anime.json").read_text())
        self.manga = [{"id": 30025, "kind": "manga"}]

    def test_registry(self):
        self.assertEqual(len(self.rows), len({(x["type"], x["tmdb"]) for x in self.rows}))
        self.assertEqual(len(self.rows), len({x["anime"] for x in self.rows}))
        self.assertEqual(len(self.rows), len({x["imdb"] for x in self.rows}))
        for x in self.rows:
            self.assertIn(x["scope"], {"main", "partial", "start", "alternative"})
            if x["scope"] == "main":
                self.assertTrue(x["source"].startswith("https://"))
                if x["type"] == "tv":
                    self.assertTrue(all(n > 0 for n in x["seasons"]))
        self.assertNotIn(("tv", 111110), {(x["type"], x["tmdb"]) for x in self.rows})

    def test_direct_adaptations_only(self):
        def edge(anime, year, relation="ADAPTATION", fmt="TV"):
            return {"relationType": relation, "node": {
                "type": "ANIME", "id": anime, "format": fmt, "startDate": {"year": year}}}

        def links(edges):
            response = {"Page": {"media": [{"id": 30025, "relations": {"edges": edges}}]}}
            with patch.object(books, "gql", return_value=response):
                return books.verified_links(self.manga, self.rows)

        result = links([edge(5114, 2009), edge(121, 2003)])
        self.assertEqual({r["tmdb"]: r["scope"] for r in result}, {31911: "main", 37863: "alternative"})
        for invalid in [edge(5114, 2009, "SEQUEL"), edge(5114, 2009, "SIDE_STORY"),
                        edge(5114, 2010), edge(5114, 2009, fmt="MOVIE")]:
            self.assertEqual(links([invalid]), [])

    def test_optional_enrichment(self):
        with patch.object(books, "gql", side_effect=RuntimeError):
            self.assertEqual(books.story_links(self.manga), [])
