# AgentCompany

AgentCompany is a local Codex orchestration framework with two workflows:

- Interactive task loop in web UI (`manager -> coder -> reviewer`)
- GitHub App issue automation (`read issue -> evaluate -> implement -> open PR`)

## Features

- Local web app with live execution logs
- Multi-round coding and review loop using local Codex CLI
- Non-git directory support for interactive tasks
- GitHub App integration for issue triage and PR creation
- Optional scheduler for periodic issue processing

## Project Layout

- `app.py`: HTTP server + interactive workflow + issue bot API
- `issue_bot.py`: GitHub App auth, issue triage, coding, PR automation, scheduler service
- `static/index.html`: web UI
- `static/app.js`: task polling + issue bot controls
- `run.sh`: start server without scheduler
- `run_with_issue_bot.sh`: start server with issue bot scheduler
- `.env.example`: required environment variables for issue bot

## Prerequisites

- `codex` CLI available in PATH
- Python 3.10+
- Skills available at `/home/lviy/daily/skills`:
  - `team-manager`
  - `team-coder`
  - `team-reviewer`

Install dependencies:

```bash
cd /home/lviy/daily/AgentCompany
python3 -m pip install -r requirements.txt
```

## Start (Interactive Workflow)

```bash
cd /home/lviy/daily/AgentCompany
./run.sh
```

Open `http://127.0.0.1:8765`.

## Configure GitHub Issue Bot

1. Copy env template and fill values:

```bash
cd /home/lviy/daily/AgentCompany
cp .env.example .env
```

Required values in `.env`:

- `AGENTCOMPANY_GITHUB_APP_ID`
- `AGENTCOMPANY_GITHUB_INSTALLATION_ID`
- `AGENTCOMPANY_GITHUB_PRIVATE_KEY_PATH`
- `AGENTCOMPANY_GITHUB_REPO` (owner/repo)
- `AGENTCOMPANY_LOCAL_REPO_PATH`

2. Add issue label policy (recommended):
- default only issues with `agent:auto-fix` are processed

3. Start server with scheduler:

```bash
cd /home/lviy/daily/AgentCompany
./run_with_issue_bot.sh
```

The scheduler interval is controlled by `AGENTCOMPANY_ISSUE_INTERVAL_SECONDS`.

## Issue Bot Behavior

For each selected issue:

1. Check whether an open PR already exists for that issue
2. Run manager analysis to decide `ACTIONABLE` vs `SKIP`
3. If actionable:
   - create a fresh branch from base
   - invoke coder agent to implement fix
   - commit and push branch
   - open draft PR (configurable)
   - comment PR link back to issue

## HTTP API

- `GET /api/health`
- `POST /api/tasks`
- `GET /api/tasks`
- `GET /api/tasks/<task_id>`
- `GET /api/issue-bot/status`
- `POST /api/issue-bot/run-once`

## Notes

- Issue bot requires a clean git worktree in `AGENTCOMPANY_LOCAL_REPO_PATH`.
- Issue bot actions are scoped by GitHub App permissions.
- Interactive task and issue bot are independent; both can run in one server process.
