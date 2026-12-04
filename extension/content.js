(() => {
  let wasGenerating = false;
  let lastSignature = "";
  let debounceTimer = null;

  const USER_SELECTORS = [
    '[data-message-author-role="user"]',
    '[data-testid="user-message"]',
    ".font-user-message",
    "user-query",
    ".query-text",
    '[class*="user-message"]',
    '[class*="UserMessage"]',
    '[class*="message-user"]',
    '[class*="prompt"]'
  ];

  const ASSISTANT_SELECTORS = [
    '[data-message-author-role="assistant"]',
    '[data-testid="assistant-message"]',
    ".font-claude-message",
    "model-response",
    ".ds-markdown",
    ".markdown-body",
    '[class*="assistant-message"]',
    '[class*="AssistantMessage"]',
    '[class*="markdown"]'
  ];

  const STOP_BUTTON_SELECTORS = [
    'button[data-testid="stop-button"]',
    'button[aria-label*="Stop" i]',
    'button[aria-label*="Cancel" i]',
    'button[aria-label*="停止" i]',
    'button[aria-label*="暂停" i]',
    'button[title*="Stop" i]',
    'button[title*="停止" i]',
    '[data-is-streaming="true"]',
    '.result-streaming',
    '[class*="stop-generating"]',
    '[class*="stopGenerating"]'
  ];

  function isVisible(el) {
    if (!el) return false;
    const style = window.getComputedStyle(el);
    if (style.display === "none" || style.visibility === "hidden" || style.opacity === "0") {
      return false;
    }
    return el.offsetParent !== null || el.getClientRects().length > 0;
  }

  function extractLastText(selectors, maxLen) {
    for (const sel of selectors) {
      let nodes;
      try {
        nodes = document.querySelectorAll(sel);
      } catch (_) {
        continue;
      }
      for (let i = nodes.length - 1; i >= 0; i--) {
        const text = (nodes[i].innerText || "").replace(/\s+/g, " ").trim();
        if (text.length >= 2) {
          return text.slice(0, maxLen);
        }
      }
    }
    return "";
  }

  function detectGenerating() {
    for (const sel of STOP_BUTTON_SELECTORS) {
      let el;
      try {
        el = document.querySelector(sel);
      } catch (_) {
        continue;
      }
      if (el && isVisible(el)) {
        return true;
      }
    }
    return false;
  }

  function pushUpdate(force = false) {
    const prompt = extractLastText(USER_SELECTORS, 260);
    const preview = extractLastText(ASSISTANT_SELECTORS, 300);
    const generating = detectGenerating();

    let status = undefined;
    if (generating) {
      status = "running";
      wasGenerating = true;
    } else if (wasGenerating) {
      status = "done";
      wasGenerating = false;
    }

    const sig = `${location.href}|${document.title}|${generating}|${status || ""}|${prompt.slice(0, 80)}|${preview.slice(0, 80)}`;
    if (!force && sig === lastSignature) {
      return;
    }
    lastSignature = sig;

    try {
      chrome.runtime.sendMessage({
        type: "content_update",
        title: document.title || "",
        last_prompt: prompt,
        last_response_preview: preview,
        is_generating: generating,
        status
      });
    } catch (_) {
      // Extension context may be invalidated after reload
    }
  }

  function schedulePush() {
    if (debounceTimer) return;
    debounceTimer = setTimeout(() => {
      debounceTimer = null;
      pushUpdate(false);
    }, 550);
  }

  const observer = new MutationObserver(schedulePush);
  if (document.documentElement) {
    observer.observe(document.documentElement, {
      childList: true,
      subtree: true,
      attributes: true,
      attributeFilter: ["data-is-streaming", "aria-label", "class"]
    });
  }

  const VOICE_HIGH_KEYWORDS = [
    "dictate",
    "dictation",
    "start dictation",
    "stop dictation",
    "voice input",
    "speech to text",
    "听写",
    "语音输入",
    "开始语音",
    "spracheingabe",
    "diktieren"
  ];

  const VOICE_MED_KEYWORDS = [
    "microphone",
    "mic",
    "麦克风",
    "话筒",
    "mikrofon",
    "record voice",
    "录音",
    "按住说话",
    "语音"
  ];

  const VOICE_EXCLUDE_KEYWORDS = [
    "read aloud",
    "朗读",
    "voice settings",
    "语音设置",
    "audio settings",
    "volume",
    "mute",
    "静音",
    "speaker",
    "voice mode",
    "voice call",
    "语音通话",
    "实时语音"
  ];

  function scoreDomVoiceButton(el) {
    if (!el || !isVisible(el) || el.disabled) return -1;
    const label = [
      el.getAttribute("aria-label") || "",
      el.getAttribute("title") || "",
      el.getAttribute("data-testid") || "",
      el.getAttribute("data-tooltip") || "",
      (el.innerText || "").trim()
    ]
      .join(" ")
      .replace(/\s+/g, " ")
      .trim()
      .toLowerCase();

    if (!label) return 0;
    for (const bad of VOICE_EXCLUDE_KEYWORDS) {
      if (label.includes(bad)) return -10;
    }
    for (const kw of VOICE_HIGH_KEYWORDS) {
      if (label.includes(kw)) return 10;
    }
    for (const kw of VOICE_MED_KEYWORDS) {
      if (label.includes(kw)) return 7;
    }
    if (label.includes("voice") || label.includes("speech")) return 4;
    return 0;
  }

  function clickNativeVoiceButton() {
    const candidates = document.querySelectorAll('button, [role="button"]');
    let bestEl = null;
    let bestScore = 0;
    let bestLabel = "";

    for (const el of candidates) {
      const sc = scoreDomVoiceButton(el);
      if (sc > bestScore) {
        bestScore = sc;
        bestEl = el;
        bestLabel =
          el.getAttribute("aria-label") ||
          el.getAttribute("title") ||
          el.getAttribute("data-testid") ||
          (el.innerText || "").trim() ||
          "microphone";
      }
    }

    if (!bestEl) {
      return { ok: false, error: "No visible native microphone/dictation button found on page." };
    }
    try {
      bestEl.focus();
      bestEl.click();
      return { ok: true, label: bestLabel.slice(0, 60) };
    } catch (err) {
      return { ok: false, error: String(err) };
    }
  }

  chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    if (msg && msg.type === "trigger_native_voice") {
      sendResponse(clickNativeVoiceButton());
      return false;
    }
  });

  setInterval(() => pushUpdate(false), 2500);
  setTimeout(() => pushUpdate(true), 1000);
})();
