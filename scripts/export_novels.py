#!/usr/bin/env python3
"""
Génère docs/novels.json : catalogue Romans & Essais (8 catégories, fiction & non-fiction).

- Socle curaté en français : data/novels_referentiel.json (279 grands titres équilibrés :
  Littérature, Roman historique, SF & Fantasy, Polar, Philosophie, Dev perso & Psycho,
  Histoire & Biographies, Sciences & Société).
- Enrichissement Hardcover (si HARDCOVER_TOKEN est défini) :
    * Matching fiable sur l'édition canonique (la plus votée) de chaque titre.
    * Découverte complémentaire des livres les mieux notés par genre (tri intemporel par note).
    * Regroupement par saga/série (book_series) : 1 seule fiche par saga (ancrée sur le tome 1,
      note moyenne pondérée de la saga, détail tome par tome dans la fiche) → élimine le biais de
      survie des tomes 2, 3, 6 ou 14 et les doublons de sagas.
    * Exclusion croisée des BD/comics (data/bd_referentiel.json + tags + descriptions).
- Classement équilibré (score /10, indépendant de la récence) :
    * Normalisation par catégorie (z-score sur la note bayésienne Hardcover) pour qu'un chef-d'œuvre
      de philosophie ou de littérature ne soit pas écrasé par les notes de fantasy, + bonus canonique / prix.
- Enrichissement français automatique (Wikipédia FR + Open Library en secours).

Usage :
  HARDCOVER_TOKEN=... python scripts/export_novels.py [--out docs/novels.json]
"""
import argparse
import datetime
import json
import math
import os
import re
import sys
import time
import unicodedata
from pathlib import Path

import requests

ROOT_DIR = Path(__file__).resolve().parent.parent
REF = ROOT_DIR / "data" / "novels_referentiel.json"
BD_REF = ROOT_DIR / "data" / "bd_referentiel.json"
CACHE_PATH = ROOT_DIR / ".cache" / "novels_enrich.json"

HARDCOVER = "https://api.hardcover.app/v1/graphql"
WIKI_FR = "https://fr.wikipedia.org/w/api.php"
WIKI_EN = "https://en.wikipedia.org/w/api.php"
OPENLIBRARY = "https://openlibrary.org/search.json"

UA = "popcorn-bg/1.0 (https://github.com/pierre-lebihan/popcorn-bg)"
STOP = {
    "le", "la", "les", "l", "de", "des", "du", "d", "et", "a", "au", "aux", "en", "un", "une",
    "the", "of", "an", "and", "in", "to", "for", "on", "with", "by", "from",
}
BAD_TITLE_HINTS = (
    "summary", "study guide", "workbook", "book review", "analysis of",
    "cliff notes", "sparknotes", "box set", "boxed set", "omnibus", "coloring book",
    "trivia", "quiz", "companion", "audio interview", "works of ", "secrets of the ",
    "complete collection", "complete series", "collection set",
    "3 books", "2 books", "4 books", "books set", "classique hachette",
)
COMIC_GENRES = {
    "comics", "comic", "comic book", "comic books", "manga", "graphic novels", "graphic novel",
    "comics & graphic novels", "manhwa", "webtoon", "bande dessinee", "bande dessinée",
    "sequential art", "superheroes",
}
COMIC_TITLE_RE = re.compile(r"\bvol\.?\s*\d+\b|\bbatman\b|\bspider-?man\b|\bx-men\b", re.I)
COMIC_DESC_RE = re.compile(
    r"(?<!adapted into a )(?<!into a )\b(graphic novels?|comic books?|comic strips?|manga series|webtoon)\b",
    re.I,
)

HC_SEARCH = """
query ($q: String!) {
  search(query: $q, query_type: "Book", per_page: 20, page: 1) { results }
}
"""

HC_DISCOVER_BY_TAG = """
query ($tag: String!, $minVotes: Int!, $limit: Int!) {
  books(
    where: {
      ratings_count: { _gte: $minVotes }
      rating: { _gte: 4.0 }
      taggable_counts: {
        tag: {
          tag_category: { slug: { _eq: "genre" } }
          tag: { _eq: $tag }
        }
      }
    }
    order_by: { rating: desc }
    limit: $limit
  ) {
    id
    slug
    title
    description
    pages
    release_year
    rating
    ratings_count
    users_count
    cached_tags
    image { url }
    contributions(limit: 3) {
      author { name }
    }
    book_series(limit: 2) {
      position
      series {
        id
        name
        slug
        books_count
      }
    }
  }
}
"""

HC_SERIES_BY_SLUGS = """
query ($slugs: [String!]!) {
  books(where: { slug: { _in: $slugs } }) {
    slug
    book_series(limit: 2) {
      position
      series {
        id
        name
        slug
        books_count
      }
    }
  }
}
"""

HC_SERIES_VOLUMES = """
query ($seriesIds: [Int!]!) {
  series(where: { id: { _in: $seriesIds } }) {
    id
    name
    slug
    books_count
    book_series(
      where: { position: { _gte: 1 }, book: { ratings_count: { _gte: 15 } } }
      order_by: { position: asc }
      limit: 60
    ) {
      position
      book {
        id
        slug
        title
        description
        pages
        release_year
        rating
        ratings_count
        cached_tags
        image { url }
        contributions(limit: 3) {
          author { name }
        }
      }
    }
  }
}
"""

# (tag Hardcover, catégorie interne, min ratings_count, limit)
DISCOVER_SEGMENTS = [
    ("Classics", "litterature", 250, 90),
    ("Literature", "litterature", 200, 60),
    ("Historical Fiction", "historique", 200, 90),
    ("Science Fiction", "sff", 350, 90),
    ("Fantasy", "sff", 400, 90),
    ("Thriller", "polar", 250, 75),
    ("Mystery", "polar", 250, 75),
    ("Philosophy", "philo", 80, 90),
    ("Self-Help", "devperso", 150, 80),
    ("Psychology", "devperso", 120, 80),
    ("History", "histoire", 120, 90),
    ("Biography", "histoire", 150, 70),
    ("Science", "sciences", 100, 90),
    ("Economics", "sciences", 60, 60),
]

