"""
Cinema watcher for seats.movie (runs on GitHub Actions every ~5 minutes).

- Every STATUS_EVERY_MIN minutes it sends a Telegram message listing the open
  cinemas and their show timings.
- When the number of cinemas goes UP, it sends an immediate alert in the same
  format (header says NEW THEATRE OPEN, the new cinema is marked (NEW)).

Message format:
    Avengers: Doomsday - 17/12,
    1.Cinema name
    Show timings : 6.01am, 6.30am, ...
    2.Cinema name
    Show timings : ...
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
MOVIE_NAME = "Avengers: Doomsday"
BASE_URL = "https://seats.movie/tiruppur/movies/avengers-doomsday-et00439706"
# One page per date, written YYYYMMDD. Add more dates if you want, e.g. "20261218".
# Please keep this list short: seats.movie is a free site run by one person.
DATES = ["20261217"]
# The link shown at the bottom of each message, one per date (YYYYMMDD).
# A date missing here falls back to the seats.movie page.
BOOKING_URLS = {
    "20261217": "https://in.bookmyshow.com/movies/tiruppur/avengers-doomsday/buytickets/ET00526312/20261217?etCodes=*&language=tamil&refEventCode=ET00526312",
}
STATUS_EVERY_MIN = 30    # status message interval
ALARM_REPEATS = 5        # messages sent at once when a NEW cinema is found
# --------------------------------

STATE_FILE = "state.json"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
COUNT_RE = re.compile(r"(\d+)\s+shows?\s+at\s+(\d+)\s+cinemas?", re.I)
TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})\s*([AP]M)$", re.I)
# In the "All shows" view a cinema heading looks like "Sri Sakthi Cinemas Multiplex: Tirupur"
HEADER_RE = re.compile(r"^(.*\S)\s*:\s*tirupp?ur$", re.I)


def send_telegram(text):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    data = urllib.parse.urlencode(
        {"chat_id": CHAT_ID, "text": text, "disable_web_page_preview": "true"}
    ).encode()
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


def parse_shows(body_text):
    """{cinema name: set of times} from the 'All shows' view text."""
    lines = [l.strip() for l in body_text.splitlines() if l.strip()]
    result = {}
    current = None
    for l in lines:
        h = HEADER_RE.match(l)
        if h:
            current = h.group(1).strip()
            result.setdefault(current, set())
            continue
        t = TIME_RE.match(l)
        if t and current:
            result[current].add(f"{int(t.group(1))}:{t.group(2)} {t.group(3).upper()}")
    return result


def time_key(t):
    m = TIME_RE.match(t)
    h, mi, ap = int(m.group(1)) % 12, int(m.group(2)), m.group(3).upper()
    return (h + (12 if ap == "PM" else 0)) * 60 + mi


def fmt_time(t):
    m = TIME_RE.match(t)
    return f"{int(m.group(1))}.{m.group(2)}{m.group(3).lower()}"


def collect_shows(page):
    """Opens 'All shows', then goes through each time-of-day chip, and merges
    every cinema and timing it sees."""
    merged = {}

    def grab():
        for name, times in parse_shows(page.inner_text("body")).items():
            merged.setdefault(name, set()).update(times)

    try:
        page.get_by_text("All shows", exact=True).first.click(timeout=4000)
        page.wait_for_timeout(1500)
        grab()
    except Exception as e:
        print(f"could not open All shows: {e}")
    for chip in ("Afternoon", "Evening", "Night"):
        try:
            page.get_by_text(re.compile(rf"^{chip}\s*\d*$")).first.click(timeout=3000)
            page.wait_for_timeout(1200)
            grab()
        except Exception as e:
            print(f"could not click {chip}: {e}")
    return merged


def format_message(header, shows_map, new_names, url):
    lines = [f"{header},"]
    if shows_map:
        for n, name in enumerate(sorted(shows_map), start=1):
            tag = " (NEW)" if name in new_names else ""
            times = ", ".join(fmt_time(t) for t in sorted(shows_map[name], key=time_key))
            lines.append(f"{n}.{name}{tag}")
            lines.append(f"Show timings : {times}")
    else:
        lines.append("Could not read the theatre list.")
    lines.append("")
    lines.append(url)
    return "\n".join(lines)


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
            site = f"seats.movie v6 {date}"
            s = state.setdefault(
                site,
                {"max": None, "names": [], "last_status": 0,
                 "blocked": False, "unreadable": False},
            )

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

            if cinemas is None:
                print(f"[{site}] could not find the cinema count")
                if not s["unreadable"]:
                    send_telegram(f"{pretty_date(date)}: could not read the theatre count from the page.")
                    s["unreadable"] = True
                continue
            s["unreadable"] = False

            now = time.time()
            first_run = s["max"] is None
            increased = (not first_run) and cinemas > s["max"]
            status_due = now - s["last_status"] >= STATUS_EVERY_MIN * 60 - 120

            if not (first_run or increased or status_due):
                print(f"[{site}] checked: {shows} shows, {cinemas} cinemas (quiet)")
                continue

            shows_map = collect_shows(page)
            read = sum(len(v) for v in shows_map.values())
            print(f"[{site}] read {read} of {shows} shows from {len(shows_map)} cinemas")

            link = BOOKING_URLS.get(date, url)
            title = f"{MOVIE_NAME} - {pretty_date(date)}"
            if increased:
                new_names = {n for n in shows_map if n not in s["names"]}
                msg = format_message(f"NEW THEATRE OPEN - {title}", shows_map, new_names, url)
                for _ in range(ALARM_REPEATS):
                    send_telegram(msg)
                    time.sleep(3)
            else:
                send_telegram(format_message(title, shows_map, set(), link))

            s["max"] = max(s["max"] or 0, cinemas)
            s["names"] = sorted(set(s["names"]) | set(shows_map))
            s["last_status"] = now

        browser.close()

    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)


if __name__ == "__main__":
    main()
