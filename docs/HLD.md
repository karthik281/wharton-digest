# High Level Design — Wharton Email Digest Agent

## Overview

A scheduled Python agent that fetches emails from a Gmail inbox, summarises them using Claude, and delivers the digest to Telegram once daily.

---

## Architecture

```
┌──────────────────────────────┐   ┌──────────────────────────────┐
│     Windows Task Scheduler   │   │     Windows Task Scheduler   │
│     Daily at 7 AM            │   │     On Login (persistent)    │
└──────────────┬───────────────┘   └──────────────┬───────────────┘
               │ runs                              │ runs
               ▼                                   ▼
┌──────────────────────┐         ┌──────────────────────────────────┐
│      agent.py        │         │          listener.py             │
│   (one-shot run)     │         │    (long-polling loop)           │
└──────────┬───────────┘         │                                  │
           │                     │  User sends /digest on Telegram  │
           │                     │          │                       │
           │                     │          ▼                       │
           │                     │   handle_command()               │
           │                     │          │ calls                 │
           │                     │          ▼                       │
           │                     │   agent.main()  ────────────────►│
           │                     └──────────────────────────────────┘
           │                                │
           ▼                                ▼
┌──────────────────────────────────────────────────────────────────┐
│                        agent.py pipeline                         │
│                                                                  │
│  ┌─────────────┐   ┌──────────────────┐   ┌─────────────────┐  │
│  │   Gmail     │   │   Summarisation  │   │    Telegram     │  │
│  │   Module    │──▶│     Module       │──▶│    Module       │  │
│  │             │   │  (Claude API)    │   │  (Bot API)      │  │
│  └─────────────┘   └──────────────────┘   └─────────────────┘  │
│                                                                  │
│  ┌──────────────────────────────────────────────────────────┐   │
│  │              Cross-cutting: Logging · Retry · Config     │   │
│  └──────────────────────────────────────────────────────────┘   │
└──────────────────────────────────────────────────────────────────┘
```

---

## Data Flow

```
1. Task Scheduler fires run_agent.bat
2. agent.py loads .env (credentials, API keys)
3. validate_config() — fail fast if anything missing
4. Gmail OAuth2 — load cached token.json or re-authenticate
5. Gmail API — query emails from last 24h
6. Claude API — summarise emails into structured Telegram HTML
7. Telegram Bot API — deliver digest to user's chat
8. Log result to logs/agent.log with rotation
```

---

## External Dependencies

| Service | Purpose | Auth method |
|---|---|---|
| Gmail API (Google) | Read inbox | OAuth2 Desktop flow, token cached in token.json |
| Anthropic Claude API | Email summarisation | API key in .env |
| Telegram Bot API | Message delivery | Bot token + chat ID in .env |

---

## Scheduling

| Task | Mechanism | Trigger | Log |
|---|---|---|---|
| Daily digest | Task Scheduler → `run_agent.bat` | Daily 7:00 AM local time | `logs/agent.log` |
| Telegram listener | Task Scheduler → `run_listener.bat` | On user login (persistent) | `logs/listener.log` |

- **Timezone:** Follows machine timezone (AUS Eastern — Sydney). DST handled automatically by Windows.
- **Listener restart:** `run_listener.bat` contains a loop — restarts `listener.py` automatically within 5 seconds if it crashes.
- **Log rotation:** 1 MB per file, 5 backups retained for both logs.

---

## Security

- All credentials stored in `.env` (gitignored)
- Gmail token cached in `token.json` (gitignored); refreshed automatically, re-authenticated on expiry
- Gmail scope is read-only (`gmail.readonly`) — agent cannot send or delete emails
- Telegram bot token scoped to a single bot; messages sent only to the configured `TELEGRAM_CHAT_ID`
- No credentials are logged

---

## Failure Modes

| Failure | Behaviour |
|---|---|
| Missing env var / credentials.json | `sys.exit(1)` immediately with clear log message |
| Gmail API transient error | Retry 3× with exponential backoff, then exit 1 |
| Claude API transient error | Retry 3× with exponential backoff, then exit 1 |
| Telegram transient error | Retry 3× with exponential backoff, then exit 1 |
| Token expired | Auto-refresh; re-authenticate via browser if refresh fails |
| 0 emails found | Sends "No emails in the last 24 hours." digest (confirms agent is running) |

---

## Future Enhancements

- **Email filtering:** Per-sender rules, importance scoring
- **Multi-inbox:** Support multiple Gmail accounts
- **Persistence:** Store processed message IDs to avoid re-summarising on overlap
- **Webhook mode:** Replace long-polling with a Telegram webhook + lightweight HTTP server for lower latency