GENRE_FR = {
    "fiction": "Fiction",
    "nonfiction": "Essai",
    "non-fiction": "Essai",
    "classics": "Classique",
    "classic": "Classique",
    "literature": "Littérature",
    "literary fiction": "Littérature",
    "historical fiction": "Roman historique",
    "historical": "Historique",
    "history": "Histoire",
    "science fiction": "SF",
    "sci-fi": "SF",
    "fantasy": "Fantasy",
    "dystopia": "Dystopie",
    "dystopian": "Dystopie",
    "mystery": "Mystère",
    "thriller": "Thriller",
    "crime": "Policier",
    "horror": "Horreur",
    "suspense": "Suspense",
    "philosophy": "Philosophie",
    "stoicism": "Stoïcisme",
    "self-help": "Dev perso",
    "self help": "Dev perso",
    "personal development": "Dev perso",
    "psychology": "Psychologie",
    "productivity": "Productivité",
    "business": "Business",
    "finance": "Finances",
    "economics": "Économie",
    "biography": "Biographie",
    "memoir": "Mémoires",
    "autobiography": "Autobiographie",
    "science": "Sciences",
    "physics": "Physique",
    "biology": "Biologie",
    "sociology": "Sociologie",
    "politics": "Politique",
    "war": "Guerre",
    "adventure": "Aventure",
    "romance": "Romance",
    "drama": "Drame",
    "humor": "Humour",
    "spirituality": "Spiritualité",
    "nature": "Nature",
    "environment": "Écologie",
    "technology": "Tech & IA",
    "mythology": "Mythologie",
}

SESSION = requests.Session()
SESSION.headers.update({"User-Agent": UA})


def norm_text(s: str) -> str:
    return unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode("ascii").lower()


def norm_tokens(s: str) -> set[str]:
    return {t for t in re.split(r"[^a-z0-9]+", norm_text(s)) if t and t not in STOP}


def slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", norm_text(s)).strip("-")[:95]


def author_lastnames(authors: str) -> set[str]:
    out: set[str] = set()
    for part in (authors or "").split(","):
        words = [w for w in re.split(r"[^a-z0-9]+", norm_text(part)) if len(w) >= 3]
        if words:
            out.add(words[-1])
    return out


def clean_text(desc: str | None, max_len: int = 850) -> str:
    if not desc:
        return ""
    txt = re.sub(r"<[^>]+>", "", desc)
    txt = re.sub(r"\[\d+\]", "", txt)
    txt = re.sub(r"\n{3,}", "\n\n", txt)
    txt = re.sub(r"[ \t]+", " ", txt).strip()
    if len(txt) <= max_len:
        return txt
    cut = txt[:max_len]
    last_dot = max(cut.rfind(". "), cut.rfind(".\n"))
    if last_dot > max_len * 0.55:
        return cut[: last_dot + 1].strip()
    return cut.rstrip() + "…"


def translate_genres(raw_genres: list[str], cat_label: str) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for g in raw_genres or []:
        k = str(g).strip().lower()
        fr = GENRE_FR.get(k)
        if fr and fr not in seen and fr.lower() != cat_label.lower():
            seen.add(fr)
            out.append(fr)
    return out[:4]


def bayesian_rating(rating: float, votes: int, prior_mean: float = 4.05, prior_m: int = 50) -> float:
    if not rating or rating <= 0:
        return 0.0
    v = max(0, votes)
    return (v * rating + prior_m * prior_mean) / (v + prior_m)


# ---------------- Cache disque ----------------

def load_cache() -> dict:
    if CACHE_PATH.exists():
        try:
            return json.loads(CACHE_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"wiki": {}, "ol": {}}


def save_cache(cache: dict) -> None:
    try:
        CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        CACHE_PATH.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


# ---------------- Hardcover ----------------

def hc_post(token: str, query: str, variables: dict) -> dict | None:
    auth = token if token.lower().startswith("bearer ") else "Bearer " + token
    headers = {"Content-Type": "application/json", "authorization": auth, "User-Agent": UA}
    for attempt in range(4):
        r = SESSION.post(HARDCOVER, json={"query": query, "variables": variables}, headers=headers, timeout=30)
        if r.status_code == 429:
            wait = 15 * (attempt + 1)
            print(f"  ⏳ Hardcover rate limit, pause {wait}s…", file=sys.stderr)
            time.sleep(wait)
            continue
        if r.status_code >= 500:
            time.sleep(5 * (attempt + 1))
            continue
        r.raise_for_status()
        body = r.json()
        if body.get("errors"):
            raise RuntimeError(str(body["errors"])[:300])
        return body.get("data") or {}
    return None


def hc_search(token: str, q: str) -> list[dict]:
    data = hc_post(token, HC_SEARCH, {"q": q})
    if not data:
        return []
    res = (data.get("search") or {}).get("results") or {}
    if isinstance(res, str):
        res = json.loads(res)
    return [h.get("document") or {} for h in (res.get("hits") or [])]


def is_knockoff(doc_title: str, want_title: str) -> bool:
    dt = norm_text(doc_title)
    wt = norm_text(want_title)
    return any(h in dt and h not in wt for h in BAD_TITLE_HINTS)


def is_comic_doc(genres: list[str]) -> bool:
    return any(str(g).strip().lower() in COMIC_GENRES for g in (genres or []))


