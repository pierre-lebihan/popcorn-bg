// Les groupes ne contiennent que des liens directs vérifiés par l'export.
// Aucune écriture dans les fiches, le suivi ou les préférences.
const PopcornStories = (() => {
  const key = item => item.type + ":" + item.id;

  function matches(item, link) {
    return item?.genres?.includes("Animation") && Number(item.year) === link.year &&
      /^tt\d+$/.test(link.imdb) && item.imdbUrl === "https://www.imdb.com/title/" + link.imdb + "/";
  }

  // Un changement de découpage ou une liste IMDb tronquée invalide la couverture.
  function coversMain(item, link) {
    if (link.scope !== "main" || !link.source) return false;
    if (item.type === "movie") return true;
    const sizes = link.seasons;
    if (!Array.isArray(sizes) || !sizes.length || item.seasonMode !== "tmdb_seasons" ||
        item.releasedSeasons?.length !== sizes.length || !Array.isArray(item.episodes)) return false;
    const episodes = new Set(item.episodes.map(ep => ep[0] + ":" + ep[1]));
    if (episodes.size !== item.episodes.length) return false;
    for (const [i, n] of sizes.entries()) {
      if (item.releasedSeasons[i] !== i + 1 || !Number.isInteger(n) || n < 1) return false;
      for (let e = 1; e <= n; e++) if (!episodes.delete((i + 1) + ":" + e)) return false;
    }
    return episodes.size === 0;
  }

  // Même sélection d'histoires dans les deux distributions, BG ∪ FR.
  // Les ex æquo occupent le milieu de leur intervalle.
  function percentile(values, score) {
    return Math.round(100 * values.reduce((n, x) => n + (x < score ? 1 : x === score ? 0.5 : 0), 0) / values.length);
  }

  function rank(groups, type) {
    const pairs = [];
    for (const group of groups.values()) {
      const m = group.book.item;
      const videos = group.videos.filter(v => v.item.type === type && v.scope !== "alternative");
      if (videos.length !== 1) continue;
      const v = videos[0];
      if (m.votes >= 1000 && v.item.votes >= 3000 && m.score > 0 && v.item.imdb > 0) pairs.push([m, v]);
    }
    if (pairs.length < 20) return;
    const manga = pairs.map(([m]) => m.score);
    const anime = pairs.map(([, v]) => v.item.imdb);
    for (const [m, v] of pairs) {
      v.ranks = { manga: percentile(manga, m.score), anime: percentile(anime, v.item.imdb), count: pairs.length };
    }
  }

  function build(books, views, active) {
    const index = new Map();
    if (!Array.isArray(books.storyLinks) || !views.BG) return index;
    const all = new Map();
    for (const view of Object.values(views)) {
      if (!view) continue;
      for (const item of [...view.movies, ...view.series]) {
        if (!all.has(key(item))) all.set(key(item), { item, countries: [] });
        const version = all.get(key(item));
        version.countries.push(view.netflixCountry);
        if (view === active) version.item = item;
      }
    }
    const manga = new Map(books.manga.filter(x => x.kind === "manga").map(x => [x.id, x]));
    const groups = new Map();
    const links = books.storyLinks.filter(l => l && ["tv","movie"].includes(l.type) &&
      ["main","partial","start","alternative"].includes(l.scope) && Number.isInteger(l.anime));
    for (const link of links) {
      const id = link.type + ":" + link.tmdb;
      const raw = all.get(id);
      const m = manga.get(link.manga);
      if (!m || !raw || !matches(raw.item, link)) continue;
      if (links.some(l => l !== link && (l.anime === link.anime || (l.type === link.type && l.tmdb === link.tmdb)))) continue;
      if (!groups.has(m.id)) {
        const book = { item: m, key: key(m), available: true };
        groups.set(m.id, { book, videos: [] });
      }
      const group = groups.get(m.id);
      group.videos.push({
        ...raw, key: id, available: raw.countries.includes(active.netflixCountry) && !!raw.item.providers?.length,
        scope: link.scope, main: m.status === "FINISHED" && coversMain(raw.item, link),
        anime: link.anime, title: link.title
      });
      index.set(id, group);
      index.set(key(m), group);
    }
    rank(groups, "tv");
    rank(groups, "movie");
    return index;
  }

  function recommend(group, settings, excluded) {
    const { book, videos } = group;
    const choice = settings.choices[book.key];
    const available = videos.filter(v => v.available && !excluded(v.item));
    const picked = [book, ...available].find(v => v.key === choice);
    if (picked) return { winner: picked, reason: "Ton choix sur cet appareil." };
    if (choice) return { winner: book, reason: "Ton choix est absent ou exclu ici. Il reste mémorisé." };
    let winner = book;
    let advantage = 0;
    for (const v of available) {
      if (!v.main || !v.ranks || v.item.votes < 10000 || book.item.votes < 3000) continue;
      const lead = v.ranks.anime - v.ranks.manga;
      const threshold = (settings.original ? 25 : 5) + (v.item.type === "movie" ? 20 : 0);
      if (lead >= threshold && v.ranks.anime >= 80 && lead > advantage) {
        winner = v;
        advantage = lead;
      }
    }
    if (winner !== book) return { winner, reason: "L’animé couvre la trame principale et se classe nettement mieux dans son support." };
    const reason = !available.length ? "Aucune adaptation disponible dans cette sélection."
      : available.every(v => v.scope === "alternative") ? "Ces versions divergent. Le manga reste le choix de lecture."
      : available.some(v => v.main) ? "Les classements et les votes ne donnent pas assez d’avance à l’animé."
      : "La vidéo ne couvre qu’une partie du récit ou sa couverture reste à confirmer.";
    return { winner, reason };
  }

  function visible(group, id, settings, status, history, excluded) {
    if (!group || (!settings.best && !settings.hide) || !["all", "todoMe", "todoBoth"].includes(status)) return true;
    const { book, videos } = group;
    const current = id === book.key ? book : videos.find(v => v.key === id);
    if (history(current.item) === "catchup") return true;
    // « Masqué » et « à jour » sur une adaptation partielle ne prouvent rien sur l'histoire.
    if (settings.hide && (current === book || current.main) &&
        ((book.item.status === "FINISHED" && history(book.item) === "watched") ||
         videos.some(v => v.main && history(v.item) === "watched"))) return false;
    if (!settings.best || history(current.item) !== "unwatched") return true;
    const { winner } = recommend(group, settings, excluded);
    if (winner === current || current.scope === "alternative" || (current.scope === "main" && !current.main)) return true;
    if (history(winner.item) !== "unwatched") return true;
    // Après une vidéo incomplète, conserver le manga pour poursuivre.
    if (current === book && videos.some(v => v.available && !v.main &&
        ["catchup", "watched"].includes(history(v.item)))) return true;
    return false;
  }

  return { build, recommend, visible };
})();
if (typeof module !== "undefined") module.exports = PopcornStories;
