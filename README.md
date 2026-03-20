<<<<<<< HEAD
# AgentCompany (Local Codex Multi-Agent Framework)

A local orchestration framework that runs `manager -> coder -> reviewer` loops via Codex CLI and shows live process logs in a web UI.

## Features

- Local web app for task submission
- Manager prompt refinement
- Multi-round coder/reviewer loop
- Pass/revise decisions with round limit
- Live events from each agent command
- Automatic learning log append to team skills references

## Project Layout

- `app.py`: HTTP server + task orchestrator
- `static/index.html`: web UI
- `static/app.js`: polling + rendering
- `run.sh`: start script

## Prerequisites

- `codex` CLI available in PATH
- Existing skills under `/home/lviy/daily/skills`:
  - `team-manager`
  - `team-coder`
  - `team-reviewer`

## Start

```bash
cd /home/lviy/daily/AgentCompany
./run.sh
```

Open `http://127.0.0.1:8765`.

## Usage

1. Set `Repository Path` (for example `~/sglang`).
2. Enter a coding task in `Task Prompt`.
3. Set `Max Rounds` and `Base Branch`.
4. Click `Start Task`.
5. Watch live manager/coder/reviewer logs in the page.

## API

- `GET /api/health`
- `POST /api/tasks`
- `GET /api/tasks`
- `GET /api/tasks/<task_id>`

### Create Task Example

```bash
curl -X POST http://127.0.0.1:8765/api/tasks \
  -H 'Content-Type: application/json' \
  -d '{
    "prompt": "Fix tokenizer bug in parser path and add regression test",
    "repo_path": "~/sglang",
    "max_rounds": 3,
    "base_branch": "main"
  }'
```

## Notes

- The framework keeps code changes uncommitted in target repo.
- Review verdict expects `VERDICT: PASS` or `VERDICT: REVISE` semantics.
- Non-git directories are supported; reviewer automatically switches to direct file review mode.
- Learning entries are appended to:
  - `/home/lviy/daily/skills/team-manager/references/learning-log.md`
  - `/home/lviy/daily/skills/team-coder/references/learning-log.md`
  - `/home/lviy/daily/skills/team-reviewer/references/learning-log.md`
=======
# AgentCompany
You are the boss of company!
>>>>>>> origin/main
