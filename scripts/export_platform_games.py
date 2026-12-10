#!/usr/bin/env python3
"""Construit les catalogues installables et rattache les versions Xbox connues."""
import argparse
import datetime as dt
import hashlib
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urljoin, urlparse

from bs4 import BeautifulSoup
import requests

from export_games import (DEFAULT_FIT, STEAM_SURE, Igdb, ROOT_DIR, UA, _fit, log,
                          multiplayer_from_igdb, norm, steamdb_rating)

MARKET = "BG"
WIKI = "https://www.pcgamingwiki.com"
PLAY = "https://play.google.com/store/apps/details"
APPLE = "https://itunes.apple.com"
PAGES = "https://pierre-lebihan.github.io/popcorn-bg"
PUBLISHED = PAGES + "/platform-catalog.json"
STEAM_APP = "https://store.steampowered.com/app/{}/"

# Lignes « Availability » des fiches PCGamingWiki dont les systèmes comprennent macOS.
WIKI_STORES = {"steam": "steam", "gog.com": "gog", "gog": "gog", "epic games store": "epic", "egs": "epic",
               "epic": "epic", "battle.net": "battlenet", "macapp": "macApp", "mac app store": "macApp",
               "itch.io": "itch"}
STORE_URLS = {"gog": "https://www.gog.com/game/{}", "epic": "https://store.epicgames.com/p/{}",
              "battlenet": "https://shop.battle.net/product/{}", "macApp": "https://apps.apple.com/app/id{}"}
# Boutiques des jeux PC et console (le reste du rayon Mac vient des boutiques mobiles d'Apple).
PC_SHOPS = {"steam", "gog.com", "gog", "epic games store", "egs", "epic", "battle.net", "itch.io", "humble",
            "humble store", "gamesplanet", "gmg", "gamersgate", "zoom platform", "zoom", "ea app", "retail",
            "amazon.com", "amazon", "origin", "ubisoft connect", "uplay"}
# Distribution commerciale : écarte émulateurs, recompilations de fans et portages communautaires,
# présents dans la liste ARM de PCGamingWiki mais introuvables en boutique.
SHOPS = PC_SHOPS | {"macapp", "mac app store", "app store"}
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


