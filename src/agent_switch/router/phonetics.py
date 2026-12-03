from __future__ import annotations

from difflib import SequenceMatcher
import re
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

try:  # Optional enhancement if user installs pypinyin
    from pypinyin import Style, lazy_pinyin  # type: ignore
except ImportError:
    lazy_pinyin = None  # type: ignore
    Style = None  # type: ignore

# Zero-dependency Chinese homophone & near-homophone equivalence groups
# Covers common nickname / AI-assistant phonetic confusions from Whisper ASR.
_ZH_SOUND_GROUPS: Tuple[str, ...] = (
    "阿啊呀哇哈",
    "柴才财菜拆猜采彩材踩",
    "劳老捞牢佬落烙涝脑闹",
    "记机鸡极基寄计技际季既纪济给",
    "小晓笑消肖校效销潇",
    "瑟色塞社蛇舍设射涉",
    "红宏洪虹弘鸿哄轰",
    "豆都斗抖兜逗",
    "包宝报保抱薄爆胞",
    "元原圆源远园员缘愿",
    "卡咖喀咔",
    "索所锁缩梭",
    "克客科可课刻颗壳",
    "德得",
    "谷古鼓骨股姑",
    "歌哥格个割鸽",
    "罗螺络落洛",
    "姆木目幕母暮模",
    "龙隆笼拢",
    "查茶擦察插叉",
    "特态太泰",
    "双爽霜",
    "子紫资字自仔",
    "座做坐作左",
    "深申身伸神审",
    "度渡杜肚都",
    "基鸡机吉极",
    "米迷密蜜觅",
    "反范泛翻番",
    "重中钟忠众种",
    "力利立丽理里李",
)

_ZH_CHAR_TO_GROUP: Dict[str, str] = {}
for _idx, _group in enumerate(_ZH_SOUND_GROUPS):
    _tag = f"g{_idx}"
    for _ch in _group:
        if _ch not in _ZH_CHAR_TO_GROUP:
            _ZH_CHAR_TO_GROUP[_ch] = _tag

# Short English letter-acronym phonetic variants commonly produced by Whisper
_ACRONYM_VARIANTS: Dict[str, Tuple[str, ...]] = {
    "at": ("a t", "a.t.", "a-t", "80", "eighty", "诶踢", "哎踢", "阿特", "诶提"),
    "ai": ("a i", "a.i.", "爱", "诶爱"),
    "vs": ("v s", "v.s."),
    "wt": ("w t", "w.t."),
    "ds": ("d s", "d.s."),
}

_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
_LATIN_WORD_RE = re.compile(r"[a-zA-ZäöüßÄÖÜ0-9]+")


def _fuzzy_pinyin_syllable(syl: str) -> str:
    s = syl.lower()
    # Fold common Mandarin fuzzy pairs (zh/z, ch/c, sh/s, l/n, eng/en, ing/in)
    for src, dst in (("zh", "z"), ("ch", "c"), ("sh", "s")):
        if s.startswith(src):
            s = dst + s[len(src) :]
    if s.startswith("n"):
        s = "l" + s[1:]
    if s.endswith("ing"):
        s = s[:-1]
    elif s.endswith("eng"):
        s = s[:-1]
    return s


def zh_phonetic_key(text: str) -> List[str]:
    """Convert a CJK string into a sequence of phonetic group keys."""
    chars = [c for c in text if "\u4e00" <= c <= "\u9fff"]
    if not chars:
        return []
    if lazy_pinyin is not None:
        syls = lazy_pinyin("".join(chars), style=Style.NORMAL)
        return [_fuzzy_pinyin_syllable(s) for s in syls]
    return [_ZH_CHAR_TO_GROUP.get(c, c) for c in chars]


def latin_phonetic_skeleton(word: str) -> str:
    """Lightweight Soundex/Metaphone-inspired ASCII skeleton for EN/DE fuzzy matching."""
    w = (
        word.lower()
        .replace("ä", "a")
        .replace("ö", "o")
        .replace("ü", "u")
        .replace("ß", "s")
    )
    w = re.sub(r"[^a-z0-9]", "", w)
    if not w:
        return ""
    for src, dst in (
        ("ph", "f"),
        ("th", "s"),
        ("ck", "k"),
        ("ch", "k"),
        ("sh", "s"),
        ("sch", "s"),
        ("qu", "k"),
        ("gh", ""),
        ("wh", "w"),
        ("wr", "r"),
        ("kn", "n"),
    ):
        w = w.replace(src, dst)
    w = w.replace("c", "k").replace("q", "k").replace("z", "s")
    # Collapse repeated characters
    w = re.sub(r"(.)\1+", r"\1", w)
    return w


