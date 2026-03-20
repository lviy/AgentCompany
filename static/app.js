const els = {
  repoPath: document.getElementById('repoPath'),
  prompt: document.getElementById('prompt'),
  maxRounds: document.getElementById('maxRounds'),
  baseBranch: document.getElementById('baseBranch'),
  startBtn: document.getElementById('startBtn'),
  status: document.getElementById('status'),
  taskMeta: document.getElementById('taskMeta'),
  managerSummary: document.getElementById('managerSummary'),
  logs: document.getElementById('logs'),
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
