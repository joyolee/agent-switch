from __future__ import annotations

import math
import re
import time
from typing import Dict, List, Optional, Sequence, Set, Tuple

from ..models import (
    INTENT_MINIMIZE,
    INTENT_PEEK,
    INTENT_SWITCH,
    STATUS_CLOSED,
    STATUS_DONE,
    STATUS_IDLE,
    STATUS_RUNNING,
    RouteDecision,
    ScoredCandidate,
    Session,
)
from .phonetics import alias_matches_query

# Multilingual provider aliases (ZH / EN / DE + common ASR phonetic confusions)
PROVIDER_ALIASES: Dict[str, Tuple[str, ...]] = {
    "chatgpt": (
        "chatgpt",
        "chat gpt",
        "gpt",
        "gpt4",
        "gpt-4",
        "gpt5",
        "gpt-5",
        "openai",
        "查特",
        "茶特",
        "擦特",
    ),
    "claude": (
        "claude",
        "claud",
        "klod",
        "anthropic",
        "克劳德",
        "克劳",
        "扣德",
    ),
    "gemini": (
        "gemini",
        "google ai",
        "aistudio",
        "ai studio",
        "双子座",
        "双子",
        "杰米尼",
        "洁米尼",
        "鸡米尼",
    ),
    "deepseek": (
        "deepseek",
        "deep seek",
        "深度求索",
        "深度",
        "ds",
    ),
    "perplexity": (
        "perplexity",
        "pplx",
        "困惑度",
    ),
    "grok": (
        "grok",
    ),
    "kimi": (
        "kimi",
        "moonshot",
        "月之暗面",
        "基米",
    ),
    "doubao": (
        "doubao",
        "豆包",
        "字节豆包",
    ),
    "yuanbao": (
        "yuanbao",
        "元宝",
        "腾讯元宝",
    ),
    "cursor": (
        "cursor",
        "卡索",
        "科索",
        "克索",
        "光标",
    ),
    "vscode": (
        "vscode",
        "vs code",
        "visual studio code",
        "代码编辑器",
    ),
    "terminal": (
        "terminal",
        "windows terminal",
        "wt",
        "终端",
        "命令行",
        "konsole",
        "shell",
        "bash",
    ),
    "powershell": (
        "powershell",
        "power shell",
        "pwsh",
        "终端",
        "命令行",
    ),
    "obsidian": (
        "obsidian",
        "笔记",
    ),
    "windsurf": (
        "windsurf",
    ),
    "antigravity": (
        "antigravity",
        "anti gravity",
        "反重力",
    ),
    "chrome": (
        "chrome",
        "google chrome",
        "谷歌浏览器",
        "谷歌",
        "浏览器",
        "克罗姆",
        "克隆",
        "browser",
    ),
    "edge": (
        "edge",
        "msedge",
        "microsoft edge",
        "微软浏览器",
    ),
    "firefox": (
        "firefox",
        "火狐",
    ),
    "brave": (
        "brave",
    ),
}

# Precompiled word-boundary patterns for short ASCII aliases to avoid false hits
_SHORT_ASCII_ALIAS_SET = {"ds", "wt", "gpt"}

_PEEK_PATTERNS: Tuple[re.Pattern, ...] = (
    # Chinese
    re.compile(
        r"(看看|看一下|看下|瞄一眼|瞄一下|状态|跑完了吗|跑完没|好了吗|好没|完成了吗|完成没|最近完成|有哪些在跑|谁在跑|进度|还在跑吗|怎么样了|概括|总览)"
    ),
    # English
    re.compile(
        r"\b(peek|status|check|overview|summary|is\s+\w+\s+(done|finished|running|ready)|are\s+any\s+(done|running)|what'?s\s+(running|done)|finished\?|done\?|running\?)\b",
        re.IGNORECASE,
    ),
    # German
    re.compile(
        r"\b(guck\s*mal|schau\s*mal|status|übersicht|uebersicht|wie\s+weit|fertig|läuft\s*(noch|es|das)?|laeuft\s*(noch|es|das)?|erledigt)\b",
        re.IGNORECASE,
    ),
)

