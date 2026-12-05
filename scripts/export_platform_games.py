#!/usr/bin/env python3
"""Construit les catalogues installables et rattache les versions Xbox connues."""
import argparse
import hashlib
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import parse_qs, unquote, urljoin, urlparse

from bs4 import BeautifulSoup
import requests

from export_games import Igdb, ROOT_DIR, UA, log, multiplayer_from_igdb, norm, steamdb_rating

MARKET = "BG"
WIKI = "https://www.pcgamingwiki.com"
PLAY = "https://play.google.com/store/apps/details"
APPLE = "https://itunes.apple.com"
PUBLISHED = "https://pierre-lebihan.github.io/popcorn-bg/platform-catalog.json"
IGDB_MP_FIELDS = (
    "game_modes,multiplayer_modes.offlinecoop,multiplayer_modes.offlinecoopmax,"
    "multiplayer_modes.offlinemax,multiplayer_modes.onlinecoop,multiplayer_modes.onlinecoopmax,"
    "multiplayer_modes.onlinemax,multiplayer_modes.splitscreen"
)


def request(url, **params):
    response = requests.get(url, timeout=10, params=params, headers={"User-Agent": UA})
    response.raise_for_status()
    return response


def mac_games(candidates=None):
    page = request(WIKI + "/w/api.php", action="parse", page="List_of_macOS_ARM_games",
                   prop="text", format="json").json()["parse"]["text"]["*"]
    soup = BeautifulSoup(page, "html.parser")
    games = []
    for section in ("Native_support_for_ARM_and_Intel_64-bit", "ARM-only_games"):
        heading = soup.find(id=section)
        if not heading:
            raise ValueError(f"Section PCGamingWiki absente : {section}")
        for row in heading.find_next("table").select("tr.template-infotable-body"):
            title = row.select_one("th a[href^='/wiki/']")
            cells = row.find_all("td", recursive=False)
            if title and len(cells) >= 4:
                link = urljoin(WIKI, title["href"])
                title_text = title.get_text(strip=True)
                entry = {"title": title_text, "developer": cells[1].get_text(" ", strip=True),
                         "year": cells[3].get_text(strip=True)[:4], "platforms": {"macWiki": link}}
                slug = (candidates or {}).get(norm(title_text), "")
                if slug:
                    entry["igdbSlug"] = slug
                games.append(entry)
    return games


def batches(items, size):
    items = list(items)
    for start in range(0, len(items), size):
        yield items[start:start + size]


def restore_mac_metadata(games):
    # PCGamingWiki peut refuser les requêtes de GitHub Actions. Le dernier export
    # publié est prioritaire sur cet instantané vérifié depuis les mêmes sources.
    cache = json.loads((ROOT_DIR / "data/mac-store-cache.json").read_text())
    for game in games:
        cached = cache.get(game["platforms"]["macWiki"], {})
        for key, value in cached.items():
            game.setdefault(key, value)


def mac_review_links(raw):
    raw = re.sub(r"<!--.*?-->", "", raw, flags=re.S)
    links = {}
    itch = re.search(r"\{\{Availability/row\s*\|\s*itch\.io\s*\|\s*"
                     r"(https://[a-z0-9-]+\.itch\.io/[a-z0-9-]+)/?\s*\|", raw, re.I)
    if itch:
        links["itchUrl"] = itch[1]
    slug = re.search(r"\{\{Infobox game/row/reception\s*\|\s*IGDB\s*\|\s*([a-z0-9-]+)\s*\|", raw, re.I)
    if not slug or slug[1] == "link":
        slug = re.search(r"^\|igdb[ \t]*=[ \t]*([a-z0-9-]+)[ \t]*$", raw, re.M | re.I)
    if slug and slug[1] != "link":
        links["igdbReviewSlug"] = slug[1]
    return links


