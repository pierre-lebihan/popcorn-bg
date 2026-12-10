#!/usr/bin/env python3
"""Repère sur Steam les jeux Mac natifs Apple Silicon, d'après les exigences déclarées par l'éditeur.

Candidats : jeux Xbox Cloud déjà associés à une fiche Steam, meilleures ventes Mac de Steam et jeux les plus
possédés selon SteamSpy (filtrés sur la compatibilité Mac). Un jeu n'est confirmé que si ses exigences Mac ne
citent qu'un processeur Apple (« Apple M1 », « Apple Silicon only », « requires an Apple processor ») :
« Intel ou Apple Silicon » ne dit pas si le binaire est universel ou s'il passe par Rosetta.

Sorties :
- docs/steam-mac.json : jeux Xbox Cloud confirmés natifs (lu par l'app) ;
- docs/steam-mac-cache.json : vérifications Steam, réutilisées 45 jours, d'où export_platform_games.py tire
  les jeux natifs hors Xbox Cloud.

data/steam-mac-seed.json complète le cache publié : vérifications faites en une fois hors CI (Steam limite
appdetails à ~200 fiches par 5 minutes, soit ~150 fiches par export de nuit).
"""
import argparse
import datetime as dt
import html
import json
import re
import sys
import time
from pathlib import Path

import requests

from export_games import PREV_URL, ROOT_DIR, UA, core

NATIVE_CPU = re.compile(r"\b(?:Apple Silicon|Apple M[1-9]\d*|M[1-9]\d*)\b", re.I)
PAGES = PREV_URL.rsplit("/", 1)[0]
SEED = ROOT_DIR / "data/steam-mac-seed.json"
RECHECK_DAYS = 45
FORGET_DAYS = 365


def requirement_lines(minimum: str) -> list[str]:
    # Les éditeurs écrivent leurs exigences en liste (<li>) ou en lignes séparées par <br>.
    parts = re.split(r"<li\b[^>]*>|</li>|<br\s*/?>", minimum, flags=re.I)
    return [html.unescape(re.sub(r"<[^>]*>", " ", part)).strip() for part in parts]


def native_mac(data: dict) -> bool:
    if data.get("type") != "game" or not data.get("platforms", {}).get("mac"):
        return False
    requirements = data.get("mac_requirements")
    if not isinstance(requirements, dict):
        return False
    for text in requirement_lines(requirements.get("minimum") or ""):
        if re.search(r"\brequires an Apple processor\b", text, re.I):
            return True
        if re.match(r"^\s*(?:Processor|CPU)\s*:", text, re.I) and NATIVE_CPU.search(text):
            if not re.search(r"\b(?:Intel|Rosetta|AMD)\b", text, re.I):
                return True
    return False


def app_details(session: requests.Session, appid: str) -> dict:
    response = session.get(
        "https://store.steampowered.com/api/appdetails",
        params={"appids": appid, "cc": "bg", "l": "english"},
        timeout=8,
    )
    response.raise_for_status()
    result = response.json()[appid]
    return result["data"] if result["success"] else {}


def check_entry(data: dict, today: dt.date) -> dict:
    entry = {"at": today.isoformat(), "title": data.get("name", ""), "native": native_mac(data),
             "mac": bool(data.get("platforms", {}).get("mac"))}
    if data.get("developers"):
        entry["dev"] = ", ".join(data["developers"][:2])
    if (data.get("metacritic") or {}).get("score"):
        entry["meta"] = data["metacritic"]["score"]
    return entry


def top_sellers(session: requests.Session, count: int) -> list[str]:
    """Meilleures ventes Mac de Steam (jeux uniquement), dans l'ordre du classement."""
    ids: list[str] = []
    for start in range(0, count, 100):
        try:
            response = session.get("https://store.steampowered.com/search/results/", timeout=15, params={
                "query": "", "start": start, "count": 100, "os": "mac", "category1": 998,
                "filter": "topsellers", "infinite": 1, "cc": "bg"})
            response.raise_for_status()
            found = re.findall(r'data-ds-appid="(\d+)"', response.json()["results_html"])
        except (requests.RequestException, ValueError, KeyError) as exc:
            print(f"Steam meilleures ventes Mac : {exc}", file=sys.stderr)
            break
        if not found:
            break
        ids.extend(found)
    return list(dict.fromkeys(ids))


def steamspy_top(session: requests.Session) -> list[str]:
    """Les 1 000 jeux Steam les plus possédés selon SteamSpy (API publique, 1 requête / min)."""
    try:
        response = session.get("https://steamspy.com/api.php", params={"request": "all", "page": 0}, timeout=30)
        response.raise_for_status()
        apps = response.json().values()
    except (requests.RequestException, ValueError) as exc:
        print(f"SteamSpy : {exc}", file=sys.stderr)
        return []
    return [str(app["appid"]) for app in apps if app.get("appid")]