_ZH_NUM_MAP: Dict[str, int] = {
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}

_EN_DE_ORD_MAP: Dict[str, int] = {
    "first": 1,
    "1st": 1,
    "erste": 1,
    "ersten": 1,
    "erstes": 1,
    "second": 2,
    "2nd": 2,
    "zweite": 2,
    "zweiten": 2,
    "zweites": 2,
    "third": 3,
    "3rd": 3,
    "dritte": 3,
    "dritten": 3,
    "drittes": 3,
    "fourth": 4,
    "4th": 4,
    "vierte": 4,
    "fifth": 5,
    "5th": 5,
    "fünfte": 5,
    "sixth": 6,
    "6th": 6,
    "seventh": 7,
    "7th": 7,
    "eighth": 8,
    "8th": 8,
    "ninth": 9,
    "9th": 9,
}

_TAB_WORD_RE = re.compile(r"(标签页|标签|页签|\btab\b|\btabs\b)", re.IGNORECASE)
_ZH_TAB_IDX_RE = re.compile(r"第\s*([1-9]|1[0-9]|[一二两三四五六七八九十])\s*个?\s*(?:标签页|标签|页签|tab)", re.IGNORECASE)
_EN_TAB_NUM_RE = re.compile(r"\btab\s*#?\s*([1-9]|1[0-9])\b", re.IGNORECASE)
_LAST_TAB_RE = re.compile(r"(最后一个\s*(?:标签页|标签|页签|tab)|\blast\s+tab\b|\bletzte[ns]?\s+tab\b)", re.IGNORECASE)


def extract_tab_index(query: str) -> Optional[int]:
    """Extract 1-based browser tab index (or -1 for last tab) if user asked for Nth tab."""
    text = (query or "").strip()
    if not text or not _TAB_WORD_RE.search(text):
        return None
    if _LAST_TAB_RE.search(text):
        return -1
    m_zh = _ZH_TAB_IDX_RE.search(text)
    if m_zh:
        tok = m_zh.group(1)
        return int(tok) if tok.isdigit() else _ZH_NUM_MAP.get(tok)
    m_en = _EN_TAB_NUM_RE.search(text)
    if m_en:
        return int(m_en.group(1))
    low = text.lower()
    for word, idx in _EN_DE_ORD_MAP.items():
        if re.search(rf"\b{re.escape(word)}\s+tab\b", low):
            return idx
    return None

_MINIMIZE_PATTERNS: Tuple[re.Pattern, ...] = (
    # Chinese
    re.compile(
        r"(最小化|收起来|收起|藏起来|隐藏|退下|你可以走了|可以走了|你走吧|走吧|先走吧|滚吧|下去吧|先下去|关小|缩小|靠边|先收起来)"
    ),
    # English
    re.compile(
        r"\b(minimi[sz]e|hide|dismiss|go\s+away|put\s+away|tuck\s+away|send\s+away|get\s+out\s+of\s+the\s+way)\b",
        re.IGNORECASE,
    ),
    # German
    re.compile(
        r"\b(minimier\w*|versteck\w*|ausblend\w*|weg\s+damit|kannst\s+gehen|geh\s+weg|mach\s+klein)\b",
        re.IGNORECASE,
    ),
)

_SWITCH_EXPLICIT_PATTERNS: Tuple[re.Pattern, ...] = (
    re.compile(r"(切到|切换|切回|打开|回到|跳到|转到|重开|恢复|去那个)"),
    re.compile(
        r"\b(switch|open|go\s+to|back\s+to|jump\s+to|focus|reopen|bring\s+up)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(wechsel|wechsle|geh\s+zu|zurück\s+zu|zurueck\s+zu|öffne|oeffne|zeig\s+mir)\b",
        re.IGNORECASE,
    ),
)

_RECENCY_HINT_RE = re.compile(
    r"(刚才|刚刚|上一个|上一次|最近|前一个|\blast\b|\bprevious\b|\brecent\b|\bzuletzt\b|\bvorherig\w*\b|\bgerade\b)",
    re.IGNORECASE,
)

