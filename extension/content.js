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

  setInterval(() => pushUpdate(false), 2500);
  setTimeout(() => pushUpdate(true), 1000);
})();
