#!/usr/bin/env python3
"""Lead generation CLI tool with restart-safe crawling and optional Google Sheets sync."""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import deque
from dataclasses import asdict, dataclass
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from typing import Deque, Dict, Iterable, List, Optional, Set, Tuple
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen

EMAIL_REGEX = re.compile(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", re.IGNORECASE)
SOCIAL_PATTERNS = {
    "youtube": ("youtube.com", "youtu.be"),
    "linkedin": ("linkedin.com",),
    "facebook": ("facebook.com",),
    "instagram": ("instagram.com",),
    "twitter": ("twitter.com", "x.com"),
    "tiktok": ("tiktok.com",),
}
COMMON_SKIP_EXTENSIONS = (
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".svg",
    ".webp",
    ".ico",
    ".pdf",
    ".zip",
    ".mp4",
    ".avi",
)
STATE_VERSION = 1
SHEET_HEADERS = [
    "first_name",
    "channel_name",
    "email",
    "youtube_or_social_links",
    "source_website",
    "niche",
    "location",
    "country",
    "city",
]


@dataclass
class Lead:
    first_name: str
    channel_name: str
    email: str
    youtube_or_social_links: str
    source_website: str
    niche: str
    location: str
    country: str
    city: str


class LinkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: Set[str] = set()
        self.title: str = ""
        self._in_title = False
        self.meta: Dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if tag.lower() == "a" and "href" in attr_map:
            self.links.add(attr_map["href"].strip())
        if tag.lower() == "title":
            self._in_title = True
        if tag.lower() == "meta":
            key = (attr_map.get("property") or attr_map.get("name") or "").lower().strip()
            content = attr_map.get("content", "").strip()
            if key and content:
                self.meta[key] = content

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title and data.strip():
            self.title += data.strip() + " "


def normalize_website(url: str) -> str:
    url = url.strip()
    if not url:
        return ""
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    return url.rstrip("/")


def fetch_html(url: str, timeout: int) -> str:
    request = Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (X11; Linux x86_64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            )
        },
    )
    with urlopen(request, timeout=timeout) as response:  # nosec B310
        content_type = response.headers.get("Content-Type", "")
        if "text/html" not in content_type:
            return ""
        raw = response.read()
    return raw.decode("utf-8", errors="ignore")


def extract_emails(text: str) -> List[str]:
    emails = {e.lower() for e in EMAIL_REGEX.findall(unescape(text or ""))}
    cleaned = set()
    for email in emails:
        if any(email.endswith(ext) for ext in COMMON_SKIP_EXTENSIONS):
            continue
        if email.startswith("example@") or email.endswith("@example.com"):
            continue
        cleaned.add(email)
    return sorted(cleaned)


def extract_social_links(links: Iterable[str]) -> Dict[str, Set[str]]:
    out: Dict[str, Set[str]] = {name: set() for name in SOCIAL_PATTERNS}
    for link in links:
        parsed = urlparse(link)
        netloc = parsed.netloc.lower()
        for social_name, hosts in SOCIAL_PATTERNS.items():
            if any(host in netloc for host in hosts):
                out[social_name].add(link)
    return out


def guess_first_name(email: str) -> str:
    local_part = email.split("@", 1)[0]
    token = re.split(r"[._\-0-9]+", local_part)[0].strip()
    if not token:
        return "Unknown"
    return token.capitalize()


def guess_channel_name(title: str, meta: Dict[str, str], fallback_host: str) -> str:
    for key in ("og:site_name", "twitter:title", "application-name"):
        if meta.get(key):
            return meta[key].strip()
    cleaned_title = re.sub(r"\s+", " ", (title or "").strip())
    if cleaned_title:
        for sep in ("|", "-", "•"):
            if sep in cleaned_title:
                return cleaned_title.split(sep)[0].strip()
        return cleaned_title
    return fallback_host


def new_state() -> Dict[str, object]:
    return {
        "version": STATE_VERSION,
        "processed_websites": [],
        "website_progress": {},
        "leads_by_email": {},
    }


