#!/usr/bin/env python3
import argparse
import json
import mimetypes
import os
import subprocess
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from issue_bot import IssueBotService

BASE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BASE_DIR.parent
STATIC_DIR = BASE_DIR / "static"
SKILLS_DIR = PROJECT_ROOT / "skills"

TEAM_MANAGER_SKILL = SKILLS_DIR / "team-manager"
TEAM_CODER_SKILL = SKILLS_DIR / "team-coder"
TEAM_REVIEWER_SKILL = SKILLS_DIR / "team-reviewer"

MAX_LOG_CHARS = 400
MAX_EVENTS = 2000


@dataclass
class TaskState:
    task_id: str
    prompt: str
    repo_path: str
    max_rounds: int
    base_branch: str
    status: str = "queued"
    created_at: str = field(default_factory=lambda: utc_now())
    updated_at: str = field(default_factory=lambda: utc_now())
    accepted: Optional[bool] = None
    manager_brief: str = ""
    manager_summary: str = ""
    rounds: List[Dict[str, Any]] = field(default_factory=list)
    events: List[Dict[str, Any]] = field(default_factory=list)
    error: str = ""


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


TASKS: Dict[str, TaskState] = {}
TASKS_LOCK = threading.Lock()
ISSUE_BOT_SERVICE = IssueBotService.from_env()


def sanitize_line(text: str, max_len: int = MAX_LOG_CHARS) -> str:
    clean = " ".join(text.strip().split())
    if len(clean) <= max_len:
        return clean
    return clean[: max_len - 3] + "..."


def clip_text(text: str, max_len: int = 9000) -> str:
    if len(text) <= max_len:
        return text
    return text[:max_len] + "\n...[truncated]"


def add_event(task_id: str, agent: str, kind: str, message: str, extra: Optional[Dict[str, Any]] = None) -> None:
    payload = {
        "ts": utc_now(),
        "agent": agent,
        "kind": kind,
        "message": sanitize_line(message),
    }
    if extra:
        payload["extra"] = extra

    with TASKS_LOCK:
        task = TASKS.get(task_id)
        if not task:
            return
        task.events.append(payload)
        if len(task.events) > MAX_EVENTS:
            task.events = task.events[-MAX_EVENTS:]
        task.updated_at = utc_now()


def set_status(task_id: str, status: str, error: str = "") -> None:
    with TASKS_LOCK:
        task = TASKS.get(task_id)
        if not task:
            return
        task.status = status
        task.updated_at = utc_now()
        if error:
            task.error = error