def best_hc_match(item: dict, docs: list[dict]) -> dict | None:
    """Choisit l'édition canonique Hardcover (priorité à l'auteur + volume de votes)."""
    hc_str = item.get("hc") or ""
    alt_str = item.get("alt") or ""
    title_str = item["title"]
    want_all = norm_tokens(hc_str) | norm_tokens(alt_str) | norm_tokens(title_str)
    # Les tokens auteur incluent aussi ceux présents dans la requête hc (ex. Plato, Dostoevsky, Marcus Aurelius)
    author_toks = norm_tokens(item.get("authors", ""))
    lastnames = author_lastnames(item.get("authors", ""))
    hc_toks = norm_tokens(hc_str)

    best, best_key = None, None
    for d in docs:
        d_title = d.get("title") or ""
        if not d_title or is_knockoff(d_title, hc_str or title_str):
            continue
        if is_comic_doc(d.get("genres") or []):
            continue
        hay_title = norm_tokens(d_title)
        hay_authors_str = " ".join(d.get("author_names") or [])
        hay_authors = norm_tokens(hay_authors_str)
        hay_last = author_lastnames(hay_authors_str)

        # Titre : au moins 1 mot significatif en commun (hors noms d'auteurs)
        title_toks = (want_all - hay_authors) or want_all
        overlap = len(title_toks & hay_title)
        if overlap == 0:
            continue

        # Auteur : correspondance sur nom FR ou sur un token de la requête hc (noms EN : Plato, Seneca, Dostoevsky…)
        auth_ok = bool((lastnames & hay_last) or (author_toks & hay_authors) or (hc_toks & hay_last))
        ratings = int(d.get("ratings_count") or 0)
        if not auth_ok and ratings < 100:
            continue

        # Priorité : bon auteur + édition réellement notée (>= 15 votes) + nombre de votes (édition canonique)
        has_votes = ratings >= 15
        # Évite qu'un autre livre du même auteur partageant juste 1 mot rare batte le vrai titre
        ratio = overlap / max(1, min(len(hay_title), len(title_toks)))
        good_title = ratio >= 0.5 or overlap >= 2
        key = (auth_ok, has_votes, good_title, ratings, overlap)
        if best_key is None or key > best_key:
            best, best_key = d, key
    if best is None or (not best_key[0] and best_key[3] < 200):
        return None
    return best


def extract_cached_genres(cached_tags) -> list[str]:
    if not cached_tags:
        return []
    if isinstance(cached_tags, dict):
        genres = cached_tags.get("Genre") or cached_tags.get("genre") or []
        return [g.get("tag") if isinstance(g, dict) else str(g) for g in genres if g]
    if isinstance(cached_tags, list):
        return [g.get("tag") if isinstance(g, dict) else str(g) for g in cached_tags if g]
    return []


def extract_all_cached_tags(cached_tags) -> list[str]:
    if not cached_tags:
        return []
    out: list[str] = []
    if isinstance(cached_tags, dict):
        for vals in cached_tags.values():
            if isinstance(vals, list):
                for g in vals:
                    out.append(g.get("tag") if isinstance(g, dict) else str(g))
    elif isinstance(cached_tags, list):
        for g in cached_tags:
            out.append(g.get("tag") if isinstance(g, dict) else str(g))
    return [x for x in out if x]


def load_bd_exclusions() -> list[tuple[list[set[str]], set[str]]]:
    """Charge le référentiel BD & comics pour éviter tout doublon dans Romans & Essais (Maus, Watchmen, Saga…)."""
    if not BD_REF.exists():
        return []
    try:
        bd_titles = json.loads(BD_REF.read_text(encoding="utf-8")).get("titles") or []
    except Exception:
        return []
    pairs: list[tuple[list[set[str]], set[str]]] = []
    for it in bd_titles:
        variants = []
        for field in ("title", "hc"):
            toks = norm_tokens(it.get(field) or "")
            if toks:
                variants.append(toks)
        lastnames = author_lastnames(it.get("authors") or "")
        if variants and lastnames:
            pairs.append((variants, lastnames))
    return pairs


def is_in_bd_shelf(title: str, authors: str, bd_exclusions: list[tuple[list[set[str]], set[str]]]) -> bool:
    tt = norm_tokens(title)
    al = author_lastnames(authors)
    if not tt or not al:
        return False
    for variants, bd_last in bd_exclusions:
        if not (al & bd_last):
            continue
        if any(v <= tt for v in variants):
            return True
    return False


def primary_series_info(book_series_list: list[dict] | None) -> tuple[int | None, str, float | None, int]:
    """Retourne (series_id, series_name, position, books_count) de la série principale d'un livre."""
    if not book_series_list:
        return None, "", None, 0
    for bs in book_series_list:
        s = bs.get("series") if isinstance(bs, dict) else None
        if not isinstance(s, dict) or not s.get("id"):
            continue
        bc = int(s.get("books_count") or 0)
        pos = bs.get("position")
        # Ignore les méta-séries fantaisistes (ex. "1001 Books to Read", > 40 livres sans position)
        if bc > 40 and pos is None:
            continue
        return int(s["id"]), str(s.get("name") or "").strip(), (float(pos) if pos is not None else None), bc
    return None, "", None, 0


def fetch_series_for_slugs(token: str, slugs: list[str]) -> dict[str, tuple[int | None, str, float | None, int]]:
    """Récupère par lots les informations de série des livres curatés."""
    out: dict[str, tuple[int | None, str, float | None, int]] = {}
    unique = [s for s in dict.fromkeys(slugs) if s]
    for i in range(0, len(unique), 80):
        batch = unique[i : i + 80]
        try:
            data = hc_post(token, HC_SERIES_BY_SLUGS, {"slugs": batch})
            for b in (data or {}).get("books") or []:
                slug = str(b.get("slug") or "")
                if slug:
                    out[slug] = primary_series_info(b.get("book_series"))
        except Exception as e:
            print(f"  ⚠️ Séries Hardcover lot {i} ignoré : {e}", file=sys.stderr)
            break
        time.sleep(1.05)
    return out


