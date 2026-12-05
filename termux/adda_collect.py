#!/usr/bin/env python3
"""Collect Adda247 listings, descriptions and full article text on the phone,
upload them to Drive and start the GitHub workflow. Needs only requests and
beautifulsoup4. ADDA_BRIDGE_URL and ADDA_PHONE_SECRET select the Drive bridge;
if the upload fails, titles and descriptions travel with the request instead.

  adda_collect.py             collect and start the workflow
  adda_collect.py --dry-run   collect and report; start nothing
  adda_collect.py --resend    resend every saved description (fallback path)
"""
import argparse
import base64
import fcntl
import gzip
import html
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone

import requests
from bs4 import BeautifulSoup

OWNER, REPO = "vinay3301", "NEWS_and_CA_Updater"
WORKFLOW = "manual_production_update.yml"
BRANCH = "main"
API = f"https://api.github.com/repos/{OWNER}/{REPO}/actions"
SITE = "https://currentaffairs.adda247.com/"
STATE_DIR = os.path.expanduser("~/.cache/news-ca")
STATE_FILE = os.path.join(STATE_DIR, "adda247_state.json")
IST = timezone(timedelta(hours=5, minutes=30))
CA_DAYS, BANKING_DAYS = 3, 90
PAUSE_SECONDS = 2
STOP_AFTER_REFUSALS = 5
# GitHub allows 65,535 characters for all workflow inputs together.
MAX_PAYLOAD = 60000
# Same limit as the Drive bridge.
MAX_DRIVE_PAYLOAD = 20 * 1024 * 1024
DATA_COPY = os.path.join(STATE_DIR, "adda_data.json.gz")
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.5",
}
# Same headline filters as News_CA_Updater.py.
SKIP_WORDS = [
    "riddle", "optical illusion", "quiz", "brain teaser", "iq test",
    "admit card", "result", "recruitment", "vacancy", "exam date",
    "admission", "university", "hall ticket", "answer key", "cutoff",
    "cut-off", "selection list", "ssc", "upsc", "ibps", "banking exam",
    "job alert", "salary", "notification", "free mock test", "mock test",
    "we are hiring", "apprentice recruitment", "online registration",
    "monthly current affairs pdf", "capsule pdf", "download monthly",
]
DATE_PATTERN = re.compile(
    r"(January|February|March|April|May|June|July|August|September|October|"
    r"November|December)\s+\d{1,2},\s+\d{4}"
)


def clean(text):
    text = (text or "").replace("₹", "Rs ")
    return re.sub(r"\s+", " ", text).strip()


def today():
    return datetime.now(IST).date()


def listing_date(text):
    match = DATE_PATTERN.search(text or "")
    if match:
        try:
            return datetime.strptime(match.group(0), "%B %d, %Y").date()
        except ValueError:
            pass
    return today()


def wanted(title, link):
    return (
        len(title) >= 15
        and link.startswith(SITE)
        and not any(word in title.lower() for word in SKIP_WORDS)
    )


def get(session, url, attempts):
    """Return (status, text). Status 0 means the request itself failed."""
    status = 0
    for attempt in range(1, attempts + 1):
        time.sleep(PAUSE_SECONDS)
        try:
            response = session.get(url, headers=HEADERS, timeout=20)
            status = response.status_code
            if status == 200:
                return status, response.text
        except requests.RequestException as exc:
            status = 0
            print(f"[!] {type(exc).__name__}: {url}")
        print(f"[!] HTTP {status} (attempt {attempt}/{attempts}): {url}")
        if attempt < attempts:
            time.sleep(10 * attempt)
    return status, ""


def parse_current_affairs(page):
    soup = BeautifulSoup(page, "html.parser")
    cutoff = today() - timedelta(days=CA_DAYS)
    rows = []
    for post in soup.select(
        "article, li.category_postlist, div.post-content, "
        "div.entry-header, div.ca-card"
    ):
        anchor = post.find("a", href=True)
        if not anchor:
            continue
        title, link = clean(anchor.get_text(strip=True)), anchor["href"].strip()
        if not wanted(title, link):
            continue
        date_tag = (
            post.find("p", class_=lambda c: c and "date" in c.lower())
            or post.find("time")
            or post.find("span", class_=lambda c: c and "date" in c.lower())
        )
        date = listing_date(date_tag.get_text(strip=True) if date_tag else "")
        if date >= cutoff:
            rows.append({"s": "C", "u": link, "t": title, "d": date.isoformat()})
    return rows


