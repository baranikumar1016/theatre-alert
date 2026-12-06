"""
District movie watcher (runs on GitHub Actions every ~5 minutes).
Opens the District movies page in a headless Chrome and sends a Telegram
alert when a watched movie name (like "doomsday") appears on the page.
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
    "District Tiruppur movies": "https://www.district.in/movies/",
}
WATCH_WORDS = ["doomsday"]   # lowercase; alert when ANY of these appears
ALARM_REPEATS = 5
# --------------------------------

STATE_FILE = "state.json"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
RATING_RE = re.compile(r"^(UA\d+\+|UA|U|A)\s*\|", re.I)


def send_telegram(text):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    data = urllib.parse.urlencode({"chat_id": CHAT_ID, "text": text}).encode()
    urllib.request.urlopen(url, data=data, timeout=20)


def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def guess_titles(lines):
    """Movie cards look like: Title, then 'UA16+ | Tamil'."""
    titles = []
    for i, l in enumerate(lines):
        if i > 0 and RATING_RE.match(l):
            titles.append(lines[i - 1])
    return titles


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
            s = state.setdefault(site, {"started": False, "alerted": False, "blocked": False})

            try:
                resp = page.goto(url, wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(6000)
                for _ in range(4):   # scroll so the full movie list loads
                    page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                    page.wait_for_timeout(1500)
                status = resp.status if resp else 0
                text = page.inner_text("body")
            except Exception as e:
                print(f"[{site}] could not load page: {e}")
                continue

            if status >= 400:
                print(f"[{site}] blocked, HTTP {status}")
                if not s["blocked"]:
                    send_telegram(f"{site}: the cloud checker was blocked (HTTP {status}).")
                    s["blocked"] = True
                continue
            s["blocked"] = False

            lines = [l.strip() for l in text.splitlines() if l.strip()]
            titles = guess_titles(lines)
            low = text.lower()
            hits = [w for w in WATCH_WORDS if w in low]

            if not s["started"]:
                s["started"] = True
                shown = ", ".join(titles[:12]) if titles else " ".join(lines)[:200]
                status_line = "WATCHED MOVIE IS ALREADY LISTED." if hits else "Doomsday not listed yet."
                send_telegram(f"Cloud watch started on {site}.\nMovies seen: {shown}\n{status_line}")

            if hits and not s["alerted"]:
                for _ in range(ALARM_REPEATS):
                    send_telegram(f"MOVIE LISTED on District! Found: {', '.join(hits)}\n{url}")
                    time.sleep(3)
                s["alerted"] = True

            print(f"[{site}] checked, listed={bool(hits)}")

        browser.close()

    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)


if __name__ == "__main__":
    main()