def load_mac_store_ids(games):
    # Les liens proviennent de la fiche du jeu, y compris pour les titres homonymes.
    by_title = {unquote(urlparse(g["platforms"]["macWiki"]).path.removeprefix("/wiki/")).replace("_", " "): g
                for g in games}
    for batch in batches(by_title, 25):
        try:
            query = request(WIKI + "/w/api.php", action="query", format="json", prop="revisions",
                            rvprop="content", rvslots="main", titles="|".join(batch)).json()["query"]
            normalized = {n["to"]: n["from"] for n in query.get("normalized", [])}
            for page in query["pages"].values():
                title = page["title"]
                g = by_title.get(normalized.get(title, title))
                if not g or not page.get("revisions"):
                    continue
                raw = page["revisions"][0]["slots"]["main"]["*"]
                g.update(mac_review_links(raw))
                steam = re.search(r"^\|\s*steam appid\s*=\s*(\d+)[ \t]*$", raw, re.M | re.I)
                apple = re.search(r"\{\{Availability/row\s*\|\s*MacApp\s*\|\s*id(\d+)\s*\|", raw, re.I)
                if steam:
                    appid = int(steam[1])
                    if g.get("steam", {}).get("appid") != appid:
                        g["steam"] = {"appid": appid}
                if apple:
                    g["macAppStoreId"] = apple[1]
        except (ValueError, KeyError, OSError) as error:
            log(f"PCGamingWiki (liens boutiques) : {error}")
            if isinstance(error, requests.HTTPError) and error.response.status_code in (403, 429):
                break


def load_mac_steam_reviews(games):
    by_steam = {}
    for g in games:
        if appid := g.get("steam", {}).get("appid"):
            by_steam.setdefault(appid, []).append(g)
    for batch in batches(by_steam, 40):
        payload = {"ids": [{"appid": appid} for appid in batch],
                   "context": {"country_code": MARKET, "language": "english"},
                   "data_request": {"include_reviews": True, "include_assets": True}}
        try:
            result = request("https://api.steampowered.com/IStoreBrowseService/GetItems/v1/",
                             input_json=json.dumps(payload, separators=(",", ":"))).json()
            for item in result["response"].get("store_items", []):
                if item.get("success") != 1 or item.get("appid") not in by_steam:
                    continue
                reviews = item.get("reviews", {}).get("summary_filtered", {})
                assets = item.get("assets", {})
                image = assets.get("library_capsule") or assets.get("header")
                for g in by_steam[item["appid"]]:
                    if reviews.get("review_count") and "percent_positive" in reviews:
                        g["steam"].update(total=reviews["review_count"], percent=reviews["percent_positive"])
                    if image and assets.get("asset_url_format"):
                        path = assets["asset_url_format"].replace("${FILENAME}", image)
                        g["cover"] = "https://shared.fastly.steamstatic.com/store_item_assets/" + path
        except (ValueError, KeyError, OSError) as error:
            log(f"Steam (avis Mac) : {error}")


