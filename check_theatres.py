"""
Avengers: Doomsday Theatre Watcher

- GitHub Actions checks every 5 minutes.
- Sends NEW THEATRE OPEN notification every 30 minutes.
- Includes ALL existing and newly added theatres.
- Marks newly detected theatres with (NEW).
- Repeats the alert every 30 minutes.
- Remembers detected theatres using state.json.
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

BASE_URL = (
    "https://seats.movie/tiruppur/movies/"
    "avengers-doomsday-et00439706"
)

DATES = ["20261217"]

STATUS_EVERY_MIN = 30

STATE_FILE = "state.json"

# ------------------------------

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)

COUNT_RE = re.compile(
    r"(\d+)\s+shows?\s+at\s+(\d+)\s+cinemas?",
    re.I
)

TIME_RE = re.compile(
    r"^(\d{1,2}):(\d{2})\s*([AP]M)$",
    re.I
)

HEADER_RE = re.compile(
    r"^(.*\S)\s*:\s*tirupp?ur$",
    re.I
)


def send_telegram(message):

    url = (
        f"https://api.telegram.org/"
        f"bot{BOT_TOKEN}/sendMessage"
    )

    data = urllib.parse.urlencode({
        "chat_id": CHAT_ID,
        "text": message,
        "disable_web_page_preview": "true"
    }).encode()

    response = urllib.request.urlopen(
        url,
        data=data,
        timeout=20
    )

    result = json.loads(
        response.read().decode()
    )

    if not result.get("ok"):
        raise RuntimeError(
            f"Telegram error: {result}"
        )

    print("TELEGRAM SUCCESS: Message sent")


def load_state():

    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)

    except Exception:
        return {}


def pretty_date(date):

    return f"{date[6:8]}/{date[4:6]}"


def read_counts(html, body_text):

    for source in (html, body_text):

        match = COUNT_RE.search(source)

        if match:
            return (
                int(match.group(1)),
                int(match.group(2))
            )

    return None, None


def parse_shows(body_text):

    lines = [
        line.strip()
        for line in body_text.splitlines()
        if line.strip()
    ]

    result = {}
    current = None

    for line in lines:

        header = HEADER_RE.match(line)

        if header:

            current = header.group(1).strip()

            result.setdefault(current, set())

            continue

        match = TIME_RE.match(line)

        if match and current:

            show_time = (
                f"{int(match.group(1))}:"
                f"{match.group(2)} "
                f"{match.group(3).upper()}"
            )

            result[current].add(show_time)

    return result


def time_key(t):

    match = TIME_RE.match(t)

    hour = int(match.group(1)) % 12
    minute = int(match.group(2))
    period = match.group(3).upper()

    return (
        hour + (12 if period == "PM" else 0)
    ) * 60 + minute


def fmt_time(t):

    match = TIME_RE.match(t)

    return (
        f"{int(match.group(1))}."
        f"{match.group(2)}"
        f"{match.group(3).lower()}"
    )


def collect_shows(page):

    merged = {}

    def grab():

        found = parse_shows(
            page.inner_text("body")
        )

        for name, times in found.items():

            merged.setdefault(name, set())

            merged[name].update(times)

    try:

        page.get_by_text(
            "All shows",
            exact=True
        ).first.click(timeout=4000)

        page.wait_for_timeout(1500)

        grab()

    except Exception as e:

        print(f"All shows issue: {e}")

    for chip in (
        "Afternoon",
        "Evening",
        "Night"
    ):

        try:

            page.get_by_text(
                re.compile(rf"^{chip}\s*\d*$")
            ).first.click(timeout=3000)

            page.wait_for_timeout(1200)

            grab()

        except Exception as e:

            print(f"{chip} filter issue: {e}")

    return merged


def format_message(
    header,
    shows_map,
    new_names
):

    lines = [f"{header},"]

    if not shows_map:

        lines.append(
            "Could not read the theatre list."
        )

        return "\n".join(lines)

    for number, name in enumerate(
        sorted(shows_map),
        start=1
    ):

        tag = (
            " (NEW)"
            if name in new_names
            else ""
        )

        times = ", ".join(
            fmt_time(t)
            for t in sorted(
                shows_map[name],
                key=time_key
            )
        )

        lines.append(
            f"{number}.{name}{tag}"
        )

        lines.append(
            f"Show timings : {times}"
        )

    return "\n".join(lines)


def main():

    state = load_state()

    with sync_playwright() as p:

        browser = p.chromium.launch()

        context = browser.new_context(
            user_agent=USER_AGENT,
            locale="en-IN",
            viewport={
                "width": 1366,
                "height": 768
            }
        )

        page = context.new_page()

        for date in DATES:

            url = f"{BASE_URL}?date={date}"

            site = f"seats.movie v6 {date}"

            s = state.setdefault(
                site,
                {
                    "names": [],
                    "last_status": 0,
                    "blocked": False,
                    "unreadable": False
                }
            )

            try:

                response = page.goto(
                    url,
                    wait_until="domcontentloaded",
                    timeout=60000
                )

                page.wait_for_timeout(6000)

                status = (
                    response.status
                    if response else 0
                )

                html = page.content()

                body_text = page.inner_text("body")

            except Exception as e:

                print(
                    f"[{site}] Page loading failed: {e}"
                )

                continue

            if status >= 400 and status != 404:

                print(f"[{site}] HTTP {status}")

                if not s["blocked"]:

                    send_telegram(
                        f"{site}: Could not read page. "
                        f"HTTP {status}"
                    )

                    s["blocked"] = True

                continue

            s["blocked"] = False

            shows, cinemas = read_counts(
                html,
                body_text
            )

            if cinemas is None:

                print(
                    f"[{site}] Cinema count unavailable"
                )

                if not s["unreadable"]:

                    send_telegram(
                        f"{pretty_date(date)}: "
                        "Could not read theatre count."
                    )

                    s["unreadable"] = True

                continue

            s["unreadable"] = False

            now = time.time()

            first_run = (
                s["last_status"] == 0
            )

            status_due = (
                first_run
                or now - s["last_status"]
                >= STATUS_EVERY_MIN * 60
            )

            if not status_due:

                print(
                    f"[{site}] Checked: "
                    f"{shows} shows, "
                    f"{cinemas} cinemas. Waiting."
                )

                continue

            # Collect ALL existing and new theatres

            shows_map = collect_shows(page)

            read = sum(
                len(times)
                for times in shows_map.values()
            )

            print(
                f"[{site}] Read {read} shows "
                f"from {len(shows_map)} cinemas"
            )

            if not shows_map:

                print(
                    f"[{site}] Theatre list unreadable. "
                    "Keeping previous state."
                )

                continue

            # Find genuinely new cinema names

            previous_names = set(
                s.get("names", [])
            )

            current_names = set(
                shows_map.keys()
            )

            new_names = (
                current_names - previous_names
            )

            title = (
                f"{MOVIE_NAME} - "
                f"{pretty_date(date)}"
            )

            if first_run:

                # Establish the initial baseline

                message = format_message(
                    title,
                    shows_map,
                    set()
                )

            else:

                # Repeat this alert every 30 minutes

                message = format_message(
                    f"NEW THEATRE OPEN - {title}",
                    shows_map,
                    new_names
                )

            send_telegram(message)

            # Remember all detected theatres

            s["names"] = sorted(
                previous_names | current_names
            )

            s["last_status"] = now

            print(
                f"[{site}] Notification sent successfully"
            )

        browser.close()

    # Save state

    with open(
        STATE_FILE,
        "w",
        encoding="utf-8"
    ) as f:

        json.dump(
            state,
            f,
            indent=2
        )


if __name__ == "__main__":

    main()
