const state = {
  notes: [],
  selected: new Set(),
  sessionId: null,
  currentQuestion: null,
  feedbackPending: false,
  health: null,
};

const $ = (selector) => document.querySelector(selector);
const views = [
  "emptyState",
  "loadingState",
  "lessonView",
  "quizView",
  "summaryView",
  "errorState",
];

function showView(id) {
  for (const view of views) {
    $(`#${view}`).classList.toggle("is-hidden", view !== id);
  }
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  let payload;
  try {
    payload = await response.json();
  } catch {
    throw new Error(`服务返回了非 JSON 内容（HTTP ${response.status}）`);
  }
  if (!response.ok || payload.ok === false) {
    throw new Error(payload.error || `请求失败（HTTP ${response.status}）`);
  }
  return payload;
}

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function inlineMarkdown(value) {
  let text = escapeHtml(value);
  text = text.replace(/`([^`]+)`/g, "<code>$1</code>");
  text = text.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  text = text.replace(/\*([^*]+)\*/g, "<em>$1</em>");
  text = text.replace(/\[([^\]]+)\]\((https?:\/\/[^)]+)\)/g, '<a href="$2" target="_blank" rel="noreferrer">$1</a>');
  text = text.replace(/\[\[([^\]]+)\]\]/g, "<code>$1</code>");
  return text;
}

function renderMarkdown(markdown) {
  const lines = String(markdown || "").split(/\r?\n/);
  const html = [];
  let listType = null;
  let inCode = false;
  let codeLines = [];

  const closeList = () => {
    if (listType) {
      html.push(`</${listType}>`);
      listType = null;
    }
  };

  for (const rawLine of lines) {
    const line = rawLine.trimEnd();
    if (line.trim().startsWith("```")) {
      closeList();
      if (inCode) {
        html.push(`<pre><code>${escapeHtml(codeLines.join("\n"))}</code></pre>`);
        codeLines = [];
        inCode = false;
      } else {
        inCode = true;
      }
      continue;
    }
    if (inCode) {
      codeLines.push(rawLine);
      continue;
    }
    if (!line.trim()) {
      closeList();
      continue;
    }
    const heading = line.match(/^(#{1,3})\s+(.+)$/);
    if (heading) {
      closeList();
      const level = heading[1].length;
      html.push(`<h${level}>${inlineMarkdown(heading[2])}</h${level}>`);
      continue;
    }
    if (/^>\s?/.test(line)) {
      closeList();
      html.push(`<blockquote>${inlineMarkdown(line.replace(/^>\s?/, ""))}</blockquote>`);
      continue;
    }
    const unordered = line.match(/^\s*[-*]\s+(.+)$/);
    if (unordered) {
      if (listType !== "ul") {
        closeList();
        html.push("<ul>");
        listType = "ul";
      }
      html.push(`<li>${inlineMarkdown(unordered[1])}</li>`);
      continue;
    }
    const ordered = line.match(/^\s*\d+[.)]\s+(.+)$/);
    if (ordered) {
      if (listType !== "ol") {
        closeList();
        html.push("<ol>");
        listType = "ol";
      }
      html.push(`<li>${inlineMarkdown(ordered[1])}</li>`);
      continue;
    }
    closeList();
    html.push(`<p>${inlineMarkdown(line)}</p>`);
  }
  closeList();
  if (inCode) {
    html.push(`<pre><code>${escapeHtml(codeLines.join("\n"))}</code></pre>`);
  }
  return html.join("");
}

function toast(message) {
  const element = $("#toast");
  element.textContent = message;
  element.classList.add("visible");
  window.clearTimeout(toast.timer);
  toast.timer = window.setTimeout(() => element.classList.remove("visible"), 3000);
}

async function loadHealth() {
  const pill = $("#statusPill");
  const text = $("#statusText");
  pill.classList.remove("ok", "error");
  try {
    const data = await api("/api/health");
    state.health = data;
    const config = data.config;
    $("#vaultLabel").textContent = config.vault_exists ? config.vault : "Vault 路径不可用";
    if (data.ollama.ok) {
      pill.classList.add("ok");
      text.textContent = `${data.ollama.current_model} · 本地在线`;
    } else {
      pill.classList.add("error");
      text.textContent = "Ollama 未连接";
    }
    fillSettings(data);
  } catch (error) {
    pill.classList.add("error");
    text.textContent = "本地应用异常";
    throw error;
  }
}

async function loadNotes(query = "") {
  const list = $("#noteList");
  if (!state.notes.length) {
    list.innerHTML = '<div class="note-empty">正在读取笔记…</div>';
  }
  try {
    const data = await api(`/api/notes?q=${encodeURIComponent(query)}`);
    state.notes = data.notes;
    renderNotes();
  } catch (error) {
    list.innerHTML = `<div class="note-empty">${escapeHtml(error.message)}</div>`;
  }
}

