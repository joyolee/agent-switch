from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import re
from typing import Any, Dict, Optional

try:  # Python 3.11+
    import tomllib  # type: ignore
except ImportError:  # pragma: no cover - Python <3.11 fallback
    tomllib = None  # type: ignore


def _parse_toml_value(raw: str) -> Any:
    raw = raw.strip()
    if not raw:
        return ""
    if (raw.startswith('"') and raw.endswith('"')) or (
        raw.startswith("'") and raw.endswith("'")
    ):
        inner = raw[1:-1]
        if raw.startswith('"'):
            inner = (
                inner.replace(r"\"", '"')
                .replace(r"\\", "\\")
                .replace(r"\n", "\n")
                .replace(r"\t", "\t")
            )
        return inner
    lower = raw.lower()
    if lower == "true":
        return True
    if lower == "false":
        return False
    if raw.startswith("[") and raw.endswith("]"):
        inside = raw[1:-1].strip()
        if not inside:
            return []
        return [_parse_toml_value(item) for item in inside.split(",")]
    if re.fullmatch(r"[+-]?\d+", raw):
        return int(raw)
    if re.fullmatch(r"[+-]?(\d+\.\d*|\.\d+)([eE][+-]?\d+)?", raw):
        return float(raw)
    return raw


def _strip_toml_comment(line: str) -> str:
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_double:
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            return line[:idx]
    return line


def parse_simple_toml(text: str) -> Dict[str, Any]:
    """Minimal zero-dependency TOML parser for flat & sectioned key-value configs."""
    data: Dict[str, Any] = {}
    current: Dict[str, Any] = data
    for raw_line in text.splitlines():
        line = _strip_toml_comment(raw_line).strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
            current = data
            for part in section.split("."):
                part = part.strip()
                if part not in current or not isinstance(current[part], dict):
                    current[part] = {}
                current = current[part]
            continue
        if "=" in line:
            key, val = line.split("=", 1)
            current[key.strip()] = _parse_toml_value(val)
    return data


def load_toml_file(path: Path) -> Dict[str, Any]:
    raw_bytes = path.read_bytes()
    if tomllib is not None:
        return tomllib.loads(raw_bytes.decode("utf-8"))
    return parse_simple_toml(raw_bytes.decode("utf-8"))


@dataclass
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 18765


@dataclass
class StoreConfig:
    db_path: str = "data/agent_switch.db"


@dataclass
class WindowsConfig:
    enabled: bool = True
    poll_interval_sec: float = 0.75


@dataclass
class RouterConfig:
    recency_half_life_sec: float = 1800.0
    llm_fallback_threshold: float = 0.45


@dataclass
class LLMConfig:
    enabled: bool = False
    provider: str = "openai"  # "openai" | "ollama"
    base_url: str = "http://127.0.0.1:11434"
    model: str = "qwen2.5:3b"
    api_key: str = ""
    timeout_sec: float = 2.5


@dataclass
class ASRConfig:
    engine: str = "auto"  # "auto" | "onnx-asr" | "faster-whisper" | "openai" | "text"
    onnx_model: str = "nemo-parakeet-tdt-0.6b-v3"
    whisper_model: str = "base"
    whisper_device: str = "cpu"
    whisper_compute_type: str = "int8"
    whisper_language: str = ""
    whisper_prompt: str = (
        "AgentSwitch commands: 打开 Chrome, Edge, Cursor, VS Code, PowerShell, Terminal, "
        "Antigravity, Obsidian, ChatGPT, Claude, Gemini, DeepSeek, Perplexity, Kimi, 豆包, 元宝, Grok. "
        "切到, 切回, 打开, 最小化, 收起来, 退下, 你可以走了, 看看状态, 跑完了吗, "
        "switch to, open, minimize, hide, status, zurück zu, fertig, weg."
    )
    hotword_biasing: bool = True
    extra_hotwords: list = field(default_factory=list)
    openai_base_url: str = "https://api.openai.com/v1"
    openai_api_key: str = ""
    openai_model: str = "whisper-1"
    sample_rate: int = 16000
    max_record_sec: float = 12.0
    device_index: int = -1