def fetch_series_details(token: str, series_ids: list[int]) -> dict[int, dict]:
    """Récupère les tomes principaux (position entière >= 1) de chaque saga."""
    out: dict[int, dict] = {}
    unique = sorted({int(x) for x in series_ids if x})
    if not unique:
        return out
    print(f"📚 Récupération des tomes de {len(unique)} sagas sur Hardcover…", file=sys.stderr)
    for i in range(0, len(unique), 15):
        batch = unique[i : i + 15]
        try:
            data = hc_post(token, HC_SERIES_VOLUMES, {"seriesIds": batch})
            for s in (data or {}).get("series") or []:
                sid = int(s["id"])
                # Garder un seul livre par position entière (1, 2, 3…) — le plus voté si plusieurs éditions
                by_pos: dict[int, dict] = {}
                for bs in s.get("book_series") or []:
                    pos = bs.get("position")
                    b = bs.get("book") or {}
                    if pos is None or not b.get("title"):
                        continue
                    try:
                        pf = float(pos)
                    except (TypeError, ValueError):
                        continue
                    # Ignorer les novellas intermédiaires (ex. 1.5, 2.5) et les positions > 20
                    if pf < 1 or pf > 20 or abs(pf - round(pf)) > 0.01:
                        continue
                    pi = int(round(pf))
                    votes = int(b.get("ratings_count") or 0)
                    if pi not in by_pos or votes > int(by_pos[pi].get("ratings_count") or 0):
                        by_pos[pi] = b
                volumes = []
                book1 = by_pos.get(1)
                for pi in sorted(by_pos):
                    b = by_pos[pi]
                    votes = int(b.get("ratings_count") or 0)
                    rating = round(float(b.get("rating") or 0), 2)
                    if votes < 20 and pi > 1:
                        continue
                    volumes.append({
                        "pos": pi,
                        "title": str(b.get("title") or "").strip(),
                        "slug": str(b.get("slug") or "").strip(),
                        "rating": rating,
                        "votes": votes,
                        "pages": int(b.get("pages") or 0) or None,
                        "year": str(b.get("release_year") or ""),
                    })
                out[sid] = {
                    "id": sid,
                    "name": str(s.get("name") or "").strip(),
                    "slug": str(s.get("slug") or "").strip(),
                    "volumes": volumes,
                    "book1": book1,
                }
        except Exception as e:
            print(f"  ⚠️ Détails sagas lot {i} ignoré : {e}", file=sys.stderr)
            break
        time.sleep(1.05)
    return out


def aggregate_series_rating(volumes: list[dict], fallback_rating: float, fallback_votes: int) -> tuple[float, int]:
    """Calcule la note pondérée d'une saga (ancrée sur les votes de chaque tome, donc dominée par le tome 1)."""
    rated = [v for v in volumes if v.get("rating", 0) > 0 and v.get("votes", 0) > 0]
    if not rated:
        return fallback_rating, fallback_votes
    tot_w = sum(v["votes"] for v in rated)
    avg = sum(v["rating"] * v["votes"] for v in rated) / tot_w
    # Nombre de votes représentatif = max des tomes (typiquement le tome 1), pour ne pas multiplier par 10
    rep_votes = max(v["votes"] for v in rated)
    return round(avg, 2), rep_votes


def discover_hardcover_books(
    token: str,
    existing_slugs: set[str],
    existing_keys: set[tuple[str, str]],
    existing_series_ids: set[int],
    bd_exclusions: list[tuple[list[set[str]], set[str]]],
) -> tuple[list[dict], dict[int, str]]:
    """Découvre les livres les mieux notés par catégorie.
    - Les one-shots et tomes 1 sont ajoutés directement.
    - Les suites (tome > 1) ne sont PAS ajoutées en doublon : on note leur series_id pour
      résoudre automatiquement leur tome 1 et leurs volumes dans fetch_series_details.
    """
    discovered: list[dict] = []
    extra_series_cats: dict[int, str] = {}
    seen_slugs = set(existing_slugs)
    seen_keys = set(existing_keys)
    seen_series = set(existing_series_ids)

    print("🔎 Découverte des livres les mieux notés sur Hardcover par catégorie…", file=sys.stderr)
    for tag, cat, min_votes, lim in DISCOVER_SEGMENTS:
        try:
            data = hc_post(token, HC_DISCOVER_BY_TAG, {"tag": tag, "minVotes": min_votes, "limit": lim})
            books = (data or {}).get("books") or []
            added = 0
            for b in books:
                slug = str(b.get("slug") or "").strip()
                title = str(b.get("title") or "").strip()
                if not title or not slug or slug in seen_slugs:
                    continue
                if is_knockoff(title, "") or COMIC_TITLE_RE.search(title):
                    continue
                pages = int(b.get("pages") or 0)
                if 0 < pages < 40:
                    continue
                all_tags = extract_all_cached_tags(b.get("cached_tags"))
                if is_comic_doc(all_tags):
                    continue
                desc_clean = clean_text(b.get("description"))
                if COMIC_DESC_RE.search(desc_clean):
                    continue
                authors = ", ".join(
                    c["author"]["name"]
                    for c in (b.get("contributions") or [])
                    if isinstance(c, dict) and isinstance(c.get("author"), dict) and c["author"].get("name")
                )
                if not authors:
                    continue
                if is_in_bd_shelf(title, authors, bd_exclusions):
                    continue

                sid, sname, pos, _bc = primary_series_info(b.get("book_series"))
                if sid is not None:
                    if sid in seen_series:
                        # Saga déjà présente (tome 1 déjà dans le catalogue) → on ignore les suites !
                        continue
                    if pos is not None and pos > 1.05:
                        # Suite d'une saga pas encore présente → on résoudra le tome 1 + tous les tomes ensuite
                        if sid not in extra_series_cats:
                            extra_series_cats[sid] = cat
                        continue

                key = (slugify(title), slugify(authors.split(",")[0]))
                if key in seen_keys:
                    continue
                rating = round(float(b.get("rating") or 0), 2)
                votes = int(b.get("ratings_count") or 0)
                if rating < 4.0 or votes < min_votes:
                    continue

                seen_slugs.add(slug)
                seen_keys.add(key)
                if sid is not None:
                    seen_series.add(sid)
                    extra_series_cats.pop(sid, None)

                img = b.get("image") or {}
                discovered.append({
                    "hc_slug": slug,
                    "title_en": title,
                    "authors": authors,
                    "year": b.get("release_year") or "",
                    "pages": pages or None,
                    "category": cat,
                    "hcRating": rating,
                    "votes": votes,
                    "cover": img.get("url") or "" if isinstance(img, dict) else "",
                    "raw_genres": extract_cached_genres(b.get("cached_tags")),
                    "description_en": desc_clean,
                    "seriesId": sid,
                    "seriesName": sname,
                })
                added += 1
            print(f"  + {added:2d} titres découverts ({tag} → {cat})", file=sys.stderr)
        except Exception as e:
            print(f"  ⚠️ Découverte Hardcover ({tag}) ignorée : {e}", file=sys.stderr)
            if "not found in type" in str(e).lower():
                break
        time.sleep(1.1)

    # Retirer les sagas finalement ajoutées via un tome 1 dans un segment ultérieur
    for sid in seen_series:
        extra_series_cats.pop(sid, None)
    return discovered, extra_series_cats


