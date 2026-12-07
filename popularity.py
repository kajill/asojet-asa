"""ASO Jet numbers source. The Safari service writes to the same cache."""

import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import unicodedata


ASOJET_SUPPORT = Path.home() / "Library" / "Application Support" / "asojet.app"
SERVICE_DIR = ASOJET_SUPPORT / "AppleAdsPopularity"
CACHE = SERVICE_DIR / "data" / "popularity.sqlite3"
ASOJET_DB = ASOJET_SUPPORT / "aso_app_db.sqlite"
REFRESH_SECONDS = 15 * 24 * 60 * 60
PAGE_SIZE = 500
CLI_TIMEOUT = 40


def key_for(phrase):
    if not isinstance(phrase, str) or not phrase.strip():
        raise ValueError("Ожидалась непустая поисковая фраза.")
    return " ".join(unicodedata.normalize("NFC", phrase).lower().split())


def country_code(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z]{2}", value):
        raise ValueError("Укажите двухбуквенный код страны App Store.")
    return value.upper()


def read_connection(path):
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)


def saved_scores(country, keys):
    if not keys or not CACHE.exists():
        return {}
    keys = sorted(keys)
    scores = {}
    with closing(read_connection(CACHE)) as db:
        for offset in range(0, len(keys), PAGE_SIZE):
            chunk = keys[offset:offset + PAGE_SIZE]
            placeholders = ",".join("?" for _ in chunk)
            rows = db.execute(
                f"SELECT phrase, score, checked_at FROM popularity WHERE country = ? AND phrase IN ({placeholders})",
                (country, *chunk),
            )
            scores.update((phrase, (score, checked_at)) for phrase, score, checked_at in rows)
    return scores


def numbers(request):
    market = request.get("market", {})
    if request.get("operation") != "numbers" or market.get("store") != "appStore":
        raise ValueError("Модуль Apple Ads читает числа только для App Store.")
    country = country_code(market.get("country"))
    if not isinstance(request.get("phrases"), list):
        raise ValueError("Ожидался список поисковых фраз.")
    phrases = {phrase: key_for(phrase) for phrase in request["phrases"]}
    saved = saved_scores(country, set(phrases.values()))
    results = {}
    for phrase, key in phrases.items():
        if key in saved:
            score, checked_at = saved[key]
            date = datetime.fromtimestamp(checked_at, timezone.utc).isoformat()
            results[phrase] = {"volume": score, "raw": json.dumps({
                "source": "Apple Ads", "country": country, "checked_at": date,
            })}
    return {"numbers": results}


def cli_json(*args):
    cli = shutil.which("asojet") or "/usr/local/bin/asojet"
    result = subprocess.run([cli, *args, "--json"], capture_output=True, text=True,
                            timeout=CLI_TIMEOUT, check=True)
    return json.loads(result.stdout)


def local_apps():
    with closing(read_connection(ASOJET_DB)) as db:
        rows = [
            {"store": "appStore", "name": name, "storeId": store_id, "markets": json.loads(markets)}
            for name, store_id, markets in db.execute(
                "SELECT name, store_id, markets FROM d_b_app_items WHERE store = 'appStore'"
            )
        ]
    return app_list(rows)


def tracked_apps():
    try:
        return app_list(cli_json("apps")["apps"])
    except (OSError, subprocess.SubprocessError):
        return local_apps()


def app_list(rows):
    apps = []
    for row in rows:
        app_id = row.get("storeId")
        if row["store"] == "appStore" and app_id and re.fullmatch(r"[0-9]+", app_id):
            markets = [country_code(market) for market in row["markets"]]
            apps.append({"name": row["name"], "id": app_id, "countries": markets})
    return sorted(apps, key=lambda app: (app["name"].casefold(), app["id"]))


