#!/usr/bin/env python3
"""Telegram command listener — natural language + shortcut commands."""

import json
import logging
import os
import re
import sys
import time
from logging.handlers import RotatingFileHandler

import anthropic
import requests
from dotenv import load_dotenv

load_dotenv()

# ---------------------------------------------------------------------------
# Paths & config
# ---------------------------------------------------------------------------
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(SCRIPT_DIR, "logs")
LOG_PATH = os.path.join(LOG_DIR, "listener.log")

POLL_TIMEOUT = 30
REQUIRED_ENV_VARS = ["TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "ANTHROPIC_API_KEY"]

HELP_TEXT = (
    "<b>Wharton Digest — Commands</b>\n\n"
    "<b>digest</b> [time] — summarize recent emails\n"
    "  <code>digest</code>  ·  <code>digest 3d</code>  ·  <code>digest 1w</code>  ·  <code>digest 2w</code>\n\n"
    "<b>email N</b> — full content of email #N from the last digest or search\n"
    "  <code>email 2</code>\n\n"
    "<b>search</b> [query] — search emails by keyword (default: last 7 days)\n"
    "  <code>search recruiting</code>  ·  <code>search deadline</code>\n\n"
    "<b>status</b> — confirm the listener is running\n"
    "<b>help</b>  or  <b>?</b> — show this message\n\n"
    "💬 <b>Or just type naturally:</b>\n"
    "  <i>\"summary of the last 3 days\"</i>\n"
    "  <i>\"find emails about the career fair\"</i>\n"
    "  <i>\"show me email 2\"</i>\n"
    "  <i>\"what emails did I get this week?\"</i>"
)

# System prompt for Claude NL intent parsing
NL_SYSTEM = (
    "You parse messages for an email digest Telegram bot. Return ONLY valid JSON, no other text.\n\n"
    "Actions:\n"
    "  digest  → {\"action\":\"digest\",\"params\":{\"hours\":<int>}}   summarize emails, default 24h\n"
    "  email   → {\"action\":\"email\",\"params\":{\"index\":<int>}}    full content of email #N\n"
    "  search  → {\"action\":\"search\",\"params\":{\"query\":\"<str>\",\"hours\":<int>}}  search, default hours=168\n"
    "  status  → {\"action\":\"status\",\"params\":{}}\n"
    "  help    → {\"action\":\"help\",\"params\":{}}\n"
    "  unknown → {\"action\":\"unknown\",\"params\":{\"message\":\"<ask for clarification>\"}}\n\n"
    "Time conversions: '3 days'→72, '1 week'→168, '2 weeks'→336, '1 month'→720.\n\n"
    "Examples:\n"
    "  'summary of emails in last 3 days'   → {\"action\":\"digest\",\"params\":{\"hours\":72}}\n"
    "  'show me email 3'                    → {\"action\":\"email\",\"params\":{\"index\":3}}\n"
    "  'find emails about recruiting'       → {\"action\":\"search\",\"params\":{\"query\":\"recruiting\",\"hours\":168}}\n"
    "  'what can you do'                    → {\"action\":\"help\",\"params\":{}}\n"
    "  'are you running?'                   → {\"action\":\"status\",\"params\":{}}"
)


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
def _setup_logging() -> logging.Logger:
    os.makedirs(LOG_DIR, exist_ok=True)
    fmt = logging.Formatter(
        "%(asctime)s %(levelname)-8s %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
    )
    log = logging.getLogger("wharton_listener")
    log.setLevel(logging.INFO)

    fh = RotatingFileHandler(LOG_PATH, maxBytes=1_000_000, backupCount=5)
    fh.setFormatter(fmt)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)

    log.addHandler(fh)
    log.addHandler(sh)
    return log


logger = _setup_logging()


# ---------------------------------------------------------------------------
# Telegram helpers
# ---------------------------------------------------------------------------
def _bot_url(method: str) -> str:
    return f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/{method}"


def send_message(text: str, parse_mode: str = "HTML") -> None:
    resp = requests.post(
        _bot_url("sendMessage"),
        json={
            "chat_id": os.environ["TELEGRAM_CHAT_ID"],
            "text": text,
            "parse_mode": parse_mode,
        },
        timeout=10,
    )
    resp.raise_for_status()


def get_updates(offset: int) -> list[dict]:
    resp = requests.post(
        _bot_url("getUpdates"),
        json={
            "offset": offset,
            "timeout": POLL_TIMEOUT,
            "allowed_updates": ["message"],
        },
        timeout=POLL_TIMEOUT + 5,
    )
    resp.raise_for_status()
    return resp.json().get("result", [])


