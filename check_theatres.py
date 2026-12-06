"""
New-cinema watcher for seats.movie (runs on GitHub Actions every ~5 minutes).
Opens the movie page in a headless Chrome and reads the header line
"N shows at M cinemas". Sends a Telegram alert when M goes UP
(meaning a new cinema opened shows).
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
BASE_URL = "https://seats.movie/tiruppur/movies/avengers-doomsday-et00439706"
# One page per date, written YYYYMMDD. Add more dates if you want, e.g. "20261218".
# Please keep this list short: seats.movie is a free site run by one person.
DATES = ["20261217"]
ALARM_REPEATS = 5
# --------------------------------

STATE_FILE = "state.json"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
COUNT_RE = re.compile(r"(\d+)\s+shows?\s+at\s+(\d+)\s+cinemas?", re.I)
CODE_RE = re.compile(r"/show/([A-Za-z0-9]+)/\d+")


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


def pretty_date(d):
    return f"{d[6:8]}/{d[4:6]}"


def read_counts(html, body_text):
    """Returns (shows, cinemas) or (None, None) if the header line is not found."""
    for source in (html, body_text):
        m = COUNT_RE.search(source)
        if m:
            return int(m.group(1)), int(m.group(2))
    return None, None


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
            site = f"seats.movie v3 {date}"
            s = state.setdefault(site, {"max": None, "blocked": False, "unreadable": False})

            try:
                resp = page.goto(url, wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(6000)
                status = resp.status if resp else 0
                html = page.content()
                body_text = page.inner_text("body")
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

            shows, cinemas = read_counts(html, body_text)
            codes = sorted(set(CODE_RE.findall(html)))

            if cinemas is None:
                print(f"[{site}] could not find the cinema count")
                if not s["unreadable"]:
                    snippet = " ".join(body_text.split())[:250]
                    send_telegram(
                        f"{pretty_date(date)}: could not find the 'shows at cinemas' line "
                        f"(HTTP {status}, size {len(html)}).\nPage text starts: {snippet}"
                    )
                    s["unreadable"] = True
                continue
            s["unreadable"] = False

            if s["max"] is None:
                s["max"] = cinemas
                send_telegram(
                    f"Cinema watch started for {pretty_date(date)}. "
                    f"Right now: {shows} shows at {cinemas} cinema(s)."
                )
                print(f"[{site}] started: {shows} shows, {cinemas} cinemas")
                continue

            if cinemas > s["max"]:
                extra = f"\nCinema codes seen: {', '.join(codes)}" if codes else ""
                for _ in range(ALARM_REPEATS):
                    send_telegram(
                        f"NEW CINEMA for {pretty_date(date)}! "
                        f"Cinemas went from {s['max']} to {cinemas} ({shows} shows).{extra}\n{url}"
                    )
                    time.sleep(3)
                s["max"] = cinemas
            print(f"[{site}] checked: {shows} shows, {cinemas} cinemas")

        browser.close()

    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)


if __name__ == "__main__":
    main()
