"""
New-cinema watcher for seats.movie (runs on GitHub Actions every ~5 minutes).
Opens the movie page in a headless Chrome, collects the cinema codes that have
shows, and sends a Telegram alert when a NEW cinema (not in KNOWN_CODES) appears.
"""

import json
import os
import re
import time
import urllib.parse
import urllib.request

from playwright.sync_api import sync_playwright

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

    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context(
            user_agent=USER_AGENT, locale="en-IN", viewport={"width": 1366, "height": 768}
        )
        page = context.new_page()

        for date in DATES:
            url = f"{BASE_URL}?date={date}"
            site = f"seats.movie v2 {date}"
            s = state.setdefault(site, {"seen": None, "blocked": False})

            try:
                resp = page.goto(url, wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(6000)
                for _ in range(3):   # scroll so the full show list loads
                    page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                    page.wait_for_timeout(1000)
                status = resp.status if resp else 0
                html = page.content()
            except Exception as e:
                print(f"[{site}] could not load page: {e}")
                continue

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
                names = ", ".join(venues.values()) if venues else "none found"
                send_telegram(
                    f"Cinema watch started for {pretty_date(date)}. "
                    f"Cinemas with shows now ({len(codes)}): {names}\n"
                    f"(HTTP {status}, page size {len(html)})"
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

        browser.close()

    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)


if __name__ == "__main__":
    main()