function renderNotes() {
  const list = $("#noteList");
  if (!state.notes.length) {
    list.innerHTML = '<div class="note-empty">没有找到匹配的 Markdown 笔记</div>';
    return;
  }
  list.innerHTML = state.notes
    .map((note) => {
      const selected = state.selected.has(note.path);
      return `
        <button class="note-item ${selected ? "selected" : ""}" data-path="${escapeHtml(note.path)}" type="button">
          <span class="note-check">${selected ? "✓" : ""}</span>
          <span>
            <span class="note-name">${escapeHtml(note.name)}</span>
            <span class="note-path">${escapeHtml(note.path)}</span>
          </span>
        </button>
      `;
    })
    .join("");
  for (const item of list.querySelectorAll(".note-item")) {
    item.addEventListener("click", () => toggleNote(item.dataset.path));
  }
  $("#selectionCount").textContent = String(state.selected.size);
}

function toggleNote(path) {
  if (state.selected.has(path)) {
    state.selected.delete(path);
  } else {
    state.selected.add(path);
  }
  renderNotes();
}

async function startSession() {
  if (!state.selected.size) {
    toast("请先从左侧选择至少一篇笔记");
    return;
  }
  const button = $("#startButton");
  button.disabled = true;
  showView("loadingState");
  $("#loadingTitle").textContent = "读取笔记并建立知识地图";
  $("#loadingDetail").textContent = "本地模型正在提炼概念、关系与边界。长笔记通常需要几十秒。";
  try {
    const data = await api("/api/session/start", {
      method: "POST",
      body: JSON.stringify({
        source_files: [...state.selected],
        focus: $("#focusInput").value.trim(),
        question_count: Number($("#questionCount").value),
      }),
    });
    state.sessionId = data.session_id;
    $("#lessonTitle").textContent = data.lesson_title;
    $("#lessonBody").innerHTML = renderMarkdown(data.lesson_markdown);
    $("#sourceStrip").innerHTML = data.source_files
      .map((path) => `<span class="source-chip">${escapeHtml(path)}</span>`)
      .join("");
    showView("lessonView");
    window.scrollTo({ top: 0, behavior: "smooth" });
  } catch (error) {
    showError(error.message);
  } finally {
    button.disabled = false;
  }
}

async function beginQuiz() {
  const button = $("#beginQuizButton");
  button.disabled = true;
  button.textContent = "正在准备…";
  try {
    const data = await api("/api/session/begin", {
      method: "POST",
      body: JSON.stringify({ session_id: state.sessionId }),
    });
    state.currentQuestion = data.question;
    showQuestion(data.question);
  } catch (error) {
    showError(error.message);
  } finally {
    button.disabled = false;
    button.textContent = "开始闭卷测验";
  }
}

function showQuestion(question) {
  state.currentQuestion = question;
  state.feedbackPending = false;
  $("#quizProgress").textContent = `题目 ${question.index} / ${question.total}`;
  $("#difficultyChip").textContent = question.difficulty;
  $("#questionType").textContent = question.question_type;
  $("#questionConcept").textContent = question.concept_title;
  $("#questionText").textContent = question.question;
  $("#answerInput").value = "";
  $("#answerInput").disabled = false;
  $("#submitAnswerButton").disabled = false;
  $("#hintButton").disabled = false;
  $("#hintBox").classList.add("is-hidden");
  $("#hintBox").textContent = "";
  $("#feedbackCard").classList.add("is-hidden");
  showView("quizView");
  window.scrollTo({ top: 0, behavior: "smooth" });
  window.setTimeout(() => $("#answerInput").focus(), 250);
}

async function submitAnswer() {
  if (state.feedbackPending) return;
  const answer = $("#answerInput").value.trim();
  if (!answer) {
    toast("先写下你的回答，也可以写“我不知道”");
    return;
  }
  const button = $("#submitAnswerButton");
  button.disabled = true;
  button.textContent = "正在评价…";
  $("#answerInput").disabled = true;
  $("#hintButton").disabled = true;
  try {
    const data = await api("/api/session/answer", {
      method: "POST",
      body: JSON.stringify({ session_id: state.sessionId, answer }),
    });
    state.feedbackPending = true;
    const feedback = data.feedback;
    $("#gradeChip").textContent = feedback.grade;
    $("#verdictText").textContent = feedback.verdict;
    $("#feedbackText").textContent = feedback.feedback;
    $("#modelAnswerText").textContent = feedback.model_answer;
    $("#nextButton").textContent = data.complete ? "完成本次学习" : "下一题";
    $("#nextButton").dataset.complete = String(data.complete);
    $("#feedbackCard").classList.remove("is-hidden");
    window.setTimeout(
      () => $("#feedbackCard").scrollIntoView({ behavior: "smooth", block: "nearest" }),
      120,
    );
  } catch (error) {
    $("#answerInput").disabled = false;
    $("#hintButton").disabled = false;
    toast(error.message);
  } finally {
    button.disabled = false;
    button.textContent = "提交回答";
  }
}