def load_state(path: Path) -> Dict[str, object]:
    if not path.exists():
        return new_state()
    try:
        with path.open("r", encoding="utf-8") as f:
            payload = json.load(f)
    except (json.JSONDecodeError, OSError):
        return new_state()
    if not isinstance(payload, dict):
        return new_state()

    state = new_state()
    raw_processed = payload.get("processed_websites", [])
    processed = [item for item in raw_processed if isinstance(item, str)] if isinstance(raw_processed, list) else []
    state["processed_websites"] = sorted(set(processed))
    state["website_progress"] = payload.get("website_progress", {}) if isinstance(payload.get("website_progress"), dict) else {}
    state["leads_by_email"] = payload.get("leads_by_email", {}) if isinstance(payload.get("leads_by_email"), dict) else {}
    return state


def save_state(path: Path, state: Dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)


def get_website_progress(state: Dict[str, object], website: str) -> Dict[str, List[str]]:
    progress = state.setdefault("website_progress", {})
    if website not in progress:
        progress[website] = {"queue": [website], "visited": []}
    entry = progress[website]
    queue = entry.get("queue", [website])
    visited = entry.get("visited", [])
    return {
        "queue": [q for q in queue if isinstance(q, str)],
        "visited": [v for v in visited if isinstance(v, str)],
    }


def mark_website_progress(state: Dict[str, object], website: str, queue: Deque[str], visited: Set[str]) -> None:
    progress = state.setdefault("website_progress", {})
    progress[website] = {
        "queue": list(queue),
        "visited": sorted(visited),
    }


def mark_website_done(state: Dict[str, object], website: str) -> None:
    processed = set(state.setdefault("processed_websites", []))
    processed.add(website)
    state["processed_websites"] = sorted(processed)


def remember_lead(state: Dict[str, object], lead: Lead) -> None:
    leads = state.setdefault("leads_by_email", {})
    leads[lead.email] = asdict(lead)


def collect_site_leads(
    website: str,
    niche: str,
    location: str,
    country: str,
    city: str,
    max_pages: int,
    timeout: int,
    state: Dict[str, object],
    state_path: Path,
) -> List[Lead]:
    root_url = normalize_website(website)
    if not root_url:
        return []

    processed_websites = set(state.get("processed_websites", []))
    if root_url in processed_websites:
        return []

    parsed_root = urlparse(root_url)
    root_host = parsed_root.netloc
    progress = get_website_progress(state, root_url)
    queue: Deque[str] = deque(progress["queue"] or [root_url])
    visited: Set[str] = set(progress["visited"])

    leads: Dict[str, Lead] = {}
    known_emails = set(state.get("leads_by_email", {}).keys())

    while queue and len(visited) < max_pages:
        url = queue.popleft()
        if url in visited:
            continue
        visited.add(url)

        try:
            html = fetch_html(url, timeout=timeout)
        except Exception:
            mark_website_progress(state, root_url, queue, visited)
            save_state(state_path, state)
            continue
        if not html:
            mark_website_progress(state, root_url, queue, visited)
            save_state(state_path, state)
            continue

        parser = LinkParser()
        parser.feed(html)

        emails = extract_emails(html)
        social_map = extract_social_links(parser.links)
        social_links = sorted({item for values in social_map.values() for item in values})
        channel_name = guess_channel_name(parser.title, parser.meta, root_host)

        for email in emails:
            if email in known_emails or email in leads:
                continue
            lead = Lead(
                first_name=guess_first_name(email),
                channel_name=channel_name,
                email=email,
                youtube_or_social_links=", ".join(social_links),
                source_website=root_url,
                niche=niche,
                location=location,
                country=country,
                city=city,
            )
            leads[email] = lead
            remember_lead(state, lead)

        for href in parser.links:
            absolute = urljoin(url, href)
            parsed = urlparse(absolute)
            if parsed.scheme not in {"http", "https"}:
                continue
            if parsed.netloc != root_host:
                continue
            normalized = parsed._replace(fragment="", query="").geturl().rstrip("/")
            if normalized.endswith(COMMON_SKIP_EXTENSIONS):
                continue
            if normalized not in visited:
                queue.append(normalized)

        mark_website_progress(state, root_url, queue, visited)
        save_state(state_path, state)

    # Mark as done only when crawl queue is exhausted.
    # If max_pages was reached but queue still has items, keep progress for next run.
    if not queue:
        mark_website_done(state, root_url)
        mark_website_progress(state, root_url, deque(), visited)
        save_state(state_path, state)
    else:
        mark_website_progress(state, root_url, queue, visited)
        save_state(state_path, state)

    return sorted(leads.values(), key=lambda lead: lead.email)


def save_csv(leads: List[Lead], out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=SHEET_HEADERS)
        writer.writeheader()
        for lead in leads:
            writer.writerow(asdict(lead))