def iso_date(text):
    """« October 7, 2026 », « 2026-10-07 » ou « 2026 » → « 2026-10-07 » / « 2026 » (None si inconnue)."""
    text = text.strip()
    for fmt in ("%B %d, %Y", "%b %d, %Y", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            pass
    return text if re.fullmatch(r"(?:19|20)\d\d", text) else None


def wiki_mac_details(raw):
    """Boutiques qui vendent le jeu sur Mac et note presse (Metacritic, sinon OpenCritic) d'une fiche wiki."""
    raw = re.sub(r"<!--.*?-->", "", raw, flags=re.S)
    details = mac_review_links(raw)
    stores, shops = {}, set()
    # Recompilation ou portage de fans : le studio d'origine est marqué « Original » dans l'infobox,
    # ou le téléchargement exige une copie du jeu d'origine.
    fan_port = bool(re.search(r"\{\{Infobox game/row/developer\s*\|[^|}]*\|\s*Original\s*\}\}", raw, re.I))
    windows = False
    for row in re.finditer(r"\{\{Availability/row\s*\|([^\n]*)\}\}", raw, re.I):
        parts = [part.strip() for part in row[1].split("|")]
        systems = next((p for p in reversed(parts) if re.search(r"windows|os ?x|mac|linux|\bdos\b", p, re.I)), "")
        windows = windows or bool(re.search(r"windows", systems, re.I))
        if not re.search(r"os ?x|mac", systems, re.I):
            continue
        name = parts[0].lower()
        shops.add(name)
        if re.search(r"\brequires\b[^|]*\b(?:original|copy|data files|rom)\b", row[1], re.I):
            fan_port = True
        key, ident = WIKI_STORES.get(name), parts[1] if len(parts) > 1 else ""
        if not key or not ident or key in stores:
            continue
        if key == "steam" and ident.isdigit():
            stores[key] = STEAM_APP.format(ident)
        elif key == "itch" and ident.startswith("https://"):
            stores[key] = ident
        elif key == "macApp" and (app := re.fullmatch(r"(?:id)?(\d+)", ident)):
            stores[key] = STORE_URLS[key].format(app[1])
        elif key in ("gog", "epic", "battlenet") and re.fullmatch(r"[\w.-]+", ident):
            stores[key] = STORE_URLS[key].format(quote(ident))
    details.update(stores=stores, macShops=sorted(shops), fanPort=fan_port, windows=windows)
    released = re.search(r"\{\{Infobox game/row/date\s*\|\s*Windows\s*\|\s*([^|}]*)", raw, re.I)
    if released and (since := iso_date(released[1])):
        details["pcSince"] = since
    for source in ("Metacritic", "OpenCritic"):
        score = re.search(r"\{\{Infobox game/row/reception\s*\|\s*" + source + r"\s*\|[^|}]*\|\s*(\d{1,3})\s*\}\}",
                          raw, re.I)
        if score and 0 < int(score[1]) <= 100:
            details.update(press=int(score[1]), pressSrc=source)
            break
    return details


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
                g.update(wiki_mac_details(raw))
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


def drop_fan_ports(games):
    """Retire les recompilations de fans de la liste ARM de PCGamingWiki, sauf si une boutique vend le jeu."""
    shops = SHOPS - {"retail"}  # La boîte d'origine ne prouve rien pour un portage ARM de fans.
    kept, dropped = [], []
    for g in games:
        (dropped if g.get("fanPort") and not shops & set(g.get("macShops", [])) else kept).append(g)
    if dropped:
        log(f"PCGamingWiki : {len(dropped)} portages de fans écartés ({', '.join(sorted(g['title'] for g in dropped))})")
    return kept


def steam_price(item):
    """Prix Steam BG en euros : {final, base, pct} (base et pct seulement pendant une promotion)."""
    option = item.get("best_purchase_option") or {}
    final = option.get("final_price_in_cents")
    if final is None:
        return None
    price = {"final": int(final) / 100, "store": "steam", "url": STEAM_APP.format(item["appid"])}
    base = option.get("original_price_in_cents")
    pct = option.get("discount_pct")
    if pct and base and int(base) > int(final):
        price.update(base=int(base) / 100, pct=int(pct))
    return price


def load_mac_steam_reviews(games):
    by_steam = {}
    for g in games:
        if appid := g.get("steam", {}).get("appid"):
            by_steam.setdefault(appid, []).append(g)
    for batch in batches(by_steam, 40):
        payload = {"ids": [{"appid": appid} for appid in batch],
                   "context": {"country_code": MARKET, "language": "english"},
                   "data_request": {"include_reviews": True, "include_assets": True, "include_release": True,
                                    "include_basic_info": True, "include_all_purchase_options": True}}
        try:
            result = request("https://api.steampowered.com/IStoreBrowseService/GetItems/v1/",
                             input_json=json.dumps(payload, separators=(",", ":"))).json()
            for item in result["response"].get("store_items", []):
                if item.get("success") != 1 or item.get("appid") not in by_steam:
                    continue
                reviews = item.get("reviews", {}).get("summary_filtered", {})
                assets = item.get("assets", {})
                image = assets.get("library_capsule") or assets.get("header")
                released = (item.get("release") or {}).get("steam_release_date")
                summary = (item.get("basic_info") or {}).get("short_description", "")
                price = steam_price(item)
                for g in by_steam[item["appid"]]:
                    if reviews.get("review_count") and "percent_positive" in reviews:
                        g["steam"].update(total=reviews["review_count"], percent=reviews["percent_positive"])
                    if image and assets.get("asset_url_format"):
                        path = assets["asset_url_format"].replace("${FILENAME}", image)
                        g["cover"] = "https://shared.fastly.steamstatic.com/store_item_assets/" + path
                    if released:
                        day = dt.datetime.fromtimestamp(released, dt.UTC).date().isoformat()
                        g.setdefault("year", day[:4])
                        g.setdefault("pcSince", day)
                    if summary and not g.get("overview"):
                        g["overview"] = BeautifulSoup(summary, "html.parser").get_text(" ", strip=True)[:450]
                    if price:
                        g["price"] = price
        except (ValueError, KeyError, OSError) as error:
            log(f"Steam (avis Mac) : {error}")


def steam_native_games(cache_path, known_appids):
    """Jeux Steam confirmés natifs Apple Silicon par export_steam_mac.py, absents de la liste PCGamingWiki."""
    try:
        checked = (json.loads(cache_path.read_text()) if cache_path.exists()
                   else request(PAGES + "/steam-mac-cache.json").json())["checked"]
    except (ValueError, OSError, KeyError) as error:
        log(f"Cache Steam Mac : {error}")
        return []
    games = []
    for appid, entry in checked.items():
        if not entry.get("native") or not entry.get("title") or int(appid) in known_appids:
            continue
        game = {"title": entry["title"], "developer": entry.get("dev", ""), "steam": {"appid": int(appid)},
                "stores": {"steam": STEAM_APP.format(appid)}, "macShops": ["steam"],
                "platforms": {"macSteam": STEAM_APP.format(appid)}}
        if entry.get("meta"):
            game.update(press=entry["meta"], pressSrc="Metacritic")
        games.append(game)
    return games


def gog_catalog():
    """Catalogue Mac de GOG (prix BG en euros et note des joueurs), indexé par titre normalisé."""
    found, page, pages = {}, 1, 1
    while page <= pages and page <= 40:
        try:
            data = request("https://catalog.gog.com/v1/catalog", limit=100, page=page, order="desc:trending",
                           productType="in:game", systems="in:osx", countryCode=MARKET,
                           currencyCode="EUR", locale="en-US").json()
        except (ValueError, OSError) as error:
            log(f"GOG page {page} : {error}")
            break
        pages = data.get("pages", 1)
        for product in data.get("products", []):
            key = norm(product.get("title"))
            if key and key not in found:
                found[key] = product
        page += 1
    return found


def apply_gog(games, catalog):
    matched = 0
    for g in games:
        product = catalog.get(norm(g["title"]))
        if not product:
            continue
        matched += 1
        url = product.get("storeLink") or STORE_URLS["gog"].format(product.get("slug", ""))
        g.setdefault("stores", {}).setdefault("gog", url)
        if product.get("reviewsRating") and product.get("reviewsCount"):
            g["gogRating"] = {"value": product["reviewsRating"] / 10, "votes": product["reviewsCount"]}
        amount = (product.get("price") or {})
        final, base = amount.get("finalMoney", {}).get("amount"), amount.get("baseMoney", {}).get("amount")
        try:
            final, base = float(final), float(base)
        except (TypeError, ValueError):
            continue
        offer = {"final": final, "store": "gog", "url": url}
        if base > final:
            offer.update(base=base, pct=round(100 * (1 - final / base)))
        # Garde la meilleure remise entre Steam et GOG, sinon le prix le plus bas.
        current = g.get("price")
        if not current or (offer.get("pct", 0), -final) > (current.get("pct", 0), -current["final"]):
            g["price"] = offer
    return matched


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


def load_mac_app_kinds(games):
    """Repère les fiches Mac App Store qui sont des apps iPhone/iPad (achat universel) : signe d'un jeu mobile."""
    by_apple = {}
    for g in games:
        if g.get("macAppStoreId"):
            by_apple.setdefault(g["macAppStoreId"], []).append(g)
    by_artist = {}
    for batch in batches(sorted(by_apple), 40):
        try:
            for app in request(APPLE + "/lookup", country="US", id=",".join(batch)).json()["results"]:
                devices = app.get("supportedDevices", [])
                mobile = app.get("kind") == "software" and any(d.startswith(("iPhone", "iPad")) for d in devices)
                for g in by_apple.get(str(app.get("trackId")), []):
                    g["mobileEdition"] = mobile
                    if mobile and app.get("releaseDate"):
                        g["mobileSince"] = app["releaseDate"][:10]
                        if app.get("artistId") and g.get("pcSince", "9") <= g["mobileSince"]:
                            by_artist.setdefault((app["artistId"], norm(app.get("trackName"))), []).append(g)
        except (ValueError, KeyError, OSError) as error:
            log(f"App Store (éditions mobiles) : {error}")
    # Une édition Apple Arcade (« Bloons TD 6+ », 2022) cache souvent l'app iPhone d'origine (2018), parue avant
    # la version Windows : cherche la plus ancienne app du même studio sous le même nom.
    for batch in batches(sorted({artist for artist, _ in by_artist}), 5):
        try:
            for app in request(APPLE + "/lookup", country="US", entity="software", limit=200,
                               id=",".join(map(str, batch))).json()["results"]:
                for g in by_artist.get((app.get("artistId"), norm(app.get("trackName"))), []):
                    if app.get("kind") == "software" and app.get("releaseDate"):
                        g["mobileSince"] = min(g["mobileSince"], app["releaseDate"][:10])
        except (ValueError, KeyError, OSError) as error:
            log(f"App Store (premières éditions mobiles) : {error}")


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
                          "mobileSince": g.get("releaseDate", "")[:10] or None,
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


MAC_FIELDS = ("steam", "extraRating", "stores", "macShops", "press", "pressSrc", "price", "gogRating",
              "mobileEdition", "windows", "year", "overview")
FIRST_RELEASES = ("pcSince", "mobileSince")  # première sortie connue, toutes sources confondues
PC_ONLY_SHOPS = PC_SHOPS - {"steam", "itch.io"}  # Boutiques qui ne vendent pas de portages mobiles


def mac_origin(row, cloud_ids):
    """« pc » pour un jeu PC ou console porté sur Mac, « mobile » pour un jeu iPhone/iPad qui tourne aussi sur Mac.

    Critique presse ou boutique PC (GOG, Epic, Battle.net…) : jeu PC. Sinon la première sortie tranche
    (Bloons TD 6 : iPhone avant Windows, The WereCleaner : l'inverse). Une exclusivité Apple sans version Windows
    (Apple Arcade) est mobile ; un jeu aussi sur Xbox est console.
    """
    stores = set(row.get("stores", {}))
    # « mac » n'existe que dans les fiches éditoriales (docs/platform-games.json) : portages PC et console.
    if (row.get("press") or "mac" in row["platforms"] or set(row.get("macShops", [])) & PC_ONLY_SHOPS
            or stores & {"gog", "epic", "battlenet"}):
        return "pc"
    mobile = row.get("mobileEdition") or bool({"ios", "android"} & set(row["platforms"]))
    if mobile and row.get("mobileSince") and row.get("pcSince"):
        return "mobile" if row["mobileSince"] < row["pcSince"] else "pc"
    if row.get("windows") is False and not stores - {"macApp"}:
        return "mobile"
    if row.get("cloudId") or row["id"] in cloud_ids:
        return "pc"
    return "mobile" if mobile else "pc"


# Note /5 d'une boutique (App Store, Google Play, GOG, itch.io) recalée sur l'échelle Steam faute de paires :
# les boutiques mobiles notent large (4,7/5 en moyenne), d'où une pente plus faible que pour le Store Xbox.
STORE_FIT = (10.0, 40.0, 10.0)
PRESS_VOTES = 12  # critiques derrière une note Metacritic ou OpenCritic citée par PCGamingWiki


def steam_rating(row):
    st = row.get("steam") or {}
    if st.get("total") and "percent" in st:
        return steamdb_rating(st["percent"] * st["total"] / 100, st["total"]), st["total"]
    return 0.0, 0


def press_rating(row):
    if row.get("press"):
        return row["press"], PRESS_VOTES, row.get("pressSrc", "presse")
    extra = row.get("extraRating") or {}
    if extra.get("label") == "IGDB presse" and extra.get("votes"):
        return extra["value"], extra["votes"], "IGDB"
    return None


def store_ratings(row):
    """Notes des joueurs sur 5 hors Steam : [(valeur, votes)]."""
    ratings = []
    if row.get("storeRating") and row.get("storeVotes"):
        ratings.append((row["storeRating"], row["storeVotes"]))
    if row.get("gogRating"):
        ratings.append((row["gogRating"]["value"], row["gogRating"]["votes"]))
    extra = row.get("extraRating") or {}
    if extra.get("votes") and extra.get("max") == 5:  # App Store iPhone/iPad, itch.io
        ratings.append((extra["value"], extra["votes"]))
    return ratings


def igdb_players(row):
    extra = row.get("extraRating") or {}
    return (extra["value"], extra["votes"]) if extra.get("label") == "IGDB joueurs" and extra.get("votes") else None


def rank_scores(rows, cloud):
    """Note de classement 0-100 sur l'échelle Steam (SteamDB), comme le rayon Xbox Cloud (cf. apply_scores).

    Steam fait foi dès STEAM_SURE avis. Sinon presse et notes des boutiques sont recalées sur l'échelle Steam
    (régression sur les jeux qui ont aussi une note Steam sûre) et tirées vers la moyenne quand elles sont maigres.
    Avant, une note App Store était multipliée par 20 et tirée vers 0 : World of Warcraft (93 Metacritic)
    finissait derrière des jeux mobiles notés 4,8/5 par quelques centaines de joueurs.
    """
    cloud_sure = {g["id"]: g["score"] for g in cloud
                  if g.get("scoreSrc") == "steam" and g.get("score") and (g.get("votes") or 0) >= 500}
    sure = []
    for row in rows:
        score, total = steam_rating(row)
        reference = score if total >= 500 else cloud_sure.get(row.get("cloudId") or row["id"])
        if reference:
            sure.append((row, reference))
    # Les notes maigres sont tirées vers le premier quartile des jeux de référence (portages Mac réussis,
    # donc bien notés) : un jeu peu évalué ne passe pas devant un jeu confirmé par des milliers d'avis.
    refs = sorted(s for _, s in sure)
    mean = refs[len(refs) // 4] if len(refs) >= 40 else 80.0
    fits = {"presse": _fit([(p[0], s) for r, s in sure if (p := press_rating(r))], DEFAULT_FIT["presse"]),
            "store": _fit([(v, s) for r, s in sure for v, n in store_ratings(r) if n >= 50], STORE_FIT)}
    log("🎯 Plateformes, recalage sur l'échelle Steam : "
        + ", ".join(f"{k} ×{a:.2f} {b:+.1f} (±{sd:.1f})" for k, (a, b, sd) in fits.items())
        + f", repli {mean:.1f} ({len(sure)} jeux de référence)")
    prior = 1 / 12 ** 2 * 0.15
    for row in rows:
        for field in ("score", "votes", "scoreSrc"):
            row.pop(field, None)
        score, total = steam_rating(row)
        if score and total >= STEAM_SURE:
            row.update(score=score, votes=total, scoreSrc="steam")
            continue
        parts = []  # (source, note recalée, poids = 1 / variance, votes)
        if press := press_rating(row):
            a, b, sd = fits["presse"]
            parts.append(("presse", a * press[0] + b, 1 / sd ** 2 * press[1] / (press[1] + 5), 0))
            row.setdefault("press", round(press[0]))
            row.setdefault("pressSrc", press[2])
        for value, votes in store_ratings(row):
            a, b, sd = fits["store"]
            parts.append(("store", a * value + b, 1 / sd ** 2 * votes / (votes + 300), votes))
        if players := igdb_players(row):
            a, b, sd = fits["presse"]
            parts.append(("store", a * players[0] + b, 1 / sd ** 2 * players[1] / (players[1] + 300), players[1]))
        if score:
            parts.append(("steam", score, 1 / 12 ** 2 * total / (total + 50), total))
        if not parts:
            continue
        weight = sum(p[2] for p in parts) + prior
        best = max(parts, key=lambda p: p[2])
        row.update(score=round(min(100.0, (sum(p[1] * p[2] for p in parts) + mean * prior) / weight), 1),
                   scoreSrc=best[0], votes=best[3] or max(p[3] for p in parts))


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
            for field in FIRST_RELEASES:
                if dates := [d for d in (row.get(field), g.get(field)) if d]:
                    row[field] = min(dates)
            if platform in ("macWiki", "macSteam"):
                for field in MAC_FIELDS:
                    if field == "stores" and g.get("stores"):
                        row["stores"] = {**g["stores"], **row.get("stores", {})}
                    elif g.get(field) is not None and (field not in ("year", "overview") or not row.get(field)):
                        row[field] = g[field]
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
    games = list(rows.values())
    for row in games:
        if {"mac", "macWiki", "macSteam"} & set(row["platforms"]):
            row["origin"] = mac_origin(row, cloud_ids)
        for field in INTERNAL_FIELDS:  # utiles à l'export seulement (restent dans platform-sources.json)
            row.pop(field, None)
    rank_scores(games, cloud)
    return games


INTERNAL_FIELDS = ("fanPort", "windows", "mobileEdition", "mobileSince", "pcSince", "macShops")


CARRY_MAC = ("steam", "macAppStoreId", "cover", "storeVotes", "storeRating", "storeRatingLabel", "itchUrl",
             "igdbReviewSlug", "extraRating", "stores", "macShops", "press", "pressSrc", "fanPort", "windows",
             "mobileEdition", "mobileSince", "pcSince", "gogRating", "year", "overview")
# Instantané PCGamingWiki (data/mac-store-cache.json) : tout sauf les données qui changent chaque jour.
SNAPSHOT_FIELDS = tuple(f for f in CARRY_MAC if f not in ("gogRating", "year", "overview"))


def load_previous(path, name):
    if path.exists():
        return json.loads(path.read_text())
    try:
        return request(f"{PAGES}/{name}").json()
    except (ValueError, OSError):
        return {}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--games", type=Path, default=ROOT_DIR / "docs/games.json")
    parser.add_argument("--out", type=Path, default=ROOT_DIR / "docs/platform-catalog.json")
    parser.add_argument("--sources", type=Path, default=ROOT_DIR / "docs/platform-sources.json")
    parser.add_argument("--steam-cache", type=Path, default=ROOT_DIR / "docs/steam-mac-cache.json")
    parser.add_argument("--snapshot", action="store_true", help="réécrit data/mac-store-cache.json (hors CI)")
    args = parser.parse_args()
    curated = json.loads((ROOT_DIR / "docs/platform-games.json").read_text())
    cloud = json.loads(args.games.read_text())["games"] if args.games.exists() else []
    previous_games = load_previous(args.out, "platform-catalog.json")
    # Avant décembre 2026, les sources étaient publiées dans platform-catalog.json.
    previous_sources = load_previous(args.sources, "platform-sources.json").get("sources") \
        or previous_games.get("sources", {})
    client = None
    try:
        credentials = (os.getenv("TWITCH_CLIENT_ID"), os.getenv("TWITCH_CLIENT_SECRET"))
        if all(credentials):
            client = Igdb(*credentials)
        candidates = igdb_candidates(client)
    except (ValueError, OSError, KeyError, RuntimeError) as error:
        log(f"IGDB mobile : {error}")
        candidates = {"ios": {}, "android": {}, "mac": {}, "mp": {}}
    cloud_appids = {g["steam"]["appid"] for g in cloud if (g.get("steam") or {}).get("appid")}
    sources = {}

    def steam_natives():
        known = cloud_appids | {g["steam"]["appid"] for g in sources["mac"] if g.get("steam", {}).get("appid")}
        return steam_native_games(args.steam_cache, known)

    for key, load in (("mac", lambda: mac_games(candidates["mac"])), ("macSteam", steam_natives),
                      ("ios", lambda: ios_games(candidates["ios"])),
                      ("android", lambda: android_games(candidates["android"]))):
        old = previous_sources.get(key, [])
        try:
            fresh = load()
        except (ValueError, OSError, KeyError) as error:
            log(f"Catalogue {key} : {error}")
            fresh = []
        mac = key in ("mac", "macSteam")
        # Les classements mobiles changent tous les jours : conserve aussi les jeux déjà découverts.
        # Côté Mac, la liste du jour fait foi (un jeu retiré n'est plus natif), sauf si la source est en panne.
        by_link = {store_key(next(iter(g["platforms"].values()))): g for g in old}
        prev_by_link = dict(by_link)
        if mac and fresh:
            by_link = {}
        for game in fresh:
            link = store_key(next(iter(game["platforms"].values())))
            prev_game = prev_by_link.get(link, {})
            if not game.get("igdbSlug") and prev_game.get("igdbSlug"):
                game["igdbSlug"] = prev_game["igdbSlug"]
            if not game.get("mp") and prev_game.get("mp"):
                game["mp"] = prev_game["mp"]
            if mac:
                for field in CARRY_MAC:
                    if field in prev_game:
                        game.setdefault(field, prev_game[field])
            by_link[link] = game
        for game in by_link.values():
            game.pop("price", None)  # Les promotions sont relues à chaque export.
            slug = game.get("igdbSlug")
            if slug and candidates["mp"].get(slug):
                game["mp"] = candidates["mp"][slug]
        sources[key] = list(by_link.values())
        if key == "mac":
            restore_mac_metadata(sources[key])
            load_mac_store_ids(sources[key])
            sources[key] = drop_fan_ports(sources[key])
        log(f"Catalogue {key} : {len(fresh)} jeux vérifiés, {len(sources[key])} au total")

    mac = sources["mac"] + sources["macSteam"]
    load_mac_steam_reviews(mac)
    load_mac_app_kinds(sources["mac"])
    load_mac_apple_reviews(sources["mac"])
    log(f"GOG : {apply_gog(mac, gog_catalog())} jeux Mac natifs vendus sur GOG")
    unrated = [g for g in mac if not g.get("steam", {}).get("total") and not g.get("storeVotes")]
    load_itch_reviews(unrated)
    if client:
        load_igdb_reviews([g for g in unrated if not g.get("extraRating") or
                           g["extraRating"]["label"].startswith("IGDB")], client)
    if not all(sources.values()):
        log("Une source est vide, les fiches éditoriales restent disponibles.")
    games = merge(sources, curated, cloud, previous_games.get("games", []))
    mac_rows = [g for g in games if "origin" in g]
    log(f"🍏 Rayon Mac : {len(mac_rows)} jeux natifs ({sum(g['origin'] == 'mobile' for g in mac_rows)} portages mobiles, "
        f"{sum(1 for g in mac_rows if g.get('price', {}).get('pct'))} en promo)")
    log(f"👥 Plateformes multijoueur : {sum(1 for g in games if g.get('mp'))} jeux")
    args.out.write_text(json.dumps({"games": games}, ensure_ascii=False, separators=(",", ":")))
    args.sources.write_text(json.dumps({"sources": sources}, ensure_ascii=False, separators=(",", ":")))
    if args.snapshot:
        snapshot = {g["platforms"]["macWiki"]: {f: g[f] for f in SNAPSHOT_FIELDS if f in g} for g in sources["mac"]}
        lines = (f"  {json.dumps(link)}: {json.dumps(entry, ensure_ascii=False)}" for link, entry in sorted(snapshot.items()))
        (ROOT_DIR / "data/mac-store-cache.json").write_text("{\n" + ",\n".join(lines) + "\n}\n")


if __name__ == "__main__":
    main()