# ---------------- Wikipédia FR & Open Library ----------------

def wiki_batch_fetch(titles: list[str]) -> dict[str, dict]:
    """Récupère extraits, URL et vignettes sur Wikipédia FR par lots de 20."""
    out: dict[str, dict] = {}
    for i in range(0, len(titles), 20):
        batch = titles[i : i + 20]
        try:
            r = SESSION.get(
                WIKI_FR,
                params={
                    "action": "query",
                    "format": "json",
                    "titles": "|".join(batch),
                    "redirects": 1,
                    "prop": "extracts|pageimages|info",
                    "exintro": 1,
                    "explaintext": 1,
                    "exchars": 750,
                    "exlimit": "max",
                    "pithumbsize": 360,
                    "pilimit": "max",
                    "inprop": "url",
                },
                timeout=20,
            )
            r.raise_for_status()
            q = r.json().get("query") or {}
            norm_map = {x["from"]: x["to"] for x in (q.get("normalized") or [])}
            redir_map = {x["from"]: x["to"] for x in (q.get("redirects") or [])}
            pages_by_title = {}
            for p in (q.get("pages") or {}).values():
                if "missing" in p or not p.get("title"):
                    continue
                pages_by_title[p["title"]] = p
            for orig in batch:
                t = norm_map.get(orig, orig)
                t = redir_map.get(t, t)
                p = pages_by_title.get(t)
                if not p:
                    continue
                extract = clean_text(p.get("extract"))
                if "homonymie" in extract.lower() or "peut désigner" in extract.lower()[:160]:
                    continue
                if len(extract) < 50:
                    continue
                out[orig] = {
                    "title": p.get("title") or orig,
                    "overview": extract,
                    "wikiUrl": p.get("fullurl") or "",
                    "cover": (p.get("thumbnail") or {}).get("source") or "",
                }
        except Exception as e:
            print(f"  ⚠️ Wikipédia FR lot {i}: {e}", file=sys.stderr)
        time.sleep(0.15)
    return out


def wiki_search_one(title: str, author: str) -> dict | None:
    """Recherche ciblée sur Wikipédia FR si le titre direct n'a pas suffi."""
    last = author.split(",")[0].strip().split()[-1] if author else ""
    try:
        r = SESSION.get(
            WIKI_FR,
            params={
                "action": "query",
                "format": "json",
                "list": "search",
                "srsearch": f'"{title}" {last}',
                "srlimit": 3,
            },
            timeout=15,
        )
        r.raise_for_status()
        hits = (r.json().get("query") or {}).get("search") or []
        if not hits:
            return None
        want_t = norm_tokens(title)
        for h in hits:
            ht = norm_tokens(h.get("title") or "")
            snip = norm_text(h.get("snippet") or "")
            if (want_t & ht) or (last and norm_text(last) in snip):
                res = wiki_batch_fetch([h["title"]])
                if h["title"] in res:
                    return res[h["title"]]
    except Exception:
        pass
    return None


