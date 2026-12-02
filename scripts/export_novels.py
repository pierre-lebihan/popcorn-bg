#!/usr/bin/env python3
"""
Génère docs/novels.json : catalogue Romans & Essais (8 catégories, fiction & non-fiction).

- Socle curaté en français : data/novels_referentiel.json (250+ grands titres équilibrés :
  Littérature, Roman historique, SF & Fantasy, Polar, Philosophie, Dev perso & Psycho,
  Histoire & Biographies, Sciences & Société).
- Enrichissement Hardcover (si HARDCOVER_TOKEN est défini) :
    * Notes lecteurs (/5), nombre de votes, couvertures HD, nombre de pages, genres, liens.
    * Découverte complémentaire des titres les mieux notés par genre sur Hardcover.
- Enrichissement français automatique (Wikipédia FR + Open Library en secours) :
    * Résumés en français, liens Wikipédia FR, couvertures de secours.
- Les « lus » ne sont PAS ici : ils sont stockés dans Supabase (colonne novels de popcorn_user_state).

Usage :
  HARDCOVER_TOKEN=... python scripts/export_novels.py [--out docs/novels.json]
"""
import argparse
import datetime
import json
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
    "summary of", "study guide", "workbook", "book review", "analysis of",
    "cliff notes", "sparknotes", "box set", "boxed set", "omnibus", "coloring book",
    "trivia", "quiz", "companion guide", "complete collection", "complete series",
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
  search(query: $q, query_type: "Book", per_page: 10, page: 1) { results }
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
  }
}
"""

# (tag Hardcover, catégorie interne, min ratings_count, limit)
# Tri par meilleure note (rating: desc) avec seuil minimal de votes par catégorie :
# arbitrage intemporel basé sur la qualité, indépendant de la récence ou des trends.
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


def bayesian_score(rating: float, votes: int, prior_mean: float = 4.05, prior_m: int = 40) -> float:
    if not rating or rating <= 0:
        return 0.0
    v = max(0, votes)
    return round((v * rating + prior_m * prior_mean) / (v + prior_m), 2)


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
    want_title = item.get("alt") or item.get("hc") or item["title"]
    want_toks = norm_tokens(want_title) | norm_tokens(item["title"])
    author_toks = norm_tokens(item.get("authors", ""))
    # Retirer les tokens de l'auteur de want_toks si hc incluait l'auteur
    title_only_toks = want_toks - author_toks or want_toks

    best, best_key = None, None
    for d in docs:
        d_title = d.get("title") or ""
        if not d_title or is_knockoff(d_title, want_title):
            continue
        if is_comic_doc(d.get("genres") or []):
            continue
        hay_title = norm_tokens(d_title)
        hay_authors = norm_tokens(" ".join(d.get("author_names") or []))
        overlap = len(title_only_toks & hay_title)
        auth_overlap = len(author_toks & hay_authors)
        if overlap == 0:
            continue
        if auth_overlap == 0 and overlap < max(1, len(norm_tokens(item["title"]))):
            continue
        ratings = int(d.get("ratings_count") or 0)
        exact = hay_title <= title_only_toks
        key = (auth_overlap > 0, exact, overlap, ratings)
        if best_key is None or key > best_key:
            best, best_key = d, key
    if best is None or (not best_key[0] and best_key[3] < 50):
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


def author_lastnames(authors: str) -> set[str]:
    out: set[str] = set()
    for part in (authors or "").split(","):
        words = [w for w in re.split(r"[^a-z0-9]+", norm_text(part)) if len(w) >= 3]
        if words:
            out.add(words[-1])
    return out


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


def discover_hardcover_books(token: str, existing_slugs: set[str], existing_keys: set[tuple[str, str]]) -> list[dict]:
    discovered: list[dict] = []
    seen_slugs = set(existing_slugs)
    seen_keys = set(existing_keys)
    bd_exclusions = load_bd_exclusions()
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
                raw_genres = extract_cached_genres(b.get("cached_tags"))
                authors = ", ".join(
                    c["author"]["name"]
                    for c in (b.get("contributions") or [])
                    if isinstance(c, dict) and isinstance(c.get("author"), dict) and c["author"].get("name")
                )
                if not authors:
                    continue
                if is_in_bd_shelf(title, authors, bd_exclusions):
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
                img = b.get("image") or {}
                discovered.append({
                    "hc_slug": slug,
                    "title_en": title,
                    "authors": authors,
                    "year": b.get("release_year") or "",
                    "pages": int(b.get("pages") or 0) or None,
                    "category": cat,
                    "hcRating": rating,
                    "votes": votes,
                    "usersCount": int(b.get("users_count") or 0),
                    "cover": img.get("url") or "" if isinstance(img, dict) else "",
                    "raw_genres": raw_genres,
                    "description_en": desc_clean,
                })
                added += 1
            print(f"  + {added:2d} titres découverts ({tag} → {cat})", file=sys.stderr)
        except Exception as e:
            print(f"  ⚠️ Découverte Hardcover ({tag}) ignorée : {e}", file=sys.stderr)
            if "not found in type" in str(e).lower():
                break
        time.sleep(1.1)
    return discovered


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
                # Ignorer les pages d'homonymie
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
            # 2e passe : recherche ciblée (titre + nom d'auteur)
            for it in still_missing:
                found = wiki_search_one(it["title"], it["authors"])
                wiki_cache[it["id"]] = found or {}
                time.sleep(0.08)
        save_cache(cache)

    # 2. Enrichissement Hardcover + assemblage des titres curatés
    out: list[dict] = []
    seen_hc_slugs: set[str] = set()
    seen_keys: set[tuple[str, str]] = set()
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
                if idx % 25 == 0 or idx == len(titles):
                    print(f"  … Hardcover {idx}/{len(titles)} ({hc_ok} trouvés)", file=sys.stderr)
            except Exception as e:
                print(f"  ⚠️ Hardcover {it['title']!r}: {e}", file=sys.stderr)
            time.sleep(1.05)  # 60 req / min

        rating = round(float(hc.get("rating") or 0), 2) if hc else 0.0
        votes = int(hc.get("ratings_count") or 0) if hc else 0
        score = bayesian_score(rating, votes)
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
            "score": score,
            "hcRating": rating,
            "votes": votes,
            "awards": it.get("awards") or [],
            "fr": bool(it.get("fr")),
            "genres": genres,
            "cover": cover,
            "hcUrl": f"https://hardcover.app/books/{hc['slug']}" if hc and hc.get("slug") else "",
            "wikiUrl": w.get("wikiUrl") or "",
            "overview": overview,
            "curated": True,
        }
        out.append(entry)

    save_cache(cache)

    # 3. Découverte complémentaire via Hardcover (si token disponible)
    discovered_count = 0
    if token and not args.no_discover:
        extra_books = discover_hardcover_books(token, seen_hc_slugs, seen_keys)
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
            cache_key = "hc:" + b["hc_slug"]
            w = wiki_cache.get(cache_key) or {}
            title_fr = w.get("frTitle") or b["title_en"]
            alt = b["title_en"] if norm_text(title_fr) != norm_text(b["title_en"]) else ""
            sid = slugify(b["hc_slug"] or title_fr)
            if not sid or sid in existing_ids:
                continue
            existing_ids.add(sid)

            genres = translate_genres(b["raw_genres"], cat_info["short"])
            if cat_info["short"] not in genres:
                genres = [cat_info["short"]] + genres[:3]

            out.append({
                "id": sid,
                "type": "novel",
                "kind": cat_info["kind"],
                "category": b["category"],
                "title": title_fr,
                "alt": alt,
                "authors": b["authors"],
                "year": str(b["year"] or ""),
                "pages": b["pages"],
                "score": bayesian_score(b["hcRating"], b["votes"]),
                "hcRating": b["hcRating"],
                "votes": b["votes"],
                "awards": [],
                "fr": False,
                "genres": genres,
                "cover": b["cover"] or w.get("cover") or "",
                "hcUrl": f"https://hardcover.app/books/{b['hc_slug']}",
                "wikiUrl": w.get("wikiUrl") or "",
                "overview": w.get("overview") or b["description_en"],
                "curated": False,
            })
            discovered_count += 1
        save_cache(cache)

    # Tri principal : meilleure note bayésienne Hardcover, puis votes, puis prix, puis titre
    out.sort(key=lambda x: (-x["score"], -x["votes"], -len(x["awards"]), -int(bool(x["curated"])), x["title"]))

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
        f"✅ {len(out)} livres ({len(titles)} curatés + {discovered_count} découverts Hardcover, "
        f"Hardcover {hc_ok}/{len(titles)}, couvertures {with_cov}, résumés {with_ov}) → {p} ({p.stat().st_size / 1024:.0f} Ko)",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()
