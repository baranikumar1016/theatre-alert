"""
Cloud version: runs on GitHub Actions every ~5 minutes.
Opens the BookMyShow page in a headless Chrome, finds theatres that have
showtimes, and sends Telegram alerts when a NEW theatre appears.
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
PAGES = {
    "BookMyShow 17 Dec": "https://in.bookmyshow.com/movies/tiruppur/avengers-doomsday/buytickets/ET00526312/20261217?etCodes=*&language=tamil&refEventCode=ET00526312",
    # Add more dates the same way, one line each:
    # "BookMyShow 18 Dec": "PASTE_URL_FOR_18_DEC",
}
KNOWN_THEATRES = ["sri sakthi"]
CITY_RE = re.compile(r":\s*tirupp?ur\s*$", re.I)
ALARM_REPEATS = 5
# --------------------------------

TIME_RE = re.compile(r"^\d{1,2}:\d{2}\s*(AM|PM)\b", re.I)
STATE_FILE = "state.json"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)


def send_telegram(text):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    data = urllib.parse.urlencode({"chat_id": CHAT_ID, "text": text}).encode()
    urllib.request.urlopen(url, data=data, timeout=20)


def read_venues(body_text):
    """A theatre counts only if showtimes appear under its name."""
    lines = [l.strip() for l in body_text.splitlines() if l.strip()]
    found, current, has_shows = [], None, False
    for l in lines:
        if len(l) < 100 and CITY_RE.search(l):
            if current and has_shows:
                found.append(current)
            current, has_shows = l, False
        elif current and TIME_RE.match(l):
            has_shows = True
    if current and has_shows:
        found.append(current)
    return sorted(set(found))


def is_known(name):
    n = name.lower()
    return any(k in n for k in KNOWN_THEATRES)


def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def main():
    state = load_state()

    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context(
            user_agent=USER_AGENT, locale="en-IN", viewport={"width": 1366, "height": 768}
        )
        page = context.new_page()

        for site, url in PAGES.items():
            if url.startswith("PASTE"):
                continue
            s = state.setdefault(site, {"seen": None, "blocked": False, "warned": False})

            try:
                resp = page.goto(url, wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(8000)
                status = resp.status if resp else 0
                body = page.inner_text("body")
            except Exception as e:
                print(f"[{site}] could not load page: {e}")
                continue

            if status >= 400:
                print(f"[{site}] blocked, HTTP {status}")
                if not s["blocked"]:
                    send_telegram(
                        f"{site}: BookMyShow blocked the cloud checker (HTTP {status}). "
                        "Cloud version may not work for this site."
                    )
                    s["blocked"] = True
                continue
            s["blocked"] = False

            venues = read_venues(body)

            if not venues:
                print(f"[{site}] no theatre with showtimes found")
                if not s["warned"]:
                    send_telegram(
                        f"{site}: no theatre with showtimes found. Either none is open yet "
                        "or the page could not be read."
                    )
                    s["warned"] = True
                continue

            if s["seen"] is None:
                s["seen"] = venues
                send_telegram(f"Cloud alert started. {site}: theatres with shows now: " + ", ".join(venues))
                continue

            fresh = [v for v in venues if v not in s["seen"] and not is_known(v)]
            if fresh:
                for _ in range(ALARM_REPEATS):
                    send_telegram(f"NEW THEATRE on {site}: {', '.join(fresh)}\n{url}")
                    time.sleep(3)
            s["seen"] = sorted(set(s["seen"]) | set(venues))
            print(f"[{site}] checked, {len(venues)} theatres with shows")

        browser.close()

    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)


if __name__ == "__main__":
    main()