_STATUS_RUNNING_HINT_RE = re.compile(
    r"(正在跑|在跑|运行中|生成中|还没完|\brunning\b|\bstreaming\b|\bgenerating\b|\bläuft\b|\blaeuft\b)",
    re.IGNORECASE,
)

_STATUS_DONE_HINT_RE = re.compile(
    r"(跑完|刚完|完成了|好了|\bdone\b|\bfinished\b|\bcompleted\b|\bready\b|\bfertig\b|\berledigt\b)",
    re.IGNORECASE,
)

_STATUS_CLOSED_HINT_RE = re.compile(
    r"(关掉|关闭|已关|重开|恢复|\bclosed\b|\breopen\b|\bgeschlossen\b|\bwieder\s*öffnen\b)",
    re.IGNORECASE,
)

_STOPWORDS: Set[str] = {
    # EN
    "the",
    "a",
    "an",
    "to",
    "of",
    "in",
    "on",
    "at",
    "for",
    "with",
    "and",
    "or",
    "is",
    "are",
    "was",
    "be",
    "me",
    "my",
    "that",
    "this",
    "one",
    "tab",
    "window",
    "chat",
    "conversation",
    "switch",
    "open",
    "go",
    "back",
    "jump",
    "focus",
    "show",
    "reopen",
    "peek",
    "check",
    "status",
    # DE
    "der",
    "die",
    "das",
    "ein",
    "eine",
    "zu",
    "zum",
    "zur",
    "mit",
    "und",
    "oder",
    "ist",
    "sind",
    "mir",
    "mal",
    "bitte",
    "wechsel",
    "wechsle",
    "geh",
    "zurück",
    "zurueck",
    "öffne",
    "oeffne",
    "zeig",
    "guck",
    "schau",
    "fenster",
    # ZH single filler chars handled separately
}

_ZH_FILLER_CHARS: Set[str] = set(
    "的了把帮我请给到回切开去那这个一上下看看瞄眼状态嘛吗呢吧啊呀哦嗯就还在刚才刚刚"
)

_LATIN_TOKEN_RE = re.compile(r"[a-zA-ZäöüßÄÖÜ0-9_+#.-]+")
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")


def fold_german(text: str) -> str:
    return (
        text.lower()
        .replace("ä", "ae")
        .replace("ö", "oe")
        .replace("ü", "ue")
        .replace("ß", "ss")
    )


def tokenize_multilingual(text: str) -> Tuple[List[str], Set[str]]:
    """Return `(meaningful_tokens, cjk_bigrams)` for mixed ZH / EN / DE text."""
    if not text:
        return [], set()

    tokens: List[str] = []
    seen: Set[str] = set()

    def _add(tok: str) -> None:
        if tok and tok not in seen:
            seen.add(tok)
            tokens.append(tok)

    # Latin / German / numeric tokens
    for match in _LATIN_TOKEN_RE.finditer(text):
        raw = match.group(0).lower().strip(".-")
        if not raw or raw in _STOPWORDS:
            continue
        if len(raw) == 1 and not raw.isdigit():
            continue
        _add(raw)
        folded = fold_german(raw)
        if folded != raw and folded not in _STOPWORDS:
            _add(folded)

    # CJK tokens: filter out pure filler chars, emit meaningful chars & bigrams
    cjk_bigrams: Set[str] = set()
    for match in _CJK_RUN_RE.finditer(text):
        run = match.group(0)
        # Keep bigrams of full run for phrase matching
        for i in range(len(run) - 1):
            bg = run[i : i + 2]
            if not (bg[0] in _ZH_FILLER_CHARS and bg[1] in _ZH_FILLER_CHARS):
                cjk_bigrams.add(bg)
                _add(bg)
        # Also keep non-filler individual CJK chars for short queries (e.g. "税", "债", "诗")
        for ch in run:
            if ch not in _ZH_FILLER_CHARS:
                _add(ch)

    return tokens, cjk_bigrams


