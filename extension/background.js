const WS_URL = "ws://127.0.0.1:18765/ws";
const KEEPALIVE_ALARM = "agentswitch-keepalive";

const PROVIDER_DOMAINS = [
  ["chatgpt.com", "chatgpt"],
  ["chat.openai.com", "chatgpt"],
  ["claude.ai", "claude"],
  ["gemini.google.com", "gemini"],
  ["aistudio.google.com", "gemini"],
  ["chat.deepseek.com", "deepseek"],
  ["deepseek.com", "deepseek"],
  ["perplexity.ai", "perplexity"],
  ["grok.com", "grok"],
  ["kimi.moonshot.cn", "kimi"],
  ["kimi.com", "kimi"],
  ["doubao.com", "doubao"],
  ["yuanbao.tencent.com", "yuanbao"]
];

let ws = null;
let reconnectAttempt = 0;
let reconnectTimer = null;

function browserName() {
  const ua = (navigator.userAgent || "").toLowerCase();
  if (ua.includes("edg/")) return "msedge";
  if (ua.includes("brave")) return "brave";
  return "chrome";
}

function detectProvider(url) {
  if (!url) return null;
  try {
    const host = new URL(url).hostname.toLowerCase();
    for (const [domain, provider] of PROVIDER_DOMAINS) {
      if (host === domain || host.endsWith("." + domain)) {
        return provider;
      }
    }
  } catch (_) {}
  return null;
}

function normalizeUrl(url) {
  if (!url) return "";
  try {
    const u = new URL(url);
    let host = u.hostname.toLowerCase();
    if (host === "chat.openai.com") host = "chatgpt.com";
    else if (host.startsWith("www.")) host = host.slice(4);
    let path = u.pathname.replace(/\/{2,}/g, "/");
    if (path.length > 1) path = path.replace(/\/+$/, "");
    return `${u.protocol}//${host}${path}`;
  } catch (_) {
    return url.replace(/\/+$/, "");
  }
}

function wsSend(payload) {
  if (ws && ws.readyState === WebSocket.OPEN) {
    try {
      ws.send(JSON.stringify(payload));
      return true;
    } catch (_) {
      return false;
    }
  }
  return false;
}

function scheduleReconnect() {
  if (reconnectTimer) return;
  const delay = Math.min(15000, 1000 * Math.pow(1.6, reconnectAttempt));
  reconnectAttempt += 1;
  reconnectTimer = setTimeout(() => {
    reconnectTimer = null;
    connect();
  }, delay);
}

function connect() {
  if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) {
    return;
  }
  try {
    ws = new WebSocket(WS_URL);
  } catch (_) {
    scheduleReconnect();
    return;
  }

  ws.onopen = async () => {
    reconnectAttempt = 0;
    wsSend({
      type: "hello",
      meta: { browser: browserName(), extension_version: "0.1.0" }
    });
    await syncAllTabs();
  };

  ws.onmessage = async (event) => {
    let msg;
    try {
      msg = JSON.parse(event.data);
    } catch (_) {
      return;
    }
    if (!msg || typeof msg !== "object") return;

    if (msg.type === "command") {
      await handleCommand(msg);
    } else if (msg.type === "request_sync" || msg.type === "request_snapshot") {
      await syncAllTabs();
    }
  };

  ws.onerror = () => {
    // onclose handles reconnect
  };

  ws.onclose = () => {
    ws = null;
    scheduleReconnect();
  };
}

async function syncAllTabs() {
  try {
    const allTabs = await chrome.tabs.query({});
    const tracked = [];
    for (const tab of allTabs) {
      const provider = detectProvider(tab.url);
      if (!provider) continue;
      tracked.push({
        provider,
        tab_id: tab.id,
        window_id: tab.windowId,
        url: tab.url,
        title: tab.title || provider,
        active: Boolean(tab.active)
      });
    }
    wsSend({ type: "sync_tabs", tabs: tracked });
  } catch (_) {}
}