def wiki_en_to_fr_batch(books: list[dict]) -> dict[str, dict]:
    """Résout par lots les pages Wikipédia EN → FR (titre français + résumé FR) pour les livres découverts."""
    en_to_fr_title: dict[str, str] = {}
    unique_en = list(dict.fromkeys(b["title_en"] for b in books if b.get("title_en")))
    for i in range(0, len(unique_en), 20):
        batch = unique_en[i : i + 20]
        try:
            r = SESSION.get(
                WIKI_EN,
                params={
                    "action": "query",
                    "format": "json",
                    "titles": "|".join(batch),
                    "prop": "langlinks",
                    "lllang": "fr",
                    "lllimit": "max",
                    "redirects": 1,
                },
                timeout=20,
            )
            r.raise_for_status()
            q = r.json().get("query") or {}
            norm_map = {x["from"]: x["to"] for x in (q.get("normalized") or [])}
            redir_map = {x["from"]: x["to"] for x in (q.get("redirects") or [])}
            fr_by_en = {}
            for p in (q.get("pages") or {}).values():
                if "missing" in p or not p.get("title"):
                    continue
                lls = p.get("langlinks") or []
                if lls and lls[0].get("*"):
                    fr_by_en[p["title"]] = lls[0]["*"]
            for orig in batch:
                t = norm_map.get(orig, orig)
                t = redir_map.get(t, t)
                if t in fr_by_en:
                    en_to_fr_title[orig] = fr_by_en[t]
        except Exception as e:
            print(f"  ⚠️ Wikipédia EN→FR lot {i}: {e}", file=sys.stderr)
        time.sleep(0.12)

    fr_pages = list(dict.fromkeys(en_to_fr_title.values()))
    fr_data = wiki_batch_fetch(fr_pages) if fr_pages else {}
    out: dict[str, dict] = {}
    for b in books:
        fr_page = en_to_fr_title.get(b["title_en"])
        if fr_page and fr_page in fr_data:
            info = dict(fr_data[fr_page])
            clean_fr = re.sub(
                r"\s*\((roman|livre|essai|récit|nouvelle|cycle|trilogie|série|ouvrage)[^)]*\)\s*$",
                "",
                fr_page,
                flags=re.I,
            )
            info["frTitle"] = clean_fr.strip()
            out["hc:" + b["hc_slug"]] = info
    return out


def openlibrary_cover(title: str, author: str) -> tuple[str, int | None]:
    """Récupère une couverture (et un nombre de pages de secours) sur Open Library."""
    first_author = author.split(",")[0].strip() if author else ""
    try:
        r = SESSION.get(
            OPENLIBRARY,
            params={"title": title, "author": first_author, "limit": 4, "fields": "cover_i,number_of_pages_median"},
            timeout=15,
        )
        r.raise_for_status()
        for d in (r.json().get("docs") or []):
            cid = d.get("cover_i")
            pages = d.get("number_of_pages_median")
            if cid:
                return f"https://covers.openlibrary.org/b/id/{cid}-L.jpg", (int(pages) if pages else None)
    except Exception:
        pass
    return "", None


# ---------------- Classement équilibré (anti-biais genre & scolaire) ----------------

def compute_balanced_scores(items: list[dict]) -> None:
    """Calcule un score équilibré /10 par catégorie :
    - Moyenne bayésienne sur la note Hardcover (puis normalisation z-score au sein de chaque catégorie
      pour qu'un 4.15 en Littérature/Philo vaille autant qu'un 4.45 en Fantasy).
    - Bonus transparent pour les prix littéraires majeurs (+0.45) et le canon classique (+0.35),
      compensant le biais des lectures scolaires imposées.
    - Totalement indépendant de l'année de parution.
    """
    by_cat: dict[str, list[dict]] = {}
    for it in items:
        by_cat.setdefault(it["category"], []).append(it)

    for cat, group in by_cat.items():
        rated = [x for x in group if (x.get("hcRating") or 0) > 0 and (x.get("votes") or 0) > 0]
        if rated:
            cat_mean_raw = sum(x["hcRating"] for x in rated) / len(rated)
            bayes_vals = [bayesian_rating(x["hcRating"], x["votes"], prior_mean=cat_mean_raw, prior_m=50) for x in rated]
            mean_b = sum(bayes_vals) / len(bayes_vals)
            var_b = sum((v - mean_b) ** 2 for v in bayes_vals) / len(bayes_vals)
            std_b = max(0.14, math.sqrt(var_b))
        else:
            cat_mean_raw, mean_b, std_b = 4.05, 4.05, 0.2

        for x in group:
            r = float(x.get("hcRating") or 0)
            v = int(x.get("votes") or 0)
            bonus = 0.0
            if x.get("awards"):
                bonus += 0.45
            if x.get("canon"):
                bonus += 0.35
            if r > 0 and v > 0:
                b = bayesian_rating(r, v, prior_mean=cat_mean_raw, prior_m=50)
                z = (b - mean_b) / std_b
                if v < 150:
                    z -= 0.15
                sc = 7.6 + z * 0.72 + bonus
                x["score"] = round(max(5.5, min(9.9, sc)), 2)
            else:
                # Livre sans note Hardcover (ex. auteur FR récent) : score de repli sobre selon prix/canon
                x["score"] = round(7.2 + bonus, 2) if (x.get("awards") or x.get("canon")) else 6.8


