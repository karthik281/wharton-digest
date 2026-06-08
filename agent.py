#!/usr/bin/env python3
"""Wharton Email Digest Agent — production version."""

import base64
import json
import logging
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from functools import wraps
from logging.handlers import RotatingFileHandler

import anthropic
import requests
from dotenv import load_dotenv
from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

load_dotenv()

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
TOKEN_PATH = os.path.join(SCRIPT_DIR, "token.json")
CREDENTIALS_PATH = os.path.join(SCRIPT_DIR, "credentials.json")
LOG_DIR = os.path.join(SCRIPT_DIR, "logs")
LOG_PATH = os.path.join(LOG_DIR, "agent.log")
STATE_PATH = os.path.join(LOG_DIR, "last_digest_emails.json")

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
REQUIRED_ENV_VARS = ["ANTHROPIC_API_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"]


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
def _setup_logging() -> logging.Logger:
    os.makedirs(LOG_DIR, exist_ok=True)
    fmt = logging.Formatter(
        "%(asctime)s %(levelname)-8s %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
    )
    log = logging.getLogger("wharton_digest")
    log.setLevel(logging.INFO)

    # delay=True avoids holding the file open when imported by the listener process
    fh = RotatingFileHandler(LOG_PATH, maxBytes=1_000_000, backupCount=5, delay=True)
    fh.setFormatter(fmt)

    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)

    log.addHandler(fh)
    log.addHandler(sh)
    return log


logger = _setup_logging()


# ---------------------------------------------------------------------------
# Retry
# ---------------------------------------------------------------------------
def with_retry(max_attempts: int = 3, delay: float = 2.0):
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            for attempt in range(1, max_attempts + 1):
                try:
                    return func(*args, **kwargs)
                except Exception as exc:
                    if attempt == max_attempts:
                        raise
                    wait = delay * (2 ** (attempt - 1))
                    logger.warning(
                        "%s attempt %d/%d failed: %s. Retrying in %.0fs…",
                        func.__name__, attempt, max_attempts, exc, wait,
                    )
                    time.sleep(wait)
        return wrapper
    return decorator


# ---------------------------------------------------------------------------
# Config validation
# ---------------------------------------------------------------------------
def validate_config() -> None:
    missing = [v for v in REQUIRED_ENV_VARS if not os.getenv(v)]
    if missing:
        raise EnvironmentError(
            f"Missing required environment variables: {', '.join(missing)}"
        )
    if not os.path.exists(CREDENTIALS_PATH):
        raise FileNotFoundError(
            f"credentials.json not found at {CREDENTIALS_PATH}. "
            "Follow SETUP.md to download it from Google Cloud Console."
        )


