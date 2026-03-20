#!/usr/bin/env python3
import os
import re
import subprocess
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote

import jwt
import requests


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_bool(value: Optional[str], default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "y", "on"}


def sanitize_line(text: str, max_len: int = 300) -> str:
    compact = " ".join(str(text).strip().split())
    if len(compact) <= max_len:
        return compact
    return compact[: max_len - 3] + "..."


def clip_text(text: str, max_len: int = 9000) -> str:
    if len(text) <= max_len:
        return text
    return text[:max_len] + "\n...[truncated]"


def slugify(text: str, max_len: int = 28) -> str:
    out = re.sub(r"[^a-zA-Z0-9]+", "-", text.lower()).strip("-")
    if not out:
        out = "issue"
    return out[:max_len].strip("-")


@dataclass
class IssueBotConfig:
    github_app_id: str
    github_installation_id: str
    github_private_key_path: str
    github_repo: str
    local_repo_path: str
    base_branch: str = "main"
    required_label: str = "agent:auto-fix"
    allow_unlabeled: bool = False
    max_issues_per_run: int = 2
    schedule_enabled: bool = False
    interval_seconds: int = 900
    open_draft_pr: bool = True
    comment_on_skip: bool = False
    codex_model: str = ""
    codex_reasoning_effort: str = ""
    command_timeout_seconds: int = 3600

    @classmethod
    def from_env(cls) -> Tuple[Optional["IssueBotConfig"], List[str]]:
        missing: List[str] = []

        def req(name: str) -> str:
            value = os.getenv(name, "").strip()
            if not value:
                missing.append(name)
            return value

        cfg = cls(
            github_app_id=req("AGENTCOMPANY_GITHUB_APP_ID"),
            github_installation_id=req("AGENTCOMPANY_GITHUB_INSTALLATION_ID"),
            github_private_key_path=req("AGENTCOMPANY_GITHUB_PRIVATE_KEY_PATH"),
            github_repo=req("AGENTCOMPANY_GITHUB_REPO"),
            local_repo_path=req("AGENTCOMPANY_LOCAL_REPO_PATH"),
            base_branch=os.getenv("AGENTCOMPANY_GITHUB_BASE_BRANCH", "main").strip() or "main",
            required_label=os.getenv("AGENTCOMPANY_ISSUE_REQUIRED_LABEL", "agent:auto-fix").strip() or "agent:auto-fix",
            allow_unlabeled=parse_bool(os.getenv("AGENTCOMPANY_ISSUE_ALLOW_UNLABELED"), False),
            max_issues_per_run=max(1, min(int(os.getenv("AGENTCOMPANY_ISSUE_MAX_PER_RUN", "2")), 20)),
            schedule_enabled=parse_bool(os.getenv("AGENTCOMPANY_ISSUE_SCHEDULE_ENABLED"), False),
            interval_seconds=max(60, int(os.getenv("AGENTCOMPANY_ISSUE_INTERVAL_SECONDS", "900"))),
            open_draft_pr=parse_bool(os.getenv("AGENTCOMPANY_ISSUE_DRAFT_PR"), True),
            comment_on_skip=parse_bool(os.getenv("AGENTCOMPANY_ISSUE_COMMENT_ON_SKIP"), False),
            codex_model=os.getenv("AGENTCOMPANY_CODEX_MODEL", "").strip(),
            codex_reasoning_effort=os.getenv("AGENTCOMPANY_CODEX_REASONING_EFFORT", "").strip(),
            command_timeout_seconds=max(60, int(os.getenv("AGENTCOMPANY_COMMAND_TIMEOUT_SECONDS", "3600"))),
        )

        if cfg.github_private_key_path and not Path(cfg.github_private_key_path).expanduser().exists():
            missing.append("AGENTCOMPANY_GITHUB_PRIVATE_KEY_PATH(file-not-found)")

        if cfg.github_repo and "/" not in cfg.github_repo:
            missing.append("AGENTCOMPANY_GITHUB_REPO(invalid-format-owner/repo)")

        if missing:
            return None, missing
        return cfg, []