def parse_banking(page):
    """Return (rows, found_list)."""
    soup = BeautifulSoup(page, "html.parser")
    container = soup.find("ul", class_="lcp_catlist")
    if not container:
        return [], False
    cutoff = today() - timedelta(days=BANKING_DAYS)
    rows = []
    for item in container.find_all("li"):
        block = item.find("div", class_="desc")
        anchor = block.find("a", href=True) if block else None
        if not anchor:
            continue
        title, link = clean(anchor.get_text(strip=True)), anchor["href"].strip()
        if not wanted(title, link):
            continue
        date_tag = block.find("p")
        date = listing_date(date_tag.get_text() if date_tag else "")
        if date >= cutoff:
            rows.append({"s": "B", "u": link, "t": title, "d": date.isoformat()})
    return rows, True


def collect_listings(session):
    rows, failed = [], set()
    for url in (SITE, SITE + "latest-posts/"):
        status, page = get(session, url, 3)
        found = parse_current_affairs(page) if status == 200 else []
        print(f"[CA] HTTP {status}, {len(found)} recent item(s): {url}")
        if status != 200:
            failed.add("C")
        rows += found

    # Only page 1: Adda247 returns it for every ?lcp_page0= address. Articles
    # that later drop off it are kept by add_banking_history().
    status, page = get(session, SITE + "banking-current-affairs/", 3)
    found, has_list = parse_banking(page) if status == 200 else ([], False)
    print(f"[Banking] page 1: HTTP {status}, {len(found)} item(s)")
    if not has_list:
        failed.add("B")
    rows += found

    unique = {}
    for row in rows:
        unique.setdefault((row["s"], row["u"]), row)
    rows = sorted(unique.values(), key=lambda r: r["d"], reverse=True)
    for code in ("C", "B"):
        if not any(row["s"] == code for row in rows):
            failed.add(code)
    return rows, sorted(failed)


def add_banking_history(rows, state):
    """Remember listed Banking articles and return the full 90-day list."""
    listed = {row["u"] for row in rows if row["s"] == "B"}
    for row in rows:
        if row["s"] == "B":
            entry = state["articles"].setdefault(row["u"], {})
            entry["banking"] = {"t": row["t"], "d": row["d"]}
    cutoff = (today() - timedelta(days=BANKING_DAYS)).isoformat()
    earlier = [
        {"s": "B", "u": url, "t": entry["banking"]["t"], "d": entry["banking"]["d"]}
        for url, entry in state["articles"].items()
        if url not in listed
        and entry.get("banking", {}).get("d", "") >= cutoff
    ]
    print(f"[Banking] {len(earlier)} earlier article(s) added from this phone.")
    return sorted(rows + earlier, key=lambda r: r["d"], reverse=True)


def parse_description(page, title):
    soup = BeautifulSoup(page, "html.parser")
    tag = (
        soup.find("meta", attrs={"name": "description"})
        or soup.find("meta", attrs={"property": "og:description"})
    )
    text = clean(html.unescape(tag.get("content", ""))) if tag else ""
    if not text:
        for script in soup.find_all("script", type="application/ld+json"):
            try:
                data = json.loads(script.string or script.get_text())
            except ValueError:
                continue
            for entry in data if isinstance(data, list) else [data]:
                if isinstance(entry, dict) and entry.get("description"):
                    text = clean(entry["description"])
                    break
            if text:
                break
    image = soup.find("meta", property="og:image")
    image = image.get("content", "").strip() if image else ""
    text = text[:500]
    if text.casefold() == title.casefold():
        text = ""
    return text, image if image.startswith("https://") else ""


def parse_body(page):
    """Return the article body HTML, or "" if the page has none."""
    soup = BeautifulSoup(page, "html.parser")
    body = soup.select_one("div.entry-content")
    if body is None:
        return ""
    for tag in body(["script", "style", "noscript", "iframe", "form", "svg",
                     "button", "ins", "img"]):
        tag.decompose()
    if len(clean(body.get_text(" "))) < 200:
        return ""
    return body.decode_contents()