async function requestHint() {
  const button = $("#hintButton");
  button.disabled = true;
  try {
    const data = await api("/api/session/hint", {
      method: "POST",
      body: JSON.stringify({ session_id: state.sessionId }),
    });
    $("#hintBox").textContent = `提示 ${data.hint_level}/3：${data.hint}`;
    $("#hintBox").classList.remove("is-hidden");
  } catch (error) {
    toast(error.message);
  } finally {
    button.disabled = false;
  }
}

async function nextOrFinish() {
  const button = $("#nextButton");
  const complete = button.dataset.complete === "true";
  button.disabled = true;
  button.textContent = complete ? "正在保存…" : "正在载入…";
  try {
    if (complete) {
      const data = await api("/api/session/finish", {
        method: "POST",
        body: JSON.stringify({ session_id: state.sessionId }),
      });
      $("#summaryText").textContent = `会话已写入 ${data.store}，下次到期复习会由本地调度器安排。`;
      showView("summaryView");
    } else {
      const data = await api("/api/session/next", {
        method: "POST",
        body: JSON.stringify({ session_id: state.sessionId }),
      });
      showQuestion(data.question);
    }
  } catch (error) {
    toast(error.message);
  } finally {
    button.disabled = false;
    button.textContent = complete ? "完成本次学习" : "下一题";
  }
}

function showError(message) {
  $("#errorText").textContent = message;
  showView("errorState");
  toast(message);
}

function resetSession() {
  state.sessionId = null;
  state.currentQuestion = null;
  state.feedbackPending = false;
  showView("emptyState");
  window.scrollTo({ top: 0, behavior: "smooth" });
}

function fillSettings(health) {
  const config = health.config;
  $("#settingsVault").value = config.vault || "";
  $("#settingsOllamaUrl").value = config.ollama_url || "";
  $("#settingsMaxChars").value = config.max_source_chars || 16000;
  const select = $("#settingsModel");
  const models = health.ollama.models?.length
    ? health.ollama.models
    : [config.model];
  select.innerHTML = [...new Set([...models, config.model])]
    .filter(Boolean)
    .map((model) => `<option value="${escapeHtml(model)}">${escapeHtml(model)}</option>`)
    .join("");
  select.value = config.model;
}

async function saveSettings() {
  const button = $("#saveSettingsButton");
  button.disabled = true;
  try {
    await api("/api/config", {
      method: "POST",
      body: JSON.stringify({
        vault: $("#settingsVault").value.trim(),
        ollama_url: $("#settingsOllamaUrl").value.trim(),
        model: $("#settingsModel").value,
        max_source_chars: Number($("#settingsMaxChars").value),
        store_folder: state.health?.config?.store_folder || "Learning Review",
        request_timeout_seconds: state.health?.config?.request_timeout_seconds || 300,
      }),
    });
    $("#settingsDialog").close();
    state.notes = [];
    state.selected.clear();
    await loadHealth();
    await loadNotes($("#noteSearch").value.trim());
    toast("设置已保存");
  } catch (error) {
    toast(error.message);
  } finally {
    button.disabled = false;
  }
}

function bindEvents() {
  let searchTimer;
  $("#noteSearch").addEventListener("input", (event) => {
    window.clearTimeout(searchTimer);
    searchTimer = window.setTimeout(() => loadNotes(event.target.value.trim()), 220);
  });
  $("#startButton").addEventListener("click", startSession);
  $("#beginQuizButton").addEventListener("click", beginQuiz);
  $("#submitAnswerButton").addEventListener("click", submitAnswer);
  $("#hintButton").addEventListener("click", requestHint);
  $("#nextButton").addEventListener("click", nextOrFinish);
  $("#finishButton").addEventListener("click", resetSession);
  $("#newSessionButton").addEventListener("click", resetSession);
  $("#restartButton").addEventListener("click", resetSession);
  $("#retryButton").addEventListener("click", resetSession);
  $("#settingsButton").addEventListener("click", () => $("#settingsDialog").showModal());
  $("#saveSettingsButton").addEventListener("click", saveSettings);
  $("#statusPill").addEventListener("click", async () => {
    try {
      await loadHealth();
      toast(state.health?.ollama?.ok ? "本地模型连接正常" : "Ollama 未连接");
    } catch (error) {
      toast(error.message);
    }
  });
  $("#answerInput").addEventListener("keydown", (event) => {
    if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
      submitAnswer();
    }
  });
}

async function init() {
  bindEvents();
  try {
    await loadHealth();
    await loadNotes();
  } catch (error) {
    showError(error.message);
  }
}

init();