def load_mac_apple_reviews(games):
    by_apple = {}
    for g in games:
        if g.get("macAppStoreId") and not g.get("steam", {}).get("total"):
            by_apple.setdefault(g["macAppStoreId"], []).append(g)
    pending = set(by_apple)
    mobile_matches = {}
    for country in (MARKET, "US"):
        for batch in batches(sorted(pending), 40):
            try:
                apps = request(APPLE + "/lookup", country=country, id=",".join(batch)).json()["results"]
                for app in apps:
                    appid = str(app["trackId"])
                    if app.get("artistId") and app.get("trackName"):
                        mobile_matches[appid] = (app["artistId"], norm(app["trackName"]))
                    for g in by_apple.get(appid, []):
                        if app.get("artworkUrl512") and not g.get("cover"):
                            g["cover"] = app["artworkUrl512"]
                        if app.get("userRatingCount") and app.get("averageUserRating"):
                            g.update(storeRating=app["averageUserRating"], storeVotes=app["userRatingCount"],
                                     storeRatingLabel=f"App Store {country}")
                            pending.discard(appid)
            except (ValueError, KeyError, OSError) as error:
                log(f"App Store {country} (avis Mac) : {error}")
                # En cas de panne locale, conserve les notes BG déjà connues.
                pending.difference_update(appid for appid in batch if any(
                    g.get("storeRatingLabel") == f"App Store {MARKET}" for g in by_apple[appid]))

    # Les éditions Apple Arcade Mac et iPhone ont souvent deux identifiants.
    by_artist = {}
    for appid in pending:
        if appid in mobile_matches:
            by_artist.setdefault(mobile_matches[appid], []).extend(by_apple[appid])
    for batch in batches(sorted({artist for artist, title in by_artist}), 5):
        try:
            apps = request(APPLE + "/lookup", country="US", entity="software", limit=200,
                           id=",".join(map(str, batch))).json()["results"]
            matches = {}
            for app in apps:
                key = (app.get("artistId"), norm(app.get("trackName")))
                if key in by_artist and app.get("kind") == "software" and "6014" in map(str, app.get("genreIds", [])):
                    matches.setdefault(key, {})[app["trackId"]] = app
            for key, editions in matches.items():
                if len(editions) != 1:
                    continue
                app = next(iter(editions.values()))
                if app.get("userRatingCount") and app.get("averageUserRating"):
                    for game in by_artist[key]:
                        game["extraRating"] = {"label": "App Store iPhone/iPad US", "max": 5,
                                               "value": app["averageUserRating"], "votes": app["userRatingCount"],
                                               "url": f"https://apps.apple.com/us/app/id{app['trackId']}"}
        except (ValueError, KeyError, OSError) as error:
            log(f"App Store iPhone/iPad (avis Mac) : {error}")


def load_itch_reviews(games):
    for g in games:
        if not g.get("itchUrl") or g.get("extraRating", {}).get("label", "").startswith("App Store"):
            continue
        try:
            soup = BeautifulSoup(request(g["itchUrl"]).content, "html.parser")
            rating = soup.select_one('[itemprop="aggregateRating"]')
            if rating:
                value = rating.select_one('[itemprop="ratingValue"][content]')
                count = rating.select_one('[itemprop="ratingCount"][content]')
                if value and count and 0 < float(value["content"]) <= 5 and int(count["content"]) > 0:
                    g["extraRating"] = {"label": "itch.io", "max": 5, "value": float(value["content"]),
                                        "votes": int(count["content"]), "url": g["itchUrl"]}
        except (ValueError, OSError) as error:
            log(f"itch.io {g['title']} : {error}")


def load_igdb_reviews(games, client):
    # Le slug du wiki peut désigner le jeu d’origine d’un port communautaire.
    # Exige aussi le titre de l’édition, ou le titre et le studio pour la recherche sans slug.
    for batch in batches(games, 35):
        titles = ",".join(json.dumps(g["title"], ensure_ascii=False) for g in batch)
        slugs = ",".join(json.dumps(slug) for g in batch if (slug := g.get("igdbReviewSlug")))
        where = f"(platforms = (14) & name = ({titles}))"
        if slugs:
            where += f" | slug = ({slugs})"
        try:
            rows = client.q("games", "fields name,slug,platforms,rating,rating_count,aggregated_rating,aggregated_rating_count,"
                            f"involved_companies.developer,involved_companies.company.name; where ({where}); limit 500;")
        except (ValueError, KeyError, OSError, RuntimeError) as error:
            log(f"IGDB (avis Mac) : {error}")
            continue
        for g in batch:
            title = norm(re.sub(r" \(\d{4}\)$", "", g["title"]))
            matches = []
            for row in rows:
                if norm(row["name"]) != title:
                    continue
                devs = {norm(c["company"]["name"]) for c in row.get("involved_companies", [])
                        if c.get("developer") and c.get("company", {}).get("name")}
                studios = {norm(name) for name in g.get("developer", "").split(",")} - {""}
                if g.get("igdbReviewSlug"):
                    if row["slug"] == g["igdbReviewSlug"]:
                        matches.append(row)
                elif 14 in row.get("platforms", []) and studios & devs:
                    matches.append(row)
            if len(matches) != 1:
                continue
            row = matches[0]
            for field, label in (("rating", "IGDB joueurs"), ("aggregated_rating", "IGDB presse")):
                if row.get(field + "_count") and row.get(field) is not None:
                    g["extraRating"] = {"label": label, "max": 100, "value": row[field],
                                        "votes": row[field + "_count"], "url": "https://www.igdb.com/games/" + row["slug"]}
                    break