def extract_providers(
    query: str,
    custom_aliases: Optional[Dict[str, Sequence[str]]] = None,
) -> List[str]:
    """Extract canonical provider names mentioned in the query (exact + phonetic aliases)."""
    hits = extract_provider_matches(query, custom_aliases=custom_aliases)
    return [prov for prov, _alias, _strength in hits]


def extract_provider_matches(
    query: str,
    custom_aliases: Optional[Dict[str, Sequence[str]]] = None,
) -> List[Tuple[str, str, float]]:
    """Return `(provider, matched_alias, strength)` sorted by strongest match first."""
    low = (query or "").lower()
    folded = fold_german(low)
    best_by_provider: Dict[str, Tuple[str, float]] = {}

    # 1. User custom aliases first (exact + phonetic / homophone / fuzzy)
    if custom_aliases:
        for provider, aliases in custom_aliases.items():
            prov = provider.strip().lower()
            for alias in aliases:
                ok, strength, _kind = alias_matches_query(query, alias, is_custom=True)
                if ok:
                    prev = best_by_provider.get(prov)
                    if prev is None or strength > prev[1]:
                        best_by_provider[prov] = (alias, strength + 0.05)

    # 2. Fast exact pass over built-in multilingual aliases (<0.2ms)
    for provider, aliases in PROVIDER_ALIASES.items():
        for alias in aliases:
            if alias in _SHORT_ASCII_ALIAS_SET:
                if re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", folded):
                    prev = best_by_provider.get(provider)
                    if prev is None or 1.0 > prev[1]:
                        best_by_provider[provider] = (alias, 1.0)
                    break
            elif alias in low or alias in folded:
                prev = best_by_provider.get(provider)
                if prev is None or 1.0 > prev[1]:
                    best_by_provider[provider] = (alias, 1.0)
                break

    # 3. Built-in phonetic/fuzzy fallback ONLY if no provider matched exactly yet
    if not best_by_provider:
        for provider, aliases in PROVIDER_ALIASES.items():
            for alias in aliases:
                if alias in _SHORT_ASCII_ALIAS_SET:
                    continue
                ok, strength, _kind = alias_matches_query(query, alias, is_custom=False)
                if ok:
                    prev = best_by_provider.get(provider)
                    if prev is None or strength > prev[1]:
                        best_by_provider[provider] = (alias, strength)

    ranked = [(prov, alias, st) for prov, (alias, st) in best_by_provider.items()]
    ranked.sort(key=lambda item: item[2], reverse=True)
    return ranked


def detect_intent(query: str) -> str:
    """Classify a query into INTENT_MINIMIZE, INTENT_PEEK, or INTENT_SWITCH."""
    text = (query or "").strip()
    if not text:
        return INTENT_PEEK

    if any(p.search(text) for p in _MINIMIZE_PATTERNS):
        return INTENT_MINIMIZE

    has_peek = any(p.search(text) for p in _PEEK_PATTERNS)
    has_switch = any(p.search(text) for p in _SWITCH_EXPLICIT_PATTERNS)

    if has_peek and not has_switch:
        return INTENT_PEEK
    # Question-style status check without switch verb
    if text.endswith(("?", "？")) and has_peek:
        return INTENT_PEEK
    return INTENT_SWITCH


def _remove_provider_aliases(
    query: str,
    providers: Sequence[str],
    custom_aliases: Optional[Dict[str, Sequence[str]]] = None,
) -> str:
    cleaned = query
    for provider in providers:
        all_aliases = list(PROVIDER_ALIASES.get(provider, ()))
        if custom_aliases and provider in custom_aliases:
            all_aliases.extend(custom_aliases[provider])
        for alias in all_aliases:
            if alias.lower() in _SHORT_ASCII_ALIAS_SET or len(alias) <= 2:
                cleaned = re.sub(
                    rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])",
                    " ",
                    cleaned,
                    flags=re.IGNORECASE,
                )
            else:
                cleaned = re.sub(re.escape(alias), " ", cleaned, flags=re.IGNORECASE)
    return cleaned