async function handleCommand(msg) {
  const { cmd_id, command } = msg;
  const reply = (ok, extra = {}) => {
    wsSend({ type: "cmd_result", cmd_id, ok, ...extra });
  };

  try {
    if (command === "request_sync") {
      await syncAllTabs();
      reply(true, { action: "synced" });
      return;
    }

    if (command === "focus_tab") {
      const targetTabId = msg.tab_id;
      if (typeof targetTabId === "number") {
        try {
          const tab = await chrome.tabs.get(targetTabId);
          if (tab) {
            await chrome.windows.update(tab.windowId, { focused: true });
            await chrome.tabs.update(tab.id, { active: true });
            reply(true, { action: "focused_tab", tab_id: tab.id, window_id: tab.windowId });
            return;
          }
        } catch (_) {
          // Tab no longer exists; fall through to URL match / reopen
        }
      }
      await focusOrOpenByUrl(msg.url, msg.canonical_url, reply);
      return;
    }

    if (command === "open_url") {
      await focusOrOpenByUrl(msg.url, msg.canonical_url, reply);
      return;
    }

    if (command === "focus_tab_index") {
      const requested = Number(msg.tab_index);
      let tabs = await chrome.tabs.query({ lastFocusedWindow: true });
      if (!tabs || !tabs.length) {
        tabs = await chrome.tabs.query({});
      }
      tabs.sort((a, b) => (a.index || 0) - (b.index || 0));
      if (!tabs.length) {
        reply(false, { error: "No browser tabs open." });
        return;
      }
      const zeroIdx = requested === -1 ? tabs.length - 1 : requested - 1;
      if (zeroIdx < 0 || zeroIdx >= tabs.length) {
        reply(false, { error: `Tab #${requested} out of range (${tabs.length} tabs open).` });
        return;
      }
      const target = tabs[zeroIdx];
      await chrome.windows.update(target.windowId, { focused: true });
      await chrome.tabs.update(target.id, { active: true });
      reply(true, {
        action: "focused_tab_index",
        tab_id: target.id,
        window_id: target.windowId,
        title: target.title || "",
        url: target.url || ""
      });
      return;
    }

    if (command === "trigger_native_voice") {
      let tabs = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
      if (!tabs || !tabs.length) {
        tabs = await chrome.tabs.query({ active: true });
      }
      const activeTab = tabs && tabs[0];
      if (!activeTab || typeof activeTab.id !== "number") {
        reply(false, { error: "No active browser tab found." });
        return;
      }
      const provider = detectProvider(activeTab.url) || "browser";
      try {
        const res = await chrome.tabs.sendMessage(activeTab.id, { type: "trigger_native_voice" });
        if (res && res.ok) {
          reply(true, {
            action: "extension_dom",
            provider,
            label: res.label || "mic",
            title: activeTab.title || ""
          });
        } else {
          reply(false, {
            provider,
            error: (res && res.error) || `No native mic button found on ${provider} tab.`
          });
        }
      } catch (err) {
        reply(false, {
          provider,
          error: `Content script unavailable on active tab (${provider}): ${String(err)}`
        });
      }
      return;
    }

    reply(false, { error: `Unknown command: ${command}` });
  } catch (err) {
    reply(false, { error: String(err) });
  }
}

async function focusOrOpenByUrl(url, canonicalUrl, reply) {
  if (!url) {
    reply(false, { error: "Missing url" });
    return;
  }
  const targetNorm = normalizeUrl(canonicalUrl || url);
  const tabs = await chrome.tabs.query({});
  const existing = tabs.find((t) => normalizeUrl(t.url) === targetNorm);
  if (existing) {
    await chrome.windows.update(existing.windowId, { focused: true });
    await chrome.tabs.update(existing.id, { active: true });
    reply(true, { action: "focused_tab", tab_id: existing.id, window_id: existing.windowId });
    return;
  }

  const created = await chrome.tabs.create({ url, active: true });
  if (created && created.windowId) {
    try {
      await chrome.windows.update(created.windowId, { focused: true });
    } catch (_) {}
  }
  reply(true, {
    action: "reopened_tab",
    tab_id: created ? created.id : null,
    window_id: created ? created.windowId : null
  });
}

// ---- Browser tab lifecycle listeners ----

chrome.tabs.onActivated.addListener(async ({ tabId }) => {
  connect();
  try {
    const tab = await chrome.tabs.get(tabId);
    const provider = detectProvider(tab.url);
    if (!provider) return;
    wsSend({
      type: "tab_activated",
      provider,
      tab_id: tab.id,
      window_id: tab.windowId,
      url: tab.url,
      title: tab.title || provider,
      active: true
    });
  } catch (_) {}
});

chrome.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
  if (!changeInfo.title && !changeInfo.url && changeInfo.status !== "complete") {
    return;
  }
  const provider = detectProvider(tab.url);
  if (!provider) return;
  connect();
  wsSend({
    type: "tab_update",
    provider,
    tab_id: tab.id,
    window_id: tab.windowId,
    url: tab.url,
    title: tab.title || provider,
    active: Boolean(tab.active)
  });
});

chrome.tabs.onRemoved.addListener((tabId) => {
  wsSend({ type: "tab_removed", tab_id: tabId });
});

// ---- Messages from content.js and popup.js ----

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg || typeof msg !== "object") return;

  if (msg.type === "content_update" && sender.tab) {
    const tab = sender.tab;
    const provider = detectProvider(tab.url);
    if (!provider) return;
    connect();
    wsSend({
      type: "content_update",
      provider,
      tab_id: tab.id,
      window_id: tab.windowId,
      url: tab.url,
      title: msg.title || tab.title || provider,
      active: Boolean(tab.active),
      last_prompt: msg.last_prompt || "",
      last_response_preview: msg.last_response_preview || "",
      is_generating: Boolean(msg.is_generating),
      status: msg.status || undefined
    });
    return;
  }

  if (msg.type === "popup_sync_now") {
    connect();
    syncAllTabs().then(() => sendResponse({ ok: true, connected: Boolean(ws && ws.readyState === WebSocket.OPEN) }));
    return true;
  }

  if (msg.type === "popup_status") {
    sendResponse({ connected: Boolean(ws && ws.readyState === WebSocket.OPEN) });
    return false;
  }
});

// ---- MV3 Service Worker Keepalive Alarm ----

function ensureAlarm() {
  chrome.alarms.create(KEEPALIVE_ALARM, { periodInMinutes: 0.4 });
}

chrome.runtime.onInstalled.addListener(() => {
  ensureAlarm();
  connect();
});

chrome.runtime.onStartup.addListener(() => {
  ensureAlarm();
  connect();
});

chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === KEEPALIVE_ALARM) {
    if (ws && ws.readyState === WebSocket.OPEN) {
      wsSend({ type: "ping" });
    } else {
      connect();
    }
  }
});

ensureAlarm();
connect();