def igdb_candidates(client):
    empty = {"ios": {}, "android": {}, "mac": {}, "mp": {}}
    if not client:
        return empty
    candidates = {"ios": {}, "android": {}, "mac": {}, "mp": {}}
    for platform in (34, 39):  # Android, iOS
        for g in client.q("games", f"fields slug,websites.url,{IGDB_MP_FIELDS}; "
                          f"where platforms = ({platform}) & rating_count >= 8 & websites != null; "
                          "sort total_rating desc; limit 250;"):
            mp = multiplayer_from_igdb(g)
            if mp:
                candidates["mp"][g["slug"]] = mp
            for website in g.get("websites", []):
                url = urlparse(website["url"])
                if url.hostname == "play.google.com" and url.path == "/store/apps/details":
                    for package in parse_qs(url.query).get("id", []):
                        candidates["android"][package] = g["slug"]
                if url.hostname in {"apps.apple.com", "itunes.apple.com"}:
                    match = re.search(r"/id(\d+)(?:/|$)", url.path)
                    if match:
                        candidates["ios"][match[1]] = g["slug"]
    try:
        for g in client.q("games", f"fields name,slug,{IGDB_MP_FIELDS}; "
                          "where platforms = (14) & rating_count >= 8; "
                          "sort total_rating desc; limit 500;"):
            mp = multiplayer_from_igdb(g)
            if mp:
                candidates["mp"][g["slug"]] = mp
            key = norm(g.get("name", ""))
            if key:
                candidates["mac"].setdefault(key, g["slug"])
    except (ValueError, OSError, KeyError, RuntimeError) as error:
        log(f"IGDB Mac : {error}")
    return candidates


def ios_games(candidates):
    ids = dict.fromkeys(candidates)
    for chart in ("toppaidapplications", "topfreeapplications"):
        feed = request(f"{APPLE}/bg/rss/{chart}/limit=100/genre=6014/json").json()["feed"]
        ids.update((item["id"]["attributes"]["im:id"], None) for item in feed.get("entry", []))
    games = []
    ids = list(ids)
    for start in range(0, len(ids), 40):
        data = request(APPLE + "/lookup", country=MARKET, id=",".join(ids[start:start + 40])).json()
        for g in data["results"]:
            if g.get("kind") != "software" or "6014" not in map(str, g.get("genreIds", [])):
                continue
            games.append({"title": g["trackName"], "developer": g.get("artistName", ""),
                          "cover": g.get("artworkUrl512", ""), "year": g.get("releaseDate", "")[:4],
                          "overview": g.get("description", "")[:450],
                          "genres": [genre for genre in g.get("genres", []) if genre != "Games"],
                          "storeRating": g.get("averageUserRating", 0), "storeVotes": g.get("userRatingCount", 0),
                          "storeRatingLabel": "App Store", "igdbSlug": candidates.get(str(g["trackId"]), ""),
                          "platforms": {"ios": f"https://apps.apple.com/bg/app/id{g['trackId']}"}})
    return games


