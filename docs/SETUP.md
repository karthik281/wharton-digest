# Setup Guide

## Prerequisites

- Python 3.11+
- A Google account that receives the emails you want summarised
- An Anthropic account
- A Telegram account

---

## 1. Python environment

```
cd "Wharton Digest"
python -m venv venv
venv\Scripts\pip install -r requirements.txt
```

---

## 2. Gmail API credentials (~10 min)

1. Go to [console.cloud.google.com](https://console.cloud.google.com) — sign in with your **personal Google account**
2. Create a new project (e.g. `Wharton Digest`)
3. **APIs & Services → Library** → search `Gmail API` → **Enable**
4. **APIs & Services → Credentials → + Create Credentials → OAuth client ID**
   - If prompted to configure consent screen: User type **External** → fill app name → Save and Continue through all steps
   - Application type: **Desktop app**
   - Name: `Wharton Digest`
5. Download the JSON → rename to `credentials.json` → place in the project root
6. **APIs & Services → OAuth consent screen → Edit App → Next → Next → Test users**
   - Add the email address you want to read (e.g. your `@upenn.edu` address)

> The GCP project lives under your personal Google account, but the agent reads whichever inbox you sign into during step 3 of First Run below.

---

## 3. Anthropic API key

1. Go to [console.anthropic.com](https://console.anthropic.com) → **Settings → API Keys → Create Key**
2. Copy the key — you will add it to `.env` below

---

## 4. Telegram bot (~2 min)

1. Open Telegram → message **@BotFather** → send `/newbot`
2. Follow the prompts — copy the **bot token** it gives you
3. Message **@userinfobot** → copy your numeric **chat ID**
4. Search for your new bot by name and send it any message (required before it can message you first)

---

## 5. Configure credentials

```
cp .env.example .env
```

Edit `.env`:

```
ANTHROPIC_API_KEY=sk-ant-...
TELEGRAM_BOT_TOKEN=...
TELEGRAM_CHAT_ID=...
```

Leave `EMAIL_FILTER` blank to receive all emails, or set a filter:

```
EMAIL_FILTER=from:@wharton.upenn.edu OR from:@upenn.edu
```

---

## 6. First run — authorise Gmail

```
venv\Scripts\python agent.py
```

A browser tab opens. Sign in with the Google account whose inbox you want to read, then click **Allow**. A `token.json` is saved — all future runs are headless (no browser needed).

---

## 7. Start the Telegram listener

```
venv\Scripts\python listener.py
```

You will receive a Telegram message confirming the listener started. Send `/digest` to test end-to-end.

---

## 8. Schedule automated runs

Both tasks are pre-registered in Windows Task Scheduler during setup. To verify:

```
schtasks /query /tn "Wharton Email Digest" /fo list
schtasks /query /tn "Wharton Digest Listener" /fo list
```

To re-register manually if needed:

```powershell
# Daily digest — 7 AM
schtasks /create /tn "Wharton Email Digest" /tr "C:\Users\raoka\Documents\Ideas\Agents\Wharton Digest\scripts\run_agent.bat" /sc daily /st 07:00 /f

# Listener — on login
$action = New-ScheduledTaskAction -Execute "C:\Users\raoka\Documents\Ideas\Agents\Wharton Digest\scripts\run_listener.bat"
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit 0 -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName "Wharton Digest Listener" -Action $action -Trigger $trigger -Settings $settings -RunLevel Limited -Force
```

---

## File checklist

Before running, confirm these files exist in the project root:

- [ ] `credentials.json` — downloaded from Google Cloud Console
- [ ] `token.json` — auto-generated on first run
- [ ] `.env` — filled with your API keys