def fetch_articles(session, rows, state):
    refused = 0
    for row in rows:
        entry = state["articles"].setdefault(row["u"], {})
        entry["seen"] = today().isoformat()
        if entry.get("b"):
            continue
        if refused >= STOP_AFTER_REFUSALS:
            continue
        status, page = get(session, row["u"], 1)
        refused = refused + 1 if status in (403, 429) else 0
        if refused == STOP_AFTER_REFUSALS:
            print("[!] Repeatedly refused; remaining articles wait for next run.")
        if status == 200:
            text, image = parse_description(page, row["t"])
            if text and text != entry.get("x"):
                entry.update(x=text, delivered=False)
            if image:
                entry["i"] = image
            body = parse_body(page)
            if body:
                entry["b"] = body
            else:
                print(f"[!] No article body found: {row['u']}")
            save_state(state)


def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as handle:
            state = json.load(handle)
    except FileNotFoundError:
        state = {}
    except ValueError:
        print("[!] Saved state is unreadable; starting again.")
        state = {}
    state.setdefault("articles", {})
    state.setdefault("batches", {})
    return state


def save_state(state):
    with open(STATE_FILE + ".tmp", "w", encoding="utf-8") as handle:
        json.dump(state, handle, ensure_ascii=False)
    os.replace(STATE_FILE + ".tmp", STATE_FILE)