def android_game(package, slug):
    url = f"{PLAY}?id={package}&gl={MARKET}&hl=en"
    try:
        page = request(url).text
        for raw in re.findall(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', page, flags=re.S):
            g = json.loads(raw)
            category = g.get("applicationCategory", "") if isinstance(g, dict) else ""
            if not category.startswith("GAME"):
                continue
            ratings = g.get("aggregateRating", {})
            seller = g.get("author") or {}
            return {"title": g["name"], "developer": seller.get("name", ""),
                    "cover": g.get("image", ""), "overview": g.get("description", "")[:450],
                    "genres": [category.removeprefix("GAME_").replace("_", " ").title()] if category != "GAME" else [],
                    "storeRating": float(ratings.get("ratingValue", 0)), "storeVotes": int(ratings.get("ratingCount", 0)),
                    "storeRatingLabel": "Google Play", "igdbSlug": slug, "platforms": {"android": url}}
    except (ValueError, KeyError, OSError) as error:
        log(f"Google Play {package}: {error}")
    return None


def android_games(candidates):
    page = request("https://play.google.com/store/games", gl=MARKET, hl="en").text
    ranked = dict.fromkeys(re.findall(r"/store/apps/details\?id=([a-zA-Z0-9_.]+)", page))
    ranked.update(candidates)
    with ThreadPoolExecutor(max_workers=6) as pool:
        return [game for game in pool.map(android_game, ranked, ranked.values()) if game]


def store_key(url):
    if "play.google.com/" in url:
        return "android:" + parse_qs(urlparse(url).query)["id"][0]
    if "apps.apple.com/" in url:
        match = re.search(r"/id(\d+)(?:/|$)", urlparse(url).path)
        if match:
            return "apple:" + match[1]
    return url.split("?", 1)[0].rstrip("/")


def merge(sources, curated, cloud, previous):
    rows = {g["id"]: dict(g, platforms=dict(g["platforms"])) for g in curated}
    known = {store_key(url): g["id"] for g in previous for url in g["platforms"].values()}
    indexed = {store_key(url): g["id"] for g in curated for url in g["platforms"].values()}
    xbox = {}
    cloud_ids = {g["id"] for g in cloud}
    for g in cloud:
        for key in {norm(g["title"]), norm(g.get("en")), g.get("igdbSlug"), g.get("igdbParent")} - {"", None}:
            xbox.setdefault(key, {})[g["id"]] = g
    identities = {}
    for game_id, row in rows.items():
        if row.get("developer"):
            identities[(norm(row["title"]), norm(row["developer"]))] = game_id
    for source in sources.values():
        for g in source:
            if not g["title"].strip():
                continue
            platform, url = next(iter(g["platforms"].items()))
            key = store_key(url)
            matches = xbox.get(g.get("igdbSlug")) or xbox.get(norm(g["title"]), {})
            cloud_id = next(iter(matches)) if len(matches) == 1 else None
            identity = (norm(g["title"]), norm(g.get("developer")))
            # Pour une fiche mobile hors IGDB, confirme aussi le studio ou l’éditeur.
            if cloud_id and platform != "macWiki" and not g.get("igdbSlug"):
                match = matches[cloud_id]
                publishers = {norm(match.get("developer")), norm(match.get("publisher"))} - {""}
                if identity[1] not in publishers:
                    cloud_id = None
            slug = g.get("igdbSlug")
            existing_id = identities.get(slug) or (identities.get(identity) if identity[1] else None)
            game_id = indexed.get(key) or known.get(key) or cloud_id or existing_id
            if not game_id:
                game_id = "STORE" + hashlib.sha256(key.encode()).hexdigest()[:15].upper()
            if game_id not in rows:
                rows[game_id] = {**g, "id": game_id, "type": "game", "platforms": {}}
            row = rows[game_id]
            row["platforms"][platform] = url
            if cloud_id and cloud_id != game_id and game_id not in cloud_ids:
                row["cloudId"] = cloud_id
            if not row.get("cover") and g.get("cover"):
                row["cover"] = g["cover"]
            if platform == "macWiki" and g.get("steam"):
                st = g["steam"]
                row["steam"] = st
                if st.get("total") and "percent" in st:
                    row.update(score=steamdb_rating(st["percent"] * st["total"] / 100, st["total"]),
                               votes=st["total"], scoreSrc="steam")
            if platform == "macWiki" and g.get("extraRating"):
                row["extraRating"] = g["extraRating"]
            if not row.get("mp") and g.get("mp"):
                row["mp"] = g["mp"]
            if g.get("storeVotes", 0) > row.get("storeVotes", 0):
                for field in ("storeRating", "storeVotes", "storeRatingLabel"):
                    row[field] = g[field]
            indexed[key] = game_id
            if slug:
                identities.setdefault(slug, game_id)
            if identity[1]:
                identities.setdefault(identity, game_id)
    return list(rows.values())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--games", type=Path, default=ROOT_DIR / "docs/games.json")
    parser.add_argument("--out", type=Path, default=ROOT_DIR / "docs/platform-catalog.json")
    args = parser.parse_args()
    curated = json.loads((ROOT_DIR / "docs/platform-games.json").read_text())
    cloud = json.loads(args.games.read_text())["games"] if args.games.exists() else []
    try:
        previous = json.loads(args.out.read_text()) if args.out.exists() else request(PUBLISHED).json()
    except (ValueError, OSError):
        previous = {}
    client = None
    try:
        credentials = (os.getenv("TWITCH_CLIENT_ID"), os.getenv("TWITCH_CLIENT_SECRET"))
        if all(credentials):
            client = Igdb(*credentials)
        candidates = igdb_candidates(client)
    except (ValueError, OSError, KeyError, RuntimeError) as error:
        log(f"IGDB mobile : {error}")
        candidates = {"ios": {}, "android": {}, "mac": {}, "mp": {}}
    sources = {}
    for key, load in (("mac", lambda: mac_games(candidates["mac"])), ("ios", lambda: ios_games(candidates["ios"])),
                      ("android", lambda: android_games(candidates["android"]))):
        old = previous.get("sources", {}).get(key, [])
        try:
            fresh = load()
        except (ValueError, OSError, KeyError) as error:
            log(f"Catalogue {key} : {error}")
            fresh = []
        # Les classements changent tous les jours. Conserve aussi les jeux déjà découverts.
        by_link = {store_key(next(iter(g["platforms"].values()))): g for g in old}
        for game in fresh:
            link = store_key(next(iter(game["platforms"].values())))
            prev_game = by_link.get(link, {})
            if not game.get("igdbSlug") and prev_game.get("igdbSlug"):
                game["igdbSlug"] = prev_game["igdbSlug"]
            if not game.get("mp") and prev_game.get("mp"):
                game["mp"] = prev_game["mp"]
            if key == "mac":
                for field in ("steam", "macAppStoreId", "cover", "storeVotes", "storeRating", "storeRatingLabel",
                              "itchUrl", "igdbReviewSlug", "extraRating"):
                    if field in prev_game:
                        game.setdefault(field, prev_game[field])
            by_link[link] = game
        for game in by_link.values():
            slug = game.get("igdbSlug")
            if slug and candidates["mp"].get(slug):
                game["mp"] = candidates["mp"][slug]
        sources[key] = list(by_link.values())
        if key == "mac":
            restore_mac_metadata(sources[key])
            load_mac_store_ids(sources[key])
            load_mac_steam_reviews(sources[key])
            load_mac_apple_reviews(sources[key])
            unrated = [g for g in sources[key] if not g.get("steam", {}).get("total") and not g.get("storeVotes")]
            load_itch_reviews(unrated)
            if client:
                load_igdb_reviews([g for g in unrated if not g.get("extraRating") or
                                   g["extraRating"]["label"].startswith("IGDB")], client)
        log(f"Catalogue {key} : {len(fresh)} jeux vérifiés, {len(by_link)} au total")
    if not all(sources.values()):
        log("Une source est vide, les fiches éditoriales restent disponibles.")
    games = merge(sources, curated, cloud, previous.get("games", []))
    log(f"👥 Plateformes multijoueur : {sum(1 for g in games if g.get('mp'))} jeux")
    args.out.write_text(json.dumps({"sources": sources, "games": games}, ensure_ascii=False, separators=(",", ":")))


if __name__ == "__main__":
    main()
