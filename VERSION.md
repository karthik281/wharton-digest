# Version History

## v1.1.0 — 2026-06-06

### Changed
- Switched summarisation model from `claude-sonnet-4-6` to `claude-haiku-4-5-20251001` (~4x cost reduction, ~$0.90/year at daily usage)

---

## v1.0.0 — 2026-06-06

Initial production release.

### Features
- Gmail OAuth2 integration with cached token and auto-refresh
- Fetches all emails from the last 24 hours (configurable filter)
- Claude API summarisation with prompt caching — structured into Deadlines, Events, Announcements
- Telegram delivery with HTML formatting, bold dates, italic sender names
- On-demand `/digest` trigger via persistent Telegram bot listener
- `/status` and `/help` commands
- Exponential backoff retry on all external API calls (3 attempts)
- Rotating file logs — `agent.log` and `listener.log` (1 MB, 5 backups)
- Config validation at startup with clear error messages
- Windows Task Scheduler integration — daily 7 AM digest, on-login listener with auto-restart
- 50 unit tests covering all functions
- HLD and LLD documentation
