@echo off
cd /d "C:\Users\raoka\Documents\Ideas\Agents\Wharton Digest"
if not exist logs mkdir logs
venv\Scripts\python agent.py >> logs\agent_errors.log 2>&1
