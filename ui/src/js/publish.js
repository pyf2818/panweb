// ---------- 发布任务：跨视图轮询、幂等提交与可恢复状态 ----------
function pubTaskBusy() {
  return !!pubTask && PUB_BUSY_STATES.includes(pubTask.state);
}

const PUB_POLL_TIMEOUT_MS = 20 * 60 * 1000;

function pubRequestId() {
  if (window.crypto && typeof window.crypto.randomUUID === "function")
    return window.crypto.randomUUID();
  return Date.now().toString(36) + "-" + Math.random().toString(36).slice(2) + "-" +
    Math.random().toString(36).slice(2);
}

function renderPubTask() {
  const bar = document.getElementById("pub-taskbar");
  if (!bar) return;
  bar.hidden = !pubTask;
  if (!pubTask) return;
  const task = pubTask;
  const text = document.getElementById("pub-taskbar-text");
  const action = document.getElementById("pub-taskbar-action");
  const close = document.getElementById("pub-taskbar-close");
  bar.dataset.state = task.state;
  if (task.state === "preparing") text.textContent = "正在准备发布内容…";
  else if (task.state === "submitting")
    text.textContent = task.submitError ? "提交结果未确认，可安全重试" : "正在提交发布任务…";
  else if (task.state === "running") text.textContent = task.label + " · " + (task.step || "处理中…");
  else if (task.state === "succeeded") text.textContent = task.label + " · 已完成";
  else if (task.state === "lost") text.textContent = task.label + " · 控制台重启后任务状态丢失";
  else text.textContent = task.label + " · 失败";
  action.hidden = false;
  action.textContent = task.state === "submitting" && task.submitError ? "重试提交"
    : task.mode === "form" ? "查看进度" : "查看结果";
  close.hidden = pubTaskBusy();
  const cancel = document.getElementById("pub-cancel");
  if (cancel) cancel.textContent = pubTaskBusy() ? "返回（后台继续）" : "取消";
  const back = document.getElementById("stage-back");
  if (back) back.textContent = pubTaskBusy() ? "返回（后台继续）" : "返回预览";
}

function showPublishTask() {
  if (!pubTask) return;
  switchPage("apps");
  if (pubTask.mode === "form") {
    pubTab = pubTask.tab;
    switchTab(pubTab, true);
    openStageCreate();
    renderPubFeedback(pubTask);
  } else {
    renderBackgroundPubTask(pubTask);
  }
}

function dismissPubTask() {
  if (!pubTask || pubTaskBusy()) return;
  pubTask = null;
  setCommandBusy(commandBusy);
  renderPubTask();
  resetPubFeedback();
}

function createPubTask(state, options) {
  const task = Object.assign({
    state, requestId: pubRequestId(), jobId: null, step: "准备中…", steps: [],
    error: null, submitError: null, inFlight: false, result: null
  }, options || {});
  pubTask = task;
  setCommandBusy(commandBusy);
  renderPubTask();
  return task;
}

async function startPublishJob(path, body, options) {
  if (pubTaskBusy()) { showPublishTask(); return false; }
  const task = createPubTask("submitting", Object.assign({}, options, {path, body}));
  if (task.mode === "form") renderPubFeedback(task);
  else renderBackgroundPubTask(task);
  return submitPublishTask(task);
}

async function retryPubTask() {
  if (!pubTask || (pubTask.state !== "submitting" && pubTask.state !== "preparing") ||
      !pubTask.submitError) return;
  return submitPublishTask(pubTask);
}

async function submitPublishTask(task) {
  if (!currentPubTask(task) || task.inFlight || task.state === "running") return false;
  task.inFlight = true;
  task.submitError = null;
  task.state = "submitting";
  task.step = "正在提交…";
  setCommandBusy(commandBusy);
  renderPubTask();
  if (task.mode === "form") renderPubFeedback(task);
  else renderBackgroundPubTask(task);
  const payload = Object.assign({}, task.body, {async: true, request_id: task.requestId});
  const d = await api(task.path, payload);
  task.inFlight = false;
  if (!currentPubTask(task)) return false;
  if (!d.ok) {
    if (d.error && d.error.type === "network") {
      task.submitError = d.error;
      task.step = "连接中断，等待重试";
      renderPubTask();
      if (task.mode === "form") renderPubFeedback(task);
      else renderBackgroundPubTask(task);
      return false;
    }
    finishPubTask(task, "failed", d.error || {message: "发布任务未能启动"});
    return false;
  }
  if (!d.data || !d.data.job) {
    finishPubTask(task, "succeeded", null, d.data || {});
    return true;
  }
  task.jobId = d.data.job;
  task.state = "running";
  task.step = "任务已启动";
  setCommandBusy(commandBusy);
  renderPubTask();
  if (task.mode === "form") renderPubFeedback(task);
  else renderBackgroundPubTask(task);
  return pollPublish(task);
}

function currentPubTask(task) {
  return !!task && !["succeeded", "failed", "lost", "cancelled"].includes(task.state);
}

