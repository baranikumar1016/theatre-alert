
"""
Cinema watcher for seats.movie
GitHub Actions: every ~5 minutes.

Features:
- Regular updates every 5 minutes.
- All existing theatres included in every notification.
- Newly added theatres marked (NEW).
- Five repeated messages for a new theatre alert.
- Detects new theatres even if total count stays the same.
- No repeated NEW alert for previously detected theatres.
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

# ---------- SETTINGS ----------
MOVIE_NAME = "Avengers: Doomsday"
BASE_URL = "https://seats.movie/tiruppur/movies/avengers-doomsday-et00439706"

DATES = ["20261217"]

STATUS_EVERY_MIN = 5
ALARM_REPEATS = 5
ALARM_DELAY_SECONDS = 3
# ------------------------------

STATE_FILE = "state.json"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)

COUNT_RE = re.compile(r"(\d+)\s+shows?\s+at\s+(\d+)\s+cinemas?", re.I)
TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})\s*([AP]M)$", re.I)
HEADER_RE = re.compile(r"^(.*\S)\s*:\s*tirupp?ur$", re.I)


def send_telegram(message):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"

    data = urllib.parse.urlencode({
        "chat_id": CHAT_ID,
        "text": message,
        "disable_web_page_preview": "true",
    }).encode()

    with urllib.request.urlopen(url, data=data, timeout=20) as response:
        result = json.loads(response.read().decode("utf-8"))

    if not result.get("ok"):
        raise RuntimeError(f"Telegram API error: {result}")


def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as file:
            return json.load(file)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as file:
        json.dump(state, file, indent=2, ensure_ascii=False)


def pretty_date(date):
    return f"{date[6:8]}/{date[4:6]}"


def normalize_name(name):
    return " ".join(name.casefold().split())


def read_counts(html, body_text):
    for source in (html, body_text):
        match = COUNT_RE.search(source)
        if match:
            return int(match.group(1)), int(match.group(2))
    return None, None


def parse_shows(body_text):
    lines = [line.strip() for line in body_text.splitlines() if line.strip()]
    result = {}
    current = None

    for line in lines:
        header = HEADER_RE.match(line)

        if header:
            current = header.group(1).strip()
            result.setdefault(current, set())
            continue

        time_match = TIME_RE.match(line)

        if time_match and current:
            formatted = (
                f"{int(time_match.group(1))}:"
                f"{time_match.group(2)} "
                f"{time_match.group(3).upper()}"
            )
            result[current].add(formatted)

    return result


def time_key(value):
    match = TIME_RE.match(value)

    hour = int(match.group(1)) % 12
    minute = int(match.group(2))
    period = match.group(3).upper()

    return (hour + (12 if period == "PM" else 0)) * 60 + minute


def fmt_time(value):
    match = TIME_RE.match(value)

    return (
        f"{int(match.group(1))}."
        f"{match.group(2)}"
        f"{match.group(3).lower()}"
    )


def collect_shows(page):
    merged = {}

    def grab():
        found = parse_shows(page.inner_text("body"))

        for name, times in found.items():
            merged.setdefault(name, set()).update(times)

    try:
        page.get_by_text("All shows", exact=True).first.click(timeout=4000)
        page.wait_for_timeout(1500)
        grab()

    except Exception as error:
        print(f"Could not open All shows: {error}")

    for chip in ("Afternoon", "Evening", "Night"):
        try:
            page.get_by_text(
                re.compile(rf"^{chip}\s*\d*$")
            ).first.click(timeout=3000)

            page.wait_for_timeout(1200)
            grab()

        except Exception as error:
            print(f"Could not click {chip}: {error}")

    return merged


def format_message(header, shows_map, new_names=None):
    new_keys = {
        normalize_name(name)
        for name in (new_names or set())
    }

    lines = [f"{header},"]

    if not shows_map:
        lines.append("Could not read the theatre list.")
        return "\n".join(lines)

    for number, name in enumerate(sorted(shows_map), start=1):

        tag = (
            " (NEW)"
            if normalize_name(name) in new_keys
            else ""
        )

        times = ", ".join(
            fmt_time(value)
            for value in sorted(
                shows_map[name],
                key=time_key
            )
        )

        lines.append(f"{number}.{name}{tag}")
        lines.append(f"Show timings : {times}")

    return "\n".join(lines)


def main():
    state = load_state()

    with sync_playwright() as playwright:

        browser = playwright.chromium.launch()

        context = browser.new_context(
            user_agent=USER_AGENT,
            locale="en-IN",
            viewport={"width": 1366, "height": 768},
        )

        page = context.new_page()

        for date in DATES:

            url = f"{BASE_URL}?date={date}"
            site = f"seats.movie v6 {date}"

            saved = state.setdefault(site, {
                "max": None,
                "names": [],
                "last_status": 0,
                "blocked": False,
                "unreadable": False,
                "list_unreadable": False,
            })

            previous_names = set(saved.get("names", []))

            previous_keys = {
                normalize_name(name)
                for name in previous_names
            }

            try:
                response = page.goto(
                    url,
                    wait_until="domcontentloaded",
                    timeout=60000,
                )

                page.wait_for_timeout(6000)

                http_status = response.status if response else 0
                html = page.content()
                body_text = page.inner_text("body")

            except Exception as error:
                print(f"[{site}] Could not load page: {error}")
                continue

            if http_status >= 400 and http_status != 404:

                print(f"[{site}] HTTP {http_status}")

                if not saved.get("blocked", False):
                    send_telegram(
                        f"{site}: could not read the page "
                        f"(HTTP {http_status})."
                    )
                    saved["blocked"] = True

                continue

            saved["blocked"] = False

            shows, cinema_count = read_counts(html, body_text)

            if cinema_count is None:

                print(f"[{site}] Could not find cinema count")

                if not saved.get("unreadable", False):
                    send_telegram(
                        f"{pretty_date(date)}: "
                        "could not read the theatre count."
                    )
                    saved["unreadable"] = True

                continue

            saved["unreadable"] = False

            # Collect the complete theatre list.
            shows_map = collect_shows(page)

            if not shows_map:

                print(f"[{site}] Theatre list unreadable")

                if not saved.get("list_unreadable", False):
                    send_telegram(
                        f"{pretty_date(date)}: "
                        "could not read the theatre list."
                    )
                    saved["list_unreadable"] = True

                continue

            saved["list_unreadable"] = False

            current_names = set(shows_map)

            # First run establishes existing theatres as baseline.
            first_run = not previous_keys

            # Detect new theatre by name, not total count.
            new_names = set()

            if not first_run:
                new_names = {
                    name
                    for name in current_names
                    if normalize_name(name) not in previous_keys
                }

            now = time.time()

            status_due = (
                now - float(saved.get("last_status", 0))
                >= STATUS_EVERY_MIN * 60
            )

            title = f"{MOVIE_NAME} - {pretty_date(date)}"

            if new_names:

                print(
                    f"[{site}] NEW THEATRES: "
                    f"{', '.join(sorted(new_names))}"
                )

                # Includes ALL existing and new theatres.
                message = format_message(
                    f"NEW THEATRE OPEN - {title}",
                    shows_map,
                    new_names,
                )

                # Send five repeated alerts.
                for repeat in range(ALARM_REPEATS):

                    send_telegram(message)

                    if repeat < ALARM_REPEATS - 1:
                        time.sleep(ALARM_DELAY_SECONDS)

            elif first_run or status_due:

                message = format_message(
                    title,
                    shows_map
                )

                send_telegram(message)

                print(f"[{site}] Regular status sent")

            else:

                print(
                    f"[{site}] Checked: {shows} shows, "
                    f"{cinema_count} cinemas; no new theatre"
                )

            # Remember all detected theatres.
            # Previously detected theatres will not trigger NEW again.
            saved["names"] = sorted(
                previous_names | current_names
            )

            saved["max"] = max(
                saved.get("max") or 0,
                cinema_count
            )

            if new_names or first_run or status_due:
                saved["last_status"] = now

        browser.close()

    save_state(state)


if __name__ == "__main__":
    main()