def alias_matches_query(
    query: str,
    alias: str,
    *,
    is_custom: bool = False,
) -> Tuple[bool, float, str]:
    """Check whether `alias` matches `query` exactly or phonetically.

    Returns `(matched, strength, match_kind)` where `strength` is in `[0.0, 1.0]`.
    """
    q_raw = (query or "").strip()
    a_raw = (alias or "").strip()
    if not q_raw or not a_raw:
        return False, 0.0, ""

    q_low = q_raw.lower()
    a_low = a_raw.lower()

    # 1. Short ASCII alias (1-2 chars like "AT", "DS", "WT")
    if re.fullmatch(r"[a-z0-9]{1,2}", a_low):
        # Word-boundary match; guard English preposition "at" unless CJK/standalone/command-framed
        if a_low == "at":
            if re.search(
                r"(?:^|[\u4e00-\u9fff\s,，。！？!?])at(?:$|[\u4e00-\u9fff\s,，。！？!?])",
                q_low,
            ):
                # Avoid false hit on English phrases like "look at the code"
                if not re.search(r"\b(look|looking|stare|work|working|stay)\s+at\b", q_low):
                    return True, 1.0, "exact_alias"
        else:
            if re.search(rf"(?<![a-z0-9]){re.escape(a_low)}(?![a-z0-9])", q_low):
                return True, 1.0, "exact_alias"

        # Spaced/phonetic variants for custom short acronyms (e.g. "A T", "80")
        if is_custom:
            for variant in _ACRONYM_VARIANTS.get(a_low, ()):
                if variant in q_low:
                    return True, 0.92, "phonetic_acronym"
        return False, 0.0, ""

    # 2. Exact substring match (CJK or multi-char Latin)
    if a_low in q_low:
        return True, 1.0, "exact_alias"

    # 3. Chinese homophone / near-homophone sliding-window match (length >= 2 CJK chars)
    a_zh = zh_phonetic_key(a_raw)
    if len(a_zh) >= 2:
        for run in _CJK_RE.findall(q_raw):
            q_zh = zh_phonetic_key(run)
            n = len(a_zh)
            if len(q_zh) < n:
                continue
            for i in range(len(q_zh) - n + 1):
                if q_zh[i : i + n] == a_zh:
                    return True, 0.94, "zh_phonetic"

    # 4. English / German fuzzy + phonetic skeleton match (for words length >= 4)
    if re.fullmatch(r"[a-zäöüß]{4,}", a_low):
        a_skel = latin_phonetic_skeleton(a_low)
        for word in _LATIN_WORD_RE.findall(q_low):
            if len(word) < 3:
                continue
            raw_ratio = SequenceMatcher(None, word, a_low).ratio()
            w_skel = latin_phonetic_skeleton(word)
            skel_ratio = SequenceMatcher(None, w_skel, a_skel).ratio() if (w_skel and a_skel) else 0.0
            best = max(raw_ratio, skel_ratio)
            # Tighter threshold for built-in aliases, slightly more forgiving for user custom names
            threshold = 0.74 if is_custom else 0.84
            if best >= threshold and word[0] == a_low[0]:
                return True, round(best, 3), "latin_fuzzy"
            if is_custom and skel_ratio >= 0.85:
                return True, round(skel_ratio, 3), "latin_phonetic"

    return False, 0.0, ""


def build_hotword_list(
    custom_aliases: Optional[Dict[str, Sequence[str]]] = None,
    extra_hotwords: Optional[Iterable[str]] = None,
) -> List[str]:
    """Assemble prioritized hotword list: custom nicknames first, then core AI/IDE names."""
    seen = set()
    ordered: List[str] = []

    def _add(item: str) -> None:
        cleaned = (item or "").strip()
        if cleaned and cleaned.lower() not in seen:
            seen.add(cleaned.lower())
            ordered.append(cleaned)

    # 1. User custom nicknames have top priority in Whisper hotwords
    if custom_aliases:
        for alias_list in custom_aliases.values():
            for alias in alias_list:
                _add(alias)

    # 2. Extra user hotwords
    if extra_hotwords:
        for hw in extra_hotwords:
            _add(hw)

    # 3. Core AI & desktop app names
    for core in (
        "ChatGPT",
        "Claude",
        "Gemini",
        "DeepSeek",
        "Perplexity",
        "Kimi",
        "豆包",
        "元宝",
        "Grok",
        "Cursor",
        "VS Code",
        "Chrome",
        "Edge",
        "PowerShell",
        "Terminal",
        "Antigravity",
        "Obsidian",
    ):
        _add(core)

    return ordered