async function pollPublish(task) {
  const startedAt = Date.now();
  let failures = 0;
  while (currentPubTask(task)) {
    const d = await api("/api/job?id=" + encodeURIComponent(task.jobId));
    if (!currentPubTask(task)) return false;
    if (!d.ok) {
      const err = d.error || {};
      if (err.type === "not_found") {
        finishPubTask(task, "lost", {message: err.message || "任务状态已丢失",
          hint: "控制台可能已重启；请检查应用状态后再决定是否重新发布。"});
        return false;
      }
      failures += 1;
      task.step = "连接中断，正在重连（" + failures + "）…";
      renderPubTask();
      if (task.mode === "form") showPubProgress(task);
      else renderBackgroundPubTask(task);
      await sleep(Math.min(1000 * Math.pow(2, failures - 1), 15000));
      continue;
    }
    failures = 0;
    if (Date.now() - startedAt > PUB_POLL_TIMEOUT_MS) {
      finishPubTask(task, "failed", {message: "任务处理超时",
        hint: "发布任务长时间没有完成；请检查应用状态后重试。"});
      return false;
    }
    const job = d.data || {};
    task.step = job.step || task.step;
    task.steps = Array.isArray(job.steps) ? job.steps.slice() : task.steps;
    task.done = !!job.done;
    renderPubTask();
    if (task.mode === "form") showPubProgress(task);
    else renderBackgroundPubTask(task);
    if (!job.done) {
      await sleep(700);
      continue;
    }
    if (job.ok) finishPubTask(task, "succeeded", null, job.result || {});
    else finishPubTask(task, "failed", job.error || {message: "发布失败"});
    return !!job.ok;
  }
  return false;
}

function finishPubTask(task, state, error, result) {
  if (!currentPubTask(task)) return;
  task.state = state;
  task.error = error;
  task.result = result || null;
  task.inFlight = false;
  if (pubTask === task) {
    setCommandBusy(commandBusy);
    renderPubTask();
  }
  if (state === "succeeded") {
    if (task.mode === "form") pubDone(task, task.result || {});
    else if (task.onSuccess) task.onSuccess(task.result || {}, task);
  } else {
    if (task.mode === "form") renderPubFeedback(task);
    else {
      renderBackgroundPubTask(task);
      if (task.onError) task.onError(task.error || {}, task);
    }
  }
}

function renderBackgroundPubTask(task) {
  if (task.state === "failed" || task.state === "lost") {
    const err = task.error || {};
    return addError(err.message || "任务失败", err.hint || "可查看应用状态后重试");
  }
  stageNote('<span class="sn-step">◌ ' + esc(task.label || "发布任务") + " · " +
    esc(task.step || "处理中…") + "</span>");
  announce(task.label + "，" + (task.step || "处理中"));
}

function renderPubFeedback(task) {
  const btn = document.getElementById("pub-btn");
  if (!btn || !task) return;
  hidePubError();
  const box = document.getElementById("pub-progress");
  if (box) box.hidden = true;
  btn.disabled = pubTaskBusy();
  btn.textContent = task.tab === "project" ? "启动并发布"
    : task.tab === "cloud" ? "上传并托管" : "发布";
  if (task.state === "submitting" && task.submitError) {
    pubFail(task.submitError, true);
  } else if (task.state === "preparing" || task.state === "submitting" || task.state === "running") {
    showPubProgress(task);
    btn.textContent = task.state === "preparing" ? "正在读取文件…"
      : task.state === "submitting" ? "正在提交…" : (task.step || "处理中…");
  } else if (task.state === "failed" || task.state === "lost") {
    pubFail(task.error || {message: "任务状态丢失"}, false);
  }
}

function showPubProgress(job) {
  const box = document.getElementById("pub-progress");
  const steps = job.steps || [];
  const wasHidden = box.hidden;
  document.getElementById("pub-step").textContent = job.step || "准备中…";
  box.hidden = false;
  box.classList.toggle("done", !!job.done);
  const done = job.done ? steps : steps.slice(0, -1);
  document.getElementById("pub-steps").innerHTML = done.map(s =>
    '<li class="done">' + esc(s) + '</li>').join("");
  if (wasHidden) revealFeedback(box);
}
function revealFeedback(box) {
  if (!box || box.hidden) return;
  try { box.scrollIntoView({block: "center", behavior: "smooth"}); } catch (e) {}
}
function pubFail(err, submitRetry) {
  const btn = document.getElementById("pub-btn");
  btn.disabled = pubTaskBusy();
  btn.textContent = pubTab === "project" ? "启动并发布" : pubTab === "cloud" ? "上传并托管" : "发布";
  const box = document.getElementById("pub-error");
  const msg = err && err.message ? err.message : "发布失败";
  const hint = err && err.hint ? err.hint : "";
  const extra = err && (err.type === "port_not_serving" || err.type === "ambiguous_port")
    ? '<button class="btn btn-sm" onclick="switchTab(\'project\')">去启动项目</button>' +
      '<button class="btn btn-sm" onclick="switchTab(\'port\');loadPublishOptions()">重新扫描</button>'
    : "";
  const retry = submitRetry ? "retryPubTask()" : "doPublish()";
  box.innerHTML = '<div class="pe-title">' + esc(msg) + '</div>' +
    (hint ? '<div class="pe-hint">' + esc(hint) + '</div>' : "") +
    '<div class="pe-actions"><button class="btn btn-sm btn-primary" onclick="' + retry + '">重试</button>' + extra + '</div>';
  box.hidden = false;
  document.getElementById("pub-progress").hidden = true;
  revealFeedback(box);
}
function pubDone(task, data) {
  if (!task || task.state !== "succeeded" || task.mode !== "form") return;
  const pinEl = document.getElementById("in-pin");
  if (pinEl) pinEl.value = "";
  const entryId = data && (data.id || (data.entry && data.entry.id)) || null;
  stageBack();
  toast("已发布：" + (data.share_url || data.url || entryId || "完成"));
  stageAfterPublish(entryId, data);
}
