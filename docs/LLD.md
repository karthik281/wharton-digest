# Low Level Design — Wharton Email Digest Agent

## Module Structure

```
Wharton Digest/
├── agent.py              # One-shot digest agent
├── listener.py           # Persistent Telegram command listener
├── tests/
│   ├── __init__.py
│   ├── test_agent.py     # Unit tests for agent.py
│   └── test_listener.py  # Unit tests for listener.py
├── logs/
│   ├── agent.log         # Rotating log — digest runs
│   └── listener.log      # Rotating log — listener events
├── token.json            # Auto-generated OAuth token (gitignored)
├── credentials.json      # GCP OAuth credentials (gitignored)
├── .env                  # Runtime secrets (gitignored)
├── .env.example          # Template (safe to commit)
├── requirements.txt
├── run_agent.bat         # Task Scheduler entry point (daily)
├── run_listener.bat      # Task Scheduler entry point (on login, auto-restart)
├── HLD.md
└── LLD.md
```

---

## Function Reference

### `_setup_logging() → logging.Logger`
Configures the `wharton_digest` logger with:
- `RotatingFileHandler` → `logs/agent.log`, max 1 MB, 5 backups
- `StreamHandler` → stdout
- Format: `YYYY-MM-DD HH:MM:SS LEVEL    message`

---

### `with_retry(max_attempts=3, delay=2.0) → decorator`
Exponential backoff retry decorator. Applied to all external API calls.

| Attempt | Wait before next |
|---|---|
| 1 | 2s |
| 2 | 4s |
| 3 | raises |

```python
@with_retry(max_attempts=3, delay=2.0)
def fetch_recent_emails(service, hours=24): ...
```

---

### `validate_config() → None`
Checks at startup:
1. All vars in `REQUIRED_ENV_VARS` are set and non-empty
2. `credentials.json` exists at `SCRIPT_DIR/credentials.json`

Raises `EnvironmentError` or `FileNotFoundError` on failure. Called before any API call.

---

### `get_gmail_service() → Resource`
Gmail OAuth2 Desktop flow:
1. Load `token.json` if it exists
2. If expired → `creds.refresh(Request())`; on `RefreshError` → re-authenticate
3. If no token → `InstalledAppFlow.run_local_server(port=0)` (opens browser once)
4. Persist refreshed/new token to `token.json`

Returns a `googleapiclient` `Resource` object for the Gmail v1 API.

---

### `extract_body(payload: dict) → str`
Recursive MIME parser.

```
Priority:
1. mimeType == "text/plain" → decode base64url body data
2. Recurse into payload["parts"] → return first non-empty result
3. Fallback → decode payload["body"]["data"] directly
```

Decodes with `errors="ignore"` to handle malformed UTF-8. Returns empty string if no body found.

---

### `fetch_recent_emails(service, hours=24) → list[dict]`
Decorated with `@with_retry(max_attempts=3)`.

**Gmail query construction:**
```python
cutoff = datetime.now(UTC) - timedelta(hours=hours)
after_date = cutoff.strftime("%Y/%m/%d")   # date string — more reliable than unix timestamp
query = f"after:{after_date} {EMAIL_FILTER}".strip()
```

**Per-message structure:**
```python
{
    "subject": str,   # headers["Subject"] or "No Subject"
    "from":    str,   # headers["From"] or "Unknown"
    "date":    str,   # headers["Date"] or ""
    "body":    str,   # extract_body() result, truncated to 1500 chars
}
```

Individual `HttpError` on message fetch is caught and logged as warning — agent continues with remaining messages.

---

### `summarize_emails(emails: list[dict]) → str`
Decorated with `@with_retry(max_attempts=3)`.

Returns `"No emails in the last 24 hours."` immediately if list is empty.

**Prompt design:**
- System prompt uses `cache_control: ephemeral` (prompt caching) — static system prompt is not re-billed on repeated runs
- Body per email truncated to 800 chars in the prompt (separate from 1500 char storage limit)
- Output format: Telegram HTML (`<b>`, `<i>` only), structured sections, bullet points

**Model:** `claude-sonnet-4-6`, `max_tokens=1024`

---

### `send_telegram(text: str) → None`
Decorated with `@with_retry(max_attempts=3)`.

- Endpoint: `POST https://api.telegram.org/bot{TOKEN}/sendMessage`
- Payload: `{"chat_id": ..., "text": ..., "parse_mode": "HTML"}`
- Message truncated to 4096 chars (Telegram limit) with `"..."` suffix if exceeded
- `resp.raise_for_status()` — triggers retry on 4xx/5xx

