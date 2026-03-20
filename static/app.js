const els = {
  repoPath: document.getElementById('repoPath'),
  prompt: document.getElementById('prompt'),
  maxRounds: document.getElementById('maxRounds'),
  baseBranch: document.getElementById('baseBranch'),
  startBtn: document.getElementById('startBtn'),
  runIssueBotBtn: document.getElementById('runIssueBotBtn'),
  status: document.getElementById('status'),
  taskMeta: document.getElementById('taskMeta'),
  managerSummary: document.getElementById('managerSummary'),
  logs: document.getElementById('logs'),
  issueBotStatus: document.getElementById('issueBotStatus'),
  issueBotResult: document.getElementById('issueBotResult'),
};

let currentTaskId = null;
let pollTimer = null;

function setStatus(text, state = 'idle') {
  els.status.textContent = text;
  els.status.className = `status ${state}`;
}

function renderTask(task) {
  els.taskMeta.textContent = `task_id=${task.task_id} | status=${task.status} | repo=${task.repo_path} | rounds=${task.rounds.length}/${task.max_rounds}`;
  els.managerSummary.textContent = task.manager_summary || '(waiting)';

  const lines = task.events.map((e) => {
    return `[${e.ts}] [${e.agent}] [${e.kind}] ${e.message}`;
  });
  els.logs.textContent = lines.join('\n');
  els.logs.scrollTop = els.logs.scrollHeight;

  if (task.status === 'completed') {
    setStatus(`Completed (${task.accepted ? 'ACCEPT' : 'ROUND_LIMIT_REACHED'})`, 'completed');
    stopPolling();
    els.startBtn.disabled = false;
  } else if (task.status === 'failed') {
    setStatus(`Failed: ${task.error || 'unknown error'}`, 'failed');
    stopPolling();
    els.startBtn.disabled = false;
  } else {
    setStatus(`Running task ${task.task_id}`, 'running');
  }
}

async function fetchTask(taskId) {
  const resp = await fetch(`/api/tasks/${taskId}`);
  if (!resp.ok) {
    throw new Error(`fetch task failed: ${resp.status}`);
  }
  return await resp.json();
}

function startPolling(taskId) {
  stopPolling();
  pollTimer = setInterval(async () => {
    try {
      const task = await fetchTask(taskId);
      renderTask(task);
    } catch (err) {
      setStatus(`Polling error: ${err.message}`, 'failed');
      stopPolling();
      els.startBtn.disabled = false;
    }
  }, 1500);
}

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
}

function renderIssueBotStatus(status) {
  if (!status || !status.configured) {
    const missing = (status && status.missing_env && status.missing_env.length)
      ? status.missing_env.join(', ')
      : 'missing configuration';
    els.issueBotStatus.textContent = `Not configured: ${missing}`;
    return;
  }

  const runState = status.running ? 'running' : 'idle';
  const scheduler = status.scheduler_enabled ? `enabled (${status.interval_seconds}s)` : 'disabled';
  const lastRun = status.last_run_finished_at || 'never';
  const lastError = status.last_error ? ` | last_error=${status.last_error}` : '';
  els.issueBotStatus.textContent = `configured | run_state=${runState} | scheduler=${scheduler} | last_run=${lastRun}${lastError}`;

  if (status.last_result) {
    const r = status.last_result;
    els.issueBotResult.textContent = `last_result: scanned=${r.scanned_issues}, selected=${r.selected_issues}, opened_prs=${(r.opened_prs || []).length}, skipped=${(r.skipped || []).length}, errors=${(r.errors || []).length}`;
  } else {
    els.issueBotResult.textContent = 'last_result: (none)';
  }
}

async function refreshIssueBotStatus() {
  try {
    const resp = await fetch('/api/issue-bot/status');
    if (!resp.ok) {
      throw new Error(`HTTP ${resp.status}`);
    }
    const status = await resp.json();
    renderIssueBotStatus(status);
  } catch (err) {
    els.issueBotStatus.textContent = `Issue bot status fetch failed: ${err.message}`;
  }
}

async function runIssueBotOnce() {
  els.runIssueBotBtn.disabled = true;
  try {
    const resp = await fetch('/api/issue-bot/run-once', { method: 'POST' });
    const data = await resp.json();
    if (!resp.ok) {
      throw new Error(data.message || data.error || `HTTP ${resp.status}`);
    }
    els.issueBotResult.textContent = `Issue bot triggered: ${data.message}`;
    renderIssueBotStatus(data.issue_bot);
  } catch (err) {
    els.issueBotResult.textContent = `Issue bot trigger failed: ${err.message}`;
  } finally {
    els.runIssueBotBtn.disabled = false;
  }
}

async function createTask() {
  const prompt = els.prompt.value.trim();
  const repoPath = els.repoPath.value.trim();
  const maxRounds = Number(els.maxRounds.value || 3);
  const baseBranch = els.baseBranch.value.trim() || 'main';

  if (!prompt) {
    setStatus('Prompt is required', 'failed');
    return;
  }
  if (!repoPath) {
    setStatus('Repository path is required', 'failed');
    return;
  }

  els.startBtn.disabled = true;
  setStatus('Creating task...', 'running');
  els.logs.textContent = '';
  els.managerSummary.textContent = '(waiting)';

  try {
    const resp = await fetch('/api/tasks', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        prompt,
        repo_path: repoPath,
        max_rounds: maxRounds,
        base_branch: baseBranch,
      }),
    });

    const data = await resp.json();
    if (!resp.ok) {
      throw new Error(data.error || `HTTP ${resp.status}`);
    }

    currentTaskId = data.task_id;
    setStatus(`Task ${currentTaskId} started`, 'running');
    startPolling(currentTaskId);
  } catch (err) {
    setStatus(`Create task failed: ${err.message}`, 'failed');
    els.startBtn.disabled = false;
  }
}

els.startBtn.addEventListener('click', createTask);
els.runIssueBotBtn.addEventListener('click', runIssueBotOnce);
refreshIssueBotStatus();
setInterval(refreshIssueBotStatus, 5000);
