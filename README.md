# Wharton Email Digest

A personal agent that fetches your last 24 hours of emails, summarises them with Claude, and delivers the digest to Telegram — automatically every morning or on demand.

---

## Features

- **Daily digest** — runs every morning at 7 AM Sydney time via Windows Task Scheduler
- **On-demand trigger** — send `/digest` to your Telegram bot any time to get an instant summary
- **Structured summary** — emails grouped into Deadlines, Events, and Announcements with sender attribution
- **Resilient** — retries on transient API failures, rotating logs, auto-restarts on crash
- **Secure** — Gmail read-only scope, Telegram messages sent only to your chat ID

---

## Quick Start

1. Follow [SETUP.md](SETUP.md) to configure Gmail, Anthropic, and Telegram credentials
2. Copy `.env.example` → `.env` and fill in your keys
3. Run once to authorise Gmail:
   ```
   venv\Scripts\python agent.py
   ```
4. Start the Telegram listener:
   ```
   venv\Scripts\python listener.py
   ```

From that point, the daily schedule and on-login listener are handled automatically by Task Scheduler.

---

## Telegram Commands

| Command | Description |
|---|---|
| `/digest` | Fetch and summarise emails from the last 24 hours |
| `/status` | Confirm the listener is running |
| `/help` | Show all available commands |

---

## Project Structure

```
Wharton Digest/
├── agent.py                    # One-shot digest pipeline
├── listener.py                 # Persistent Telegram command listener
├── docs/
│   ├── SETUP.md                # Step-by-step credential setup guide
│   ├── HLD.md                  # High level design
│   └── LLD.md                  # Low level design
├── scripts/
│   ├── run_agent.bat           # Task Scheduler wrapper — daily 7 AM
│   └── run_listener.bat        # Task Scheduler wrapper — on login, auto-restart
├── tests/
│   ├── test_agent.py           # 28 unit tests
│   └── test_listener.py        # 22 unit tests
├── logs/                       # Gitignored — created at runtime
│   ├── agent.log
│   └── listener.log
├── .env                        # Your credentials (gitignored)
├── .env.example                # Credential template
├── requirements.txt
├── README.md
└── VERSION.md
```

---

## Running Tests

```
venv\Scripts\pytest tests/ -v
```

50 tests, all passing.

---

## Scheduled Tasks

| Task | Trigger | Bat file |
|---|---|---|
| Daily digest | Every day at 7:00 AM | `run_agent.bat` |
| Telegram listener | On user login | `run_listener.bat` |

Both registered in Windows Task Scheduler. Logs rotate at 1 MB, 5 backups retained.

---

## Configuration

| Variable | Required | Description |
|---|---|---|
| `ANTHROPIC_API_KEY` | Yes | Claude API key |
| `TELEGRAM_BOT_TOKEN` | Yes | Bot token from @BotFather |
| `TELEGRAM_CHAT_ID` | Yes | Your chat ID from @userinfobot |
| `EMAIL_FILTER` | No | Gmail search filter (blank = all emails) |

---

## Design Docs

- [docs/HLD.md](docs/HLD.md) — architecture, data flow, failure modes
- [docs/LLD.md](docs/LLD.md) — function reference, config schema, test coverage
- [docs/SETUP.md](docs/SETUP.md) — step-by-step credential setup