@dataclass
class IssueRunResult:
    run_started_at: str
    run_finished_at: str
    scanned_issues: int
    selected_issues: int
    opened_prs: List[Dict[str, Any]] = field(default_factory=list)
    skipped: List[Dict[str, Any]] = field(default_factory=list)
    errors: List[Dict[str, Any]] = field(default_factory=list)


class IssueBot:
    def __init__(self, config: IssueBotConfig, event_cb: Optional[Callable[[str, str, Optional[Dict[str, Any]]], None]] = None):
        self.config = config
        self.event_cb = event_cb
        self.repo_owner, self.repo_name = config.github_repo.split("/", 1)
        self.local_repo = Path(config.local_repo_path).expanduser().resolve()
        self.manager_skill = self.local_repo.parent / "skills" / "team-manager"
        self.coder_skill = self.local_repo.parent / "skills" / "team-coder"

    def emit(self, level: str, message: str, extra: Optional[Dict[str, Any]] = None) -> None:
        if self.event_cb:
            self.event_cb(level, message, extra)

    def _build_app_jwt(self) -> str:
        private_key = Path(self.config.github_private_key_path).expanduser().read_text(encoding="utf-8")
        now = datetime.now(timezone.utc)
        payload = {
            "iat": int((now - timedelta(seconds=60)).timestamp()),
            "exp": int((now + timedelta(minutes=9)).timestamp()),
            "iss": self.config.github_app_id,
        }
        return jwt.encode(payload, private_key, algorithm="RS256")

    def _github_request(
        self,
        method: str,
        api_path: str,
        token: str,
        *,
        payload: Optional[Dict[str, Any]] = None,
        params: Optional[Dict[str, Any]] = None,
        app_jwt: bool = False,
    ) -> Dict[str, Any]:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if app_jwt:
            headers["Authorization"] = f"Bearer {token}"
        else:
            headers["Authorization"] = f"Bearer {token}"

        url = f"https://api.github.com{api_path}"
        response = requests.request(method, url, headers=headers, json=payload, params=params, timeout=30)
        if response.status_code >= 400:
            raise RuntimeError(
                f"GitHub API {method} {api_path} failed ({response.status_code}): {clip_text(response.text, 500)}"
            )
        if not response.text.strip():
            return {}
        return response.json()

    def _get_installation_token(self) -> str:
        app_token = self._build_app_jwt()
        path = f"/app/installations/{self.config.github_installation_id}/access_tokens"
        body = self._github_request("POST", path, app_token, app_jwt=True)
        token = body.get("token", "")
        if not token:
            raise RuntimeError("Failed to fetch installation access token")
        return token

    def _run_local(self, command: List[str], *, redact: bool = False) -> str:
        display = " ".join(command)
        if redact:
            display = " ".join(command[:3]) + " [REDACTED_REMOTE]"
        self.emit("command", display, None)
        proc = subprocess.run(
            command,
            cwd=str(self.local_repo),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            check=False,
            timeout=self.config.command_timeout_seconds,
        )
        output = proc.stdout or ""
        if output.strip():
            self.emit("log", clip_text(output, 500), None)
        if proc.returncode != 0:
            raise RuntimeError(f"Command failed rc={proc.returncode}: {display}\n{clip_text(output, 1500)}")
        return output

    def _build_codex_exec_command(self, prompt: str, *, read_only: bool = False) -> List[str]:
        cmd: List[str] = ["codex", "exec", "--full-auto", "--skip-git-repo-check"]
        if read_only:
            cmd += ["--sandbox", "read-only"]
        if self.config.codex_model:
            cmd += ["-m", self.config.codex_model]
        if self.config.codex_reasoning_effort:
            cmd += ["-c", f'model_reasoning_effort="{self.config.codex_reasoning_effort}"']
        cmd += ["-C", str(self.local_repo), prompt]
        return cmd

    def _list_open_issues(self, token: str) -> List[Dict[str, Any]]:
        issues = self._github_request(
            "GET",
            f"/repos/{self.config.github_repo}/issues",
            token,
            params={"state": "open", "per_page": "100", "sort": "created", "direction": "asc"},
        )
        if not isinstance(issues, list):
            return []
        out: List[Dict[str, Any]] = []
        for it in issues:
            if "pull_request" in it:
                continue
            label_names = {l.get("name", "") for l in it.get("labels", [])}
            if self.config.required_label and not self.config.allow_unlabeled:
                if self.config.required_label not in label_names:
                    continue
            if "agent:skip" in label_names or "agentcompany:skip" in label_names:
                continue
            out.append(it)
        return out

    def _has_open_pr_for_issue(self, token: str, issue_number: int) -> bool:
        query = f'repo:{self.config.github_repo} is:pr is:open "Closes #{issue_number}" in:body'
        result = self._github_request("GET", "/search/issues", token, params={"q": query, "per_page": "1"})
        return int(result.get("total_count", 0)) > 0

    def _analyze_issue(self, issue: Dict[str, Any]) -> Tuple[bool, str]:
        number = issue["number"]
        title = issue.get("title", "")
        body = issue.get("body", "") or "(empty)"

        prompt = f"""Use $team-manager at {self.manager_skill}.
Assess whether this GitHub issue is suitable for an automated code fix in the current repository.

Issue #{number}
Title: {title}
Body:
{clip_text(body, 5000)}

Return this exact structure:
DECISION: ACTIONABLE or SKIP
REASON:
RISK:
IMPLEMENTATION_PLAN:
"""
        output = self._run_local(self._build_codex_exec_command(prompt, read_only=True))
        match = re.search(r"DECISION:\s*(ACTIONABLE|SKIP)", output, flags=re.IGNORECASE)
        if not match:
            return False, f"Could not parse decision from analysis output: {clip_text(output, 220)}"
        decision = match.group(1).upper()
        reason_match = re.search(r"REASON:\s*(.+)", output, flags=re.IGNORECASE)
        reason = reason_match.group(1).strip() if reason_match else "No reason provided"
        return decision == "ACTIONABLE", reason

    def _ensure_clean_git_repo(self) -> None:
        if not self.local_repo.exists():
            raise RuntimeError(f"Local repo path does not exist: {self.local_repo}")
        self._run_local(["git", "rev-parse", "--is-inside-work-tree"])
        status = self._run_local(["git", "status", "--porcelain"]).strip()
        if status:
            raise RuntimeError("Local repository has uncommitted changes. Please clean it before running issue automation.")

    def _prepare_branch(self, issue_number: int, title: str) -> str:
        self._ensure_clean_git_repo()
        base = self.config.base_branch
        self._run_local(["git", "fetch", "origin", base])
        try:
            self._run_local(["git", "switch", base])
        except RuntimeError:
            self._run_local(["git", "switch", "-c", base, "--track", f"origin/{base}"])
        self._run_local(["git", "pull", "--ff-only", "origin", base])

        stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        branch = f"agent/issue-{issue_number}-{slugify(title)}-{stamp}"
        self._run_local(["git", "switch", "-c", branch])
        return branch

    def _run_coder_for_issue(self, issue: Dict[str, Any]) -> str:
        number = issue["number"]
        title = issue.get("title", "")
        body = issue.get("body", "") or "(empty)"
        prompt = f"""Use $team-coder at {self.coder_skill}.
Implement a fix for this GitHub issue in the current repository.

Issue #{number}
Title: {title}
Body:
{clip_text(body, 5000)}

Requirements:
- Make minimal safe code changes.
- Add or update tests when practical.
- Run relevant validation commands.
- Keep all changes uncommitted.
- Return sections: Change Summary, Validation, Risk Notes.
"""
        return self._run_local(self._build_codex_exec_command(prompt))

    def _commit_changes(self, issue: Dict[str, Any]) -> str:
        status = self._run_local(["git", "status", "--porcelain"]).strip()
        if not status:
            raise RuntimeError("Coder run produced no file changes.")
        self._run_local(["git", "add", "-A"])
        title = sanitize_line(issue.get("title", "update"), 72)
        message = f"fix(issue #{issue['number']}): {title}"
        self._run_local(["git", "commit", "-m", message])
        sha = self._run_local(["git", "rev-parse", "HEAD"]).strip()
        return sha

    def _push_branch(self, token: str, branch: str) -> None:
        encoded = quote(token, safe="")
        remote_url = f"https://x-access-token:{encoded}@github.com/{self.config.github_repo}.git"
        self._run_local(["git", "push", "-u", remote_url, branch], redact=True)

    def _create_pull_request(self, token: str, issue: Dict[str, Any], branch: str, coder_output: str, analysis_reason: str) -> Dict[str, Any]:
        title = f"[AgentCompany] Fix #{issue['number']}: {sanitize_line(issue.get('title', ''), 70)}"
        pr_body = f"""Automated fix generated by AgentCompany issue bot.

Closes #{issue['number']}

## Why This Issue Was Selected
{analysis_reason}

## Agent Output Summary
{clip_text(coder_output, 6000)}
"""
        payload = {
            "title": title,
            "head": branch,
            "base": self.config.base_branch,
            "body": pr_body,
            "draft": self.config.open_draft_pr,
        }
        return self._github_request("POST", f"/repos/{self.config.github_repo}/pulls", token, payload=payload)

    def _comment_issue(self, token: str, issue_number: int, body: str) -> None:
        self._github_request(
            "POST",
            f"/repos/{self.config.github_repo}/issues/{issue_number}/comments",
            token,
            payload={"body": body},
        )

    def _process_issue(self, token: str, issue: Dict[str, Any]) -> Dict[str, Any]:
        number = issue["number"]
        title = issue.get("title", "")
        self.emit("info", f"Processing issue #{number}: {sanitize_line(title, 120)}", None)
        self._ensure_clean_git_repo()

        if self._has_open_pr_for_issue(token, number):
            return {"issue_number": number, "status": "skipped", "reason": "Open PR already exists for this issue"}

        actionable, analysis_reason = self._analyze_issue(issue)
        if not actionable:
            if self.config.comment_on_skip:
                self._comment_issue(
                    token,
                    number,
                    f"AgentCompany triage result: skipping automated PR for now.\n\nReason: {analysis_reason}",
                )
            return {"issue_number": number, "status": "skipped", "reason": analysis_reason}

        branch = self._prepare_branch(number, title)
        coder_output = self._run_coder_for_issue(issue)
        commit_sha = self._commit_changes(issue)
        self._push_branch(token, branch)
        pr = self._create_pull_request(token, issue, branch, coder_output, analysis_reason)

        pr_url = pr.get("html_url", "")
        self._comment_issue(
            token,
            number,
            f"AgentCompany opened an automated PR for this issue: {pr_url}\n\nCommit: `{commit_sha}`",
        )
        return {
            "issue_number": number,
            "status": "opened_pr",
            "branch": branch,
            "commit": commit_sha,
            "pr_url": pr_url,
        }

    def run_once(self) -> IssueRunResult:
        run_started = utc_now()
        token = self._get_installation_token()
        issues = self._list_open_issues(token)
        selected = issues[: self.config.max_issues_per_run]
        self.emit("info", f"Scanned {len(issues)} candidate issues, selected {len(selected)}", None)

        result = IssueRunResult(
            run_started_at=run_started,
            run_finished_at=run_started,
            scanned_issues=len(issues),
            selected_issues=len(selected),
        )

        for issue in selected:
            try:
                item = self._process_issue(token, issue)
                if item.get("status") == "opened_pr":
                    result.opened_prs.append(item)
                else:
                    result.skipped.append(item)
            except Exception as exc:
                msg = sanitize_line(str(exc), 450)
                self.emit("error", f"Issue #{issue.get('number')} failed: {msg}", None)
                result.errors.append({"issue_number": issue.get("number"), "error": msg})
                try:
                    self._run_local(["git", "switch", self.config.base_branch])
                except Exception:
                    pass

        result.run_finished_at = utc_now()
        return result