def main() -> None:
    parser = argparse.ArgumentParser(description="Exporte le catalogue Romans & Essais (docs/novels.json)")
    parser.add_argument("--out", default=str(ROOT_DIR / "docs" / "novels.json"))
    parser.add_argument("--no-discover", action="store_true", help="Désactive la découverte complémentaire Hardcover")
    parser.add_argument("--no-ol", action="store_true", help="Désactive le secours couverture Open Library")
    args = parser.parse_args()

    ref = json.loads(REF.read_text(encoding="utf-8"))
    categories = ref["categories"]
    titles = ref["titles"]
    token = os.environ.get("HARDCOVER_TOKEN", "").strip()
    cache = load_cache()
    wiki_cache: dict = cache.setdefault("wiki", {})
    ol_cache: dict = cache.setdefault("ol", {})
    bd_exclusions = load_bd_exclusions()

    print(
        f"📖 Export Romans & Essais ({len(titles)} titres curatés, Hardcover {'oui' if token else 'non'})…",
        file=sys.stderr,
    )

    # 1. Wikipédia FR en lot pour les résumés français
    missing_wiki = [it for it in titles if it["id"] not in wiki_cache]
    if missing_wiki:
        print(f"🇫🇷 Récupération des résumés Wikipédia FR ({len(missing_wiki)} titres)…", file=sys.stderr)
        direct_keys = [it.get("wiki") or it["title"] for it in missing_wiki]
        direct_res = wiki_batch_fetch(direct_keys)
        still_missing = []
        for it, wkey in zip(missing_wiki, direct_keys):
            if wkey in direct_res:
                wiki_cache[it["id"]] = direct_res[wkey]
            else:
                still_missing.append(it)
        if still_missing:
            for it in still_missing:
                found = wiki_search_one(it["title"], it["authors"])
                wiki_cache[it["id"]] = found or {}
                time.sleep(0.08)
        save_cache(cache)

    # 2. Enrichissement Hardcover des titres curatés
    out: list[dict] = []
    seen_hc_slugs: set[str] = set()
    seen_keys: set[tuple[str, str]] = set()
    curated_slug_map: dict[str, dict] = {}
    hc_ok = 0

    for idx, it in enumerate(titles, 1):
        cat_info = categories[it["category"]]
        w = wiki_cache.get(it["id"]) or {}
        hc = None

        if token:
            try:
                q = it.get("hc") or f"{it['title']} {it['authors'].split(',')[0]}"
                doc = best_hc_match(it, hc_search(token, q))
                if doc:
                    hc = doc
                    hc_ok += 1
                    if doc.get("slug"):
                        seen_hc_slugs.add(str(doc["slug"]))
                if idx % 30 == 0 or idx == len(titles):
                    print(f"  … Hardcover {idx}/{len(titles)} ({hc_ok} trouvés)", file=sys.stderr)
            except Exception as e:
                print(f"  ⚠️ Hardcover {it['title']!r}: {e}", file=sys.stderr)
            time.sleep(1.05)

        rating = round(float(hc.get("rating") or 0), 2) if hc else 0.0
        votes = int(hc.get("ratings_count") or 0) if hc else 0
        hc_img = ((hc or {}).get("image") or {}).get("url") if isinstance((hc or {}).get("image"), dict) else ""
        cover = hc_img or ""

        pages = int((hc or {}).get("pages") or 0) or it.get("pages") or 0
        if not cover and not args.no_ol:
            if it["id"] not in ol_cache:
                q_title = it.get("alt") or it["title"]
                ol_cov, ol_p = openlibrary_cover(q_title, it["authors"])
                ol_cache[it["id"]] = {"cover": ol_cov, "pages": ol_p}
                time.sleep(0.12)
            ol = ol_cache.get(it["id"]) or {}
            cover = ol.get("cover") or w.get("cover") or ""
            if not pages and ol.get("pages"):
                pages = int(ol["pages"])
        elif not cover:
            cover = w.get("cover") or ""

        raw_genres = (hc or {}).get("genres") or []
        genres = translate_genres(raw_genres, cat_info["short"])
        if cat_info["short"] not in genres:
            genres = [cat_info["short"]] + genres[:3]

        overview = w.get("overview") or clean_text((hc or {}).get("description"))
        alt = it.get("alt") or ""
        if not alt and hc and hc.get("title") and norm_text(hc["title"]) != norm_text(it["title"]):
            alt = str(hc["title"]).strip()

        seen_keys.add((slugify(it["title"]), slugify(it["authors"].split(",")[0])))
        if alt:
            seen_keys.add((slugify(alt), slugify(it["authors"].split(",")[0])))

        hc_slug = str(hc["slug"]) if hc and hc.get("slug") else ""
        entry = {
            "id": it["id"],
            "type": "novel",
            "kind": it["kind"],
            "category": it["category"],
            "title": it["title"],
            "alt": alt,
            "authors": it["authors"],
            "year": str(it.get("year") or ""),
            "pages": pages or None,
            "score": 0.0,
            "hcRating": rating,
            "votes": votes,
            "awards": it.get("awards") or [],
            "canon": bool(it.get("canon")),
            "fr": bool(it.get("fr")),
            "genres": genres,
            "cover": cover,
            "hcUrl": f"https://hardcover.app/books/{hc_slug}" if hc_slug else "",
            "wikiUrl": w.get("wikiUrl") or "",
            "overview": overview,
            "curated": True,
            "_hcSlug": hc_slug,
            "_seriesId": None,
            "seriesName": "",
            "volumes": [],
        }
        out.append(entry)
        if hc_slug:
            curated_slug_map[hc_slug] = entry

    save_cache(cache)

    # 3. Récupération des sagas pour les curatés + découverte Hardcover (sans suites en doublon)
    discovered_count = 0
    if token:
        series_by_slug = fetch_series_for_slugs(token, list(curated_slug_map.keys()))
        existing_series_ids: set[int] = set()
        for slug, entry in curated_slug_map.items():
            sid, sname, _pos, _bc = series_by_slug.get(slug, (None, "", None, 0))
            if sid is not None:
                entry["_seriesId"] = sid
                entry["seriesName"] = sname
                existing_series_ids.add(sid)

        extra_books: list[dict] = []
        extra_series_cats: dict[int, str] = {}
        if not args.no_discover:
            extra_books, extra_series_cats = discover_hardcover_books(
                token, seen_hc_slugs, seen_keys, existing_series_ids, bd_exclusions
            )

        # Récupérer les tomes de toutes les sagas (curatées + découvertes + suites redirigées vers tome 1)
        all_series_ids = set(existing_series_ids) | {b["seriesId"] for b in extra_books if b.get("seriesId")} | set(extra_series_cats.keys())
        series_details = fetch_series_details(token, list(all_series_ids))

        # Transformer les sagas découvertes via un tome > 1 en fiche ancrée sur leur Tome 1
        for sid, cat in extra_series_cats.items():
            sdet = series_details.get(sid)
            if not sdet or not sdet.get("book1"):
                continue
            b1 = sdet["book1"]
            slug = str(b1.get("slug") or "").strip()
            title = str(b1.get("title") or "").strip()
            if not title or not slug or slug in seen_hc_slugs:
                continue
            if is_knockoff(title, "") or COMIC_TITLE_RE.search(title):
                continue
            if is_comic_doc(extract_all_cached_tags(b1.get("cached_tags"))):
                continue
            desc_clean = clean_text(b1.get("description"))
            if COMIC_DESC_RE.search(desc_clean):
                continue
            authors = ", ".join(
                c["author"]["name"]
                for c in (b1.get("contributions") or [])
                if isinstance(c, dict) and isinstance(c.get("author"), dict) and c["author"].get("name")
            )
            if not authors or is_in_bd_shelf(title, authors, bd_exclusions):
                continue
            key = (slugify(title), slugify(authors.split(",")[0]))
            if key in seen_keys:
                continue
            rating = round(float(b1.get("rating") or 0), 2)
            votes = int(b1.get("ratings_count") or 0)
            if rating < 3.9 or votes < 150:
                continue
            seen_hc_slugs.add(slug)
            seen_keys.add(key)
            img = b1.get("image") or {}
            extra_books.append({
                "hc_slug": slug,
                "title_en": title,
                "authors": authors,
                "year": b1.get("release_year") or "",
                "pages": int(b1.get("pages") or 0) or None,
                "category": cat,
                "hcRating": rating,
                "votes": votes,
                "cover": img.get("url") or "" if isinstance(img, dict) else "",
                "raw_genres": extract_cached_genres(b1.get("cached_tags")),
                "description_en": desc_clean,
                "seriesId": sid,
                "seriesName": sdet.get("name") or "",
            })

        # Enrichissement Wikipédia EN → FR par lots pour tous les livres découverts
        uncached = [b for b in extra_books if ("hc:" + b["hc_slug"]) not in wiki_cache]
        if uncached:
            print(f"🇫🇷 Résolution titres/résumés FR Wikipédia ({len(uncached)} livres découverts)…", file=sys.stderr)
            batch_res = wiki_en_to_fr_batch(uncached)
            for b in uncached:
                k = "hc:" + b["hc_slug"]
                wiki_cache[k] = batch_res.get(k) or {}
            save_cache(cache)

        existing_ids = {x["id"] for x in out}
        for b in extra_books:
            cat_info = categories[b["category"]]
            w = wiki_cache.get("hc:" + b["hc_slug"]) or {}
            title_fr = w.get("frTitle") or b["title_en"]
            alt = b["title_en"] if norm_text(title_fr) != norm_text(b["title_en"]) else ""
            sid_slug = slugify(b["hc_slug"] or title_fr)
            if not sid_slug or sid_slug in existing_ids:
                continue
            existing_ids.add(sid_slug)

            genres = translate_genres(b["raw_genres"], cat_info["short"])
            if cat_info["short"] not in genres:
                genres = [cat_info["short"]] + genres[:3]

            out.append({
                "id": sid_slug,
                "type": "novel",
                "kind": cat_info["kind"],
                "category": b["category"],
                "title": title_fr,
                "alt": alt,
                "authors": b["authors"],
                "year": str(b["year"] or ""),
                "pages": b["pages"],
                "score": 0.0,
                "hcRating": b["hcRating"],
                "votes": b["votes"],
                "awards": [],
                "canon": False,
                "fr": False,
                "genres": genres,
                "cover": b["cover"] or w.get("cover") or "",
                "hcUrl": f"https://hardcover.app/books/{b['hc_slug']}",
                "wikiUrl": w.get("wikiUrl") or "",
                "overview": w.get("overview") or b["description_en"],
                "curated": False,
                "_hcSlug": b["hc_slug"],
                "_seriesId": b.get("seriesId"),
                "seriesName": b.get("seriesName") or "",
                "volumes": [],
            })
            discovered_count += 1

        # Attacher les tomes & calculer la note moyenne pondérée de chaque saga (si >= 2 tomes)
        sagas_count = 0
        for entry in out:
            sid = entry.get("_seriesId")
            if sid and sid in series_details:
                sdet = series_details[sid]
                vols = sdet.get("volumes") or []
                if len(vols) >= 2:
                    s_rating, s_votes = aggregate_series_rating(vols, entry["hcRating"], entry["votes"])
                    entry["seriesName"] = sdet.get("name") or entry["seriesName"]
                    entry["hcRating"] = s_rating
                    entry["votes"] = s_votes
                    entry["tomesCount"] = len(vols)
                    entry["volumes"] = [
                        {
                            "pos": v["pos"],
                            "title": v["title"],
                            "rating": v["rating"],
                            "votes": v["votes"],
                            "pages": v["pages"],
                            "year": v["year"],
                        }
                        for v in vols
                    ]
                    sagas_count += 1
        print(f"📚 {sagas_count} sagas regroupées avec détail tome par tome", file=sys.stderr)

    # 4. Nettoyage champs internes + calcul du score équilibré par catégorie
    for entry in out:
        entry.pop("_hcSlug", None)
        entry.pop("_seriesId", None)
        if not entry.get("volumes"):
            entry.pop("volumes", None)
            entry.pop("seriesName", None)

    compute_balanced_scores(out)
    out.sort(key=lambda x: (-x["score"], -x["hcRating"], -x["votes"], x["title"]))

    payload = {
        "generatedAt": datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec="seconds"),
        "referentialUpdatedAt": ref["updatedAt"],
        "categories": categories,
        "novels": out,
    }
    p = Path(args.out)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    with_cov = sum(1 for x in out if x["cover"])
    with_ov = sum(1 for x in out if x["overview"])
    print(
        f"✅ {len(out)} livres ({len(titles)} curatés + {discovered_count} découverts, "
        f"Hardcover {hc_ok}/{len(titles)}, couvertures {with_cov}, résumés {with_ov}) → {p} ({p.stat().st_size / 1024:.0f} Ko)",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()
