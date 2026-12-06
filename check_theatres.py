"""
New-cinema watcher for seats.movie (runs on GitHub Actions every ~5 minutes).
Reads the movie page, collects the cinema codes that have shows, and sends
a Telegram alert when a NEW cinema (not in KNOWN_CODES) appears.
"""

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

BOT_TOKEN = os.environ["BOT_TOKEN"]
CHAT_ID = os.environ["CHAT_ID"]

# ---------- EDIT THESE ----------
BASE_URL = "https://seats.movie/tiruppur/movies/avengers-doomsday-et00439706?date=20261217"
# One page per date, written YYYYMMDD. Add more dates if you want, e.g. "20261218".
# Please keep this list short: seats.movie is a free site run by one person.
DATES = ["20261217"]
# Cinema codes you already know about. SSCT = Sri Sakthi Cinemas Multiplex.
KNOWN_CODES = ["SSCT"]
ALARM_REPEATS = 5
# --------------------------------

STATE_FILE = "state.json"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)


def send_telegram(text):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    data = urllib.parse.urlencode({"chat_id": CHAT_ID, "text": text}).encode()
    urllib.request.urlopen(url, data=data, timeout=20)


def fetch(url):
    """Returns (http_status, html). Never raises for HTTP errors."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, resp.read().decode("utf-8", errors="ignore")
    except urllib.error.HTTPError as e:
        return e.code, ""


def read_venues(html):
    """{cinema code: readable name} for every cinema that has shows on the page."""
    codes = sorted(set(re.findall(r"/show/([A-Za-z0-9]+)/\d+", html)))
    slugs = set(re.findall(r"/cinemas/([a-z0-9-]+)", html))
    venues = {}
    for c in codes:
        name = c
        for sl in slugs:
            if sl.endswith("-" + c.lower()):
                name = sl[: -(len(c) + 1)].replace("-", " ").title()
        venues[c] = name
    return venues


def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def pretty_date(d):
    return f"{d[6:8]}/{d[4:6]}"


def main():
    state = load_state()

    for date in DATES:
        url = f"{BASE_URL}?date={date}"
        site = f"seats.movie {date}"
        s = state.setdefault(site, {"seen": None, "blocked": False})

        status, html = fetch(url)

        if status >= 400 and status != 404:
            print(f"[{site}] HTTP {status}")
            if not s["blocked"]:
                send_telegram(f"{site}: could not read the page (HTTP {status}).")
                s["blocked"] = True
            continue
        s["blocked"] = False

        venues = read_venues(html) if status == 200 else {}
        codes = sorted(venues)

        if s["seen"] is None:
            s["seen"] = codes
            names = ", ".join(venues.values()) if venues else "none yet"
            send_telegram(
                f"Cinema watch started for {pretty_date(date)}. "
                f"Cinemas with shows now ({len(codes)}): {names}"
            )
            print(f"[{site}] started, {len(codes)} cinemas")
            continue

        fresh = [c for c in codes if c not in s["seen"] and c not in KNOWN_CODES]
        if fresh:
            names = ", ".join(venues[c] for c in fresh)
            for _ in range(ALARM_REPEATS):
                send_telegram(f"NEW CINEMA for {pretty_date(date)}: {names}\n{url}")
                time.sleep(3)
        s["seen"] = sorted(set(s["seen"]) | set(codes))
        print(f"[{site}] checked, {len(codes)} cinemas, new={len(fresh)}")

    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)


if __name__ == "__main__":
    main()