@dataclass
class UIConfig:
    enabled: bool = True
    backend: str = "auto"  # "auto" | "webview" | "tkinter"
    show_dock: bool = True
    crew_style: str = "work"  # "work" | "buddy"
    start_visible: bool = False
    opacity: float = 0.96
    toast_duration_ms: int = 5500


@dataclass
class HotkeysConfig:
    enabled: bool = True
    ptt: str = "alt+space"
    toggle_overlay: str = "ctrl+shift+space"
    native_voice: str = "alt+d"


@dataclass
class VoiceTriggerConfig:
    enabled: bool = True
    # Optional fallback to Windows native Win+H voice typing if no in-app mic button is found
    fallback_win_h: bool = False
    uia_max_depth: int = 16
    uia_timeout_sec: float = 2.0


@dataclass
class AppConfig:
    server: ServerConfig = field(default_factory=ServerConfig)
    store: StoreConfig = field(default_factory=StoreConfig)
    windows: WindowsConfig = field(default_factory=WindowsConfig)
    router: RouterConfig = field(default_factory=RouterConfig)
    llm: LLMConfig = field(default_factory=LLMConfig)
    asr: ASRConfig = field(default_factory=ASRConfig)
    ui: UIConfig = field(default_factory=UIConfig)
    hotkeys: HotkeysConfig = field(default_factory=HotkeysConfig)
    voice: VoiceTriggerConfig = field(default_factory=VoiceTriggerConfig)
    aliases: Dict[str, list] = field(default_factory=dict)
    personas: Dict[str, str] = field(default_factory=dict)
    apps: Dict[str, str] = field(default_factory=dict)
    voice_triggers: Dict[str, str] = field(default_factory=dict)
    config_path: str = "config.toml"


def _apply_section(target: Any, values: Dict[str, Any]) -> None:
    for key, value in values.items():
        if hasattr(target, key):
            setattr(target, key, value)


def _normalize_aliases(raw_aliases: Dict[str, Any]) -> Dict[str, list]:
    out: Dict[str, list] = {}
    for provider, val in raw_aliases.items():
        key = str(provider).strip().lower()
        if not key:
            continue
        if isinstance(val, str):
            items = [v.strip() for v in re.split(r"[,，]", val) if v.strip()]
        elif isinstance(val, (list, tuple)):
            items = [str(v).strip() for v in val if str(v).strip()]
        else:
            continue
        if items:
            out[key] = items
    return out


def _format_toml_string(val: str) -> str:
    escaped = val.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def render_aliases_toml_section(aliases: Dict[str, Any]) -> str:
    """Render a clean `[aliases]` TOML section."""
    normalized = _normalize_aliases(aliases)
    lines = [
        "[aliases]",
        "# Custom nicknames for any AI provider or desktop app.",
        "# Automatically used for BOTH ASR hotword biasing AND fuzzy phonetic routing!",
    ]
    for provider in sorted(normalized.keys()):
        items = ", ".join(_format_toml_string(item) for item in normalized[provider])
        lines.append(f"{provider} = [{items}]")
    return "\n".join(lines) + "\n"


def _replace_toml_section(
    section_name: str,
    section_text: str,
    path: Optional[str] = None,
) -> Path:
    target = Path(path or os.environ.get("AGENTSWITCH_CONFIG") or "config.toml")
    if not target.exists():
        example = target.parent / "config.example.toml"
        existing = example.read_text(encoding="utf-8") if example.is_file() else ""
    else:
        existing = target.read_text(encoding="utf-8")

    if not existing.strip():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(section_text, encoding="utf-8")
        return target

    header = f"[{section_name}]"
    lines = existing.splitlines(keepends=True)
    start_idx: Optional[int] = None
    end_idx: Optional[int] = None
    for i, line in enumerate(lines):
        stripped = _strip_toml_comment(line).strip()
        if stripped == header:
            start_idx = i
            continue
        if start_idx is not None and stripped.startswith("[") and stripped.endswith("]"):
            end_idx = i
            break

    if start_idx is not None:
        before = "".join(lines[:start_idx]).rstrip()
        after = "".join(lines[end_idx:]).lstrip("\r\n") if end_idx is not None else ""
        parts = []
        if before:
            parts.append(before + "\n\n")
        parts.append(section_text)
        if after:
            parts.append("\n" + after)
        new_content = "".join(parts)
    else:
        new_content = existing.rstrip() + "\n\n" + section_text

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(new_content, encoding="utf-8")
    return target


