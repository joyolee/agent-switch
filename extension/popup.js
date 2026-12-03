const BASE_URL = "http://127.0.0.1:18765";

const statusBadge = document.getElementById("statusBadge");
const queryInput = document.getElementById("queryInput");
const goBtn = document.getElementById("goBtn");
const syncBtn = document.getElementById("syncBtn");
const feedback = document.getElementById("feedback");
const sessionList = document.getElementById("sessionList");

async function loadState() {
  try {
    const res = await fetch(`${BASE_URL}/sessions?limit=25`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    statusBadge.textContent = `Connected (${data.ws_clients || 0} ws)`;
    statusBadge.classList.add("ok");
    renderSessions(data.sessions || []);
    const stats = data.stats || {};
    feedback.textContent = `Running: ${stats.running || 0} · Done: ${stats.done || 0} · Total: ${stats.total || 0}`;
  } catch (err) {
    statusBadge.textContent = "Bridge Offline";
    statusBadge.classList.remove("ok");
    feedback.textContent = "Start AgentSwitch locally (127.0.0.1:18765).";
    sessionList.innerHTML = "";
  }
}

function renderSessions(sessions) {
  sessionList.innerHTML = "";
  if (!sessions.length) {
    sessionList.innerHTML = `<div class="feedback">No tracked sessions yet. Click Sync.</div>`;
    return;
  }

  for (const s of sessions.slice(0, 15)) {
    const card = document.createElement("div");
    card.className = "card";
    const status = (s.status || "idle").toLowerCase();
    const title = s.title || s.last_prompt || s.url;
    const sub = s.last_prompt || s.last_response_preview || s.url;
    card.innerHTML = `
      <div class="card-top">
        <span class="provider">${escapeHtml(s.provider || "web")}</span>
        <span class="status ${escapeHtml(status)}">${escapeHtml(status.toUpperCase())}</span>
      </div>
      <div class="card-title">${escapeHtml(title)}</div>
      <div class="card-sub">${escapeHtml(sub)}</div>
    `;
    card.addEventListener("click", () => switchBySessionId(s.id));
    sessionList.appendChild(card);
  }
}

async function switchBySessionId(sessionId) {
  try {
    const res = await fetch(`${BASE_URL}/switch`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: sessionId })
    });
    const data = await res.json();
    feedback.textContent = data.message || (data.ok ? "Switched!" : "Switch failed");
    if (data.ok) window.close();
  } catch (err) {
    feedback.textContent = `Error: ${err.message}`;
  }
}

async function runQuery() {
  const query = queryInput.value.trim();
  if (!query) return;
  try {
    const res = await fetch(`${BASE_URL}/switch`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query })
    });
    const data = await res.json();
    feedback.textContent = data.message || "";
    if (data.ok && data.action !== "peek") {
      window.close();
    }
  } catch (err) {
    feedback.textContent = `Error: ${err.message}`;
  }
}

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

goBtn.addEventListener("click", runQuery);
queryInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter") runQuery();
});

syncBtn.addEventListener("click", () => {
  chrome.runtime.sendMessage({ type: "popup_sync_now" }, () => {
    setTimeout(loadState, 300);
  });
});

loadState();
queryInput.focus();