def github_headers(token):
    return {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def confirm_batches(state, token):
    """Mark descriptions delivered once the run that carried them succeeded."""
    if not state["batches"]:
        return
    try:
        response = requests.get(
            f"{API}/workflows/{WORKFLOW}/runs?per_page=50",
            headers=github_headers(token), timeout=30,
        )
        response.raise_for_status()
        runs = response.json()["workflow_runs"]
    except Exception as exc:
        print(f"[!] Could not check earlier runs: {exc}")
        return
    for batch_id, batch in list(state["batches"].items()):
        run = next(
            (r for r in runs if batch_id in (r.get("display_title") or "")), None
        )
        if run and run.get("status") != "completed":
            continue
        if run and run.get("conclusion") == "success":
            for url in batch["urls"]:
                if url in state["articles"]:
                    state["articles"][url]["delivered"] = True
        elif not run and time.time() - batch["sent"] < 6 * 3600:
            continue
        del state["batches"][batch_id]
    save_state(state)


def encode(payload):
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return base64.b64encode(gzip.compress(raw.encode("utf-8"), 9)).decode("ascii")


def build_full_payload(rows, failed, state, batch_id):
    """Everything saved for the listed articles, for the Drive data file."""
    items = []
    for row in rows:
        item = dict(row)
        entry = state["articles"].get(row["u"], {})
        item.update({k: entry[k] for k in ("x", "i", "b") if entry.get(k)})
        items.append(item)
    payload = {
        "v": 1,
        "batch_id": batch_id,
        "collected_at": datetime.now(IST).isoformat(timespec="seconds"),
        "failed": failed,
        "items": items,
    }
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return gzip.compress(raw.encode("utf-8"), 9)


def upload_to_drive(data):
    """Return "" on success, otherwise a short reason."""
    url = os.environ.get("ADDA_BRIDGE_URL", "").strip()
    secret = os.environ.get("ADDA_PHONE_SECRET", "").strip()
    if not url or not secret:
        return "ADDA_BRIDGE_URL or ADDA_PHONE_SECRET is not set"
    encoded = base64.b64encode(data).decode("ascii")
    if len(encoded) > MAX_DRIVE_PAYLOAD:
        return "data file is too large for the bridge"
    error = ""
    for attempt in range(1, 4):
        try:
            result = requests.post(
                url,
                json={"secret": secret, "action": "put_data", "base64": encoded},
                timeout=(60, 300),
            ).json()
            if result.get("ok") and result.get("size") == len(data):
                return ""
            error = f"bridge said: {result.get('error', 'unexpected reply')}"
            if result.get("status") in (400, 401, 413):
                break
        except (requests.RequestException, ValueError) as exc:
            # The message could contain the bridge URL, so report the type only.
            error = type(exc).__name__
        print(f"[!] Drive upload attempt {attempt}/3 failed: {error}")
        if attempt < 3:
            time.sleep(10 * attempt)
    return error


def build_payload(rows, failed, state, notice=""):
    items, carried = [], []
    for row in rows:
        item = dict(row)
        entry = state["articles"].get(row["u"], {})
        if entry.get("x") and not entry.get("delivered"):
            item["x"], item["i"] = entry["x"], entry.get("i", "")
            carried.append(item)
        items.append(item)
    payload = {
        "v": 1,
        "collected_at": datetime.now(IST).isoformat(timespec="seconds"),
        "failed": failed,
        "items": items,
    }
    if notice:
        payload["notice"] = notice
    data = encode(payload)
    deferred = 0
    # Too large: hold back the oldest descriptions for the next run.
    while len(data) > MAX_PAYLOAD and carried:
        for item in carried[-10:]:
            item.pop("x", None)
            item.pop("i", None)
            deferred += 1
        del carried[-10:]
        data = encode(payload)
    if len(data) > MAX_PAYLOAD:
        raise RuntimeError("Article list alone exceeds GitHub's input limit.")
    return data, sorted({item["u"] for item in carried}), deferred


def notify(message):
    if shutil.which("termux-notification"):
        subprocess.run(
            ["termux-notification", "-t", "NEWS CA collector", "-c", message],
            check=False, timeout=30,
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--resend", action="store_true")
    args = parser.parse_args()

    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token and not args.dry_run:
        raise RuntimeError("GITHUB_TOKEN is missing.")

    os.makedirs(STATE_DIR, exist_ok=True)
    lock = open(os.path.join(STATE_DIR, "collector.lock"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("Another collection is still running; nothing done.")
        return 0

    state = load_state()
    if args.resend:
        for entry in state["articles"].values():
            entry["delivered"] = False
    elif not args.dry_run:
        confirm_batches(state, token)

    session = requests.Session()
    rows, failed = collect_listings(session)
    rows = add_banking_history(rows, state)
    fetch_articles(session, rows, state)

    old = (today() - timedelta(days=BANKING_DAYS + 10)).isoformat()
    state["articles"] = {
        url: entry for url, entry in state["articles"].items()
        if entry.get("seen", "") >= old
    }
    save_state(state)

    def without(key):
        return sum(1 for r in rows if not state["articles"].get(r["u"], {}).get(key))

    missing, no_body = without("x"), without("b")
    names = {"C": "current affairs", "B": "banking"}
    summary = (
        f"CA {sum(r['s'] == 'C' for r in rows)}, "
        f"banking {sum(r['s'] == 'B' for r in rows)}, "
        f"without full text {no_body}, without description {missing}, "
        f"failed listings: {', '.join(names[c] for c in failed) or 'none'}"
    )
    print(f"SUMMARY: {summary}")

    batch_id = "adda-" + uuid.uuid4().hex[:12]
    full = build_full_payload(rows, failed, state, batch_id)
    with open(DATA_COPY, "wb") as handle:
        handle.write(full)
    print(f"Data file: {len(full) // 1024} KB, saved at {DATA_COPY}")

    if args.dry_run:
        print("DRY RUN: nothing uploaded, GitHub workflow not started.")
        return 0

    error = upload_to_drive(full)
    if not error:
        data = "drive"
        print("Data file uploaded to Drive.")
    else:
        print(f"[!] Full text NOT sent: {error}. Sending descriptions only.")
        data, urls, deferred = build_payload(
            rows, failed, state, "Full text could not be sent from the phone."
        )
        print(f"Payload: {len(data)} of {MAX_PAYLOAD} characters; "
              f"{len(urls)} description(s) included, {deferred} deferred.")
        state["batches"][batch_id] = {"urls": urls, "sent": time.time()}
        save_state(state)
    response = requests.post(
        f"{API}/workflows/{WORKFLOW}/dispatches",
        headers=github_headers(token),
        json={"ref": BRANCH, "inputs": {
            "confirm_drive_upload": "yes",
            "adda_data": data,
            "batch_id": batch_id,
        }},
        timeout=60,
    )
    if response.status_code not in (200, 204):
        state["batches"].pop(batch_id, None)
        save_state(state)
        raise RuntimeError(
            f"GitHub dispatch failed. HTTP {response.status_code}: {response.text}"
        )
    print(f"SUCCESS: workflow dispatch accepted ({batch_id}).")
    if error:
        notify(f"Full text not sent: {error}")
    elif failed or missing:
        notify(summary)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"ERROR: {error}")
        notify(f"Failed: {error}")
        sys.exit(1)