# ---------------------------------------------------------------------------
# Intent parsing
# ---------------------------------------------------------------------------
def parse_shortcut(text: str) -> dict | None:
    """Fast path: match known command patterns without calling Claude."""
    clean = text.strip().lstrip("/").lower()

    if clean in ("help", "?"):
        return {"action": "help", "params": {}}

    if clean == "status":
        return {"action": "status", "params": {}}

    # digest [N[h|d|w]]  — unit optional, defaults to days
    m = re.fullmatch(r"digest(?:\s+(\d+)([hdw])?)?", clean)
    if m:
        hours = 24
        if m.group(1):
            n = int(m.group(1))
            unit = m.group(2) or "d"
            hours = n * {"h": 1, "d": 24, "w": 168}[unit]
        return {"action": "digest", "params": {"hours": hours}}

    # email N  or  email #N
    m = re.fullmatch(r"email\s+#?(\d+)", clean)
    if m:
        return {"action": "email", "params": {"index": int(m.group(1))}}

    # search <query>
    m = re.match(r"search\s+(.+)", clean)
    if m:
        return {"action": "search", "params": {"query": m.group(1).strip(), "hours": 168}}

    return None


def parse_intent(text: str) -> dict:
    """Try shortcut first; fall back to Claude for natural language."""
    shortcut = parse_shortcut(text)
    if shortcut:
        return shortcut

    try:
        client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
        resp = client.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=150,
            system=NL_SYSTEM,
            messages=[{"role": "user", "content": text}],
        )
        return json.loads(resp.content[0].text)
    except Exception as exc:
        logger.warning("NL parsing failed: %s", exc)
        return {
            "action": "unknown",
            "params": {"message": "I didn't understand that. Send <code>help</code> for available commands."},
        }


# ---------------------------------------------------------------------------
# Command handlers
# ---------------------------------------------------------------------------
def handle_message(text: str) -> None:
    intent = parse_intent(text)
    action = intent.get("action", "unknown")
    params = intent.get("params", {})

    logger.info("Intent: %s %s", action, params)

    if action == "help":
        send_message(HELP_TEXT)

    elif action == "status":
        send_message("✅ Listener is running. Send <code>help</code> for available commands.")

    elif action == "digest":
        hours = max(1, int(params.get("hours", 24)))
        send_message("⏳ Fetching emails…")
        try:
            import agent
            send_message(agent.run_digest(hours))
        except SystemExit as exc:
            if exc.code != 0:
                logger.error("run_digest exited with code %s", exc.code)
                send_message("❌ Digest failed. Check <code>logs/agent.log</code>.")
        except Exception as exc:
            logger.error("Digest error: %s", exc, exc_info=True)
            send_message(f"❌ Digest failed: {exc}")

    elif action == "email":
        index = int(params.get("index", 0))
        if index < 1:
            send_message("❌ Please provide a valid email number, e.g. <code>email 2</code>.")
            return
        send_message(f"⏳ Fetching email #{index}…")
        try:
            import agent
            send_message(agent.run_email(index))
        except Exception as exc:
            logger.error("Email fetch error: %s", exc, exc_info=True)
            send_message(f"❌ Could not fetch email #{index}: {exc}")

    elif action == "search":
        query = params.get("query", "").strip()
        hours = max(1, int(params.get("hours", 168)))
        if not query:
            send_message("❌ Please provide a search term, e.g. <code>search recruiting</code>.")
            return
        send_message(f"⏳ Searching for \"{query}\"…")
        try:
            import agent
            send_message(agent.run_search(query, hours))
        except Exception as exc:
            logger.error("Search error: %s", exc, exc_info=True)
            send_message(f"❌ Search failed: {exc}")

    else:
        msg = params.get("message", "I didn't understand that.")
        send_message(f"🤔 {msg}")


# ---------------------------------------------------------------------------
# Auth & config
# ---------------------------------------------------------------------------
def is_authorised(chat_id: str) -> bool:
    return str(chat_id) == str(os.environ["TELEGRAM_CHAT_ID"])


def validate_config() -> None:
    missing = [v for v in REQUIRED_ENV_VARS if not os.getenv(v)]
    if missing:
        raise EnvironmentError(
            f"Missing required environment variables: {', '.join(missing)}"
        )


# ---------------------------------------------------------------------------
# Main polling loop
# ---------------------------------------------------------------------------
def main() -> None:
    try:
        validate_config()
    except EnvironmentError as exc:
        logger.critical("Config error: %s", exc)
        sys.exit(1)

    logger.info("Listener started — polling for Telegram messages")

    try:
        send_message(
            "🟢 <b>Wharton Digest listener started.</b>\n\n"
            "Send <code>help</code> or <code>?</code> for available commands."
        )
    except Exception as exc:
        logger.warning("Could not send startup message: %s", exc)

    offset = 0
    while True:
        try:
            updates = get_updates(offset)
            for update in updates:
                offset = update["update_id"] + 1

                msg = update.get("message", {})
                chat_id = str(msg.get("chat", {}).get("id", ""))
                text = msg.get("text", "").strip()

                if not is_authorised(chat_id):
                    logger.warning("Ignoring message from unauthorised chat_id: %s", chat_id)
                    continue

                if text:
                    logger.info("Message: %s", text[:80])
                    handle_message(text)

        except requests.exceptions.Timeout:
            continue
        except requests.exceptions.ConnectionError as exc:
            logger.warning("Connection error: %s — retrying in 10s", exc)
            time.sleep(10)
        except Exception as exc:
            logger.error("Unexpected polling error: %s", exc, exc_info=True)
            time.sleep(5)


if __name__ == "__main__":
    main()