# ---------------------------------------------------------------------------
# Gmail
# ---------------------------------------------------------------------------
def get_gmail_service():
    creds = None
    if os.path.exists(TOKEN_PATH):
        creds = Credentials.from_authorized_user_file(TOKEN_PATH, SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except RefreshError:
                logger.warning("Token refresh failed — re-authenticating via browser")
                creds = None
        if not creds:
            flow = InstalledAppFlow.from_client_secrets_file(CREDENTIALS_PATH, SCOPES)
            creds = flow.run_local_server(port=0)
        with open(TOKEN_PATH, "w") as fh:
            fh.write(creds.to_json())

    return build("gmail", "v1", credentials=creds)


def extract_body(payload: dict) -> str:
    """Recursively extract plain-text body from a (possibly multipart) MIME payload."""
    mime = payload.get("mimeType", "")

    if mime == "text/plain":
        data = payload.get("body", {}).get("data", "")
        if data:
            return base64.urlsafe_b64decode(data).decode("utf-8", errors="ignore")

    for part in payload.get("parts", []):
        result = extract_body(part)
        if result:
            return result

    data = payload.get("body", {}).get("data", "")
    return base64.urlsafe_b64decode(data).decode("utf-8", errors="ignore") if data else ""


@with_retry(max_attempts=3)
def fetch_recent_emails(service, hours: int = 24, extra_query: str = "") -> list[dict]:
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    after_date = cutoff.strftime("%Y/%m/%d")
    email_filter = os.getenv("EMAIL_FILTER", "")
    query = f"after:{after_date} {email_filter} {extra_query}".strip()

    logger.debug("Gmail query: %s", query)

    try:
        result = service.users().messages().list(
            userId="me", q=query, maxResults=50
        ).execute()
    except HttpError as exc:
        logger.error("Gmail list failed: %s", exc)
        raise

    emails = []
    for msg in result.get("messages", []):
        try:
            full = service.users().messages().get(
                userId="me", id=msg["id"], format="full"
            ).execute()
            headers = {
                h["name"]: h["value"]
                for h in full["payload"].get("headers", [])
            }
            body = extract_body(full["payload"])
            emails.append(
                {
                    "id": msg["id"],
                    "subject": headers.get("Subject", "No Subject"),
                    "from": headers.get("From", "Unknown"),
                    "date": headers.get("Date", ""),
                    "body": body[:1500],
                }
            )
        except HttpError as exc:
            logger.warning("Skipping message %s: %s", msg["id"], exc)

    return emails


@with_retry(max_attempts=3)
def fetch_full_email_by_id(service, message_id: str) -> dict:
    """Fetch the full (untruncated) body of a single email by Gmail message ID."""
    full = service.users().messages().get(
        userId="me", id=message_id, format="full"
    ).execute()
    headers = {
        h["name"]: h["value"]
        for h in full["payload"].get("headers", [])
    }
    body = extract_body(full["payload"])
    return {
        "subject": headers.get("Subject", "No Subject"),
        "from": headers.get("From", "Unknown"),
        "date": headers.get("Date", ""),
        "body": body,
    }


# ---------------------------------------------------------------------------
# Email state  — persists last digest/search result for `email N` lookups
# ---------------------------------------------------------------------------
def save_email_state(emails: list[dict]) -> None:
    os.makedirs(LOG_DIR, exist_ok=True)
    with open(STATE_PATH, "w", encoding="utf-8") as fh:
        json.dump(emails, fh)


def load_email_state() -> list[dict]:
    if not os.path.exists(STATE_PATH):
        return []
    with open(STATE_PATH, encoding="utf-8") as fh:
        return json.load(fh)


# ---------------------------------------------------------------------------
# Summarisation
# ---------------------------------------------------------------------------
@with_retry(max_attempts=3)
def summarize_emails(emails: list[dict]) -> str:
    if not emails:
        return "No emails found in this period."

    blocks = []
    for i, e in enumerate(emails, 1):
        blocks.append(
            f"[{i}] From: {e['from']}\n"
            f"Subject: {e['subject']}\n"
            f"Date: {e['date']}\n"
            f"Body: {e['body'][:800]}"
        )

    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    response = client.messages.create(
        model="claude-haiku-4-5-20251001",
        max_tokens=1024,
        system=[
            {
                "type": "text",
                "text": (
                    "You summarize emails for a student. "
                    "Format output as Telegram HTML using only these tags: <b> for bold, <i> for italic. "
                    "Structure: one section per category (Deadlines & Action Items, Upcoming Events, Announcements) "
                    "using a bold emoji header like <b>🚨 Deadlines & Action Items</b>. "
                    "Skip empty sections entirely. "
                    "Each bullet: • [<i>Sender</i>] plain summary. Bold only dates and deadlines. "
                    "If a section has more than one bullet, separate each bullet with a blank line. "
                    "No markdown, no #, no *, no extra headers. Be concise — phone-friendly."
                ),
                "cache_control": {"type": "ephemeral"},
            }
        ],
        messages=[
            {
                "role": "user",
                "content": (
                    f"Summarize these {len(emails)} emails:\n\n"
                    + "\n\n---\n\n".join(blocks)
                ),
            }
        ],
    )
    return response.content[0].text


# ---------------------------------------------------------------------------
# Telegram
# ---------------------------------------------------------------------------
@with_retry(max_attempts=3)
def send_telegram(text: str) -> None:
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    chat_id = os.environ["TELEGRAM_CHAT_ID"]

    if len(text) > 4096:
        text = text[:4093] + "..."

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    resp = requests.post(
        url,
        json={"chat_id": chat_id, "text": text, "parse_mode": "HTML"},
        timeout=10,
    )
    resp.raise_for_status()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _hours_label(hours: int) -> str:
    if hours % 168 == 0:
        n = hours // 168
        return f"last {n} week{'s' if n != 1 else ''}"
    if hours % 24 == 0:
        n = hours // 24
        return f"last {n} day{'s' if n != 1 else ''}"
    return f"last {hours}h"


def _esc(text: str) -> str:
    """Escape characters that would break Telegram HTML parse mode."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _email_index(emails: list[dict]) -> str:
    lines = [
        f"  {i}. {_esc(e['from'].split('<')[0].strip())} — {_esc(e['subject'])}"
        for i, e in enumerate(emails, 1)
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Public API  — called by listener and scheduled task
# ---------------------------------------------------------------------------
def run_digest(hours: int = 24) -> str:
    logger.info("Starting email digest (%s)", _hours_label(hours))
    validate_config()
    service = get_gmail_service()
    emails = fetch_recent_emails(service, hours=hours)
    save_email_state(emails)
    logger.info("Found %d email(s)", len(emails))

    date_str = datetime.now().strftime("%b %d, %Y")
    header = f"📧 <b>Email Digest — {date_str}</b> ({_hours_label(hours)})\n\n"

    if not emails:
        return header + "No emails found in this period."

    summary = summarize_emails(emails)
    return (
        header + summary
        + f"\n\n<b>{len(emails)} email(s) indexed:</b>\n"
        + _email_index(emails)
        + "\n\nSend <code>email N</code> to get the full content of any email."
    )


def run_search(query: str, hours: int = 168) -> str:
    logger.info("Searching emails: '%s' (%s)", query, _hours_label(hours))
    validate_config()
    service = get_gmail_service()
    emails = fetch_recent_emails(service, hours=hours, extra_query=query)

    if not emails:
        return f"🔍 No emails found matching <b>{query}</b> in the {_hours_label(hours)}."

    save_email_state(emails)
    logger.info("Found %d matching email(s)", len(emails))
    summary = summarize_emails(emails)
    return (
        f"🔍 <b>Search: {query}</b> ({_hours_label(hours)})\n\n"
        + summary
        + f"\n\n<b>{len(emails)} email(s) found:</b>\n"
        + _email_index(emails)
        + "\n\nSend <code>email N</code> for full content."
    )


def run_email(index: int) -> str:
    emails = load_email_state()
    if not emails:
        return "❌ No emails in memory. Run a digest or search first."
    if index < 1 or index > len(emails):
        return f"❌ Index {index} out of range — last result had {len(emails)} email(s)."

    e = emails[index - 1]
    logger.info("Fetching full content of email #%d (id=%s)", index, e.get("id", "?"))
    validate_config()
    service = get_gmail_service()

    try:
        full = fetch_full_email_by_id(service, e["id"])
        body = full["body"]
        if len(body) > 3500:
            body = body[:3500] + "\n\n[message truncated]"
        return (
            f"📨 <b>Email #{index}</b>\n"
            f"<b>From:</b> {_esc(full['from'])}\n"
            f"<b>Subject:</b> {_esc(full['subject'])}\n"
            f"<b>Date:</b> {_esc(full['date'])}\n\n"
            f"{_esc(body)}"
        )
    except Exception as exc:
        logger.error("Failed to fetch email #%d: %s", index, exc, exc_info=True)
        return f"❌ Could not fetch email #{index}: {exc}"


# ---------------------------------------------------------------------------
# Scheduled task entry point
# ---------------------------------------------------------------------------
def main() -> None:
    try:
        validate_config()
    except (EnvironmentError, FileNotFoundError) as exc:
        logger.critical("Config error: %s", exc)
        sys.exit(1)

    try:
        msg = run_digest()
        send_telegram(msg)
        logger.info("Telegram message sent. Done.")
    except Exception as exc:
        logger.error("Agent failed: %s", exc, exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
