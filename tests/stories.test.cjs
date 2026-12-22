const test = require("node:test");
const assert = require("node:assert/strict");
const { build, recommend, visible } = require("../docs/stories.js");
const registry = require("../data/anime.json");

function fixture(id = 31911) {
  const link = { ...registry.find(x => x.tmdb === id) };
  const book = { type: "manga", id: link.manga, kind: "manga", status: "FINISHED", score: 8, votes: 5000 };
  const video = {
    type: link.type, id, imdbUrl: "https://www.imdb.com/title/" + link.imdb + "/", year: String(link.year),
    genres: ["Animation"], providers: ["Netflix"], imdb: 9, votes: 50000, seasonMode: "tmdb_seasons",
    releasedSeasons: link.seasons?.map((_, i) => i + 1),
    episodes: link.seasons?.flatMap((n, i) => Array.from({ length: n }, (_, j) => [i + 1, j + 1]))
  };
  const BG = { netflixCountry: "BG", series: [], movies: [] };
  const FR = { ...BG, netflixCountry: "FR", [link.type === "tv" ? "series" : "movies"]: [video] };
  const books = { manga: [book], storyLinks: [link] };
  const group = (country = FR) => build(books, { BG, FR }, country).get("manga:" + link.manga);
  return { link, book, video, books, group, BG, FR };
}
const defaults = { best: true, original: true, hide: false, choices: {} };
const no = () => false;
const empty = () => "unwatched";

test("Ancien export, collisions et live-action ne masquent aucun titre", () => {
  const f = fixture(37854);
  f.video.genres = ["Action"];
  assert.equal(f.group(), undefined);
  f.video.genres = ["Animation"];
  f.books.storyLinks.push({ ...f.link, manga: 1 });
  assert.equal(f.group(), undefined);
  f.books.storyLinks.pop();
  f.video.imdbUrl = "https://www.imdb.com/title/tt0000000/";
  assert.equal(f.group(), undefined);
  delete f.books.storyLinks;
  assert.equal(f.group(), undefined);
});

test("Rangs relatifs calculés sur les mêmes paires, seuil de votes et préférence", () => {
  const fixtures = Array.from({ length: 25 }, (_, i) => {
    const f = fixture();
    f.link.anime = f.link.tmdb = f.link.manga = f.video.id = f.book.id = i + 1;
    f.book.score = 7 + i / 10;
    f.video.imdb = 7 + i / 10;
    return f;
  });
  const active = { ...fixtures[0].FR, series: fixtures.map(x => x.video) };
  const books = { manga: fixtures.map(x => x.book), storyLinks: fixtures.map(x => x.link) };
  const get = () => build(books, { BG: active }, active).get("manga:1");
  const f = fixtures[0];
  f.video.imdb = 10;
  let group = get();
  assert.deepEqual(group.videos[0].ranks, { manga: 2, anime: 98, count: 25 });
  assert.equal(recommend(group, defaults, no).winner.item, f.video);
  assert.equal(recommend(group, defaults, () => true).winner.item, f.book);
  f.video.votes = 5000;
  assert.equal(recommend(get(), defaults, no).winner.item, f.book);
  f.video.votes = 50000;
  f.book.score = 9.1;
  group = get();
  assert.equal(recommend(group, defaults, no).winner.item, f.book);
  assert.equal(recommend(group, { ...defaults, original: false }, no).winner.item, f.video);
});

test("Choix local, pays indisponible, exclusion et retour à l’automatique", () => {
  const f = fixture(149);
  const settings = { ...defaults, choices: { "manga:30664": "movie:149" } };
  assert.equal(recommend(f.group(), settings, no).winner.item, f.video);
  assert.equal(recommend(f.group(f.BG), settings, no).winner.item, f.book);
  assert.equal(recommend(f.group(), settings, () => true).winner.item, f.book);
  assert.equal(recommend(f.group(), defaults, no).winner.item, f.book);
  assert.equal(visible(f.group(), "manga:30664", settings, "all", empty, no), false);
  assert.equal(visible(f.group(), "manga:30664", settings, "all", x => x === f.video ? "watched" : empty(), no), true);
});

test("Historique, versions divergentes et suites restent indépendants", () => {
  const settings = { ...defaults, hide: true };
  for (const id of [88803, 37854, 37863, 31911, 1429]) {
    const f = fixture(id);
    const group = f.group();
    const seen = x => x === f.video ? "watched" : empty();
    const show = (g, history) => visible(g, g.book.key, settings, "todoMe", history, no);
    assert.equal(show(group, seen), f.link.scope !== "main");
    assert.equal(show(group, x => x === f.video ? "locked" : empty()), true);
    assert.equal(show(group, () => "catchup"), true);
    assert.equal(visible(group, group.videos[0].key, settings, "watched", seen, no), true);
    if (f.link.scope === "alternative") {
      assert.equal(visible(group, group.videos[0].key, settings, "all", empty, no), true);
    }
    if (f.link.scope === "main") {
      assert.equal(show(f.group(f.BG), seen), false);
      f.video.episodes.pop();
      assert.equal(show(f.group(), seen), true);
      assert.equal(visible(f.group(), group.videos[0].key, settings, "all", empty, no), true);
    }
  }
});