def save_json(leads: List[Lead], out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as f:
        json.dump([asdict(lead) for lead in leads], f, ensure_ascii=False, indent=2)


def upload_to_google_sheets(
    leads: List[Lead],
    credentials_path: Path,
    sheet_id: str,
    worksheet_name: str,
) -> int:
    try:
        import gspread  # type: ignore
    except ImportError as exc:
        raise RuntimeError("Google Sheets upload needs `gspread`. Install with: pip install gspread") from exc

    gc = gspread.service_account(filename=str(credentials_path))
    spreadsheet = gc.open_by_key(sheet_id)

    try:
        worksheet = spreadsheet.worksheet(worksheet_name)
    except gspread.WorksheetNotFound:
        worksheet = spreadsheet.add_worksheet(title=worksheet_name, rows=1000, cols=len(SHEET_HEADERS))

    values = worksheet.get_all_values()
    if not values:
        worksheet.append_row(SHEET_HEADERS)
        existing_emails: Set[str] = set()
    else:
        headers = values[0]
        if headers != SHEET_HEADERS:
            worksheet.clear()
            worksheet.append_row(SHEET_HEADERS)
            existing_emails = set()
        else:
            email_idx = SHEET_HEADERS.index("email")
            existing_emails = {row[email_idx].strip().lower() for row in values[1:] if len(row) > email_idx and row[email_idx].strip()}

    rows_to_add = []
    for lead in leads:
        if lead.email.lower() in existing_emails:
            continue
        rows_to_add.append([getattr(lead, key) for key in SHEET_HEADERS])
        existing_emails.add(lead.email.lower())

    if rows_to_add:
        worksheet.append_rows(rows_to_add, value_input_option="RAW")
    return len(rows_to_add)


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate leads from websites (email required).")
    parser.add_argument("--websites", required=True, help="Comma-separated websites to scan, e.g. example.com,another.org")
    parser.add_argument("--niche", default="", help="Target niche")
    parser.add_argument("--location", default="", help="Target location")
    parser.add_argument("--country", default="", help="Target country")
    parser.add_argument("--city", default="", help="Target city")
    parser.add_argument("--max-pages", type=int, default=8, help="Max pages to crawl per website")
    parser.add_argument("--timeout", type=int, default=10, help="HTTP timeout in seconds")
    parser.add_argument("--output", default="leads.csv", help="Output file path")
    parser.add_argument("--format", choices=("csv", "json"), default="csv", help="Output format")
    parser.add_argument("--state-file", default="lead_gen_state.json", help="Persistent restart-safe state file (do not delete to resume)")
    parser.add_argument("--google-credentials", default="", help="Service account JSON path for Google Sheets upload")
    parser.add_argument("--google-sheet-id", default="", help="Google Sheets document ID")
    parser.add_argument("--google-worksheet", default="Leads", help="Worksheet name to write leads")
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    websites = [normalize_website(item) for item in args.websites.split(",") if item.strip()]
    websites = [w for w in websites if w]
    if not websites:
        print("No valid websites provided.", file=sys.stderr)
        return 1

    state_path = Path(args.state_file)
    state = load_state(state_path)

    all_leads: List[Lead] = []
    for website in websites:
        all_leads.extend(
            collect_site_leads(
                website=website,
                niche=args.niche,
                location=args.location,
                country=args.country,
                city=args.city,
                max_pages=args.max_pages,
                timeout=args.timeout,
                state=state,
                state_path=state_path,
            )
        )

    leads_map = state.get("leads_by_email", {})
    deduped = [Lead(**data) for _, data in sorted(leads_map.items(), key=lambda item: item[0])]

    output_path = Path(args.output)
    if args.format == "json":
        save_json(deduped, output_path)
    else:
        save_csv(deduped, output_path)

    print(f"Saved {len(deduped)} total unique leads to {output_path}")

    if args.google_credentials and args.google_sheet_id:
        uploaded_count = upload_to_google_sheets(
            deduped,
            credentials_path=Path(args.google_credentials),
            sheet_id=args.google_sheet_id,
            worksheet_name=args.google_worksheet,
        )
        print(f"Uploaded {uploaded_count} new rows to Google Sheets ({args.google_worksheet}).")
    elif args.google_credentials or args.google_sheet_id:
        print("Google Sheets upload skipped: provide both --google-credentials and --google-sheet-id.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