class IssueBotService:
    def __init__(self, config: Optional[IssueBotConfig], missing_env: List[str]):
        self._config = config
        self._missing_env = missing_env
        self._lock = threading.Lock()
        self._events: List[Dict[str, Any]] = []
        self._max_events = 1500
        self._running = False
        self._last_error = ""
        self._last_result: Optional[Dict[str, Any]] = None
        self._last_run_started_at = ""
        self._last_run_finished_at = ""
        self._scheduler_enabled = False
        self._interval_seconds = config.interval_seconds if config else 900
        self._stop_event = threading.Event()
        self._scheduler_thread: Optional[threading.Thread] = None
        self._worker_thread: Optional[threading.Thread] = None

        self._bot = IssueBot(config, self._append_event) if config else None
        if config and config.schedule_enabled:
            self.start_scheduler()

    @classmethod
    def from_env(cls) -> "IssueBotService":
        cfg, missing = IssueBotConfig.from_env()
        return cls(cfg, missing)

    def _append_event(self, level: str, message: str, extra: Optional[Dict[str, Any]] = None) -> None:
        item: Dict[str, Any] = {"ts": utc_now(), "level": level, "message": sanitize_line(message, 500)}
        if extra:
            item["extra"] = extra
        with self._lock:
            self._events.append(item)
            if len(self._events) > self._max_events:
                self._events = self._events[-self._max_events :]

    def set_interval(self, seconds: int) -> None:
        with self._lock:
            self._interval_seconds = max(60, seconds)

    def status_snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "configured": self._config is not None,
                "missing_env": list(self._missing_env),
                "running": self._running,
                "scheduler_enabled": self._scheduler_enabled,
                "interval_seconds": self._interval_seconds,
                "last_error": self._last_error,
                "last_run_started_at": self._last_run_started_at,
                "last_run_finished_at": self._last_run_finished_at,
                "last_result": self._last_result,
                "events": list(self._events[-120:]),
            }

    def _run_once_worker(self, trigger: str) -> None:
        with self._lock:
            self._running = True
            self._last_error = ""
            self._last_run_started_at = utc_now()
        self._append_event("info", f"Issue bot run started ({trigger})", None)
        try:
            if not self._bot:
                raise RuntimeError("Issue bot is not configured")
            result = self._bot.run_once()
            summary = {
                "run_started_at": result.run_started_at,
                "run_finished_at": result.run_finished_at,
                "scanned_issues": result.scanned_issues,
                "selected_issues": result.selected_issues,
                "opened_prs": result.opened_prs,
                "skipped": result.skipped,
                "errors": result.errors,
            }
            with self._lock:
                self._last_result = summary
                self._last_run_finished_at = result.run_finished_at
            self._append_event(
                "info",
                f"Issue bot run finished: opened_prs={len(result.opened_prs)}, skipped={len(result.skipped)}, errors={len(result.errors)}",
                None,
            )
        except Exception as exc:
            with self._lock:
                self._last_error = sanitize_line(str(exc), 500)
                self._last_run_finished_at = utc_now()
            self._append_event("error", f"Issue bot run failed: {exc}", None)
        finally:
            with self._lock:
                self._running = False

    def trigger_once_async(self, trigger: str = "manual") -> Tuple[bool, str]:
        if not self._config:
            return False, f"Issue bot is not configured: {', '.join(self._missing_env)}"
        with self._lock:
            if self._running:
                return False, "Issue bot is already running"
            self._worker_thread = threading.Thread(target=self._run_once_worker, args=(trigger,), daemon=True)
            self._worker_thread.start()
        return True, "started"

    def _scheduler_loop(self) -> None:
        self._append_event("info", "Issue bot scheduler loop started", None)
        immediate = True
        while not self._stop_event.is_set():
            if not immediate:
                with self._lock:
                    wait_s = self._interval_seconds
                if self._stop_event.wait(wait_s):
                    break
            immediate = False
            started, msg = self.trigger_once_async("scheduled")
            if not started:
                self._append_event("warn", f"Scheduled run skipped: {msg}", None)
        self._append_event("info", "Issue bot scheduler loop stopped", None)

    def start_scheduler(self) -> Tuple[bool, str]:
        if not self._config:
            return False, f"Issue bot is not configured: {', '.join(self._missing_env)}"
        with self._lock:
            if self._scheduler_enabled and self._scheduler_thread and self._scheduler_thread.is_alive():
                return True, "scheduler_already_running"
            self._scheduler_enabled = True
            self._stop_event.clear()
            self._scheduler_thread = threading.Thread(target=self._scheduler_loop, daemon=True)
            self._scheduler_thread.start()
        return True, "scheduler_started"

    def stop(self) -> None:
        self._stop_event.set()
        thread = self._scheduler_thread
        if thread and thread.is_alive():
            thread.join(timeout=2)
        self._scheduler_thread = None
        with self._lock:
            self._scheduler_enabled = False