---

### `main() → None`
Orchestrator. Exit codes:
- `0` — success
- `1` — config error (logged at CRITICAL) or unhandled runtime error (logged at ERROR with traceback)

```
validate_config()
  └─ get_gmail_service()
       └─ fetch_recent_emails()
            └─ summarize_emails()
                 └─ send_telegram()
```

---

## Configuration Schema

| Variable | Required | Default | Description |
|---|---|---|---|
| `ANTHROPIC_API_KEY` | Yes | — | Anthropic API key |
| `TELEGRAM_BOT_TOKEN` | Yes | — | Telegram bot token from @BotFather |
| `TELEGRAM_CHAT_ID` | Yes | — | Recipient chat ID from @userinfobot |
| `EMAIL_FILTER` | No | `""` (all emails) | Gmail search filter appended to date query |

---

## Logging Strategy

| Level | When used |
|---|---|
| `CRITICAL` | Config validation failure — agent cannot start |
| `ERROR` | Unhandled exception in main — agent exits 1 |
| `WARNING` | Retry attempt, skipped message, token refresh failure |
| `INFO` | Normal operational events (start, email count, sent) |
| `DEBUG` | Gmail query string (not shown in production by default) |

---

## Retry Strategy

```
Attempt 1  ──fail──▶  wait 2s
Attempt 2  ──fail──▶  wait 4s
Attempt 3  ──fail──▶  raise (caught by main → exit 1)
```

Applied to: `fetch_recent_emails`, `summarize_emails`, `send_telegram`

Not applied to: `get_gmail_service` (interactive OAuth cannot be retried automatically)

---

## listener.py — Function Reference

### `is_authorised(chat_id) → bool`
Compares `str(chat_id)` against `TELEGRAM_CHAT_ID` env var. Rejects any message not from the configured chat — prevents the bot responding to strangers.

### `get_updates(offset) → list[dict]`
Long-polls `getUpdates` with `timeout=30`. Telegram holds the connection up to 30 seconds and returns immediately when a message arrives. `offset` advances past acknowledged updates so they are never re-processed.

### `handle_command(text) → None`
Dispatches on the first word (lowercased) of the message:

| Command | Action |
|---|---|
| `/digest` | Sends "⏳" confirmation, calls `agent.main()`, sends error message on failure |
| `/status` | Sends "✅ Listener is running" |
| `/help` | Sends full command list |
| anything else | Sends "Unknown command" with `/help` hint |

`SystemExit(0)` from `agent.main()` is silently swallowed (success). `SystemExit(non-zero)` or any exception sends an error message and logs at ERROR.

### `main() → None` (listener)
1. `validate_config()` — exit 1 if missing vars
2. Send startup notification to Telegram
3. `while True` long-poll loop:
   - On `Timeout`: continue (normal long-poll behaviour)
   - On `ConnectionError`: sleep 10s, retry
   - On unexpected exception: log ERROR, sleep 5s, retry

### `run_listener.bat` restart loop
```
:loop
  python listener.py
  wait 5s
goto loop
```
If `listener.py` crashes for any reason, the bat loop restarts it within 5 seconds. Combined with the Task Scheduler `on logon` trigger, the listener is always running after login.

---

## Test Coverage

| Test class | Function tested | Cases |
|---|---|---|
| `TestExtractBody` | `extract_body` | text/plain, multipart, nested, empty, missing data, unicode |
| `TestValidateConfig` (agent) | `validate_config` | all present, missing each var, missing file |
| `TestFetchRecentEmails` | `fetch_recent_emails` | no messages, single message, body truncation, missing headers, HTTP error skip |
| `TestSummarizeEmails` | `summarize_emails` | empty list, Anthropic call, prompt includes all emails, prompt caching |
| `TestSendTelegram` | `send_telegram` | correct payload, truncation, no truncation at exactly 4096, HTTP error, bot token in URL |
| `TestWithRetry` | `with_retry` | first attempt success, retry then succeed, raise after max attempts |
| `TestIsAuthorised` | `is_authorised` | match, no match, int vs string |
| `TestValidateConfig` (listener) | `validate_config` | all present, missing each var |
| `TestSendMessage` | `send_message` | URL, payload, HTTP error |
| `TestGetUpdates` | `get_updates` | result list, offset passed, empty result key |
| `TestHandleCommand` | `handle_command` | digest success/failure/exception, status, help, unknown, case-insensitive, trailing args, exit code 0 |

Run with:
```
venv\Scripts\pytest tests/ -v
```