def tracked_keywords(app_id, country):
    try:
        phrases = []
        while True:
            result = cli_json("keywords", app_id, "--market", country.lower(), "--sort", "keyword",
                              "--limit", str(PAGE_SIZE), "--offset", str(len(phrases)))
            page = [row["keyword"] for row in result["keywords"]]
            phrases.extend(page)
            if len(page) < PAGE_SIZE:
                return phrases
    except (OSError, subprocess.SubprocessError):
        return local_keywords(app_id, country)


def local_keywords(app_id, country):
    with closing(read_connection(ASOJET_DB)) as db:
        app = db.execute("SELECT id FROM d_b_app_items WHERE store = 'appStore' AND store_id = ?", (app_id,)).fetchone()
        if app is None:
            raise ValueError(f"В локальной базе ASO Jet нет приложения App Store {app_id}.")
        return [phrase for (phrase,) in db.execute(
            "SELECT phrase FROM d_b_keyword_items WHERE app_id = ? AND market_code = ? AND muted = 0 ORDER BY phrase",
            (app[0], country.lower()),
        )]


def prepare(app_id, country, *, force=False):
    if not re.fullmatch(r"[0-9]+", app_id):
        raise ValueError("Укажите числовой App Store ID из кабинета Apple Ads.")
    country = country_code(country)
    keywords = tracked_keywords(app_id, country)
    phrases = {key_for(phrase): phrase for phrase in keywords}
    saved = {} if force else saved_scores(country, phrases)
    now = int(time.time())
    cutoff = now - REFRESH_SECONDS
    due = [phrase for key, phrase in phrases.items() if key not in saved or saved[key][1] <= cutoff]
    return {"app_id": app_id, "country": country, "keywords": due, "checked_at": now}


def store_scores(country, observed, checked_at):
    CACHE.parent.mkdir(mode=0o700, exist_ok=True)
    with closing(sqlite3.connect(CACHE, timeout=10)) as db, db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS popularity (
                country TEXT NOT NULL, phrase TEXT NOT NULL,
                score INTEGER NOT NULL CHECK (score BETWEEN 0 AND 100),
                checked_at INTEGER NOT NULL, PRIMARY KEY (country, phrase)
            )
        """)
        db.executemany("""
            INSERT INTO popularity(country, phrase, score, checked_at) VALUES (?, ?, ?, ?)
            ON CONFLICT(country, phrase) DO UPDATE SET score=excluded.score, checked_at=excluded.checked_at
            WHERE excluded.checked_at >= popularity.checked_at
        """, ((country, key, score, checked_at) for key, score in observed.items()))


def save(reply):
    if reply.get("error"):
        raise ValueError(reply["error"])
    request = reply["request"]
    country = country_code(request["country"])
    checked_at = request["checked_at"]
    now = int(time.time())
    if type(checked_at) is not int or not now - 3600 <= checked_at <= now:
        raise ValueError("Запрос устарел. Запустите обновление в Safari заново.")
    requested = {key_for(phrase) for phrase in request["keywords"]}
    observed = {}
    for phrase, score in reply["scores"]:
        key = key_for(phrase)
        if key not in requested or type(score) is not int or not 0 <= score <= 100:
            raise ValueError("Apple Ads вернул неожиданную фразу или число.")
        if key in observed and observed[key] != score:
            raise ValueError("Apple Ads вернул разные числа для одной фразы.")
        observed[key] = score
    if not requested:
        return 0
    if observed:
        store_scores(country, observed, checked_at)
    return len(observed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action")
    actions.add_parser("service", help="Открыть выбор приложения и стран в Safari")
    args = parser.parse_args()
    try:
        if args.action == "service":
            from service import refresh
            refresh(tracked_apps(), prepare, save)
        else:
            print(json.dumps(numbers(json.load(sys.stdin)), ensure_ascii=False))
    except (AttributeError, KeyError, TypeError, ValueError, sqlite3.Error, OSError, RuntimeError, subprocess.SubprocessError) as error:
        if args.action is None:
            print(json.dumps({"error": {"kind": "unreadable", "message": str(error)}}, ensure_ascii=False))
        else:
            print(str(error), file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