def save_aliases_to_config(
    aliases: Dict[str, Any],
    path: Optional[str] = None,
) -> Path:
    """Persist `[aliases]` to config.toml while preserving all other sections and comments."""
    return _replace_toml_section("aliases", render_aliases_toml_section(aliases), path=path)


def render_personas_toml_section(personas: Dict[str, Any]) -> str:
    """Render a clean `[personas]` TOML section (`provider = "species:style"`)."""
    lines = [
        "[personas]",
        '# Character species & outfit style per provider: "<species>:<style>"',
        '# Species: shiba | cat | fox | penguin | owl | corgi   Style: work (suit) | buddy (t-shirt)',
    ]
    for provider in sorted(personas.keys()):
        key = str(provider).strip().lower()
        val = str(personas[provider]).strip().lower()
        if key and val:
            lines.append(f"{key} = {_format_toml_string(val)}")
    return "\n".join(lines) + "\n"


def save_personas_to_config(
    personas: Dict[str, Any],
    path: Optional[str] = None,
) -> Path:
    """Persist `[personas]` to config.toml while preserving all other sections and comments."""
    return _replace_toml_section("personas", render_personas_toml_section(personas), path=path)


def load_config(path: Optional[str] = None) -> AppConfig:
    cfg = AppConfig()
    candidates = []
    if path:
        candidates.append(Path(path))
    else:
        env_path = os.environ.get("AGENTSWITCH_CONFIG")
        if env_path:
            candidates.append(Path(env_path))
        candidates.append(Path("config.toml"))

    chosen: Optional[Path] = None
    for candidate in candidates:
        if candidate.is_file():
            chosen = candidate
            break

    if chosen is not None:
        cfg.config_path = str(chosen)
        raw = load_toml_file(chosen)
        section_map = {
            "server": cfg.server,
            "store": cfg.store,
            "windows": cfg.windows,
            "router": cfg.router,
            "llm": cfg.llm,
            "asr": cfg.asr,
            "ui": cfg.ui,
            "hotkeys": cfg.hotkeys,
            "voice": cfg.voice,
        }
        for name, obj in section_map.items():
            if isinstance(raw.get(name), dict):
                _apply_section(obj, raw[name])
        if isinstance(raw.get("aliases"), dict):
            cfg.aliases = _normalize_aliases(raw["aliases"])
        if isinstance(raw.get("personas"), dict):
            cfg.personas = {
                str(k).strip().lower(): str(v).strip().lower()
                for k, v in raw["personas"].items()
                if str(k).strip() and str(v).strip()
            }
        if isinstance(raw.get("apps"), dict):
            cfg.apps = {
                str(k).strip().lower(): str(v).strip()
                for k, v in raw["apps"].items()
                if str(k).strip() and str(v).strip()
            }
        if isinstance(raw.get("voice_triggers"), dict):
            cfg.voice_triggers = {
                str(k).strip().lower(): str(v).strip()
                for k, v in raw["voice_triggers"].items()
                if str(k).strip() and str(v).strip()
            }
    elif path:
        cfg.config_path = path

    # Allow environment overrides for API keys without writing secrets to disk
    if not cfg.llm.api_key and os.environ.get("OPENAI_API_KEY"):
        cfg.llm.api_key = os.environ["OPENAI_API_KEY"]
    if not cfg.asr.openai_api_key and os.environ.get("OPENAI_API_KEY"):
        cfg.asr.openai_api_key = os.environ["OPENAI_API_KEY"]

    return cfg