def _format_peek_summary(sessions: Sequence[Session], providers: Sequence[str]) -> str:
    filtered = list(sessions)
    if providers:
        pset = set(providers)
        filtered = [s for s in filtered if s.provider in pset]

    running = [s for s in filtered if s.status == STATUS_RUNNING]
    done = [s for s in filtered if s.status == STATUS_DONE]
    idle = [s for s in filtered if s.status == STATUS_IDLE]
    closed = [s for s in filtered if s.status == STATUS_CLOSED]

    parts: List[str] = []
    if running:
        names = ", ".join(f"{s.provider}:{s.display_title[:24]}" for s in running[:3])
        parts.append(f"RUNNING ({len(running)}): {names}")
    if done:
        names = ", ".join(f"{s.provider}:{s.display_title[:24]}" for s in done[:3])
        parts.append(f"DONE ({len(done)}): {names}")
    if not running and not done:
        if idle:
            if providers:
                names = ", ".join(f"{s.provider}:{s.display_title[:28]}" for s in idle[:3])
                parts.append(f"IDLE ({len(idle)}): {names}")
            else:
                parts.append(f"IDLE ({len(idle)})")
        elif closed:
            parts.append(f"CLOSED ({len(closed)})")
        else:
            return "No tracked AI sessions yet."
    elif idle:
        parts.append(f"IDLE ({len(idle)})")

    return " | ".join(parts)