def run_command(task_id: str, agent: str, kind: str, command: List[str], cwd: str) -> Tuple[int, str]:
    cmd_text = " ".join(command)
    add_event(task_id, agent, "command", f"[{kind}] {cmd_text}")

    output_lines: List[str] = []
    try:
        proc = subprocess.Popen(
            command,
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
    except Exception as exc:
        add_event(task_id, agent, "error", f"Failed to start command: {exc}")
        return 1, str(exc)

    assert proc.stdout is not None
    for line in proc.stdout:
        output_lines.append(line)
        stripped = line.rstrip("\n")
        if stripped:
            add_event(task_id, agent, "log", stripped)

    rc = proc.wait()
    add_event(task_id, agent, "exit", f"[{kind}] exit_code={rc}")
    return rc, "".join(output_lines)


def is_git_repository(path: str) -> bool:
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree"],
            cwd=path,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
    except Exception:
        return False
    return proc.returncode == 0 and proc.stdout.strip() == "true"


def reviewer_passed(text: str) -> bool:
    low = text.lower()
    if "verdict: pass" in low:
        return True
    if "no blocking findings" in low:
        return True
    if "p0" not in low and "p1" not in low and "p2" not in low and "verdict: revise" not in low:
        return True
    return False


def append_learning_logs(task: TaskState, manager_summary: str, last_review: str) -> None:
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    manager_line = f"- {timestamp} | task={sanitize_line(task.prompt, 120)} | accepted={task.accepted} | note={sanitize_line(manager_summary, 180)}\n"
    coder_line = f"- {timestamp} | task={sanitize_line(task.prompt, 120)} | reviewer_signal={sanitize_line(last_review, 180)}\n"
    reviewer_line = f"- {timestamp} | task={sanitize_line(task.prompt, 120)} | outcome={'pass' if task.accepted else 'revise_or_limit'}\n"

    targets = [
        (TEAM_MANAGER_SKILL / "references" / "learning-log.md", "# Manager Learning Log\n\n", manager_line),
        (TEAM_CODER_SKILL / "references" / "learning-log.md", "# Coder Learning Log\n\n", coder_line),
        (TEAM_REVIEWER_SKILL / "references" / "learning-log.md", "# Reviewer Learning Log\n\n", reviewer_line),
    ]

    for path, header, line in targets:
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_text(header, encoding="utf-8")
        with path.open("a", encoding="utf-8") as f:
            f.write(line)


def orchestrate_task(task_id: str) -> None:
    set_status(task_id, "running")

    with TASKS_LOCK:
        task = TASKS.get(task_id)
        if not task:
            return
        prompt = task.prompt
        repo_path = task.repo_path
        max_rounds = task.max_rounds
        base_branch = task.base_branch

    add_event(task_id, "manager", "stage", "Task started")

    if not Path(repo_path).exists():
        set_status(task_id, "failed", f"repo_path does not exist: {repo_path}")
        add_event(task_id, "manager", "error", f"Invalid repo_path: {repo_path}")
        return

    repo_is_git = is_git_repository(repo_path)
    add_event(task_id, "manager", "stage", f"Repository mode: {'git' if repo_is_git else 'plain-directory'}")

    manager_brief_prompt = f"""Use $team-manager at {TEAM_MANAGER_SKILL}.
Refine the user request into an execution brief for coder.
Output format:
MANAGER_BRIEF:
<concise actionable brief with acceptance criteria and validation expectations>

User request:
{prompt}
"""

    rc, manager_brief_raw = run_command(
        task_id,
        "manager",
        "refine-brief",
        ["codex", "exec", "--full-auto", "--skip-git-repo-check", "-C", repo_path, manager_brief_prompt],
        cwd=repo_path,
    )

    if rc != 0:
        set_status(task_id, "failed", "Manager failed while refining prompt")
        return

    manager_brief = manager_brief_raw.strip() or prompt
    with TASKS_LOCK:
        task = TASKS[task_id]
        task.manager_brief = clip_text(manager_brief, 5000)

    reviewer_feedback = "No prior feedback"
    accepted = False
    last_reviewer_output = ""

    for round_idx in range(1, max_rounds + 1):
        add_event(task_id, "manager", "stage", f"Round {round_idx} started")

        coder_prompt = f"""Use $team-coder at {TEAM_CODER_SKILL}.
Repository: {repo_path}
Task brief:
{manager_brief}

Reviewer feedback from previous round:
{clip_text(reviewer_feedback, 3000)}

Requirements:
- Implement minimal safe changes.
- Run relevant tests/checks.
- Keep changes uncommitted.
- Return change summary, validation commands, and risks.
"""

        coder_rc, coder_output = run_command(
            task_id,
            "coder",
            f"coding-round-{round_idx}",
            ["codex", "exec", "--full-auto", "--skip-git-repo-check", "-C", repo_path, coder_prompt],
            cwd=repo_path,
        )
        if coder_rc != 0:
            set_status(task_id, "failed", f"Coder failed in round {round_idx}")
            return

        if repo_is_git:
            reviewer_prompt = f"""Use $team-reviewer at {TEAM_REVIEWER_SKILL}.
Review current uncommitted git changes in this repository.

Context:
- Base branch: {base_branch}
- Coder output from this round:
{clip_text(coder_output, 3500)}

Review instructions:
- Inspect `git status --short`, `git diff --stat`, and `git diff`.
- Focus on correctness, regressions, and missing tests.

Required output:
- Findings ordered by severity
- Explicit verdict line: VERDICT: PASS or VERDICT: REVISE
- If REVISE, provide concrete action items for coder
"""
        else:
            reviewer_prompt = f"""Use $team-reviewer at {TEAM_REVIEWER_SKILL}.
This directory is not a git repository. Review the coder result directly based on changed files and produced code.

Context:
- Coder output from this round:
{clip_text(coder_output, 3500)}

Review instructions:
- Inspect files likely touched by coder.
- Focus on correctness, regressions, and testability.

Required output:
- Findings ordered by severity
- Explicit verdict line: VERDICT: PASS or VERDICT: REVISE
- If REVISE, provide concrete action items for coder
"""

        review_cmd = ["codex", "exec", "--full-auto", "--skip-git-repo-check", "-C", repo_path, reviewer_prompt]
        reviewer_rc, reviewer_output = run_command(
            task_id,
            "reviewer",
            f"review-round-{round_idx}",
            review_cmd,
            cwd=repo_path,
        )

        if reviewer_rc != 0:
            set_status(task_id, "failed", f"Reviewer failed in round {round_idx}")
            return

        last_reviewer_output = reviewer_output

        round_state = {
            "round": round_idx,
            "coder_output": clip_text(coder_output),
            "reviewer_output": clip_text(reviewer_output),
            "passed": reviewer_passed(reviewer_output),
        }
        with TASKS_LOCK:
            TASKS[task_id].rounds.append(round_state)

        if round_state["passed"]:
            accepted = True
            add_event(task_id, "manager", "decision", f"Round {round_idx}: ACCEPT")
            break

        reviewer_feedback = reviewer_output
        add_event(task_id, "manager", "decision", f"Round {round_idx}: REVISE")

    decision_text = "ACCEPT" if accepted else "ROUND_LIMIT_REACHED"
    summary_prompt = f"""Use $team-manager at {TEAM_MANAGER_SKILL}.
Provide final manager summary for this completed workflow.

Decision: {decision_text}
Manager brief:
{clip_text(manager_brief, 2500)}

Latest reviewer feedback:
{clip_text(last_reviewer_output, 3000)}

Return sections:
- Final Decision
- What Changed
- Validation Evidence
- Residual Risks
- Learning Update
"""

    summary_rc, summary_output = run_command(
        task_id,
        "manager",
        "final-summary",
        ["codex", "exec", "--full-auto", "--skip-git-repo-check", "-C", repo_path, summary_prompt],
        cwd=repo_path,
    )

    if summary_rc != 0:
        set_status(task_id, "failed", "Manager failed while writing final summary")
        return

    with TASKS_LOCK:
        task = TASKS[task_id]
        task.accepted = accepted
        task.manager_summary = clip_text(summary_output, 8000)

    with TASKS_LOCK:
        completed_task = TASKS.get(task_id)
    if completed_task:
        append_learning_logs(completed_task, summary_output, last_reviewer_output)
    set_status(task_id, "completed")
    add_event(task_id, "manager", "stage", f"Task completed with decision={decision_text}")


class AgentCompanyHandler(BaseHTTPRequestHandler):
    server_version = "AgentCompany/0.1"

    def _send_json(self, status_code: int, payload: Dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, file_path: Path) -> None:
        if not file_path.exists() or not file_path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        content = file_path.read_bytes()
        mime, _ = mimetypes.guess_type(str(file_path))
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", mime or "application/octet-stream")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def _parse_json_body(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(body.decode("utf-8"))

    def do_GET(self) -> None:
        if self.path == "/" or self.path == "/index.html":
            self._send_file(STATIC_DIR / "index.html")
            return

        if self.path.startswith("/static/"):
            rel = self.path.replace("/static/", "", 1)
            candidate = (STATIC_DIR / rel).resolve()
            if STATIC_DIR.resolve() not in candidate.parents and candidate != STATIC_DIR.resolve():
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            self._send_file(candidate)
            return

        if self.path == "/api/health":
            self._send_json(200, {"ok": True, "time": utc_now()})
            return

        if self.path == "/api/issue-bot/status":
            self._send_json(200, ISSUE_BOT_SERVICE.status_snapshot())
            return

        if self.path == "/api/tasks":
            with TASKS_LOCK:
                tasks = [
                    {
                        "task_id": t.task_id,
                        "status": t.status,
                        "prompt": t.prompt,
                        "repo_path": t.repo_path,
                        "created_at": t.created_at,
                        "updated_at": t.updated_at,
                    }
                    for t in TASKS.values()
                ]
            self._send_json(200, {"tasks": tasks})
            return

        if self.path.startswith("/api/tasks/"):
            task_id = self.path.split("/api/tasks/", 1)[1].strip()
            with TASKS_LOCK:
                task = TASKS.get(task_id)
                if not task:
                    self._send_json(404, {"error": "task_not_found"})
                    return
                payload = {
                    "task_id": task.task_id,
                    "status": task.status,
                    "prompt": task.prompt,
                    "repo_path": task.repo_path,
                    "max_rounds": task.max_rounds,
                    "base_branch": task.base_branch,
                    "accepted": task.accepted,
                    "manager_brief": task.manager_brief,
                    "manager_summary": task.manager_summary,
                    "rounds": task.rounds,
                    "events": task.events,
                    "error": task.error,
                    "created_at": task.created_at,
                    "updated_at": task.updated_at,
                }
            self._send_json(200, payload)
            return

        self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        if self.path == "/api/issue-bot/run-once":
            started, message = ISSUE_BOT_SERVICE.trigger_once_async("manual")
            snapshot = ISSUE_BOT_SERVICE.status_snapshot()
            status_code = 202 if started else 409
            if not snapshot.get("configured", False):
                status_code = 400
            self._send_json(
                status_code,
                {
                    "started": started,
                    "message": message,
                    "issue_bot": snapshot,
                },
            )
            return

        if self.path != "/api/tasks":
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        try:
            payload = self._parse_json_body()
        except json.JSONDecodeError:
            self._send_json(400, {"error": "invalid_json"})
            return

        prompt = (payload.get("prompt") or "").strip()
        repo_path_raw = (payload.get("repo_path") or "").strip()
        max_rounds = payload.get("max_rounds", 3)
        base_branch = (payload.get("base_branch") or "main").strip() or "main"

        if not prompt:
            self._send_json(400, {"error": "prompt_required"})
            return
        if not repo_path_raw:
            self._send_json(400, {"error": "repo_path_required"})
            return

        try:
            max_rounds = int(max_rounds)
        except Exception:
            self._send_json(400, {"error": "max_rounds_must_be_int"})
            return

        max_rounds = max(1, min(max_rounds, 8))
        repo_path = os.path.abspath(os.path.expanduser(repo_path_raw))

        task_id = uuid.uuid4().hex[:12]
        task = TaskState(
            task_id=task_id,
            prompt=prompt,
            repo_path=repo_path,
            max_rounds=max_rounds,
            base_branch=base_branch,
        )

        with TASKS_LOCK:
            TASKS[task_id] = task

        worker = threading.Thread(target=orchestrate_task, args=(task_id,), daemon=True)
        worker.start()

        self._send_json(201, {"task_id": task_id, "status": task.status})


def main() -> None:
    parser = argparse.ArgumentParser(description="AgentCompany local multi-agent orchestrator")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--enable-issue-bot-scheduler", action="store_true")
    parser.add_argument("--issue-bot-interval-seconds", type=int, default=0)
    args = parser.parse_args()

    if args.issue_bot_interval_seconds > 0:
        ISSUE_BOT_SERVICE.set_interval(args.issue_bot_interval_seconds)

    if args.enable_issue_bot_scheduler:
        started, message = ISSUE_BOT_SERVICE.start_scheduler()
        print(f"Issue bot scheduler: {message} (started={started})")
    else:
        print("Issue bot scheduler: disabled")

    server = ThreadingHTTPServer((args.host, args.port), AgentCompanyHandler)
    print(f"AgentCompany server running at http://{args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        ISSUE_BOT_SERVICE.stop()
        server.server_close()


if __name__ == "__main__":
    main()