def mac_compatible(session: requests.Session, appids: list[str]) -> set[str]:
    """Garde les jeux compatibles Mac (Intel ou Apple Silicon) avant la vérification détaillée, plus lente."""
    mac: set[str] = set()
    for start in range(0, len(appids), 40):
        batch = appids[start:start + 40]
        payload = {"ids": [{"appid": int(a)} for a in batch], "context": {"country_code": "BG", "language": "english"},
                   "data_request": {"include_platforms": True}}
        try:
            response = session.get("https://api.steampowered.com/IStoreBrowseService/GetItems/v1/", timeout=15,
                                   params={"input_json": json.dumps(payload, separators=(",", ":"))})
            response.raise_for_status()
            for item in response.json()["response"].get("store_items", []):
                if item.get("success") == 1 and item.get("platforms", {}).get("mac"):
                    mac.add(str(item["appid"]))
        except (requests.RequestException, ValueError, KeyError) as exc:
            print(f"Steam (compatibilité Mac) : {exc}", file=sys.stderr)
            break
    return mac


def previous_cache(session: requests.Session, cache_path: Path) -> dict:
    checked = {}
    if cache_path.exists():
        checked = json.loads(cache_path.read_text()).get("checked", {})
    else:
        # Publié par l'export précédent ; avant décembre 2026 le cache vivait dans steam-mac.json.
        for name in ("steam-mac-cache.json", "steam-mac.json"):
            try:
                response = session.get(f"{PAGES}/{name}", timeout=10)
                response.raise_for_status()
                checked = response.json().get("checked") or {}
            except (requests.RequestException, ValueError):
                continue
            if checked:
                break
    # Vérifications faites en une fois hors CI : évitent des semaines de remplissage à ~150 fiches par nuit.
    if SEED.exists():
        for appid, entry in json.loads(SEED.read_text()).get("checked", {}).items():
            checked.setdefault(appid, entry)
    return checked


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--games", type=Path, default=ROOT_DIR / "docs/games.json")
    parser.add_argument("--out", type=Path, default=ROOT_DIR / "docs/steam-mac.json")
    parser.add_argument("--cache", type=Path, default=ROOT_DIR / "docs/steam-mac-cache.json")
    parser.add_argument("--top-sellers", type=int, default=1000, help="nombre de meilleures ventes Mac à examiner")
    parser.add_argument("--minutes", type=float, default=2.5, help="temps max passé à interroger les fiches Steam")
    parser.add_argument("--pause", type=float, default=1.0, help="secondes entre deux fiches (limite Steam)")
    args = parser.parse_args()
    games = json.loads(args.games.read_text())["games"] if args.games.exists() else []
    cloud_ids = list(dict.fromkeys(str(g["steam"]["appid"]) for g in games if (g.get("steam") or {}).get("appid")))
    today = dt.date.today()

    with requests.Session() as session:
        session.headers["User-Agent"] = UA
        cache = previous_cache(session, args.cache)
        sellers = top_sellers(session, args.top_sellers)
        popular = steamspy_top(session)
        unknown = [a for a in popular if a not in cache and a not in sellers]
        popular_mac = mac_compatible(session, unknown)
        # Ordre de priorité : jeux Xbox Cloud, puis meilleures ventes Mac et jeux populaires en alternance.
        ranked = [a for pair in zip(sellers, [a for a in popular if a in popular_mac or cache.get(a, {}).get("mac")])
                  for a in pair]
        ranked += sellers + [a for a in popular if a in popular_mac]
        candidates = list(dict.fromkeys(cloud_ids + ranked))

        def due(appid: str) -> bool:
            at = cache.get(appid, {}).get("at", "1970-01-01")
            return (today - dt.date.fromisoformat(at)).days >= RECHECK_DAYS

        todo = [a for a in candidates if due(a)]
        deadline = time.monotonic() + args.minutes * 60
        checked_now = 0
        for appid in todo:
            if time.monotonic() >= deadline:
                break
            try:
                data = app_details(session, appid)
            except (requests.RequestException, ValueError, KeyError) as exc:
                print(f"Steam {appid}: {exc}", file=sys.stderr)
                break  # Réessai à la prochaine exécution, notamment après une limitation Steam.
            cache[appid] = check_entry(data, today)
            checked_now += 1
            time.sleep(args.pause)

    confirmed = {}
    for game in games:
        appid = str((game.get("steam") or {}).get("appid", ""))
        result = cache.get(appid, {})
        if result.get("native") and core(result["title"]) in {core(game.get("en")), core(game["title"])}:
            confirmed[game["id"]] = int(appid)
    keep = {a: e for a, e in cache.items()
            if (today - dt.date.fromisoformat(e.get("at", "1970-01-01"))).days < FORGET_DAYS}
    args.out.write_text(json.dumps({"confirmed": confirmed}, separators=(",", ":")))
    args.cache.write_text(json.dumps({"checked": keep}, ensure_ascii=False, separators=(",", ":")))
    natives = sum(1 for e in keep.values() if e.get("native"))
    print(f"Steam Mac : {checked_now} fiches vérifiées ({len(todo) - checked_now} en attente), "
          f"{len(sellers)} meilleures ventes, {len(popular_mac)} jeux SteamSpy Mac à examiner, "
          f"{natives} natifs connus, {len(confirmed)} jeux Xbox Cloud confirmés")


if __name__ == "__main__":
    main()