class HeuristicRouter:
    """Sub-5ms multilingual (ZH/EN/DE) semantic + phonetic alias + time-decay local router."""

    def __init__(
        self,
        recency_half_life_sec: float = 1800.0,
        custom_aliases: Optional[Dict[str, Sequence[str]]] = None,
    ) -> None:
        self.recency_half_life_sec = max(60.0, float(recency_half_life_sec))
        self.custom_aliases: Dict[str, List[str]] = {}
        if custom_aliases:
            self.set_custom_aliases(custom_aliases)

    def set_custom_aliases(self, aliases: Dict[str, Sequence[str]]) -> None:
        self.custom_aliases = {
            str(k).strip().lower(): [str(v).strip() for v in vals if str(v).strip()]
            for k, vals in aliases.items()
            if str(k).strip()
        }

    def route(
        self,
        query: str,
        sessions: Sequence[Session],
        *,
        now: Optional[float] = None,
    ) -> RouteDecision:
        t0 = time.perf_counter()
        now_ts = now if now is not None else time.time()
        clean_query = (query or "").strip()
        intent = detect_intent(clean_query)
        tab_index = extract_tab_index(clean_query)
        provider_hits = extract_provider_matches(clean_query, custom_aliases=self.custom_aliases)
        providers = [p for p, _, _ in provider_hits]
        requested_provider = providers[0] if providers else ""
        matched_alias = provider_hits[0][1] if provider_hits else ""

        if tab_index is not None:
            elapsed = (time.perf_counter() - t0) * 1000.0
            return RouteDecision(
                query=clean_query,
                intent=INTENT_SWITCH,
                target=None,
                confidence=0.95,
                latency_ms=elapsed,
                source="heuristic",
                candidates=[],
                tab_index=tab_index,
                matched_alias=matched_alias,
                requested_provider=requested_provider,
            )

        if not sessions:
            elapsed = (time.perf_counter() - t0) * 1000.0
            return RouteDecision(
                query=clean_query,
                intent=intent,
                target=None,
                confidence=0.8 if requested_provider else 0.0,
                latency_ms=elapsed,
                source="heuristic",
                candidates=[],
                peek_summary="No tracked AI sessions yet.",
                peek_sessions=[],
                matched_alias=matched_alias,
                requested_provider=requested_provider,
            )

        wants_recency = bool(_RECENCY_HINT_RE.search(clean_query))
        wants_running = bool(_STATUS_RUNNING_HINT_RE.search(clean_query))
        wants_done = bool(_STATUS_DONE_HINT_RE.search(clean_query))
        wants_closed = bool(_STATUS_CLOSED_HINT_RE.search(clean_query))

        # Remove explicit provider names & custom aliases so semantic content tokens are scored cleanly
        content_query = _remove_provider_aliases(
            clean_query, providers, custom_aliases=self.custom_aliases
        )
        q_tokens, q_bigrams = tokenize_multilingual(content_query)
        raw_low = clean_query.lower()
        raw_folded = fold_german(raw_low)

        # Remove status / recency / intent command tokens from semantic denominator
        semantic_tokens = [
            t
            for t in q_tokens
            if not _RECENCY_HINT_RE.fullmatch(t)
            and not _STATUS_RUNNING_HINT_RE.fullmatch(t)
            and not _STATUS_DONE_HINT_RE.fullmatch(t)
            and not _STATUS_CLOSED_HINT_RE.fullmatch(t)
        ]

        scored: List[ScoredCandidate] = []
        for s in sessions:
            score = 0.0
            reasons: List[str] = []

            # 1. Provider match
            provider_hit = False
            if providers:
                if s.provider in providers:
                    score += 4.5
                    provider_hit = True
                    reasons.append(f"provider:{s.provider}")
                else:
                    score -= 1.2

            # 2. Semantic field matching (title, last_prompt, last_response_preview, url)
            title_low = (s.title or "").lower()
            title_fold = fold_german(title_low)
            prompt_low = (s.last_prompt or "").lower()
            prompt_fold = fold_german(prompt_low)
            preview_low = (s.last_response_preview or "").lower()
            preview_fold = fold_german(preview_low)
            url_low = (s.url or "").lower()

            matched_tokens = 0
            title_hits = 0
            prompt_hits = 0
            preview_hits = 0
            url_hits = 0

            for tok in semantic_tokens:
                hit_here = False
                if tok in title_low or tok in title_fold:
                    title_hits += 1
                    hit_here = True
                if tok in prompt_low or tok in prompt_fold:
                    prompt_hits += 1
                    hit_here = True
                if tok in preview_low or tok in preview_fold:
                    preview_hits += 1
                    hit_here = True
                if tok in url_low:
                    url_hits += 1
                    hit_here = True
                if hit_here:
                    matched_tokens += 1

            if semantic_tokens:
                coverage = matched_tokens / len(semantic_tokens)
                sem_score = (
                    (title_hits / len(semantic_tokens)) * 4.8
                    + (prompt_hits / len(semantic_tokens)) * 3.8
                    + (preview_hits / len(semantic_tokens)) * 2.4
                    + (url_hits / len(semantic_tokens)) * 1.6
                    + coverage * 2.5
                )
                if sem_score > 0:
                    score += sem_score
                    reasons.append(f"semantic:{matched_tokens}/{len(semantic_tokens)}")

            # Exact multi-char phrase boost in title or prompt
            phrase_candidate = content_query.strip().lower()
            if len(phrase_candidate) >= 3:
                phrase_fold = fold_german(phrase_candidate)
                if phrase_candidate in title_low or phrase_fold in title_fold:
                    score += 3.0
                    reasons.append("exact_title_phrase")
                elif phrase_candidate in prompt_low or phrase_fold in prompt_fold:
                    score += 2.2
                    reasons.append("exact_prompt_phrase")

            # CJK bigram overlap boost for Chinese precision
            if q_bigrams:
                combined_text = f"{title_low} {prompt_low} {preview_low}"
                bg_hits = sum(1 for bg in q_bigrams if bg in combined_text)
                if bg_hits > 0:
                    score += 2.2 * (bg_hits / len(q_bigrams))
                    reasons.append(f"cjk_bigram:{bg_hits}/{len(q_bigrams)}")

            # 3. Status boosts
            if wants_running and s.status == STATUS_RUNNING:
                score += 3.2
                reasons.append("status:running")
            if wants_done and s.status == STATUS_DONE:
                score += 3.2
                reasons.append("status:done")
            if wants_closed and s.status == STATUS_CLOSED:
                score += 2.8
                reasons.append("status:closed")

            # Slight open-tab preference unless user asked for closed
            if not wants_closed:
                if s.status in (STATUS_RUNNING, STATUS_DONE, STATUS_IDLE):
                    score += 0.35
                elif s.status == STATUS_CLOSED:
                    score -= 0.2

            # 4. Exponential time decay
            age_sec = max(0.0, now_ts - (s.last_active_at or 0.0))
            decay = math.exp(-age_sec * math.log(2.0) / self.recency_half_life_sec)
            recency_weight = 3.0 if wants_recency else 1.25
            score += decay * recency_weight
            if wants_recency:
                reasons.append(f"recency:{decay:.2f}")

            # Ensure exact provider-only queries work cleanly even without semantic tokens
            if provider_hit and not semantic_tokens:
                score += 1.0

            scored.append(ScoredCandidate(session=s, score=score, reasons=reasons))

        scored.sort(key=lambda c: (c.score, c.session.last_active_at), reverse=True)

        # Compute calibrated confidence in [0.0, 1.0]
        top = scored[0]
        second_score = scored[1].score if len(scored) > 1 else 0.0
        margin = max(0.0, top.score - second_score)

        has_explicit_signal = any(
            r.startswith(("provider:", "semantic:", "cjk_bigram:", "status:", "recency:", "exact_"))
            for r in top.reasons
        )
        if not has_explicit_signal and semantic_tokens:
            # Query asked for specific words that matched nothing!
            confidence = 0.15
        else:
            raw_conf = 1.0 - math.exp(-max(0.0, top.score) / 4.5)
            margin_boost = min(0.2, margin * 0.06)
            confidence = min(0.99, max(0.05, raw_conf * 0.85 + margin_boost))

        # Prepare Peek payload when intent is PEEK
        peek_sessions: List[Session] = []
        peek_summary = ""
        if intent == INTENT_PEEK:
            if providers:
                pset = set(providers)
                peek_sessions = [c.session for c in scored if c.session.provider in pset]
            elif wants_running:
                peek_sessions = [c.session for c in scored if c.session.status == STATUS_RUNNING]
            elif wants_done:
                peek_sessions = [c.session for c in scored if c.session.status == STATUS_DONE]
            else:
                # Prioritize running -> done -> recent open
                priority = {STATUS_RUNNING: 0, STATUS_DONE: 1, STATUS_IDLE: 2, STATUS_CLOSED: 3}
                peek_sessions = sorted(
                    list(sessions),
                    key=lambda s: (priority.get(s.status, 9), -s.last_active_at),
                )
            peek_summary = _format_peek_summary(sessions, providers)
            confidence = max(confidence, 0.85)

        # Resolve final target cleanly for SWITCH vs MINIMIZE vs PEEK
        resolved_target: Optional[Session] = top.session
        if intent == INTENT_PEEK:
            resolved_target = peek_sessions[0] if peek_sessions else top.session
        elif intent == INTENT_MINIMIZE:
            if providers:
                pset = set(providers)
                open_matches = [
                    c.session
                    for c in scored
                    if c.session.provider in pset and c.session.status != STATUS_CLOSED
                ]
                resolved_target = open_matches[0] if open_matches else None
                confidence = 0.9 if resolved_target is not None else 0.5
            else:
                # No provider named (e.g. just "最小化" / "你可以走了") -> minimize foreground window
                resolved_target = None
                confidence = 0.85
        elif intent == INTENT_SWITCH and providers:
            pset = set(providers)
            provider_candidates = [c for c in scored if c.session.provider in pset]
            usable = [
                c.session
                for c in provider_candidates
                if c.session.status != STATUS_CLOSED or c.session.kind == "web"
            ]
            if usable:
                resolved_target = usable[0]
            else:
                # Provider was explicitly named, but no open window or reopenable web tab exists
                # -> leave target=None with requested_provider set so desktop app launcher/tray-wake runs!
                resolved_target = None
                confidence = max(confidence, 0.85)

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return RouteDecision(
            query=clean_query,
            intent=intent,
            target=resolved_target,
            confidence=confidence,
            latency_ms=elapsed_ms,
            source="heuristic",
            candidates=scored[:8],
            peek_summary=peek_summary,
            peek_sessions=peek_sessions[:10],
            tab_index=tab_index,
            matched_alias=matched_alias,
            requested_provider=requested_provider,
        )
