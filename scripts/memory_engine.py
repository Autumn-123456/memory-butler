#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""记忆管家 · 记忆引擎

把 Claude Code 的 transcript(JSONL) 解析成按项目归档的记忆档案。

用法（在项目根目录执行）：
    python scripts\\memory_engine.py backup
    python scripts\\memory_engine.py migrate --project 示例项目 --dry-run
    python scripts\\memory_engine.py migrate --project 示例项目
    python scripts\\memory_engine.py capture --session <会话 id>
    python scripts\\memory_engine.py list
    python scripts\\memory_engine.py show 示例项目

约束：
- 只读 transcript，不改 ~/.claude 下的任何文件。
- 只新增 projects/、backups/、config.json、index.json；不修改历史数据目录。
- 不联网、不调用模型、无第三方依赖。
- 写入前脱敏，所有文本有长度上限。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

VERSION = 2
API_VERSION = 1
API_SCHEMA_VERSION = 1
EXIT_OK = 0
EXIT_ERROR = 1
EXIT_SKIP = 2
DEFAULT_DATA_DIR = Path(
    os.environ.get(
        "CLAUDE_PLUGIN_DATA",
        str(Path.home() / ".claude" / "memory-butler"),
    )
)
DATA_DIR = Path(os.environ.get("MEMORY_BUTLER_DATA_DIR", str(DEFAULT_DATA_DIR)))
CLAUDE_PROJECTS = Path(
    os.environ.get("CLAUDE_PROJECTS_DIR", str(Path.home() / ".claude" / "projects"))
)
if not os.environ.get("CLAUDE_PROJECTS_DIR"):
    config_dir = os.environ.get("CLAUDE_CONFIG_DIR", "").strip()
    if config_dir:
        CLAUDE_PROJECTS = Path(config_dir) / "projects"

MAX_HUMAN_TURNS = 300
MAX_HUMAN_CHARS = 500
MAX_ASSISTANT_CHARS = 1200
MAX_SECTION_CHARS = 8000
MAX_DECISIONS = 12
MAX_FILES = 30
MAX_BULLETS = 15
MAX_QUESTIONS_PER_SESSION = 20
MAX_HANDOFF_CHARS = 4000
MAX_UNDO_ITEMS = 50
MAX_HISTORY_BYTES = 512 * 1024
MAX_MANUAL_CHARS = 20_000
MAX_DECISION_CANDIDATES = 8
MAX_CANDIDATES_PER_SESSION = 3
MAX_CANDIDATE_CHARS = 240
SEARCH_DB_NAME = "memory.db"
SEARCH_SCHEMA_VERSION = 2
SEARCH_DEFAULT_LIMIT = 60
SEARCH_MAX_QUERY_CHARS = 128
VERIFY_SCHEMA = 1
VERIFY_GIT_TIMEOUT = 2.0
VERIFY_TOTAL_TIMEOUT = 2.5
VERIFY_LOCK_WAIT = 1.5
VERIFY_MAX_FILES = 8
VERIFY_HASH_MAX_BYTES = 2_000_000
CANDIDATE_DECISION_RE = re.compile(
    r"(?<![的个这那])决定(?:用|使用|采用|选用|选|做|不|把|以|是|要)?"
    r"|确定(?:用|使用|采用|选用|选|选择|把|要)"
    r"|(?<![转变切替更编合兑])改用"
    r"|(?<![转变切替更编合兑])改成"
    r"|(?<![转变切替更编合兑])换成"
    r"|统一(?:用|成)"
    r"|定为|确定为|采用|选用"
)
CANDIDATE_CONSTRAINT_RE = re.compile(
    r"(?<!要)不要|不得|不许|不准|禁止|必须"
    r"|别(?:再)?(?:用|动|把|写|改|加|删|碰|发|装|放)"
    r"|不能|不可以|一律不|以后都|约定|约束条件|约束是|前提是|原则是"
)
CANDIDATE_EN_DECISION_RE = re.compile(
    r"^(?:we|i)\s+(?:finally\s+|already\s+)?"
    r"(?:decided|will\s+use|will\s+not|won't|must\b|should\s+not\b|don't\b|do\s+not\b)",
    re.I,
)
CANDIDATE_EN_CONSTRAINT_RE = re.compile(
    r"\b(?:must|never|should\s+not|do\s+not|don't|won't|constraint)\b", re.I
)
CANDIDATE_QUESTION_RE = re.compile(
    r"[？?]\s*[”\"』」]?\s*$|^(?:我想问|想问|请问|问一下)"
    r"|是什么意思|什么意思|为什么|怎么(?:样|做|办|用|才能|回事|理解)?|如何|什么作用"
    r"|能不能|可不可以|要不要|会不会|该不该|行不行|好不好|是否"
    r"|吗\s*[。！!？]?\s*[”\"』」]?\s*$|呢\s*[。！!？]?\s*[”\"』」]?\s*$"
)
CANDIDATE_HYPOTHETICAL_RE = re.compile(
    r"如果|假如|假设|要是|例如|比如|举例|可能|也许|大概|或许|推测"
)
CANDIDATE_TASK_INSTRUCTION_RE = re.compile(
    r"先别动手|把.*方案给我|分哪几个步骤|分几步|下一步(?:做|干)什么|你打算怎么"
)
GLOBAL_CONSTRAINT_HEADING_RE = re.compile(
    r"CLAUDE\.md|global constraints|global CLAUDE|Standing constraints|"
    r"Security-relevant (?:user )?constraints|Binding global constraints|"
    r"still in force|must continue to apply|沿用全局规则|安全/操作约束",
    re.I,
)
META_CANDIDATE_PREFIX_RE = re.compile(
    r"^(?:Security-relevant|Standing constraints|Binding global|Global constraints|"
    r"All user messages|Primary Request|Summary|User selections|"
    r"安全/操作约束|操作约束|沿用全局规则|全局规则)\b|"
    r"^(?:安全/操作约束|操作约束|沿用全局规则)",
    re.I,
)
_HAN_RE = re.compile(r"[㐀-鿿]")
FILE_PATH_RE = re.compile(
    r"(?:[A-Za-z]:[\\/]|/)?(?:[\w.\-]+[\\/])*[\w.\-]+\.(?:py|pyw|tsx?|jsx?|mjs|cjs|json|md|markdown|"
    r"toml|ya?ml|ini|cfg|conf|txt|csv|html?|css|scss|less|sh|bash|ps1|bat|cmd|sql|go|rs|java|kt|"
    r"c|cc|cpp|hpp?|cs|rb|php|vue|svelte|xml|lock)",
    re.I,
)

DEFAULT_MANUAL = (
    "（在这里补充你希望长期保留的说明：项目背景、你的偏好、不能动的东西。\n"
    "重新生成档案时，这一段会原样保留。）"
)

DEFAULT_CONFIG = {
    "version": VERSION,
    "mergeRules": [],
    "privacy": {
        "level": "credentials",
        "literals": [],
        "patterns": [],
    },
}

SECRET_PATTERNS = [
    (re.compile(r"(?<![A-Za-z0-9])(?:sk|pk|rk)-[A-Za-z0-9_-]{12,}"), "[REDACTED]"),
    (re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"), "[REDACTED]"),
    (re.compile(r"github_pat_[A-Za-z0-9_]{20,}"), "[REDACTED]"),
    (re.compile(r"AKIA[0-9A-Z]{16}"), "[REDACTED]"),
    (re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"), "[REDACTED]"),
    (re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-]{12,}"), "Bearer [REDACTED]"),
    (
        re.compile(
            r"(?i)\b(api[_-]?key|access[_-]?token|auth[_-]?token|token|password|passwd|secret)"
            r"\b\s*[:=]\s*['\"]?[A-Za-z0-9_\-./+=]{8,}['\"]?"
        ),
        r"\1=[REDACTED]",
    ),
    (
        # DB_PASSWORD=..., OPENAI_API_KEY=..., ANTHROPIC_AUTH_TOKEN=...
        re.compile(
            r"(?i)\b([A-Z][A-Z0-9_]*(?:PASSWORD|PASSWD|SECRET|TOKEN|API_KEY|ACCESS_KEY|PRIVATE_KEY))"
            r"\b\s*[:=]\s*['\"]?[^\s'\",;]{4,}['\"]?"
        ),
        r"\1=[REDACTED]",
    ),
    (
        # 中文键名：密码：xxx、令牌=xxx
        re.compile(r"(密码|口令|密钥|秘钥|令牌)\s*[:：=]\s*[^\s，。；;]{4,}"),
        r"\1=[REDACTED]",
    ),
    (
        re.compile(
            r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
            re.S,
        ),
        "[REDACTED]",
    ),
]

# Optional personal-information presets, enabled with privacy.level="personal".
# They are opt-in because project notes legitimately contain example emails or
# numbers; custom literals/patterns are always applied on top of the level.
PII_PATTERNS = [
    (
        re.compile(r"(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)+(?![\w-])"),
        "[REDACTED]",
    ),
    (re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"), "[REDACTED]"),
    (
        re.compile(
            r"(?<!\d)[1-9]\d{5}(?:19|20)\d{2}"
            r"(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)"
        ),
        "[REDACTED]",
    ),
]
_REDACT_RULES_CACHE: dict = {"key": None, "rules": None}


def _compile_privacy_rules() -> tuple:
    config = load_config()
    privacy = config.get("privacy") if isinstance(config, dict) else {}
    if not isinstance(privacy, dict):
        privacy = {}
    level = str(privacy.get("level") or "credentials").strip().lower()
    if level not in ("credentials", "personal"):
        level = "credentials"
    rules: list[tuple[re.Pattern, object]] = list(SECRET_PATTERNS)
    if level == "personal":
        rules.extend(PII_PATTERNS)
    literals = privacy.get("literals")
    if isinstance(literals, list):
        clean = sorted(
            {
                str(item)
                for item in literals
                if isinstance(item, (str, int, float)) and str(item)
            },
            key=len,
            reverse=True,
        )
        for literal in clean:
            rules.append((re.compile(re.escape(literal)), "[REDACTED]"))
    patterns = privacy.get("patterns")
    if isinstance(patterns, list):
        for item in patterns:
            if isinstance(item, str):
                pattern, replacement = item, "[REDACTED]"
            elif isinstance(item, dict):
                pattern = item.get("pattern") or item.get("regex")
                replacement = item.get("replacement", "[REDACTED]")
            else:
                continue
            if not isinstance(pattern, str) or not pattern:
                continue
            if not isinstance(replacement, str):
                replacement = "[REDACTED]"
            try:
                compiled = re.compile(pattern)
            except re.error:
                continue
            rules.append((compiled, replacement))
    return tuple(rules)


def _redaction_rules() -> tuple:
    path = DATA_DIR / "config.json"
    try:
        stat = path.stat()
        key = (str(path), stat.st_mtime_ns, stat.st_size)
    except OSError:
        key = (str(path), None, None)
    if _REDACT_RULES_CACHE["key"] == key and _REDACT_RULES_CACHE["rules"] is not None:
        return _REDACT_RULES_CACHE["rules"]
    rules = _compile_privacy_rules()
    _REDACT_RULES_CACHE["key"] = key
    _REDACT_RULES_CACHE["rules"] = rules
    return rules


# Compact summaries often carry the harness's own resume instructions. They are
# meant for the model that wrote the summary, not for the next project session.
SUMMARY_NOISE_PATTERNS = [
    re.compile(r"^\s*If you need specific details from before compaction.*$", re.I),
    re.compile(r"^\s*Continue the conversation from where it left off.*$", re.I),
    re.compile(r"^\s*Resume directly\b.*$", re.I),
    re.compile(
        r"^\s*Pick up the last task as if the break never happened\.?\s*$", re.I
    ),
    re.compile(
        r"^\s*This session is being continued from a previous conversation.*$", re.I
    ),
    re.compile(r"^\s*Immediately before (?:this summary|the summary request)\b.*$", re.I),
    re.compile(r"^\s*The last tool result was\b.*$", re.I),
    re.compile(r"^\s*The last assistant text before\b.*$", re.I),
    re.compile(r"^\s*No response requested\.?\s*$", re.I),
]
TRANSCRIPT_PATH_RE = re.compile(
    r"(?:[A-Za-z]:[\\/]|/)[^\s`'\"]*?[\\/]\.claude[\\/]projects[\\/][^\s`'\"]*?\.jsonl",
    re.I,
)

SECTION_NAMES = {
    "1": "Primary Request and Intent",
    "2": "Key Technical Concepts",
    "3": "Files and Code Sections",
    "4": "Errors and fixes",
    "5": "Problem Solving",
    "6": "All user messages",
    "7": "Pending Tasks",
    "8": "Current Work",
    "9": "Optional Next Step",
}

HEADING_RE = re.compile(
    r"^\s{0,3}(\d{1,2})\.\s+(?:\*\*)?([A-Za-z][^*:]{2,80}?)(?:\*\*)?\s*:?\s*$"
)
MANUAL_RE = re.compile(r"<!-- MANUAL:BEGIN -->(.*?)<!-- MANUAL:END -->", re.S)

INTERESTING = (
    '"type":"assistant"',
    '"type": "assistant"',
    '"type":"user"',
    '"type": "user"',
    '"type":"custom-title"',
    '"type": "custom-title"',
    '"ai-title"',
    '"agent-name"',
)


# ---------------------------------------------------------------- utilities


def redact(text: str) -> str:
    if not text:
        return ""
    for pattern, repl in _redaction_rules():
        text = pattern.sub(repl, text)
    return text


def strip_summary_noise(text: str) -> str:
    """Drop resume instructions and transcript pointers from compact summaries."""
    lines: list[str] = []
    for line in (text or "").splitlines():
        if any(pattern.match(line) for pattern in SUMMARY_NOISE_PATTERNS):
            continue
        line = TRANSCRIPT_PATH_RE.sub("[transcript 路径已省略]", line)
        if line.strip():
            lines.append(line)
    return "\n".join(lines)


def normalize_file_path(path: str) -> str:
    """One key per file on Windows: backslashes and a lower-case drive letter."""
    result = str(path or "").strip().replace("/", "\\")
    if re.match(r"^[A-Za-z]:", result):
        result = result[0].lower() + result[1:]
    return result


# ---------------------------------------------------------------- export path sanitization

_EXPORT_WIN_ABS_RE = re.compile(r"^[A-Za-z]:[\\/]")
_EXPORT_PATH_IN_TEXT_RE = re.compile(
    r"(?P<win>(?<![A-Za-z0-9_])[A-Za-z]:[\\/][^\s\"'<>|，。；;）)\]]+)"
    r"|(?P<unc>(?<![A-Za-z0-9_\\])\\\\[^\s\"'<>|，。；;）)\]]+)"
    r"|(?P<unix>(?<![\w:/])/(?:[^\s/\"'<>|，。；;）)\]]+/)+[^\s/\"'<>|，。；;）)\]]*)"
)


def _export_root_normalize(root: str) -> str:
    return str(root or "").strip().replace("\\", "/").rstrip("/")


def _export_root_key(root_norm: str) -> str:
    return root_norm.lower() if re.match(r"^[A-Za-z]:/", root_norm) else root_norm


def sanitize_export_path(path: str, workspace_roots=None) -> str:
    """Relativize an absolute path for external output; keep relative paths as-is.

    Absolute paths inside a known workspace root become a relative path with
    forward slashes; paths outside every root become ``<外部>/<basename>`` so no
    absolute prefix, user name or drive leaks. Relative paths are untouched.
    """
    raw = str(path or "").strip()
    if not raw:
        return ""
    win_abs = bool(_EXPORT_WIN_ABS_RE.match(raw))
    drive_relative = bool(re.match(r"^[A-Za-z]:", raw)) and not win_abs
    unc = raw.startswith("\\\\") or raw.startswith("//")
    unix_abs = raw.startswith("/") and not unc
    if not (win_abs or drive_relative or unc or unix_abs):
        return raw
    norm_raw = raw.replace("\\", "/")
    cleaned = norm_raw.rstrip("/")
    basename = cleaned.rsplit("/", 1)[-1] if "/" in cleaned else cleaned
    if re.fullmatch(r"[A-Za-z]:", basename or ""):
        basename = ""
    if win_abs:
        raw_key = norm_raw.lower()
        for root in workspace_roots or []:
            root_norm = _export_root_normalize(root)
            if not root_norm or not re.match(r"^[A-Za-z]:/", root_norm):
                continue
            root_key = root_norm.lower()
            if raw_key == root_key:
                return basename or "."
            if raw_key.startswith(root_key + "/"):
                relative = norm_raw[len(root_norm) + 1 :]
                return relative or basename
        return f"<外部>/{basename}" if basename else "<外部>"
    if unix_abs:
        raw_key = norm_raw
        for root in workspace_roots or []:
            root_norm = _export_root_normalize(root)
            if not root_norm.startswith("/"):
                continue
            if raw_key == root_norm:
                return basename or "."
            if raw_key.startswith(root_norm + "/"):
                relative = norm_raw[len(root_norm) + 1 :]
                return relative or basename
        return f"<外部>/{basename}" if basename else "<外部>"
    return f"<外部>/{basename}" if basename else "<外部>"


def sanitize_export_text(text: str, workspace_roots=None) -> str:
    """Replace absolute path substrings in free text for external output."""
    if not isinstance(text, str) or not text:
        return text

    def replace(match) -> str:
        return sanitize_export_path(match.group(0), workspace_roots)

    return _EXPORT_PATH_IN_TEXT_RE.sub(replace, text)


def _sanitize_export_value(value, workspace_roots):
    if isinstance(value, str):
        return sanitize_export_text(value, workspace_roots)
    if isinstance(value, list):
        return [_sanitize_export_value(item, workspace_roots) for item in value]
    if isinstance(value, dict):
        return {
            key: _sanitize_export_value(item, workspace_roots)
            for key, item in value.items()
        }
    return value


def _sanitize_verification_export(record, workspace_roots=None) -> dict:
    """Deep-copy a verification record with local absolute paths relativized."""
    if not isinstance(record, dict):
        return record
    roots = list(workspace_roots or [])
    out = json.loads(json.dumps(record))
    workspaces = out.get("workspaces")
    if isinstance(workspaces, list):
        for item in workspaces:
            if isinstance(item, dict) and isinstance(item.get("path"), str):
                item["path"] = sanitize_export_path(item["path"], roots)
    for key in ("files_missing", "files_changed"):
        values = out.get(key)
        if isinstance(values, list):
            out[key] = [
                sanitize_export_path(value, roots)
                if isinstance(value, str)
                else value
                for value in values
            ]
    baseline = out.get("file_baseline")
    if isinstance(baseline, dict):
        cleaned_baseline: dict = {}
        for key, value in baseline.items():
            safe_key = sanitize_export_path(str(key), roots)
            if safe_key in cleaned_baseline:
                base = safe_key
                index = 2
                while f"{base}#{index}" in cleaned_baseline:
                    index += 1
                safe_key = f"{base}#{index}"
            cleaned_baseline[safe_key] = value
        out["file_baseline"] = cleaned_baseline
    return _sanitize_export_value(out, roots)


def _project_workspace_roots(doc, state=None) -> list[str]:
    roots: list[str] = []
    seen: set[str] = set()

    def add(value) -> None:
        norm = _export_root_normalize(value)
        if not norm:
            return
        if not (re.match(r"^[A-Za-z]:/", norm) or norm.startswith("/")):
            return
        key = _export_root_key(norm)
        if key in seen:
            return
        seen.add(key)
        roots.append(norm)

    if isinstance(doc, dict):
        for group in doc.get("groups") or []:
            if isinstance(group, dict):
                add(group.get("workspace"))
    if isinstance(state, dict):
        for session in state.get("sessions") or []:
            if isinstance(session, dict):
                add(session.get("workspace"))
                add(session.get("cwd"))
    return sorted(roots, key=len, reverse=True)


def _all_project_workspace_roots() -> list[str]:
    roots: list[str] = []
    seen: set[str] = set()
    for project_dir, doc in iter_project_docs():
        state = load_json(project_dir / "state.json", {})
        for root in _project_workspace_roots(doc, state if isinstance(state, dict) else None):
            key = _export_root_key(root)
            if key in seen:
                continue
            seen.add(key)
            roots.append(root)
    return sorted(roots, key=len, reverse=True)


def ensure_group_ids(groups: list[dict], project_name: str) -> list[dict]:
    """Repair old groups with no id/name so matching and state stay stable."""
    cleaned: list[dict] = []
    for group in groups:
        if not isinstance(group, dict):
            continue
        item = dict(group)
        if not str(item.get("id") or "").strip():
            item["id"] = uuid.uuid4().hex
        if not str(item.get("name") or "").strip():
            item["name"] = project_name
        cleaned.append(item)
    return cleaned


def short(text: str, limit: int) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "…"


def clean_bullet(line: str) -> str:
    line = line.strip()
    line = re.sub(r"^(?:[-*+]|\d+[.)])\s+", "", line)
    line = re.sub(r"^\[[ xX]\]\s*", "", line)
    return redact(line.strip())


def parse_bullets(text: str, limit: int = MAX_BULLETS) -> list[str]:
    """取顶层列表项（缩进 <= 3 空格）；压缩摘要里的嵌套项通常缩进 5+。"""
    items: list[str] = []
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        if not re.match(r"^\s*(?:[-*+]|\d+[.)])\s+", line):
            continue
        indent = len(line) - len(line.lstrip(" "))
        if indent > 3:
            continue
        item = clean_bullet(line)
        if item:
            items.append(item)
        if len(items) >= limit:
            break
    return items


def tidy_block(text: str, limit: int) -> str:
    text = strip_summary_noise((text or "").strip())
    text = redact(text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return short(text, limit)


def fmt_time(value: str, with_time: bool = True) -> str:
    if not value:
        return "未知时间"
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            dt = dt.astimezone()
        return dt.strftime("%Y-%m-%d %H:%M" if with_time else "%Y-%m-%d")
    except Exception:
        head = str(value)[:16].replace("T", " ")
        return head or "未知时间"


def fmt_date(value: str) -> str:
    return fmt_time(value, with_time=False)


def human_count(session: dict) -> int:
    value = session.get("human_turns")
    if isinstance(value, list):
        return len(value)
    if isinstance(value, int):
        return value
    return int((session.get("counts") or {}).get("human", 0) or 0)


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


# ---------------------------------------------------------------- Core JSON API

def emit_core(payload: dict) -> None:
    """Write exactly one JSON object to stdout (the Core API contract)."""
    print(json.dumps(payload, ensure_ascii=False, default=str))


def core_ok(command: str, **fields) -> dict:
    payload = {
        "ok": True,
        "api_version": API_VERSION,
        "schema_version": API_SCHEMA_VERSION,
        "command": command,
    }
    payload.update(fields)
    return payload


def core_error(
    command: str,
    error_code: str,
    message: str,
    *,
    skipped: bool = False,
    reason: str = "",
    warnings: list[str] | None = None,
    **extra,
) -> dict:
    payload = {
        "ok": False,
        "api_version": API_VERSION,
        "schema_version": API_SCHEMA_VERSION,
        "command": command,
        "error": message,
        "error_code": error_code,
        "skipped": bool(skipped),
    }
    if reason:
        payload["reason"] = reason
    if warnings is not None:
        payload["warnings"] = list(warnings)
    payload.update(extra)
    return payload


def load_json(path: Path, default=None):
    try:
        with path.open("r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.replace(tmp, path)


def atomic_write_json(path: Path, data) -> None:
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def safe_name(name: str) -> str:
    name = re.sub(r'[<>:"/\\|?*]', "_", name or "").strip(" .")
    return name or "未命名项目"


WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def validate_project_name(name: str) -> tuple[str, str]:
    """Return a cleaned project name, or a human-readable refusal."""
    cleaned = (name or "").strip()
    if not cleaned:
        return "", "项目名不能为空。"
    if len(cleaned) > 80:
        return "", "项目名太长（最多 80 个字符）。"
    if cleaned.split(".")[0].strip().upper() in WINDOWS_RESERVED_NAMES:
        return "", f"「{cleaned}」是 Windows 保留名，不能用作项目名。"
    if safe_name(cleaned) == "未命名项目":
        return "", "项目名无效：去掉路径符号后为空。"
    return cleaned, ""


def norm_name(value) -> str:
    """Comparison key for project names: no whitespace, case-insensitive."""
    return re.sub(r"\s+", "", str(value or "")).lower()


def clean_alias(value) -> str:
    """Display form of an alias: Unicode whitespace collapsed to one space."""
    return " ".join(str(value or "").split())


def project_group_names(doc: dict) -> list[str]:
    """Group names are routing labels, not stored aliases.

    Keeping them out of `project.json.aliases` means removing an alias cannot
    be undone by the next capture/rebuild, while exact lookup can still resolve
    a group name through find_project_matches.
    """
    name = norm_name(doc.get("name"))
    names: list[str] = []
    for group in doc.get("groups") or []:
        if not isinstance(group, dict):
            continue
        label = clean_alias(group.get("name"))
        if label and norm_name(label) != name:
            names.append(label)
    return names


def is_archived(doc: dict) -> bool:
    return bool(doc.get("archived"))


def project_is_hidden(doc: dict) -> bool:
    """Private and archived projects are both absent from index.json."""
    return bool(doc.get("private")) or is_archived(doc)


def move_project_dir(src: Path, dst: Path) -> None:
    """Rename a project folder, allowing a case-only change on Windows."""
    if str(src) == str(dst):
        return
    if os.path.normcase(str(src)) == os.path.normcase(str(dst)):
        os.rename(str(src), str(dst))
        return
    if os.path.lexists(str(dst)):
        raise FileExistsError(f"目标目录已存在：{dst}")
    os.rename(str(src), str(dst))


def extract_text(content) -> str:
    """从 message.content 里取纯文本，忽略 thinking/tool_use/tool_result。"""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for block in content:
        if isinstance(block, str):
            parts.append(block)
        elif isinstance(block, dict) and block.get("type") == "text":
            text = block.get("text")
            if isinstance(text, str):
                parts.append(text)
    return "\n".join(p for p in parts if p).strip()


def clean_answer(raw: str) -> str:
    raw = (raw or "").strip()
    if not raw:
        return ""
    body = re.sub(
        r"^(?:The user answered:|Your questions have been answered:"
        r"|User has answered your questions:)\s*",
        "",
        raw,
    )
    body = re.split(
        r"\.\s*(?:Read the answers carefully|You can now continue)", body, maxsplit=1
    )[0]
    pairs = re.findall(r'"((?:[^"\\]|\\.)*)"="((?:[^"\\]|\\.)*)"', body)
    if pairs:
        answers = [answer.strip() for _, answer in pairs if answer.strip()]
        return redact("；".join(answers))
    match = re.search(r'="(.*?)"', body, re.S)
    if match:
        return redact(match.group(1).strip())
    return redact(body.strip().strip('"'))


# ---------------------------------------------------------------- transcript


def parse_compact(text: str) -> dict:
    """把压缩摘要拆成 9 段。返回 {raw_len, sections: {num: {title, text}}}。"""
    sections: dict[str, dict] = {}
    current: str | None = None
    buffer: list[str] = []

    def flush():
        if current is not None:
            sections[current] = {
                "title": SECTION_NAMES.get(current, current),
                "text": tidy_block(
                    strip_summary_noise("\n".join(buffer)), MAX_SECTION_CHARS
                ),
            }

    for line in (text or "").splitlines():
        match = HEADING_RE.match(line)
        num = match.group(1) if match else ""
        if match and 1 <= int(num) <= 9:
            flush()
            current = num
            buffer = []
        elif current is not None:
            buffer.append(line)
    flush()
    return {"raw_len": len(text or ""), "sections": sections}


def section_text(compact: dict | None, num: str) -> str:
    if not compact:
        return ""
    item = (compact.get("sections") or {}).get(num) or {}
    return item.get("text", "") if isinstance(item, dict) else ""


def _interesting(line: str) -> bool:
    return any(key in line for key in INTERESTING)


def parse_transcript(path: Path) -> dict:
    """读取一个 transcript JSONL，抽取记忆需要的字段。"""
    result = {
        "transcript": str(path),
        "session_id": path.stem,
        "title": "",
        "custom_title": "",
        "ai_title": "",
        "agent_name": "",
        "cwd": "",
        "git_branch": "",
        "first_at": "",
        "last_at": "",
        "human_turns": [],
        "last_assistant": "",
        "files": {},
        "bash_count": 0,
        "bash_samples": [],
        "asks": [],
        "todos": [],
        "compact": None,
        "counts": {
            "assistant": 0,
            "user": 0,
            "human": 0,
            "compacts": 0,
            "tool_use": {},
        },
    }
    ask_by_id: dict[str, dict] = {}
    last_assistant = ""

    try:
        fh = path.open("r", encoding="utf-8", errors="replace")
    except OSError:
        return result

    with fh:
        for line in fh:
            if not line.strip() or not _interesting(line):
                continue
            try:
                entry = json.loads(line)
            except Exception:
                continue
            if not isinstance(entry, dict):
                continue

            kind = entry.get("type")
            stamp = entry.get("timestamp") or ""
            if stamp:
                if not result["first_at"]:
                    result["first_at"] = stamp
                result["last_at"] = stamp

            cwd = entry.get("cwd")
            if isinstance(cwd, str) and cwd:
                result["cwd"] = cwd
            branch = entry.get("gitBranch")
            if isinstance(branch, str) and branch and branch.upper() != "HEAD":
                # Claude Code writes a literal "HEAD" on many entries; keep the
                # last real branch name instead of letting HEAD overwrite it.
                result["git_branch"] = branch

            if kind == "custom-title":
                value = entry.get("customTitle")
                if isinstance(value, str) and value.strip():
                    result["custom_title"] = redact(value.strip())
                continue
            if kind == "ai-title":
                value = entry.get("aiTitle")
                if isinstance(value, str) and value.strip():
                    result["ai_title"] = redact(value.strip())
                continue
            if kind == "agent-name":
                value = entry.get("agentName")
                if isinstance(value, str) and value.strip():
                    result["agent_name"] = redact(value.strip())
                continue

            message = entry.get("message")
            content = message.get("content") if isinstance(message, dict) else None

            if kind == "user":
                result["counts"]["user"] += 1
                if entry.get("isCompactSummary"):
                    result["counts"]["compacts"] += 1
                    text = extract_text(content)
                    if text:
                        result["compact"] = parse_compact(text)
                    continue
                origin = entry.get("origin")
                is_human = isinstance(origin, dict) and origin.get("kind") == "human"
                if is_human and not entry.get("isMeta"):
                    text = extract_text(content)
                    text = redact(text)
                    if text and not text.startswith("This session is being continued"):
                        result["counts"]["human"] += 1
                        if len(result["human_turns"]) < MAX_HUMAN_TURNS:
                            result["human_turns"].append(
                                {
                                    "at": stamp,
                                    "text": short(text, MAX_HUMAN_CHARS),
                                }
                            )
                # 配对 AskUserQuestion 的答案
                if isinstance(content, list):
                    for block in content:
                        if not isinstance(block, dict):
                            continue
                        if block.get("type") != "tool_result":
                            continue
                        ask = ask_by_id.get(str(block.get("tool_use_id") or ""))
                        if not ask:
                            continue
                        answer = extract_text(block.get("content"))
                        if answer:
                            ask["answer_raw"] = redact(answer)
                continue

            if kind == "assistant":
                result["counts"]["assistant"] += 1
                text = extract_text(content)
                if text:
                    last_assistant = redact(text)
                if not isinstance(content, list):
                    continue
                for block in content:
                    if not isinstance(block, dict) or block.get("type") != "tool_use":
                        continue
                    name = block.get("name") or ""
                    if not isinstance(name, str):
                        continue
                    tool_counts = result["counts"]["tool_use"]
                    tool_counts[name] = tool_counts.get(name, 0) + 1
                    tool_input = block.get("input")
                    if not isinstance(tool_input, dict):
                        tool_input = {}

                    if name in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
                        file_path = tool_input.get("file_path") or tool_input.get(
                            "notebook_path"
                        )
                        if isinstance(file_path, str) and file_path.strip():
                            file_path = normalize_file_path(file_path)
                            result["files"][file_path] = (
                                result["files"].get(file_path, 0) + 1
                            )
                    elif name == "Bash":
                        result["bash_count"] += 1
                        description = tool_input.get("description")
                        command = tool_input.get("command")
                        if len(result["bash_samples"]) < 40:
                            result["bash_samples"].append(
                                {
                                    "description": redact(
                                        short(str(description or ""), 120)
                                    ),
                                    "command": redact(short(str(command or ""), 200)),
                                }
                            )
                    elif name == "AskUserQuestion":
                        questions = tool_input.get("questions")
                        if isinstance(questions, list):
                            q_texts = [
                                redact(str(q.get("question") or "").strip())
                                for q in questions
                                if isinstance(q, dict) and q.get("question")
                            ]
                            if q_texts and len(ask_by_id) < MAX_QUESTIONS_PER_SESSION:
                                ask = {
                                    "id": str(block.get("id") or ""),
                                    "at": stamp,
                                    "questions": q_texts,
                                    "answer_raw": "",
                                }
                                ask_by_id[ask["id"]] = ask
                    elif name == "TodoWrite":
                        todos = tool_input.get("todos")
                        if isinstance(todos, list):
                            parsed = []
                            for todo in todos:
                                if not isinstance(todo, dict):
                                    continue
                                item = str(todo.get("content") or "").strip()
                                if not item:
                                    continue
                                parsed.append(
                                    {
                                        "content": redact(short(item, 200)),
                                        "status": str(todo.get("status") or ""),
                                    }
                                )
                            if parsed:
                                result["todos"] = parsed

    result["last_assistant"] = short(last_assistant, MAX_ASSISTANT_CHARS)
    result["asks"] = list(ask_by_id.values())
    result["files_top"] = sorted(
        result["files"].items(), key=lambda kv: kv[1], reverse=True
    )[:MAX_FILES]
    result["title"] = (
        result["custom_title"]
        or result["agent_name"]
        or result["ai_title"]
        or (result["human_turns"][0]["text"] if result["human_turns"] else "")
        or result["session_id"][:8]
    )
    return result


# ---------------------------------------------------------------- project data


def load_config() -> dict:
    path = DATA_DIR / "config.json"
    config = load_json(path)
    if isinstance(config, dict):
        return config
    return json.loads(json.dumps(DEFAULT_CONFIG))


def discover_groups() -> list[dict]:
    groups_dir = DATA_DIR / "groups"
    if not groups_dir.is_dir():
        return []
    groups: list[dict] = []
    for group_dir in sorted(groups_dir.iterdir()):
        if not group_dir.is_dir():
            continue
        meta = load_json(group_dir / "group.json") or {}
        sessions_dir = group_dir / "sessions"
        session_files = sorted(sessions_dir.glob("*.json")) if sessions_dir.is_dir() else []
        groups.append(
            {
                "dir": group_dir,
                "dir_name": group_dir.name,
                "id": meta.get("id", ""),
                "name": meta.get("name") or re.sub(r"-[0-9a-f]{8}$", "", group_dir.name),
                "workspace": meta.get("workspace", ""),
                "updated_at": meta.get("updated_at", ""),
                "session_files": session_files,
            }
        )
    return groups


def project_name_for(group: dict, config: dict) -> str:
    """Resolve a discovered group to its project.

    `groupRules` matches the group folder name (unique, ending in an 8-hex
    id) and wins over `mergeRules`, so two groups that share a display name
    can stay in separate projects. `mergeRules` still merges by display name.
    """
    dir_name = str(group.get("dir_name") or "")
    for rule in config.get("groupRules") or []:
        if not isinstance(rule, dict):
            continue
        targets = rule.get("groups") or (
            [rule.get("group")] if rule.get("group") else []
        )
        if any(dir_name == str(item) for item in targets if item):
            return str(rule.get("project") or group["name"])
    for rule in config.get("mergeRules") or []:
        if not isinstance(rule, dict):
            continue
        if group["name"] in (rule.get("groups") or []):
            return str(rule.get("project") or group["name"])
    return group["name"]


def find_transcript(session_id: str) -> Path | None:
    if not CLAUDE_PROJECTS.is_dir():
        return None
    candidates = [
        path
        for path in CLAUDE_PROJECTS.glob(f"*/{session_id}.jsonl")
        if path.is_file()
    ]
    if not candidates:
        return None
    # A resumed or copied session can leave the same id under two project
    # folders; the freshest one is the live transcript.
    try:
        return max(candidates, key=lambda path: path.stat().st_mtime_ns)
    except OSError:
        return candidates[0]


def build_sessions(groups: list[dict]) -> tuple[list[dict], list[str]]:
    """按 session id 合并旧版数据里的会话，优先用 transcript 全量解析。"""
    merged: dict[str, dict] = {}
    project_groups: list[dict] = []
    for group in groups:
        project_groups.append(
            {
                "id": group["id"],
                "name": group["name"],
                "workspace": group["workspace"],
                "dir": group["dir_name"],
            }
        )
        for session_file in group["session_files"]:
            meta = load_json(session_file) or {}
            sid = meta.get("session_id") or session_file.stem
            if sid not in merged:
                merged[sid] = {
                    "session_meta": meta,
                    "groups": [],
                    "workspace": group["workspace"],
                }
            merged[sid]["groups"].append(group["name"])
            if not merged[sid]["workspace"]:
                merged[sid]["workspace"] = group["workspace"]

    sessions: list[dict] = []
    for sid, item in merged.items():
        transcript = find_transcript(sid)
        if transcript:
            record = parse_transcript(transcript)
        else:
            record = {
                "transcript": "",
                "session_id": sid,
                "title": "",
                "custom_title": "",
                "ai_title": "",
                "agent_name": "",
                "cwd": item.get("workspace", ""),
                "git_branch": "",
                "first_at": "",
                "last_at": "",
                "human_turns": [],
                "last_assistant": "",
                "files": {},
                "files_top": [],
                "bash_count": 0,
                "bash_samples": [],
                "asks": [],
                "todos": [],
                "compact": None,
                "counts": {"assistant": 0, "user": 0, "human": 0, "compacts": 0, "tool_use": {}},
            }
        meta = item["session_meta"]
        record["missing_transcript"] = transcript is None
        record["groups"] = item["groups"]
        record["workspace"] = item.get("workspace", "")
        record["status"] = meta.get("status", "")
        record["last_event"] = meta.get("last_event", "")
        record["group_updated_at"] = meta.get("updated_at", "")
        record["group_title"] = meta.get("title", "")
        record["group_last_user"] = redact(str(meta.get("last_user") or ""))
        record["group_last_assistant"] = redact(str(meta.get("last_assistant") or ""))
        if not record.get("title"):
            record["title"] = (
                record.get("group_title")
                or short(record.get("group_last_user", ""), 60)
                or sid[:8]
            )
        if not record.get("last_at"):
            record["last_at"] = record.get("group_updated_at", "")
        sessions.append(record)

    sessions.sort(key=lambda s: s.get("last_at") or s.get("group_updated_at") or "", reverse=True)
    return sessions, project_groups


def latest_with_compact(sessions: list[dict]) -> dict | None:
    for session in sessions:
        if session.get("compact"):
            return session
    return None


def build_decisions(sessions: list[dict]) -> list[dict]:
    decisions: list[dict] = []
    seen: set[str] = set()
    for session in sessions:
        for ask in session.get("asks") or []:
            answer = clean_answer(ask.get("answer_raw", ""))
            if not answer:
                continue
            questions = "；".join(ask.get("questions") or [])
            key = questions + "||" + answer[:80]
            if key in seen:
                continue
            seen.add(key)
            decisions.append(
                {
                    "at": ask.get("at") or session.get("last_at", ""),
                    "session": session.get("session_id", ""),
                    "question": redact(questions),
                    "answer": answer,
                    "source": "ask",
                    "status": "confirmed",
                }
            )
    decisions.sort(key=lambda d: d.get("at", ""), reverse=True)
    return decisions[:MAX_DECISIONS]


def split_candidate_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[。！？!?；;])|\n+", text or "")
    return [part.strip() for part in parts if part and part.strip()]


def _clean_candidate(text: str) -> str:
    line = text.strip()
    line = re.sub(r"^(?:[-*+]|\d+[.)、])\s*", "", line)
    line = re.sub(r"^\[[ xX]\]\s*", "", line)
    line = re.sub(r"\s+", " ", line)
    return line.strip()


def _candidate_bigrams(text: str) -> set[str]:
    flat = re.sub(r"[\s\W_]+", "", text or "").lower()
    return {flat[i : i + 2] for i in range(max(0, len(flat) - 1))}


def _candidate_similar(left: str, right: str) -> bool:
    a = _candidate_bigrams(left)
    b = _candidate_bigrams(right)
    if not a or not b:
        return False
    return len(a & b) / min(len(a), len(b)) >= 0.9


def _looks_like_pasted_block(text: str) -> bool:
    """A long, structured message is usually pasted analysis, not a decision."""
    raw = str(text or "")
    lines = [line for line in raw.splitlines() if line.strip()]
    if len(raw) >= 320 and (len(lines) >= 6 or raw.count("\n") >= 8):
        return True
    if "```" in raw and len(lines) >= 4:
        return True
    return False


def _strip_global_constraint_blocks(text: str) -> str:
    """Drop verbatim CLAUDE.md constraint blocks copied into compact section 6."""
    lines = str(text or "").splitlines()
    kept: list[str] = []
    skipping = False

    def probe(line: str) -> str:
        return re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", line).strip()

    for line in lines:
        stripped = probe(line)
        if not stripped:
            skipping = False
            kept.append(line)
            continue
        heading = stripped.lstrip("*").strip()
        if GLOBAL_CONSTRAINT_HEADING_RE.search(heading) and (
            heading.endswith((":", "：", ":**"))
            or heading.startswith(
                (
                    "**",
                    "Security-relevant",
                    "Standing",
                    "Binding",
                    "Global",
                    "CLAUDE.md",
                    "安全/操作约束",
                    "操作约束",
                    "沿用全局规则",
                    "全局规则",
                )
            )
        ):
            skipping = True
            continue
        if skipping:
            if (
                re.match(r"^\s*(?:[-*+]|\d+[.)])\s+", line)
                or stripped.startswith(("「", "“", '"', "'"))
            ):
                continue
            skipping = False
        kept.append(line)
    return "\n".join(kept)


def build_decision_candidates(sessions: list[dict]) -> list[dict]:
    """Rule-based candidates from user messages and compact section 6.

    Every entry is marked ``candidate`` and rendered apart from the confirmed
    AskUserQuestion decisions; nothing here is treated as confirmed.
    Questions, hypotheticals, pasted analysis, markdown/meta lines and
    English system constraints are skipped; near-duplicates are merged.
    """
    candidates: list[dict] = []
    seen_keys: set[str] = set()
    for session in sessions:
        sid = str(session.get("session_id") or "")
        sources: list[tuple[str, str, str]] = []
        for turn in session.get("human_turns") or []:
            if not isinstance(turn, dict):
                continue
            text = str(turn.get("text") or "")
            if text:
                sources.append(
                    ("human", text, str(turn.get("at") or session.get("last_at") or ""))
                )
        compact = session.get("compact")
        all_messages = section_text(compact, "6")
        if all_messages:
            sources.append(
                ("compact", all_messages, str(session.get("last_at") or ""))
            )
        per_session = 0
        for origin, raw, at in sources:
            if origin == "human" and _looks_like_pasted_block(raw):
                continue
            raw = _strip_global_constraint_blocks(raw)
            for sentence in split_candidate_sentences(raw):
                raw_line = sentence.strip()
                if (
                    raw_line.startswith(("#", ">", "|", "**"))
                    or (raw_line.startswith("*") and not raw_line.startswith("* "))
                ):
                    continue
                line_body = re.sub(r"^(?:[-*+]|\d+[.)、])\s+", "", raw_line).strip()
                if META_CANDIDATE_PREFIX_RE.search(line_body):
                    continue
                clean = _clean_candidate(raw_line)
                if not clean or clean.startswith(("`", "|")):
                    continue
                # Very long sentences are usually pasted prose, not a single
                # decision; skip them instead of truncating mid-thought.
                if len(clean) < 6 or len(clean) > MAX_CANDIDATE_CHARS * 2:
                    continue
                probe = clean.strip("“”\"'「」『』 ")
                if CANDIDATE_QUESTION_RE.search(probe):
                    continue
                if CANDIDATE_HYPOTHETICAL_RE.search(probe):
                    continue
                if CANDIDATE_TASK_INSTRUCTION_RE.search(probe):
                    continue
                if _HAN_RE.search(probe):
                    decision = CANDIDATE_DECISION_RE.search(probe)
                    constraint = CANDIDATE_CONSTRAINT_RE.search(probe)
                    if not decision and not constraint:
                        continue
                    kind = "constraint" if constraint else "decision"
                else:
                    if not CANDIDATE_EN_DECISION_RE.search(probe):
                        continue
                    kind = (
                        "constraint"
                        if CANDIDATE_EN_CONSTRAINT_RE.search(probe)
                        else "decision"
                    )
                text = redact(short(clean, MAX_CANDIDATE_CHARS))
                key = re.sub(r"[\s\W_]+", "", text).lower()
                if not key or key in seen_keys:
                    continue
                if any(_candidate_similar(text, item["text"]) for item in candidates):
                    continue
                seen_keys.add(key)
                candidates.append(
                    {
                        "text": text,
                        "kind": kind,
                        "at": at,
                        "session": sid,
                        "source": "user_message",
                        "status": "candidate",
                    }
                )
                per_session += 1
                if per_session >= MAX_CANDIDATES_PER_SESSION:
                    break
                if len(candidates) >= MAX_DECISION_CANDIDATES:
                    candidates.sort(key=lambda c: c.get("at", ""), reverse=True)
                    return candidates
            if per_session >= MAX_CANDIDATES_PER_SESSION:
                break
        if len(candidates) >= MAX_DECISION_CANDIDATES:
            break
    candidates.sort(key=lambda c: c.get("at", ""), reverse=True)
    return candidates


def extract_compact_files(compact: dict | None, limit: int = 10) -> list[str]:
    """File paths mentioned in compact section 3 (Files and Code Sections)."""
    text = section_text(compact, "3")
    if not text:
        return []
    found: list[str] = []
    seen: set[str] = set()
    for match in FILE_PATH_RE.finditer(text):
        # Skip URLs such as https://example.com/a.py: the match starts after
        # a "/" and would otherwise look like a relative file path.
        if match.start() > 0 and text[match.start() - 1] == "/":
            continue
        raw = match.group(0).strip("`'\"*_ ")
        if not raw or "://" in raw or raw.lower().startswith("http"):
            continue
        path = normalize_file_path(raw)
        key = path.lower()
        if key in seen:
            continue
        seen.add(key)
        found.append(path)
        if len(found) >= limit:
            break
    return found


def build_file_stats(sessions: list[dict]) -> list[dict]:
    stats: dict[str, dict] = {}
    for session in sessions:
        sid = session.get("session_id", "")
        for path, count in (session.get("files") or {}).items():
            item = stats.setdefault(path, {"path": path, "edits": 0, "sessions": set()})
            item["edits"] += int(count)
            item["sessions"].add(sid)
    ordered = sorted(stats.values(), key=lambda item: item["edits"], reverse=True)
    result = []
    for item in ordered[:MAX_FILES]:
        result.append(
            {
                "path": item["path"],
                "edits": item["edits"],
                "sessions": len(item["sessions"]),
            }
        )
    return result


def dedupe_items(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        key = re.sub(r"[\s\W_]+", "", item or "").lower()
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


def _bigrams(text: str) -> set[str]:
    flat = re.sub(r"[\s\W_]+", "", text or "").lower()
    return {flat[i : i + 2] for i in range(max(0, len(flat) - 1))}


def _mostly_overlaps(text: str, other: str, threshold: float = 0.62) -> bool:
    left = _bigrams(text)
    right = _bigrams(other)
    if not left or not right:
        return False
    return len(left & right) / len(left) >= threshold


def build_state(project_name: str, groups: list[dict], sessions: list[dict]) -> dict:
    """Build the hand-off state from the newest work, not the newest compact.

    Compact summaries are snapshots of an older moment. A live session that has
    not compacted yet is still the most current source, so its last assistant
    turn (and its TodoWrite list) wins over an older compact's "current work".
    """
    latest = sessions[0] if sessions else None
    latest_compact = latest.get("compact") if latest else None
    any_compact = latest_with_compact(sessions)

    # The goal should describe the project's main line. The session with the
    # most human turns is the best local proxy; the last compact's section 1 is
    # often just the most recent question and used to overwrite the goal.
    primary = max(
        sessions,
        key=lambda s: (human_count(s), s.get("first_at") or ""),
        default=None,
    )
    goal = section_text(primary.get("compact") if primary else None, "1")
    if not goal and primary:
        goal = " / ".join(
            turn["text"] for turn in primary.get("human_turns", [])[:2]
        )
    if not goal:
        goal = section_text(any_compact, "1")
    if not goal and sessions:
        first_session = min(
            sessions,
            key=lambda s: s.get("first_at") or s.get("last_at") or "9999",
        )
        goal = " / ".join(
            turn["text"] for turn in first_session.get("human_turns", [])[:2]
        )

    current = section_text(latest_compact, "8")
    if not current and latest:
        current = latest.get("last_assistant", "")
    if not current:
        current = section_text(any_compact, "8")

    pending = section_text(latest_compact, "7")
    pending_stale = False
    pending_source = ""
    pending_session = ""
    pending_at = ""
    if pending:
        pending_source = "compact"
        pending_session = str((latest or {}).get("session_id") or "")
        pending_at = str((latest or {}).get("last_at") or "")
    if not pending and latest:
        pending = "\n".join(
            f"- {todo['content']}"
            for todo in latest.get("todos") or []
            if todo.get("status") != "completed" and todo.get("content")
        )
        if pending:
            pending_source = "todo"
            pending_session = str(latest.get("session_id") or "")
            pending_at = str(latest.get("last_at") or "")
    if not pending:
        pending = section_text(any_compact, "7")
        pending_stale = bool(pending)
        if pending:
            pending_source = "compact"
            pending_session = str((any_compact or {}).get("session_id") or "")
            pending_at = str((any_compact or {}).get("last_at") or "")

    # An older compact's "next step" is stale once a never-compacted session
    # has moved on. Only the newest compact may speak for the next step.
    next_step = section_text(latest_compact, "9")
    if next_step and pending and _mostly_overlaps(next_step, pending):
        next_step = ""

    concepts = section_text(latest_compact or any_compact, "2")
    errors = section_text(latest_compact or any_compact, "4")
    problems = section_text(latest_compact or any_compact, "5")

    todo_status: dict[str, str] = {}
    for session in sessions:
        for todo in session.get("todos") or []:
            content = str(todo.get("content") or "")
            if content and content not in todo_status:
                todo_status[content] = str(todo.get("status") or "pending")

    todos = dedupe_items(parse_bullets(pending, MAX_BULLETS))
    if not todos:
        for session in sessions:
            for todo in session.get("todos") or []:
                if todo.get("status") != "completed" and todo.get("content"):
                    todos.append(todo["content"])
            if todos:
                pending_source = pending_source or "todo"
                pending_session = pending_session or str(session.get("session_id") or "")
                pending_at = pending_at or str(session.get("last_at") or "")
                break
        todos = dedupe_items(todos)

    todo_items = [
        {
            "content": item,
            "status": todo_status.get(item, "pending"),
            "source": pending_source or "todo",
            "session": pending_session,
            "at": pending_at,
        }
        for item in todos
    ]

    files = build_file_stats(sessions)
    if not files:
        compact_files = extract_compact_files(latest_compact or any_compact)
        files = [
            {"path": path, "edits": 0, "sessions": 0, "source": "compact"}
            for path in compact_files
        ]

    return {
        "version": VERSION,
        "project": project_name,
        "updated_at": now_iso(),
        "aliases": sorted({g["name"] for g in groups if g["name"] != project_name}),
        "groups": groups,
        "goal": tidy_block(goal, 1600),
        "current_work": tidy_block(current, 1600),
        "pending_text": tidy_block(pending, 2400),
        "pending_stale": pending_stale,
        "next_step": tidy_block(next_step, 1400),
        "concepts": tidy_block(concepts, 1400),
        "errors": tidy_block(errors, 1200),
        "problems": tidy_block(problems, 1600),
        "todos": todos,
        "todo_items": todo_items,
        "decisions": build_decisions(sessions),
        "decision_candidates": build_decision_candidates(sessions),
        "files": files,
        "sessions": [
            {
                "session_id": s.get("session_id", ""),
                "title": s.get("title", ""),
                "status": s.get("status", ""),
                "workspace": s.get("workspace", ""),
                "cwd": s.get("cwd", ""),
                "first_at": s.get("first_at", ""),
                "last_at": s.get("last_at", "") or s.get("group_updated_at", ""),
                "human_turns": s.get("counts", {}).get("human", 0),
                "has_compact": bool(s.get("compact")),
                "missing_transcript": bool(s.get("missing_transcript")),
                "transcript": s.get("transcript", ""),
                "counts": s.get("counts", {}),
            }
            for s in sessions
        ],
    }


def render_brief(project_name: str, groups: list[dict], sessions: list[dict], state: dict, manual: str) -> str:
    updated = fmt_time(state.get("updated_at", "2026-01-01T00:00:00+08:00"))
    last_active = sessions[0].get("last_at") if sessions else ""
    group_desc = "、".join(
        f"{g['name']}（{short(g.get('workspace',''), 40)}）" for g in groups
    ) or "无"

    lines: list[str] = []
    lines.append(f"# {project_name}")
    lines.append("")
    lines.append(
        f"> 最后更新：{updated} ｜ 目录匹配：{group_desc} ｜ 会话：{len(sessions)} 个"
        f" ｜ 最近活动：{fmt_time(last_active)}"
    )
    verification = state.get("verification")
    if isinstance(verification, dict) and verification.get("label"):
        lines.append(f"> 现场核对：{verification_display(verification)}")
    lines.append("")
    lines.append("<!-- MANUAL:BEGIN -->")
    lines.append(manual.strip() or DEFAULT_MANUAL)
    lines.append("<!-- MANUAL:END -->")
    lines.append("")
    lines.append("<!-- AUTO:BEGIN -->")

    def add_heading(title: str, body: str):
        lines.append("")
        lines.append(f"## {title}")
        lines.append("")
        lines.append(body.strip() if body and body.strip() else "（暂无记录）")

    add_heading("项目目标", state.get("goal", ""))
    add_heading("当前进展", state.get("current_work", ""))
    if state.get("next_step"):
        add_heading("可选下一步", state.get("next_step", ""))

    todos = state.get("todos") or []
    if todos:
        body = "\n".join(f"- [ ] {item}" for item in todos[:MAX_BULLETS])
    else:
        body = state.get("pending_text", "")
    if body and state.get("pending_stale"):
        body = "> 以下待办来自较早会话，可能已经过期，请先核对。\n\n" + body
    add_heading("待办", body)

    decisions = state.get("decisions") or []
    if decisions:
        body = "\n".join(
            f"- **{fmt_date(d.get('at',''))}**（已确认）问：{d.get('question','')} → 答：{d.get('answer','')}"
            for d in decisions
        )
    else:
        body = ""
    add_heading("关键决策", body)

    candidates = state.get("decision_candidates") or []
    if candidates:
        body = "\n".join(
            f"- **{fmt_date(c.get('at',''))}**（待确认 · "
            f"{'约束' if c.get('kind') == 'constraint' else '决定'}）{c.get('text','')}"
            for c in candidates
        )
        add_heading("待确认的决定与约束", body)

    files = state.get("files") or []
    body = "\n".join(
        (
            f"- `{f['path']}` · 修改 {f['edits']} 次 · {f['sessions']} 个会话"
            if f.get("edits")
            else f"- `{f['path']}` · 摘要提及"
        )
        for f in files
    )
    add_heading("涉及文件", body)

    if sessions:
        rows = ["| 会话 | 标题 | 最近活动 | 用户轮次 |", "|---|---|---|---|"]
        for s in sessions[:20]:
            title = str(s.get("title", "")).replace("|", "\\|")
            rows.append(
                f"| `{s.get('session_id','')[:8]}` | {short(title, 60)} | "
                f"{fmt_date(s.get('last_at',''))} | {human_count(s)} |"
            )
        body = "\n".join(rows)
    else:
        body = ""
    add_heading("关联会话", body)

    add_heading("问题与解决", state.get("problems", ""))
    add_heading("经验与坑", state.get("errors", ""))
    add_heading("关键概念", state.get("concepts", ""))

    lines.append("")
    lines.append("<!-- AUTO:END -->")
    lines.append("")
    lines.append("<sub>MANUAL 区手写内容会保留；AUTO 区由记忆管家自动生成。</sub>")
    return "\n".join(lines).rstrip() + "\n"


def render_handoff(
    project_name: str,
    groups: list[dict],
    sessions: list[dict],
    state: dict,
    limit: int = MAX_HANDOFF_CHARS,
    manual: str = "",
) -> str:
    """A compact, injection-ready card: what to know before continuing.

    `brief.md` is the full archive for a person to read; this card is what the
    next session sees first, so the goal, current work and next step come first
    and only the tail can be trimmed when the budget runs out.
    """
    updated = fmt_time(state.get("updated_at", ""))
    last_active = sessions[0].get("last_at") if sessions else ""
    group_desc = "、".join(
        str(group.get("name") or "未命名目录") for group in groups
    ) or "无"
    lines = [
        f"# {project_name} · 接续卡片",
        "",
        f"- 记忆更新：{updated}",
        f"- 目录匹配：{group_desc} ｜ 会话：{len(sessions)} 个"
        f" ｜ 最近活动：{fmt_time(last_active)}",
    ]
    verification = state.get("verification")
    if isinstance(verification, dict) and verification.get("label"):
        lines.append(f"- 现场核对：{verification_display(verification)}")
    lines.extend(
        [
            "",
            "> 这是本机记忆管家生成的项目档案。请直接在此基础上继续，"
            "不要从头重新分析整个项目；不确定的细节再查文件。",
            "",
        ]
    )

    def add(title: str, body: str, budget: int) -> None:
        clean = tidy_block(body, budget)
        if clean:
            lines.extend([f"## {title}", "", clean, ""])

    add("项目目标", state.get("goal", ""), 600)
    manual_text = manual.strip()
    if manual_text and manual_text != DEFAULT_MANUAL.strip():
        add("人工备注（用户手写）", manual_text, 560)
    add("当前进展", state.get("current_work", ""), 900)
    add("下一步", state.get("next_step", ""), 450)

    todos = state.get("todos") or []
    if todos:
        body = "\n".join(f"- [ ] {item}" for item in todos[:MAX_BULLETS])
        if state.get("pending_stale"):
            body = "> 来自较早会话，可能已过期，先核对。\n\n" + body
        add("未完成待办", body, 690)

    decisions = state.get("decisions") or []
    if decisions:
        body = "\n".join(
            f"- **{fmt_date(item.get('at',''))}**（已确认）问：{item.get('question','')}"
            f" → 答：{item.get('answer','')}"
            for item in decisions[:6]
        )
        add("关键决策", body, 560)

    candidates = state.get("decision_candidates") or []
    if candidates:
        body = "\n".join(
            f"- **{fmt_date(item.get('at',''))}**（待确认 · "
            f"{'约束' if item.get('kind') == 'constraint' else '决定'}）{item.get('text','')}"
            for item in candidates[:6]
        )
        add("待确认的决定与约束", body, 380)

    files = state.get("files") or []
    if files:
        body = "\n".join(
            (
                f"- `{item['path']}` · 修改 {item['edits']} 次"
                if item.get("edits")
                else f"- `{item['path']}` · 摘要提及"
            )
            for item in files[:8]
        )
        add("关键文件", body, 380)

    add("问题与解决", state.get("problems", ""), 360)
    add("坑与经验", state.get("errors", ""), 300)
    add("关键概念", state.get("concepts", ""), 220)

    if sessions:
        body = "\n".join(
            f"- {fmt_date(session.get('last_at',''))} · "
            f"{short(session.get('title') or session.get('session_id','')[:8], 50)}"
            f"（`{session.get('session_id','')[:8]}`）"
            for session in sessions[:6]
        )
        add("最近的会话", body, 220)

    text = "\n".join(lines).rstrip() + "\n"
    if len(text) > limit:
        text = text[:limit].rsplit("\n", 1)[0].rstrip()
        text += "\n\n（接续卡片已截断；完整档案见 brief.md）\n"
    return text


def render_changelog(project_name: str, sessions: list[dict]) -> str:
    lines = [f"# {project_name} · 会话变更日志", ""]
    for session in sessions:
        title = session.get("title") or session.get("session_id", "")[:8]
        lines.append(f"## {fmt_date(session.get('last_at',''))} · {title}")
        lines.append("")
        counts = session.get("counts") or {}
        tools = counts.get("tool_use") or {}
        tool_desc = " / ".join(
            f"{name} {count}" for name, count in sorted(tools.items(), key=lambda kv: kv[1], reverse=True)[:4]
        ) or "无"
        lines.append(
            f"- 会话：`{session.get('session_id','')[:8]}`"
            f" ｜ 用户轮次：{counts.get('human',0)} ｜ 工具：{tool_desc}"
        )
        if session.get("missing_transcript"):
            lines.append("- 备注：找不到 transcript，仅保留会话摘要")
        compact = session.get("compact")
        current = section_text(compact, "8") or session.get("group_last_assistant", "")
        if current:
            flat = re.sub(r"\s+", " ", tidy_block(current, 400)).strip()
            lines.append(f"- 最近工作：{flat}")
        pending = section_text(compact, "7")
        if pending:
            bullets = parse_bullets(pending, 3)
            if bullets:
                lines.append("- 待办：" + "；".join(short(b, 100) for b in bullets))
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def read_manual(brief_path: Path) -> str:
    try:
        text = brief_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    match = MANUAL_RE.search(text)
    return match.group(1).strip() if match else ""


def read_manual_for_rebuild(brief_path: Path) -> tuple[str, str]:
    """Read the MANUAL block before a brief rewrite.

    Returns ``(manual, problem)``. An empty problem means the brief may be
    rewritten: it does not exist yet (a new project), is empty, or its MANUAL
    block was read cleanly. A non-empty problem means the existing brief.md must
    be kept untouched, so a transient read error or damaged marker never
    erases hand-written notes.
    """
    try:
        text = brief_path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return "", ""
    except OSError as exc:
        return "", f"读取 {brief_path.name} 失败（{exc}），保留原文件不重写"
    match = MANUAL_RE.search(text)
    if match:
        return match.group(1).strip(), ""
    if text.strip():
        return "", f"{brief_path.name} 缺少 MANUAL 标记，保留原文件不重写"
    return "", ""


def write_manual(brief_path: Path, manual: str) -> None:
    """Replace only the MANUAL block, leaving the AUTO archive untouched.

    A missing brief gets a minimal manual block; the following rebuild fills in
    the generated sections. The caller is responsible for rejecting marker
    injection in `manual`.
    """
    clean = str(manual or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    block = (
        "<!-- MANUAL:BEGIN -->\n"
        f"{clean}\n"
        "<!-- MANUAL:END -->"
    )
    try:
        text = brief_path.read_text(encoding="utf-8")
    except OSError:
        text = ""
    if MANUAL_RE.search(text):
        text = MANUAL_RE.sub(lambda _match: block, text, count=1)
    elif text.strip():
        text = text.rstrip() + "\n\n" + block + "\n"
    else:
        text = f"# {brief_path.parent.name}\n\n{block}\n"
    atomic_write_text(brief_path, text)


def _manual_error(manual: str) -> str:
    if len(manual) > MAX_MANUAL_CHARS:
        return f"手写内容太长（{len(manual)} 字，上限 {MAX_MANUAL_CHARS} 字）。"
    if "<!-- MANUAL:BEGIN -->" in manual or "<!-- MANUAL:END -->" in manual:
        return "手写内容不能包含 MANUAL 标记。"
    return ""


def project_index_entry(project_dir: Path, doc: dict) -> dict:
    state = load_json(project_dir / "state.json", {})
    sessions = state.get("sessions") if isinstance(state, dict) else []
    if not isinstance(sessions, list):
        sessions = []
    last_active = ""
    if sessions and isinstance(sessions[0], dict):
        last_active = str(sessions[0].get("last_at") or "")
    return {
        "name": str(doc.get("name") or project_dir.name),
        "aliases": sorted(
            {
                clean_alias(alias)
                for alias in list(doc.get("aliases") or []) + project_group_names(doc)
                if clean_alias(alias)
            }
        ),
        "sessions": len(sessions) or len(doc.get("session_ids") or []),
        "last_active": last_active or str(doc.get("updated_at") or ""),
        "path": project_dir.relative_to(DATA_DIR).as_posix(),
    }


def collect_index_entries() -> tuple[list[dict], list[str]]:
    """Rebuild index rows from every project.json; name the ones we cannot read."""
    entries: list[dict] = []
    broken: list[str] = []
    projects_dir = DATA_DIR / "projects"
    if not projects_dir.is_dir():
        return entries, broken
    for project_json in sorted(projects_dir.glob("*/project.json")):
        doc = load_json(project_json)
        if not isinstance(doc, dict):
            broken.append(project_json.parent.name)
            continue
        if project_is_hidden(doc):
            continue
        try:
            entries.append(project_index_entry(project_json.parent, doc))
        except (OSError, ValueError):
            broken.append(project_json.parent.name)
    entries.sort(key=lambda item: item.get("last_active", ""), reverse=True)
    return entries, broken


def update_index(project_name: str, state: dict, project_dir: Path) -> None:
    """Rebuild index.json from project.json files, then refresh this project.

    Rebuilding every time is cheap (one JSON per project) and means a missing,
    shrunken or hand-edited index heals on the next capture. Private projects
    are left out on purpose, so they are never auto-injected.
    """
    index_path = DATA_DIR / "index.json"
    projects, broken = collect_index_entries()
    projects = [item for item in projects if item.get("name") != project_name]
    project_doc = load_json(project_dir / "project.json", {})
    is_hidden = isinstance(project_doc, dict) and project_is_hidden(project_doc)
    if not is_hidden:
        sessions = state.get("sessions") or []
        projects.append(
            {
                "name": project_name,
                "aliases": state.get("aliases") or [],
                "sessions": len(sessions),
                "last_active": sessions[0].get("last_at", "") if sessions else "",
                "path": project_dir.relative_to(DATA_DIR).as_posix(),
            }
        )
    projects.sort(key=lambda item: item.get("last_active", ""), reverse=True)
    index = {
        "version": VERSION,
        "updated_at": now_iso(),
        "rebuilt_at": now_iso(),
        "projects": projects,
    }
    if broken:
        index["broken_projects"] = broken
    atomic_write_json(index_path, index)


def load_project_sessions(project_dir: Path) -> list[dict]:
    sessions: list[dict] = []
    sessions_dir = project_dir / "sessions"
    if not sessions_dir.is_dir():
        return sessions
    for path in sorted(sessions_dir.glob("*.json")):
        record = load_json(path)
        if isinstance(record, dict) and record.get("session_id"):
            sessions.append(record)
    return sessions


# ---------------------------------------------------------------- search index

SEARCH_SOURCE_KIND = {
    "project": "project",
    "session": "session",
    "human": "session",
    "assistant": "session",
    "compact": "session",
    "goal": "archive",
    "current": "archive",
    "next": "archive",
    "problem": "archive",
    "concept": "archive",
    "error": "archive",
    "todo": "archive",
    "todo-stale": "archive",
    "decision": "archive",
    "candidate": "archive",
    "file": "archive",
    "verification": "archive",
    "brief": "archive",
    "changelog": "archive",
}

SEARCH_LABELS = {
    "goal": "目标",
    "current": "当前进展",
    "next": "下一步",
    "problem": "问题与解决",
    "concept": "关键概念",
    "error": "经验与坑",
    "todo": "待办",
    "todo-stale": "待办（可能过期）",
    "decision": "决策",
    "candidate": "待确认",
    "file": "文件",
    "verification": "现场核对",
    "changelog": "变更日志",
}


def search_db_path() -> Path:
    return DATA_DIR / SEARCH_DB_NAME


def _remove_search_db_files(path: Path) -> None:
    for suffix in ("", "-wal", "-shm", "-journal"):
        try:
            Path(str(path) + suffix).unlink()
        except OSError:
            pass


def _connect_search_db() -> sqlite3.Connection:
    search_db_path().parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(search_db_path()), timeout=5.0)
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def _init_search_db(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS documents USING fts5("
        "project UNINDEXED, kind UNINDEXED, source UNINDEXED, session_id UNINDEXED, "
        "title UNINDEXED, at UNINDEXED, text, tokenize='trigram')"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
    )
    conn.execute(f"PRAGMA user_version = {SEARCH_SCHEMA_VERSION}")


def _open_search_db(force_rebuild: bool = False) -> sqlite3.Connection:
    path = search_db_path()
    if force_rebuild:
        _remove_search_db_files(path)
    conn: sqlite3.Connection | None = None
    try:
        conn = _connect_search_db()
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version != SEARCH_SCHEMA_VERSION:
            conn.close()
            conn = None
            _remove_search_db_files(path)
            conn = _connect_search_db()
        _init_search_db(conn)
        conn.execute("SELECT count(*) FROM documents").fetchone()
        return conn
    except sqlite3.Error:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        _remove_search_db_files(path)
        conn = _connect_search_db()
        _init_search_db(conn)
        conn.execute("SELECT count(*) FROM documents").fetchone()
        return conn


def _open_readonly_search_db() -> sqlite3.Connection:
    """Open an existing search index without creating, migrating or deleting it."""
    path = search_db_path()
    if not path.is_file():
        raise sqlite3.OperationalError("no search index")
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=1.0)
    conn.execute("PRAGMA busy_timeout=1000")
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
    except sqlite3.Error:
        conn.close()
        raise
    if version != SEARCH_SCHEMA_VERSION:
        conn.close()
        raise sqlite3.DatabaseError("search index version mismatch")
    return conn


def _search_fingerprint(project_dir: Path) -> str:
    """Changes whenever any archive file of one project changes."""
    parts: list[str] = []
    for name in ("project.json", "state.json", "brief.md", "changelog.md"):
        path = project_dir / name
        try:
            st = path.stat()
            parts.append(f"{name}:{st.st_size}:{st.st_mtime_ns}")
        except OSError:
            parts.append(f"{name}:-")
    sessions_dir = project_dir / "sessions"
    if sessions_dir.is_dir():
        for path in sorted(sessions_dir.glob("*.json")):
            try:
                st = path.stat()
                parts.append(f"s:{path.name}:{st.st_size}:{st.st_mtime_ns}")
            except OSError:
                continue
    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()


def _scan_session_docs(project: str, session: dict) -> list[tuple]:
    sid = str(session.get("session_id") or "")
    title = short(str(session.get("title") or sid[:8]), 120)
    last_at = str(session.get("last_at") or session.get("group_updated_at") or "")
    rows: list[tuple] = []

    def add(source: str, at: str, text: str, title_text: str = title) -> None:
        clean = redact(str(text or "")).strip()
        if clean:
            rows.append((project, source, sid, title_text, at, clean))

    add("session", last_at, title)
    for turn in session.get("human_turns") or []:
        if isinstance(turn, dict) and turn.get("text"):
            add("human", str(turn.get("at") or last_at), str(turn["text"]))
    if session.get("last_assistant"):
        add("assistant", last_at, session["last_assistant"])
    compact = session.get("compact")
    if isinstance(compact, dict):
        sections = compact.get("sections") or {}
        if isinstance(sections, dict):
            for num in sorted(sections.keys(), key=lambda value: str(value)):
                section = sections.get(num)
                if isinstance(section, dict) and section.get("text"):
                    add(
                        "compact",
                        last_at,
                        str(section["text"]),
                        f"{short(title, 80)} §{num}",
                    )
    return rows


def _project_search_docs(project_dir: Path, doc: dict, state: dict) -> list[tuple]:
    name = str(doc.get("name") or project_dir.name)
    aliases: list[str] = []
    for alias in [
        *(doc.get("aliases") or []),
        *project_group_names(doc),
        project_dir.name,
    ]:
        text = str(alias or "").strip()
        if text and text != name and text not in aliases:
            aliases.append(text)
    rows: list[tuple] = []

    def add(source: str, at: str, text: str, title_text: str = name) -> None:
        clean = redact(str(text or "")).strip()
        if clean:
            rows.append((name, source, "", title_text, at, clean))

    updated = str(state.get("updated_at") or "")
    sessions = load_project_sessions(project_dir)
    project_text = (
        f"{name}{' · ' + '、'.join(aliases) if aliases else ''}"
        f" · {len(sessions)} 个会话"
    )
    add("project", updated, project_text)
    for source, key in (
        ("goal", "goal"),
        ("current", "current_work"),
        ("next", "next_step"),
        ("problem", "problems"),
        ("concept", "concepts"),
        ("error", "errors"),
    ):
        value = state.get(key)
        if isinstance(value, str) and value.strip():
            add(source, updated, value)
    pending_stale = bool(state.get("pending_stale"))
    todo_source = "todo-stale" if pending_stale else "todo"
    if state.get("pending_text") and not state.get("todos"):
        add(todo_source, updated, state.get("pending_text"))
    for item in state.get("todos") or []:
        if isinstance(item, str) and item.strip():
            add(todo_source, updated, item)
    for item in state.get("decisions") or []:
        if isinstance(item, dict):
            text = f"{item.get('question', '')} → {item.get('answer', '')}".strip()
            add("decision", str(item.get("at") or updated), text)
    for item in state.get("decision_candidates") or []:
        if isinstance(item, dict) and item.get("text"):
            add("candidate", str(item.get("at") or updated), str(item["text"]))
    for item in state.get("files") or []:
        if isinstance(item, dict) and item.get("path"):
            add("file", updated, str(item["path"]))
    verification = state.get("verification")
    if isinstance(verification, dict) and (
        verification.get("label") or verification.get("summary")
    ):
        add(
            "verification",
            str(verification.get("checked_at") or updated),
            f"{verification.get('label', '')} {verification.get('summary', '')}".strip(),
        )

    brief_path = project_dir / "brief.md"
    try:
        brief_text = brief_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        brief_text = ""
    if brief_text:
        # The MANUAL block keeps user text raw in brief.md; redact before
        # indexing and skip the default placeholder wording.
        clean_brief = redact(brief_text.replace(DEFAULT_MANUAL, "").strip())
        if clean_brief:
            rows.append((name, "brief", "", name, updated, clean_brief))
    changelog_path = project_dir / "changelog.md"
    try:
        changelog_text = changelog_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        changelog_text = ""
    if changelog_text.strip():
        rows.append((name, "changelog", "", name, updated, redact(changelog_text).strip()))
    for session in sessions:
        if isinstance(session, dict):
            rows.extend(_scan_session_docs(name, session))
    return rows


def _set_search_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def sync_search_index(
    conn: sqlite3.Connection | None = None, force_rebuild: bool = False
) -> int:
    """Bring memory.db up to date with the visible project JSON/Markdown files."""
    own = conn is None
    if own:
        conn = _open_search_db(force_rebuild)
    assert conn is not None
    try:
        visible: dict[str, tuple[Path, dict]] = {}
        for project_dir, doc in iter_project_docs():
            if project_is_hidden(doc):
                continue
            name = str(doc.get("name") or project_dir.name)
            visible[name] = (project_dir, doc)
        indexed = {
            row[0] for row in conn.execute("SELECT DISTINCT project FROM documents")
        }
        for old in indexed - set(visible):
            with conn:
                conn.execute("DELETE FROM documents WHERE project = ?", (old,))
                conn.execute("DELETE FROM meta WHERE key = ?", (f"proj:{old}",))
        for name, (project_dir, doc) in visible.items():
            fingerprint = _search_fingerprint(project_dir)
            row = conn.execute(
                "SELECT value FROM meta WHERE key = ?", (f"proj:{name}",)
            ).fetchone()
            if row and row[0] == fingerprint:
                continue
            state = load_json(project_dir / "state.json")
            if not isinstance(state, dict):
                state = {}
            docs = _project_search_docs(project_dir, doc, state)
            rows_to_insert = [
                (
                    project,
                    SEARCH_SOURCE_KIND.get(source, "archive"),
                    source,
                    session_id,
                    title,
                    at,
                    text,
                )
                for (project, source, session_id, title, at, text) in docs
            ]
            with conn:
                conn.execute("DELETE FROM documents WHERE project = ?", (name,))
                conn.executemany(
                    "INSERT INTO documents(project, kind, source, session_id, title, at, text) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    rows_to_insert,
                )
                _set_search_meta(conn, f"proj:{name}", fingerprint)
        conn.commit()
        return len(visible)
    finally:
        if own:
            conn.close()


def _like_escape(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _fts_phrase(term: str) -> str:
    return '"' + term.replace('"', '""') + '"'


def _search_snippet(text: str, terms: list[str], width: int = 160) -> str:
    flat = re.sub(r"\s+", " ", text or "").strip()
    lowered = flat.lower()
    best = -1
    length = 0
    for term in terms:
        at = lowered.find(term.lower())
        if at >= 0 and (best < 0 or at < best):
            best = at
            length = len(term)
    if best < 0:
        return short(flat, 120)
    start = max(0, best - 40)
    end = min(len(flat), best + length + 40)
    piece = flat[start:end]
    if len(piece) > width:
        piece = piece[:width]
    return ("…" if start > 0 else "") + piece + ("…" if end < len(flat) else "")


def _fmt_short_time(value: str) -> str:
    if not value:
        return "未知"
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            dt = dt.astimezone()
        return dt.strftime("%m-%d %H:%M")
    except Exception:
        head = str(value)[:16].replace("T", " ")
        return head or "未知"


def _format_search_hit(row: tuple, terms: list[str]) -> dict:
    project, source, session_id, title, at, text = row
    kind = SEARCH_SOURCE_KIND.get(source, "archive")
    snippet = _search_snippet(text, terms)
    if source == "project":
        display = text
    elif source == "session":
        display = f"{snippet} · {_fmt_short_time(at)}"
    elif source == "human":
        display = f"用户发言：{snippet} · {title} · {_fmt_short_time(at)}"
    elif source == "assistant":
        display = f"助手回复：{snippet} · {title} · {_fmt_short_time(at)}"
    elif source == "compact":
        display = f"会话摘要：{snippet} · {title} · {_fmt_short_time(at)}"
    elif source == "brief":
        display = f"档案：{snippet}"
    elif source == "verification":
        display = f"现场核对：{text}"
    else:
        label = SEARCH_LABELS.get(source, source)
        display = f"{label}：{snippet}"
    return {
        "kind": kind,
        "project": project,
        "text": display,
        "source": source,
        "session_id": session_id,
        "at": at,
    }


def search_memory(
    query: str,
    project: str = "",
    limit: int = SEARCH_DEFAULT_LIMIT,
    rebuild: bool = False,
    sync: bool = True,
    readonly: bool = False,
) -> dict:
    query = re.sub(r"[\x00-\x1f]+", " ", str(query or "")).strip()
    query = query[:SEARCH_MAX_QUERY_CHARS]
    terms = [term for term in re.split(r"\s+", query) if term]
    if not terms:
        return {"ok": True, "query": query, "hits": [], "total": 0}
    if readonly:
        sync = False
        if not search_db_path().is_file():
            return {
                "ok": True,
                "query": query,
                "hits": [],
                "total": 0,
                "warnings": ["搜索索引不存在（只读模式）"],
            }
    project = str(project or "").strip()
    if project:
        found = find_project_doc(project)
        if found:
            project = str(found[1].get("name") or found[0].name)
    fts_phrases: list[str] = []
    like_terms: list[str] = []
    for term in terms:
        if len(term) >= 3:
            fts_phrases.append(_fts_phrase(term))
        else:
            like_terms.append(term)
    max_rows = max(1, min(int(limit or SEARCH_DEFAULT_LIMIT), 200))
    # Give every bucket a share so a common term in session turns cannot
    # crowd project or archive hits out before the caller's per-kind caps.
    per_kind = max(2, (max_rows + 2) // 3)
    order = (
        " ORDER BY bm25(documents) LIMIT ? OFFSET ?"
        if fts_phrases
        else " ORDER BY COALESCE(at, '') DESC, rowid DESC LIMIT ? OFFSET ?"
    )
    last_error: Exception | None = None
    for attempt in range(1 if readonly else 2):
        conn = (
            _open_readonly_search_db()
            if readonly
            else _open_search_db(rebuild or attempt > 0)
        )
        try:
            if sync:
                sync_search_index(conn)
            where: list[str] = []
            params: list = []
            if project:
                where.append("project = ?")
                params.append(project)
            if fts_phrases:
                where.append("documents MATCH ?")
                params.append(" AND ".join(fts_phrases))
            for term in like_terms:
                pattern = f"%{_like_escape(term.lower())}%"
                # Only match text: session rows store the title as text, and
                # archive rows already carry meaningful text; matching title
                # would make a short term pull in unrelated rows of a project.
                where.append("lower(text) LIKE ? ESCAPE '\\'")
                params.append(pattern)
            if not sync:
                visible = [
                    str(doc.get("name") or project_dir.name)
                    for project_dir, doc in iter_project_docs()
                    if not project_is_hidden(doc)
                ]
                if project and project not in visible:
                    return {"ok": True, "query": query, "hits": [], "total": 0}
                if visible:
                    where.append(
                        "project IN (" + ",".join("?" for _ in visible) + ")"
                    )
                    params.extend(visible)
                else:
                    return {"ok": True, "query": query, "hits": [], "total": 0}

            def fetch(kind: str, take: int, offset: int = 0) -> list:
                kind_where = [*where, "kind = ?"]
                kind_params = [*params, kind, take, offset]
                sql = (
                    "SELECT project, source, session_id, title, at, text FROM documents WHERE "
                    + " AND ".join(kind_where)
                    + order
                )
                return conn.execute(sql, kind_params).fetchall()

            buckets: dict[str, list] = {}
            for kind in ("project", "session", "archive"):
                buckets[kind] = fetch(kind, per_kind)
            remaining = max_rows - sum(len(rows) for rows in buckets.values())
            if remaining > 0:
                for kind in ("project", "session", "archive"):
                    if remaining <= 0:
                        break
                    if len(buckets[kind]) < per_kind:
                        continue
                    extra = fetch(kind, remaining, per_kind)
                    buckets[kind].extend(extra)
                    remaining -= len(extra)
            hits: list[dict] = []
            for kind in ("project", "session", "archive"):
                hits.extend(_format_search_hit(row, terms) for row in buckets[kind])
            hits = hits[:max_rows]
            return {"ok": True, "query": query, "hits": hits, "total": len(hits)}
        except sqlite3.DatabaseError as exc:
            last_error = exc
            message = str(exc).lower()
            corrupt = any(
                marker in message
                for marker in (
                    "malformed",
                    "not a database",
                    "corrupt",
                    "no such table",
                    "no such column",
                )
            )
            if attempt == 0 and corrupt and not readonly:
                continue
            raise
        finally:
            try:
                conn.close()
            except Exception:
                pass
    assert last_error is not None
    raise last_error


def purge_search_project(project_name: str) -> None:
    """Remove one project's rows from the search cache (best effort)."""
    if not search_db_path().is_file():
        return
    conn = None
    try:
        conn = _connect_search_db()
        with conn:
            conn.execute("DELETE FROM documents WHERE project = ?", (project_name,))
            conn.execute("DELETE FROM meta WHERE key = ?", (f"proj:{project_name}",))
    except Exception:
        pass
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def search_cmd(args) -> int:
    readonly = bool(getattr(args, "readonly", False))
    if readonly and args.rebuild:
        if args.json:
            emit_core(
                core_error(
                    "search",
                    "invalid_args",
                    "--readonly 不能和 --rebuild 同时使用。",
                    hits=[],
                    total=0,
                )
            )
        else:
            print("[失败] --readonly 不能和 --rebuild 同时使用。")
        return EXIT_ERROR
    try:
        result = search_memory(
            args.query,
            project=args.project,
            limit=args.limit,
            rebuild=args.rebuild,
            sync=(not args.no_sync) or args.rebuild,
            readonly=readonly,
        )
        if not bool(getattr(args, "local_paths", False)):
            roots = _all_project_workspace_roots()
            for hit in result.get("hits") or []:
                if isinstance(hit, dict) and isinstance(hit.get("text"), str):
                    hit["text"] = sanitize_export_text(hit["text"], roots)
    except Exception as exc:
        if args.json:
            emit_core(
                core_error(
                    "search", "search_failed", str(exc), hits=[], total=0
                )
            )
        else:
            print(f"[失败] 搜索失败：{exc}")
        return EXIT_ERROR
    if args.json:
        payload = core_ok("search")
        payload.update(result)
        emit_core(payload)
        return EXIT_OK
    hits = result.get("hits") or []
    if not hits:
        if not args.quiet:
            print("没有找到相关结果。")
        return EXIT_OK
    for hit in hits:
        print(f"{hit.get('project', '')}｜{hit.get('text', '')}")
    return EXIT_OK


# ---------------------------------------------------------------- verification


def _verify_time_value(value: str) -> float:
    try:
        dt = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.now().astimezone().tzinfo)
        return dt.timestamp()
    except Exception:
        return 0.0


def _sorted_sessions_for_verify(sessions: list[dict]) -> list[dict]:
    return sorted(
        sessions,
        key=lambda s: _verify_time_value(
            str(s.get("last_at") or s.get("group_updated_at") or s.get("first_at") or "")
        ),
        reverse=True,
    )


def _verification_path_under(path: str, root: str) -> bool:
    p = norm_path(path)
    r = norm_path(root)
    if not p or not r:
        return False
    return p == r or p.startswith(r.rstrip("/") + "/")


def _run_git(workspace: str, args: list[str], timeout: float = VERIFY_GIT_TIMEOUT):
    """Run one read-only git command. Returns (stdout_or_None, error)."""
    cmd = [
        "git",
        "--no-optional-locks",
        "-C",
        workspace,
        "-c",
        "core.quotepath=false",
        "-c",
        "core.fsmonitor=false",
        *args,
    ]
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")
    }
    env.update(
        {
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_TERMINAL_PROMPT": "0",
            "LC_ALL": "C",
        }
    )
    kwargs = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout,
        "env": env,
        "stdin": subprocess.DEVNULL,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        result = subprocess.run(cmd, **kwargs)
    except FileNotFoundError:
        return None, "找不到 git"
    except subprocess.TimeoutExpired:
        return None, "git 命令超时"
    except OSError as exc:
        return None, f"git 命令失败：{exc}"
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        return None, (detail[:200] if detail else f"git 退出码 {result.returncode}")
    return (result.stdout or "").strip(), ""


def git_snapshot(workspace: str, timeout: float = VERIFY_GIT_TIMEOUT) -> dict:
    info = {
        "is_git": False,
        "git_branch": "",
        "git_head": "",
        "git_dirty": False,
        "git_clean": None,
        "git_error": "",
        "git_state": "not_repo",
    }
    if not workspace or not os.path.isdir(workspace):
        info["git_error"] = "工作目录不存在"
        info["git_state"] = "error"
        return info
    deadline = time.monotonic() + max(0.05, timeout)

    def run_git(args: list[str]):
        remaining = deadline - time.monotonic()
        if remaining <= 0.05:
            return None, "git 命令超时"
        return _run_git(workspace, args, remaining)

    inside, err = run_git(["rev-parse", "--is-inside-work-tree"])
    if inside is None:
        if "not a git repository" in (err or "").lower():
            return info
        info["git_error"] = err or "无法执行 git"
        info["git_state"] = "error"
        return info
    if inside.strip().lower() != "true":
        return info
    info["is_git"] = True
    status, err = run_git(["status", "--porcelain=v2", "--branch", "--untracked-files=normal"])
    if status is None:
        info["git_error"] = err or "git status 失败"
        info["git_state"] = "error"
        return info
    branch = ""
    head = ""
    dirty = False
    for line in status.splitlines():
        if line.startswith("# branch.head "):
            value = line[len("# branch.head ") :].strip()
            if value and not value.startswith("("):
                branch = value
        elif line.startswith("# branch.oid "):
            value = line[len("# branch.oid ") :].strip()
            if value and not value.startswith("("):
                head = value[:7]
        elif line and not line.startswith("#"):
            dirty = True
    info["git_branch"] = branch
    info["git_head"] = head
    info["git_dirty"] = dirty
    info["git_clean"] = not dirty
    info["git_state"] = "dirty" if dirty else "clean"
    return info


def select_verify_workspaces(
    doc: dict,
    sessions: list[dict],
    cwd: str = "",
    override: str = "",
    session_id: str = "",
) -> list[dict]:
    candidates: list[tuple[str, str]] = []

    def usable(path: str) -> str:
        path = str(path or "").strip()
        if not path or is_broad_workspace(path):
            return ""
        try:
            return path if os.path.isdir(path) else ""
        except OSError:
            return ""

    def push(path: str, source: str) -> None:
        path = usable(path)
        if not path:
            return
        key = norm_path(path)
        if any(norm_path(existing) == key for existing, _ in candidates):
            return
        candidates.append((path, source))

    group_paths: list[str] = []
    for group in doc.get("groups") or []:
        if isinstance(group, dict):
            path = usable(str(group.get("workspace") or ""))
            if path and not any(norm_path(path) == norm_path(existing) for existing in group_paths):
                group_paths.append(path)

    def relevant(path: str) -> str:
        """A session/cwd directory counts only when it belongs to a project workspace."""
        path = usable(path)
        if not path:
            return ""
        if not group_paths:
            return path
        if any(_verification_path_under(path, group) for group in group_paths):
            return path
        return ""

    if override:
        push(override, "override")
    if cwd:
        push(relevant(cwd), "cwd")
    ordered = _sorted_sessions_for_verify(sessions)
    if session_id:
        for session in ordered:
            if str(session.get("session_id") or "") == session_id:
                push(relevant(str(session.get("cwd") or "")), "session")
                push(relevant(str(session.get("workspace") or "")), "session")
                break
    for session in ordered:
        push(relevant(str(session.get("cwd") or "")), "session")
        push(relevant(str(session.get("workspace") or "")), "session")
    for group in group_paths:
        push(group, "workspace")
    return [{"path": path, "source": source} for path, source in candidates[:3]]


def _sha256_file(path: Path, limit: int = VERIFY_HASH_MAX_BYTES) -> str:
    digest = hashlib.sha256()
    read = 0
    with path.open("rb") as fh:
        while read < limit:
            chunk = fh.read(min(65536, limit - read))
            if not chunk:
                break
            digest.update(chunk)
            read += len(chunk)
    return digest.hexdigest()


def _verify_key_files(
    state: dict, workspaces: list[dict], previous_baseline
) -> tuple[list[str], dict, list[str], list[str]]:
    ws_paths = [str(ws.get("path") or "") for ws in workspaces]

    def resolve(raw: str) -> str:
        if os.path.isabs(raw):
            return raw
        if not ws_paths:
            return ""
        for workspace in ws_paths:
            candidate = str(Path(workspace) / raw)
            if Path(candidate).exists():
                return candidate
        return str(Path(ws_paths[0]) / raw)

    entries: list[str] = []
    seen: set[str] = set()
    for item in state.get("files") or []:
        if not isinstance(item, dict):
            continue
        raw = str(item.get("path") or "").strip()
        if not raw:
            continue
        resolved = resolve(raw)
        if not resolved:
            continue
        key = norm_path(resolved)
        if key in seen:
            continue
        seen.add(key)
        entries.append(resolved)
    inside = [
        path for path in entries if any(_verification_path_under(path, ws) for ws in ws_paths)
    ]
    selected = (inside or entries)[:VERIFY_MAX_FILES]
    baseline: dict = {}
    missing: list[str] = []
    changed: list[str] = []
    prev = previous_baseline if isinstance(previous_baseline, dict) else {}
    for raw in selected:
        path = Path(raw)
        key = norm_path(raw)
        try:
            if not path.is_file():
                missing.append(raw)
                continue
            st = path.stat()
        except OSError:
            missing.append(raw)
            continue
        record = {"size": st.st_size, "mtime_ns": st.st_mtime_ns}
        if st.st_size <= VERIFY_HASH_MAX_BYTES:
            try:
                record["sha256"] = _sha256_file(path)
            except OSError:
                pass
        baseline[key] = record
        previous = prev.get(key)
        if isinstance(previous, dict):
            if record.get("sha256") and previous.get("sha256"):
                if record["sha256"] != previous["sha256"]:
                    changed.append(raw)
            elif (
                previous.get("size") != record.get("size")
                or previous.get("mtime_ns") != record.get("mtime_ns")
            ):
                changed.append(raw)
    return selected, baseline, missing, changed


def _expected_branch_for(workspace: str, sessions: list[dict]) -> str:
    for session in sessions:
        branch = str(session.get("git_branch") or "").strip()
        if not branch or branch.upper() == "HEAD":
            continue
        source = str(session.get("cwd") or "") or str(session.get("workspace") or "")
        if source and _verification_path_under(source, workspace):
            return branch
    return ""


def _basename_list(paths: list[str], limit: int = 3) -> str:
    names = [Path(path).name or path for path in paths[:limit]]
    text = "、".join(names)
    if len(paths) > limit:
        text += f" 等 {len(paths)} 个"
    return text


def build_verification(
    project_dir: Path,
    doc: dict,
    state: dict,
    sessions: list[dict],
    cwd: str = "",
    override: str = "",
    session_id: str = "",
    timeout: float = VERIFY_GIT_TIMEOUT,
    total_timeout: float = VERIFY_TOTAL_TIMEOUT,
) -> dict:
    deadline = time.monotonic() + max(0.1, total_timeout)
    workspaces = select_verify_workspaces(
        doc, sessions, cwd=cwd, override=override, session_id=session_id
    )
    ordered_sessions = _sorted_sessions_for_verify(sessions)
    previous = state.get("verification") if isinstance(state.get("verification"), dict) else {}
    previous_workspaces: dict[str, dict] = {}
    if isinstance(previous.get("workspaces"), list):
        for item in previous.get("workspaces"):
            if isinstance(item, dict):
                key = norm_path(str(item.get("path") or ""))
                if key:
                    previous_workspaces[key] = item
    selected_files, baseline, missing, changed = _verify_key_files(
        state, workspaces, previous.get("file_baseline") if previous else {}
    )
    reasons: list[str] = []
    if missing:
        reasons.append(f"关键文件不存在：{_basename_list(missing)}")
    if changed:
        reasons.append(f"自上次核对后关键文件有改动：{_basename_list(changed)}")

    workspaces_out: list[dict] = []
    git_seen = False
    git_failed = False
    branch_mismatch = False
    for ws in workspaces:
        remaining = deadline - time.monotonic()
        if remaining <= 0.05:
            snap = {
                "is_git": False,
                "git_branch": "",
                "git_head": "",
                "git_dirty": False,
                "git_error": "核对超时",
                "git_state": "error",
            }
        else:
            snap = git_snapshot(str(ws["path"]), min(timeout, remaining))
        git_error = str(snap.get("git_error") or "")
        if git_error:
            git_failed = True
            reasons.append(f"git 检查失败：{git_error}")
        if snap.get("is_git"):
            git_seen = True
            expected = _expected_branch_for(str(ws["path"]), ordered_sessions)
            current = str(snap.get("git_branch") or "")
            if not git_error and expected and expected != current:
                branch_mismatch = True
                if current:
                    reasons.append(f"当前分支 {current} 与最近会话记录的 {expected} 不一致")
                else:
                    reasons.append(
                        f"当前分支无法确定（detached HEAD），最近会话记录为 {expected}"
                    )
            prev_ws = previous_workspaces.get(norm_path(str(ws["path"])))
            current_head = str(snap.get("git_head") or "")
            previous_head = (
                str(prev_ws.get("git_head") or "")
                if isinstance(prev_ws, dict)
                else ""
            )
            head_changed = bool(
                not git_error
                and current_head
                and previous_head
                and current_head != previous_head
            )
            record = {
                "path": ws["path"],
                "source": ws["source"],
                "is_git": True,
                "git_branch": current,
                "git_head": current_head,
                "git_dirty": bool(snap.get("git_dirty")),
                "git_expected_branch": expected,
                "git_error": git_error,
                "git_state": snap.get("git_state", ""),
                "head_changed": head_changed,
            }
            if previous_head:
                record["previous_git_head"] = previous_head
            workspaces_out.append(record)
        else:
            workspaces_out.append(
                {
                    "path": ws["path"],
                    "source": ws["source"],
                    "is_git": False,
                    "git_branch": "",
                    "git_head": "",
                    "git_dirty": False,
                    "git_expected_branch": "",
                    "git_error": git_error,
                    "git_state": snap.get("git_state", ""),
                    "head_changed": False,
                }
            )

    if missing or changed or branch_mismatch or git_failed:
        status, label = "stale", "待核对"
    elif git_seen or selected_files:
        status, label = "verified", "已验证"
    else:
        status, label = "unverifiable", "无法验证"
        if not workspaces_out:
            reasons.append("没有可核对的工作目录")
        elif not reasons:
            reasons.append("工作目录不是 git 仓库，也没有关键文件可核对")
    reasons = list(dict.fromkeys(reasons))
    git_workspaces = [ws for ws in workspaces_out if ws.get("is_git")]
    git_dirty_any = any(bool(ws.get("git_dirty")) for ws in git_workspaces)
    head_changed_any = any(bool(ws.get("head_changed")) for ws in git_workspaces)

    if status == "verified":
        parts: list[str] = []
        git_parts: list[str] = []
        for ws in workspaces_out:
            if not ws.get("is_git"):
                continue
            name = Path(str(ws.get("path") or "")).name or str(ws.get("path") or "")
            clean = "工作区有未提交改动" if ws.get("git_dirty") else "工作区干净"
            bit = f"{name}：{ws.get('git_branch') or 'detached'} · {clean}"
            if ws.get("git_head"):
                bit += f" @{ws.get('git_head')}"
            if ws.get("head_changed"):
                bit += " · HEAD 较上次核对发生变化"
            git_parts.append(bit)
        if git_parts:
            parts.append("；".join(git_parts[:2]))
            if len(git_parts) > 2:
                parts.append(f"等 {len(git_parts)} 个目录")
        if selected_files:
            parts.append(
                f"关键文件 {len(selected_files) - len(missing)}/{len(selected_files)} 存在"
            )
        summary = " · ".join(parts) or "工作区检查通过"
    else:
        notes: list[str] = []
        for ws in git_workspaces:
            name = Path(str(ws.get("path") or "")).name or str(ws.get("path") or "")
            if ws.get("head_changed"):
                notes.append(f"{name}：HEAD 较上次核对发生变化")
            if ws.get("git_dirty"):
                notes.append(f"{name}：工作区有未提交改动")
        summary = "；".join([*reasons, *dict.fromkeys(notes)]) or label

    return {
        "schema": VERIFY_SCHEMA,
        "status": status,
        "label": label,
        "checked_at": now_iso(),
        "summary": short(summary, 240),
        "reasons": reasons[:8],
        "git_dirty": git_dirty_any,
        "head_changed": head_changed_any,
        "workspaces": workspaces_out,
        "files_checked": len(selected_files),
        "files_missing": missing[:12],
        "files_changed": changed[:12],
        "file_baseline": baseline,
        "session_id": session_id,
    }


def verification_display(record) -> str:
    if not isinstance(record, dict):
        return ""
    label = str(record.get("label") or "无法验证").strip()
    summary = str(record.get("summary") or "").strip()
    if summary and summary != label:
        return f"{label}：{summary}"
    return label


def carry_previous_verification(state: dict, state_path: Path) -> None:
    previous = load_json(state_path)
    if isinstance(previous, dict) and isinstance(previous.get("verification"), dict):
        state["verification"] = previous["verification"]


def verify_project(
    project_name: str,
    cwd: str = "",
    session_id: str = "",
    workspace: str = "",
    quiet: bool = False,
    json_mode: bool = False,
    no_write: bool = False,
    timeout: float = VERIFY_GIT_TIMEOUT,
    total_timeout: float | None = None,
    local_paths: bool = False,
) -> int:
    def emit_error(
        message: str,
        code: int = EXIT_ERROR,
        error_code: str = "verify_failed",
        skipped: bool = False,
        reason: str = "",
    ) -> int:
        if json_mode:
            emit_core(
                core_error(
                    "verify",
                    error_code,
                    message,
                    skipped=skipped,
                    reason=reason,
                )
            )
        else:
            print(f"[失败] {message}")
        return code

    found = find_project_doc(project_name)
    if not found:
        return emit_error(f"找不到项目「{project_name}」。", error_code="not_found")
    project_dir, doc = found
    name = str(doc.get("name") or project_dir.name)
    state_path = project_dir / "state.json"
    state = load_json(state_path)
    if not isinstance(state, dict):
        return emit_error(
            f"项目「{name}」缺少 state.json。", error_code="missing_state"
        )
    sessions = load_project_sessions(project_dir)
    if total_timeout is None:
        total_timeout = max(VERIFY_TOTAL_TIMEOUT, timeout * 1.25)
    try:
        record = build_verification(
            project_dir,
            doc,
            state,
            sessions,
            cwd=cwd,
            override=workspace,
            session_id=session_id,
            timeout=timeout,
            total_timeout=total_timeout,
        )
    except Exception as exc:
        return emit_error(f"核对现场失败：{exc}")

    if not no_write:
        lock = acquire_capture_lock(VERIFY_LOCK_WAIT)
        if lock is None:
            if json_mode:
                emit_core(
                    core_error(
                        "verify",
                        "busy",
                        "另一个捕获正在进行，请稍后重试。",
                        skipped=True,
                        reason="lock_busy",
                    )
                )
            else:
                print("[跳过] 另一个捕获正在进行，请稍后重试。")
            return EXIT_SKIP
        try:
            doc_path = project_dir / "project.json"
            fresh_doc = load_json(doc_path) if doc_path.is_file() else None
            if not isinstance(fresh_doc, dict):
                message = "项目已被删除或改名，跳过核对。"
                if json_mode:
                    emit_core(
                        core_error(
                            "verify",
                            "project_gone",
                            message,
                            skipped=True,
                            reason="project_gone",
                        )
                    )
                else:
                    print(f"[跳过] {message}")
                return EXIT_SKIP
            fresh_name = str(fresh_doc.get("name") or project_dir.name)
            if norm_name(fresh_name) != norm_name(name):
                message = "项目已被改名，跳过核对。"
                if json_mode:
                    emit_core(
                        core_error(
                            "verify",
                            "project_renamed",
                            message,
                            skipped=True,
                            reason="project_renamed",
                        )
                    )
                else:
                    print(f"[跳过] {message}")
                return EXIT_SKIP
            fresh = load_json(state_path)
            if not isinstance(fresh, dict):
                return emit_error(
                    f"项目「{fresh_name}」缺少 state.json。",
                    error_code="missing_state",
                )
            fresh["verification"] = record
            groups = ensure_group_ids(
                [
                    group
                    for group in fresh_doc.get("groups") or []
                    if isinstance(group, dict)
                ],
                fresh_name,
            )
            session_rows = (
                fresh.get("sessions") if isinstance(fresh.get("sessions"), list) else []
            )
            manual, manual_problem = read_manual_for_rebuild(
                project_dir / "brief.md"
            )
            handoff = None
            if not manual_problem:
                handoff = render_handoff(
                    fresh_name, groups, session_rows, fresh, manual=manual
                )
            atomic_write_json(state_path, fresh)
            if handoff is not None:
                atomic_write_text(project_dir / "handoff.md", handoff)
        except Exception as exc:
            return emit_error(f"保存核对结果失败：{exc}")
        finally:
            release_capture_lock(lock)

    export_record = (
        record
        if local_paths
        else _sanitize_verification_export(
            record, _project_workspace_roots(doc, state)
        )
    )
    if json_mode:
        emit_core(
            core_ok(
                "verify",
                project=name,
                status=record.get("status", ""),
                label=record.get("label", ""),
                summary=record.get("summary", ""),
                verification=export_record,
            )
        )
    elif not quiet:
        print(f"[完成] {name}：{record.get('label', '')}（{record.get('summary', '')}）")
    return EXIT_OK


def merge_captured_sessions(sessions: list[dict], captured: list[dict]) -> list[dict]:
    """Keep sessions captured since the last migration; groups do not hold them."""
    merged = {
        str(session.get("session_id")): session
        for session in sessions
        if session.get("session_id")
    }
    for record in captured:
        sid = str(record.get("session_id") or "")
        if sid and sid not in merged:
            merged[sid] = record
    ordered = list(merged.values())
    ordered.sort(
        key=lambda s: str(s.get("last_at") or s.get("group_updated_at") or ""),
        reverse=True,
    )
    return ordered


def merge_project_groups(groups: list[dict], existing: dict) -> list[dict]:
    """Keep workspace groups added by capture that no group folder backs."""
    known = {
        (str(group.get("name") or ""), norm_path(str(group.get("workspace") or "")))
        for group in groups
    }
    for group in existing.get("groups") or []:
        if not isinstance(group, dict) or not group.get("workspace"):
            continue
        key = (
            str(group.get("name") or ""),
            norm_path(str(group.get("workspace") or "")),
        )
        if key in known:
            continue
        groups.append(group)
        known.add(key)
    return groups


def load_links_doc() -> tuple[dict | None, str]:
    """Read links.json; a broken file is reported, never overwritten."""
    path = DATA_DIR / "links.json"
    if not path.is_file():
        return {"version": 1, "links": {}}, ""
    doc = load_json(path)
    if not isinstance(doc, dict):
        return None, "links.json 不是 JSON 对象"
    if not isinstance(doc.get("links"), dict):
        return None, "links.json 里的 links 不是 JSON 对象"
    return doc, ""


def write_links_doc(doc: dict) -> None:
    doc["version"] = 1
    doc["updated_at"] = now_iso()
    atomic_write_json(DATA_DIR / "links.json", doc)


# ---------------------------------------------------------------- history / undo

ACTION_LABELS = {
    "move": "移动",
    "remove": "移出",
    "restore": "放回",
    "init": "新建",
    "forget": "删除",
    "private": "私密",
    "rename": "改名",
    "archive": "归档",
    "alias": "别名",
    "setdir": "目录",
    "merge": "合并",
    "manual": "手写备注",
    "undo": "撤回",
}


def history_path() -> Path:
    return DATA_DIR / "operations.ndjson"


def undo_path() -> Path:
    return DATA_DIR / "undo-stack.json"


def _trim_history() -> None:
    path = history_path()
    try:
        if path.stat().st_size <= MAX_HISTORY_BYTES:
            return
        lines = path.read_text(encoding="utf-8").splitlines()[-500:]
        atomic_write_text(path, "\n".join(lines) + "\n")
    except OSError:
        pass


def append_history(entry: dict) -> None:
    """Append one line to the operation log; logging never breaks an action."""
    try:
        path = history_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        _trim_history()
    except OSError:
        pass


def load_undo_stack() -> list[dict]:
    doc = load_json(undo_path())
    if isinstance(doc, dict):
        items = doc.get("items")
    elif isinstance(doc, list):
        items = doc
    else:
        items = []
    if not isinstance(items, list):
        return []
    return [
        item
        for item in items
        if isinstance(item, dict) and str(item.get("action") or "")
    ]


def write_undo_stack(items: list[dict]) -> None:
    atomic_write_json(
        undo_path(),
        {
            "version": 1,
            "updated_at": now_iso(),
            "items": items[-MAX_UNDO_ITEMS:],
        },
    )


def record_operation(
    action: str,
    summary: str,
    payload: dict | None = None,
) -> dict:
    """Write history, and remember how to undo when a payload is given."""
    entry = {
        "id": uuid.uuid4().hex[:8],
        "at": now_iso(),
        "action": action,
        "summary": summary,
    }
    try:
        append_history(entry)
        if payload is not None:
            items = load_undo_stack()
            items.append({**entry, "payload": payload})
            write_undo_stack(items)
    except Exception:
        pass
    return entry


def show_history(limit: int = 10) -> int:
    path = history_path()
    entries: list[dict] = []
    if path.is_file():
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(item, dict) and item.get("summary"):
                    entries.append(item)
        except OSError:
            entries = []
    if not entries:
        print("还没有操作记录。")
        return EXIT_OK

    undoable = {str(item.get("id")) for item in load_undo_stack()}
    limit = max(1, limit)
    shown = entries[-limit:][::-1]
    print(f"最近操作（共 {len(entries)} 条，可撤回 {len(undoable)} 条）：")
    for item in shown:
        action = str(item.get("action") or "")
        label = ACTION_LABELS.get(action, action or "其他")
        mark = "  [可撤回]" if str(item.get("id")) in undoable else ""
        print(
            f"  {fmt_time(str(item.get('at') or '')):<16} {label:<4} "
            f"{short(str(item.get('summary') or ''), 90)}{mark}"
        )
    if len(entries) > limit:
        print(f"  …更早的 {len(entries) - limit} 条已省略")
    print("\n撤回最后一条：/mem undo")
    return EXIT_OK


def _restore_link(session_id: str, previous) -> None:
    links, link_error = load_links_doc()
    if link_error:
        return
    if isinstance(previous, dict):
        links["links"][session_id] = previous
    else:
        links["links"].pop(session_id, None)
    write_links_doc(links)


def detach_session(session_id: str) -> int:
    """Remove every archive and link, without leaving a removed/ marker."""
    lock = acquire_capture_lock()
    if lock is None:
        return EXIT_SKIP
    try:
        links, link_error = load_links_doc()
        if link_error:
            return EXIT_ERROR
        for project_dir, _doc in iter_project_docs():
            archive = project_dir / "sessions" / f"{session_id}.json"
            if archive.is_file():
                stash_archive(archive, f"{project_dir.name}-undo")
                rebuild_project(project_dir, drop_ids=[session_id])
        links["links"].pop(session_id, None)
        write_links_doc(links)
    except Exception:
        return EXIT_ERROR
    finally:
        release_capture_lock(lock)
    return EXIT_OK


def _deleted_backup_dir(name: str) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    base = DATA_DIR / "backups" / "deleted"
    dst = base / f"{stamp}-{safe_name(name)}"
    counter = 2
    while dst.exists():
        dst = base / f"{stamp}-{safe_name(name)}-{counter}"
        counter += 1
    dst.parent.mkdir(parents=True, exist_ok=True)
    return dst


def _restore_deleted_project(name: str, backup: str) -> tuple[bool, str]:
    source = Path(backup)
    if not source.is_dir():
        return False, f"备份目录不存在：{source}"
    target = DATA_DIR / "projects" / safe_name(name)
    if target.exists():
        return False, f"项目目录已存在，未覆盖：{target}"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(source), str(target))
    return True, f"项目「{name}」已从备份恢复。"


def _undo_rename(payload: dict) -> tuple[bool, str]:
    old = str(payload.get("old") or "")
    new = str(payload.get("new") or "")
    old_path = str(payload.get("old_path") or "")
    new_path = str(payload.get("new_path") or "")
    if not old or not new or not old_path or not new_path:
        return False, "记录缺少项目名或路径"

    lock = acquire_capture_lock()
    if lock is None:
        return False, "另一个捕获正在进行，请稍后重试"
    try:
        new_dir = DATA_DIR / new_path
        old_dir = DATA_DIR / old_path
        doc = load_json(new_dir / "project.json")
        if not isinstance(doc, dict):
            # A previous attempt may already have moved it back.
            doc = load_json(old_dir / "project.json")
            if isinstance(doc, dict) and norm_name(doc.get("name")) == norm_name(old):
                new_dir = old_dir
            else:
                return False, f"找不到项目目录：{new_dir}"

        expected = str(payload.get("created_at") or "")
        if expected and str(doc.get("created_at") or "") != expected:
            return False, "项目已被重新创建，未撤回以免误改新数据。"
        current = norm_name(doc.get("name"))
        if current not in (norm_name(new), norm_name(old)):
            return False, f"项目当前名称是「{doc.get('name')}」，与改名记录不符。"

        if str(new_dir) != str(old_dir):
            if (
                os.path.normcase(str(new_dir)) != os.path.normcase(str(old_dir))
                and os.path.lexists(str(old_dir))
            ):
                other = load_json(old_dir / "project.json")
                if not (
                    isinstance(other, dict)
                    and expected
                    and str(other.get("created_at") or "") == expected
                ):
                    return False, f"旧目录已被其他项目占用：{old_dir}"
            move_project_dir(new_dir, old_dir)

        doc = load_json(old_dir / "project.json") or {}
        doc["name"] = old
        doc["aliases"] = [
            str(alias)
            for alias in payload.get("previous_aliases") or []
            if alias
        ]
        doc["updated_at"] = now_iso()
        archived_links = doc.get("archived_links")
        if isinstance(archived_links, dict):
            for link in archived_links.values():
                if isinstance(link, dict) and norm_name(link.get("project")) == norm_name(new):
                    link["project"] = old
        atomic_write_json(old_dir / "project.json", doc)

        links, link_error = load_links_doc()
        if not link_error:
            changed = False
            for link in links["links"].values():
                if isinstance(link, dict) and norm_name(link.get("project")) == norm_name(new):
                    link["project"] = old
                    changed = True
            if changed:
                write_links_doc(links)

        rebuild_project(old_dir)
        return True, f"项目「{new}」已改回「{old}」。"
    except Exception as exc:
        return False, f"撤回改名失败：{exc}"
    finally:
        release_capture_lock(lock)


def _undo_manual(payload: dict) -> tuple[bool, str]:
    name = str(payload.get("name") or "").strip()
    if not name:
        return False, "记录缺少项目名"
    lock = acquire_capture_lock()
    if lock is None:
        return False, "另一个捕获正在进行，请稍后重试"
    try:
        found = find_project_doc(name)
        if not found:
            return False, f"项目「{name}」已经不存在。"
        project_dir, doc = found
        expected = str(payload.get("created_at") or "")
        if expected and str(doc.get("created_at") or "") != expected:
            return False, "项目已被重新创建，未撤回以免误改新数据。"
        brief_path = project_dir / "brief.md"
        current = read_manual(brief_path)
        written = str(payload.get("new_manual") or "")
        if current.strip() != written.strip():
            return False, "手写备注后来又被修改过，未撤回以免覆盖新内容。"
        previous = str(payload.get("previous_manual") or "")
        error = _manual_error(previous)
        if error:
            return False, f"撤回内容无法写回：{error}"
        write_manual(brief_path, previous)
        rebuild_project(project_dir)
        return True, f"「{name}」的手写备注已恢复。"
    except Exception as exc:
        return False, f"撤回手写备注失败：{exc}"
    finally:
        release_capture_lock(lock)


def _undo_alias(payload: dict) -> tuple[bool, str]:
    name = clean_alias(payload.get("name"))
    if not name:
        return False, "记录缺少项目名"
    lock = acquire_capture_lock()
    if lock is None:
        return False, "另一个捕获正在进行，请稍后重试"
    try:
        found = find_project_doc(name)
        if not found:
            return False, f"项目「{name}」已经不存在。"
        project_dir, doc = found
        expected = str(payload.get("created_at") or "")
        if expected and str(doc.get("created_at") or "") != expected:
            return False, "项目已被重新创建，未撤回以免误改新数据。"

        current = [
            clean_alias(item) for item in doc.get("aliases") or [] if clean_alias(item)
        ]
        added = [clean_alias(item) for item in payload.get("added") or [] if clean_alias(item)]
        removed = [clean_alias(item) for item in payload.get("removed") or [] if clean_alias(item)]
        changed = False
        skipped: list[str] = []

        for alias in added:
            kept = [
                item for item in current if norm_name(item) != norm_name(alias)
            ]
            if len(kept) != len(current):
                current = kept
                changed = True

        for alias in removed:
            if any(norm_name(item) == norm_name(alias) for item in current):
                continue
            owner = name_owner(alias, exclude_dir=project_dir)
            if owner is not None:
                owner_name = str(owner[1].get("name") or owner[0].name)
                skipped.append(f"{alias}（已被「{owner_name}」使用）")
                continue
            current.append(alias)
            changed = True

        if changed:
            doc["aliases"] = current
            doc["updated_at"] = now_iso()
            atomic_write_json(project_dir / "project.json", doc)

        links, link_error = load_links_doc()
        if link_error:
            return False, link_error
        claims = project_name_claims(project_dir, doc)
        links_changed = False
        for raw_sid, old in (payload.get("links_before") or {}).items():
            sid = str(raw_sid)
            if not isinstance(old, dict):
                continue
            if norm_name(old.get("project")) not in claims:
                continue
            link = links["links"].get(sid)
            if isinstance(link, dict) and norm_name(link.get("project")) == norm_name(name):
                links["links"][sid] = old
                links_changed = True
        if links_changed:
            write_links_doc(links)

        if changed or links_changed:
            rebuild_project(project_dir)

        if not changed and not links_changed:
            return True, "别名状态没有需要恢复的改动。"
        message = f"「{name}」的别名已恢复。"
        if skipped:
            message += " 未能恢复：" + "、".join(skipped) + "。"
        return True, message
    except Exception as exc:
        return False, f"撤回别名失败：{exc}"
    finally:
        release_capture_lock(lock)


def _undo_setdir(payload: dict) -> tuple[bool, str]:
    name = clean_alias(payload.get("name"))
    if not name:
        return False, "记录缺少项目名"
    lock = acquire_capture_lock()
    if lock is None:
        return False, "另一个捕获正在进行，请稍后重试"
    try:
        found = find_project_doc(name)
        if not found:
            return False, f"项目「{name}」已经不存在。"
        project_dir, doc = found
        expected = str(payload.get("created_at") or "")
        if expected and str(doc.get("created_at") or "") != expected:
            return False, "项目已被重新创建，未撤回以免误改新数据。"

        groups = ensure_group_ids(
            [dict(group) for group in doc.get("groups") or [] if isinstance(group, dict)],
            name,
        )
        added_ids = {
            str(item) for item in payload.get("added_group_ids") or [] if str(item)
        }
        before = [
            (str(group.get("id") or ""), str(group.get("name") or ""), norm_path(group.get("workspace") or ""))
            for group in groups
        ]

        groups = [
            group for group in groups if str(group.get("id") or "") not in added_ids
        ]
        skipped: list[str] = []
        for raw in payload.get("removed_groups") or []:
            if not isinstance(raw, dict):
                continue
            restored = ensure_group_ids([dict(raw)], name)[0]
            group_id = str(restored.get("id") or "")
            workspace = norm_path(restored.get("workspace") or "")
            if any(str(group.get("id") or "") == group_id for group in groups):
                continue
            if workspace and any(
                norm_path(group.get("workspace") or "") == workspace
                for group in groups
            ):
                skipped.append(str(restored.get("workspace") or group_id))
                continue
            groups.append(restored)

        optouts = [
            str(item) for item in doc.get("workspace_optouts") or [] if str(item).strip()
        ]
        added_optouts = {
            norm_path(str(item))
            for item in payload.get("added_optouts") or []
            if str(item).strip()
        }
        optouts = [
            item for item in optouts if norm_path(item) not in added_optouts
        ]
        for raw in payload.get("removed_optouts") or []:
            item = str(raw or "").strip()
            if not item:
                continue
            key = norm_path(item)
            if any(norm_path(existing) == key for existing in optouts):
                continue
            optouts.append(item)

        after = [
            (str(group.get("id") or ""), str(group.get("name") or ""), norm_path(group.get("workspace") or ""))
            for group in groups
        ]
        if before == after and optouts == [
            str(item) for item in doc.get("workspace_optouts") or [] if str(item).strip()
        ]:
            return True, "目录状态没有需要恢复的改动。"

        doc = {**doc, "groups": groups, "updated_at": now_iso()}
        if optouts:
            doc["workspace_optouts"] = optouts
        else:
            doc.pop("workspace_optouts", None)
        atomic_write_json(project_dir / "project.json", doc)
        rebuild_project(project_dir)

        message = f"「{name}」的目录匹配已恢复。"
        if skipped:
            message += " 已跳过（目录已被其他目录匹配占用）：" + "、".join(skipped) + "。"
        return True, message
    except Exception as exc:
        return False, f"撤回目录设置失败：{exc}"
    finally:
        release_capture_lock(lock)


def _undo_merge(payload: dict) -> tuple[bool, str]:
    source_name = clean_alias(payload.get("source"))
    target_name = clean_alias(payload.get("target"))
    if not source_name or not target_name:
        return False, "记录缺少源项目或目标项目"
    source_path = _data_relative(payload.get("source_path"))
    backup_path = _data_relative(payload.get("source_backup"))
    if source_path is None or backup_path is None:
        return False, "记录里的项目路径无效，未撤回。"
    lock = acquire_capture_lock()
    if lock is None:
        return False, "另一个捕获正在进行，请稍后重试"
    try:
        found = find_project_doc(target_name)
        if not found:
            return False, f"目标项目「{target_name}」已经不存在。"
        target_dir, target_doc = found
        expected = str(payload.get("target_created_at") or "")
        if expected and str(target_doc.get("created_at") or "") != expected:
            return False, "目标项目已被重新创建，未撤回以免误改新数据。"

        links, link_error = load_links_doc()
        if link_error:
            return False, link_error

        source_exists = source_path.exists()
        if backup_path.exists():
            if source_exists:
                return False, f"源目录已存在，未覆盖：{source_path}"
            source_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(backup_path), str(source_path))
        elif not source_exists:
            return False, "源项目备份不存在，无法恢复。"

        copied_file_ids = [
            str(item) for item in payload.get("copied_file_ids") or [] if str(item)
        ]
        for sid in copied_file_ids:
            target_archive = target_dir / "sessions" / f"{sid}.json"
            source_archive = source_path / "sessions" / f"{sid}.json"
            if not target_archive.is_file():
                continue
            source_archive.parent.mkdir(parents=True, exist_ok=True)
            try:
                if source_archive.is_file():
                    if target_archive.stat().st_mtime > source_archive.stat().st_mtime:
                        os.replace(str(target_archive), str(source_archive))
                    else:
                        target_archive.unlink()
                else:
                    os.replace(str(target_archive), str(source_archive))
            except OSError:
                target_mtime = (
                    target_archive.stat().st_mtime if target_archive.is_file() else 0
                )
                if source_archive.is_file() and source_archive.stat().st_mtime >= target_mtime:
                    target_archive.unlink(missing_ok=True)
                else:
                    shutil.copy2(str(target_archive), str(source_archive))
                    target_archive.unlink(missing_ok=True)

        target_doc = load_json(target_dir / "project.json") or target_doc
        added_ids = {
            str(item) for item in payload.get("target_added_ids") or [] if str(item)
        }
        target_doc["session_ids"] = [
            str(item)
            for item in target_doc.get("session_ids") or []
            if str(item) not in added_ids
        ]
        added_aliases = {
            norm_name(str(item))
            for item in payload.get("added_aliases") or []
            if str(item).strip()
        }
        target_doc["aliases"] = [
            clean_alias(item)
            for item in target_doc.get("aliases") or []
            if clean_alias(item) and norm_name(item) not in added_aliases
        ]
        added_groups = {
            str(item) for item in payload.get("added_group_ids") or [] if str(item)
        }
        target_doc["groups"] = [
            dict(group)
            for group in target_doc.get("groups") or []
            if isinstance(group, dict)
            and str(group.get("id") or "") not in added_groups
        ]
        added_optouts = {
            norm_path(str(item))
            for item in payload.get("added_optouts") or []
            if str(item).strip()
        }
        optouts = [
            str(item)
            for item in target_doc.get("workspace_optouts") or []
            if str(item).strip() and norm_path(str(item)) not in added_optouts
        ]
        for raw in payload.get("removed_optouts") or []:
            item = str(raw or "").strip()
            if item and not any(norm_path(existing) == norm_path(item) for existing in optouts):
                optouts.append(item)
        if optouts:
            target_doc["workspace_optouts"] = optouts
        else:
            target_doc.pop("workspace_optouts", None)
        target_doc["updated_at"] = now_iso()
        atomic_write_json(target_dir / "project.json", target_doc)

        links_changed = False
        for raw_sid in payload.get("links_added") or []:
            sid = str(raw_sid)
            link = links["links"].get(sid)
            if isinstance(link, dict) and link_targets_project(
                link, target_dir, target_doc
            ):
                del links["links"][sid]
                links_changed = True
        for raw_sid, old in (payload.get("links_before") or {}).items():
            sid = str(raw_sid)
            if not isinstance(old, dict):
                continue
            link = links["links"].get(sid)
            if isinstance(link, dict) and link_targets_project(
                link, target_dir, target_doc
            ):
                links["links"][sid] = old
                links_changed = True
        if links_changed:
            write_links_doc(links)

        restored_markers = 0
        for item in payload.get("stashed_removed") or []:
            if not isinstance(item, dict):
                continue
            marker = _data_relative(item.get("path"))
            stashed = _data_relative(item.get("backup"))
            if marker is None or stashed is None:
                continue
            if marker.exists() or not stashed.is_file():
                continue
            marker.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(stashed), str(marker))
            restored_markers += 1

        rebuild_project(source_path)
        rebuild_project(target_dir)
        detail = f"源项目「{source_name}」已恢复，目标项目的新增内容已回滚。"
        if restored_markers:
            detail += f" 恢复了 {restored_markers} 条 removed 标记。"
        return True, detail
    except Exception as exc:
        return False, f"撤回合并失败：{exc}"
    finally:
        release_capture_lock(lock)


def _apply_undo(action: str, payload: dict) -> tuple[bool, str]:
    if action == "move":
        session_id = str(payload.get("session_id") or "")
        if not session_id:
            return False, "记录缺少会话 id"
        sources = [str(name) for name in payload.get("from") or [] if name]
        previous = payload.get("previous_link")
        if sources:
            rc = move_session(
                session_id,
                sources[0],
                cwd=str(payload.get("cwd") or ""),
                quiet=True,
                no_capture=True,
                record=False,
            )
            if rc != EXIT_OK:
                return False, f"移回「{sources[0]}」失败（退出码 {rc}）"
            _restore_link(session_id, previous)
            return True, f"会话 {session_id[:8]} 已移回「{sources[0]}」。"
        rc = detach_session(session_id)
        if rc != EXIT_OK:
            return False, "取消会话关联失败"
        _restore_link(session_id, previous)
        return True, f"会话 {session_id[:8]} 已恢复为未归属状态。"

    if action == "remove":
        session_id = str(payload.get("session_id") or "")
        if not session_id:
            return False, "记录缺少会话 id"
        sources = [str(name) for name in payload.get("from") or [] if name]
        previous = payload.get("previous_link")
        if sources:
            rc = restore_session(
                session_id,
                project_name=sources[0],
                quiet=True,
                record=False,
            )
            if rc != EXIT_OK:
                return False, f"放回「{sources[0]}」失败（退出码 {rc}）"
            _restore_link(session_id, previous)
            return True, f"会话 {session_id[:8]} 已放回「{sources[0]}」。"
        _restore_link(session_id, previous)
        return True, f"会话 {session_id[:8]} 的项目关联已恢复。"

    if action == "restore":
        session_id = str(payload.get("session_id") or "")
        if not session_id:
            return False, "记录缺少会话 id"
        rc = remove_session(session_id, quiet=True, record=False)
        if rc not in (EXIT_OK, EXIT_SKIP):
            return False, f"重新移出失败（退出码 {rc}）"
        return True, f"会话 {session_id[:8]} 已重新移出。"

    if action == "private":
        name = str(payload.get("name") or "")
        if not name:
            return False, "记录缺少项目名"
        rc = set_project_private(
            name,
            bool(payload.get("previous")),
            quiet=True,
            record=False,
        )
        if rc != EXIT_OK:
            return False, f"恢复「{name}」的私密标记失败（退出码 {rc}）"
        label = "私密" if payload.get("previous") else "公开"
        return True, f"「{name}」已恢复为{label}。"

    if action == "forget":
        name = str(payload.get("name") or "")
        backup = str(payload.get("backup") or "")
        if not name or not backup:
            return False, "记录缺少项目名或备份路径"
        ok, detail = _restore_deleted_project(name, backup)
        if not ok:
            return False, detail
        links, link_error = load_links_doc()
        if not link_error:
            for sid, link in (payload.get("links") or {}).items():
                if not isinstance(link, dict):
                    continue
                current = links["links"].get(sid)
                if current is None or str(current.get("project") or "") == name:
                    links["links"][sid] = link
            write_links_doc(links)
        reindex_projects()
        return True, detail

    if action == "init":
        name = str(payload.get("name") or "")
        if not name:
            return False, "记录缺少项目名"
        found = find_project_doc(name)
        if not found:
            return False, f"项目「{name}」已经不存在。"
        project_dir, project_doc = found
        created_at = str(payload.get("created_at") or "")
        if created_at and str(project_doc.get("created_at") or "") != created_at:
            return False, f"项目「{name}」已被重新创建，未撤回以免误删新数据。"
        dest = _deleted_backup_dir(name)
        shutil.move(str(project_dir), str(dest))
        links, link_error = load_links_doc()
        if not link_error:
            wanted = name.strip().lower()
            links["links"] = {
                sid: link
                for sid, link in (links.get("links") or {}).items()
                if not (
                    isinstance(link, dict)
                    and str(link.get("project") or "").strip().lower() == wanted
                )
            }
            write_links_doc(links)
        reindex_projects()
        return True, f"项目「{name}」已移入 {dest}。"

    if action == "alias":
        return _undo_alias(payload)

    if action == "setdir":
        return _undo_setdir(payload)

    if action == "merge":
        return _undo_merge(payload)

    if action == "manual":
        return _undo_manual(payload)

    if action == "rename":
        return _undo_rename(payload)

    if action == "archive":
        name = str(payload.get("name") or "")
        if not name:
            return False, "记录缺少项目名"
        found = find_project_doc(name)
        if not found:
            return False, f"项目「{name}」已经不存在。"
        _project_dir, project_doc = found
        expected = str(payload.get("created_at") or "")
        if expected and str(project_doc.get("created_at") or "") != expected:
            return False, "项目已被重新创建，未撤回以免误改新数据。"
        target = bool(payload.get("previous"))
        if bool(project_doc.get("archived")) == target:
            label = "归档" if target else "未归档"
            return True, f"「{name}」已经处于{label}状态。"
        rc = set_project_archived(
            name,
            target,
            quiet=True,
            record=False,
            expected_created_at=expected,
        )
        if rc != EXIT_OK:
            return False, f"恢复归档状态失败（退出码 {rc}）"
        label = "归档" if target else "未归档"
        return True, f"「{name}」已恢复为{label}。"

    return False, f"未知操作类型：{action or '空'}"


def undo_last() -> int:
    lock = acquire_capture_lock()
    if lock is None:
        print("[跳过] 另一个捕获正在进行，请稍后重试。")
        return EXIT_SKIP
    try:
        items = load_undo_stack()
        if not items:
            print("[跳过] 没有可撤回的操作。")
            return EXIT_SKIP
        item = items.pop()
        write_undo_stack(items)
    except Exception as exc:
        print(f"[失败] 读取撤回记录失败：{exc}")
        return EXIT_ERROR
    finally:
        release_capture_lock(lock)

    payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}
    ok, detail = _apply_undo(str(item.get("action") or ""), payload)
    if not ok:
        try:
            current = load_undo_stack()
            current.append(item)
            write_undo_stack(current)
        except Exception:
            pass
        print(f"[失败] 撤回失败：{detail}")
        return EXIT_ERROR

    summary = str(item.get("summary") or item.get("action") or "上一条操作")
    record_operation("undo", f"撤回：{summary}")
    print(f"[完成] 已撤回：{summary}")
    if detail:
        print(f"  {detail}")
    return EXIT_OK


def rebuild_project(
    project_dir: Path,
    *,
    drop_ids: tuple[str, ...] | list[str] = (),
    add_ids: tuple[str, ...] | list[str] = (),
    quiet: bool = False,
) -> tuple[str, list[dict], dict]:
    """Rewrite state/brief/changelog after a membership change.

    `capture_session` keeps old ids on purpose; a move or removal must drop the
    id it names, so this rebuild takes the ids to drop explicitly.
    """
    project_doc = load_json(project_dir / "project.json") or {}
    name = str(project_doc.get("name") or project_dir.name)
    groups = ensure_group_ids(
        [group for group in project_doc.get("groups") or [] if isinstance(group, dict)],
        name,
    )
    sessions = load_project_sessions(project_dir)
    state = build_state(name, groups, sessions)
    carry_previous_verification(state, project_dir / "state.json")
    aliases = sorted(
        {
            clean_alias(alias)
            for alias in project_doc.get("aliases") or []
            if clean_alias(alias)
        }
    )
    state["aliases"] = sorted(
        set(aliases) | set(project_group_names(project_doc))
    )

    brief_path = project_dir / "brief.md"
    manual, manual_problem = read_manual_for_rebuild(brief_path)
    if manual_problem:
        if not quiet:
            print(f"[警告] {manual_problem}")
        brief = None
    else:
        brief = render_brief(name, groups, sessions, state, manual)
    changelog = render_changelog(name, sessions)
    handoff = render_handoff(name, groups, sessions, state, manual=manual)

    drop = {str(item) for item in drop_ids}
    session_ids = [
        str(item)
        for item in project_doc.get("session_ids") or []
        if str(item) not in drop
    ]
    for item in list(add_ids) + [
        str(session.get("session_id")) for session in sessions if session.get("session_id")
    ]:
        item = str(item)
        if item and item not in session_ids:
            session_ids.append(item)

    project_doc = {
        **project_doc,
        "version": VERSION,
        "name": name,
        "updated_at": now_iso(),
        "aliases": aliases,
        "groups": groups,
        "session_ids": session_ids,
    }
    atomic_write_json(project_dir / "project.json", project_doc)
    atomic_write_json(project_dir / "state.json", state)
    if brief is not None:
        atomic_write_text(brief_path, brief)
    atomic_write_text(project_dir / "handoff.md", handoff)
    atomic_write_text(project_dir / "changelog.md", changelog)
    update_index(name, state, project_dir)
    return name, sessions, state


def stash_archive(path: Path, label: str) -> Path | None:
    """Move a duplicate archive out of the way, keeping it under backups/."""
    if not path.is_file():
        return None
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    base = DATA_DIR / "backups" / "session-archives" / f"{stamp}-{safe_name(label)}"
    dst = base / path.name
    counter = 2
    while dst.exists():
        dst = base / f"{path.stem}-{counter}{path.suffix}"
        counter += 1
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(path), str(dst))
    return dst


def removed_session_projects(session_id: str) -> list[str]:
    """Projects that hold a removed/ archive for this session."""
    names: list[str] = []
    projects_dir = DATA_DIR / "projects"
    if not projects_dir.is_dir():
        return names
    for path in projects_dir.glob(f"*/removed/{session_id}.json"):
        if path.is_file():
            names.append(path.parent.parent.name)
    return names


def projects_holding_session(session_id: str) -> list[tuple[Path, dict]]:
    """Every project whose id list or sessions/ folder names this session."""
    owners: list[tuple[Path, dict]] = []
    for project_dir, doc in iter_project_docs():
        has_id = session_id in {str(item) for item in doc.get("session_ids") or []}
        has_archive = (project_dir / "sessions" / f"{session_id}.json").is_file()
        if has_id or has_archive:
            owners.append((project_dir, doc))
    return owners


def migrate_project(project_name: str, dry_run: bool) -> int:
    config = load_config()
    all_groups = discover_groups()
    groups = [g for g in all_groups if project_name_for(g, config) == project_name]
    if not groups:
        print(f"[错误] 没有找到归到「{project_name}」的旧版数据。")
        known = sorted({project_name_for(g, config) for g in all_groups})
        if known:
            print("可用项目：" + "、".join(known))
        return 1

    existing = find_project_doc(project_name)
    if existing and is_archived(existing[1]):
        archived_name = str(existing[1].get("name") or existing[0].name)
        print(f"[失败] 项目「{archived_name}」已归档；先 /mem archive {archived_name} off 再迁移。")
        return EXIT_ERROR
    project_dir = existing[0] if existing else DATA_DIR / "projects" / safe_name(project_name)
    if existing:
        existing_project = existing[1]
    else:
        loaded = load_json(project_dir / "project.json")
        existing_project = loaded if isinstance(loaded, dict) else {}
    display_name = str(existing_project.get("name") or project_name)
    sessions, group_meta = build_sessions(groups)
    removed_ids = {
        path.stem
        for path in (project_dir / "removed").glob("*.json")
        if path.is_file()
    }
    if removed_ids:
        sessions = [
            session
            for session in sessions
            if str(session.get("session_id")) not in removed_ids
        ]
    sessions = merge_captured_sessions(sessions, load_project_sessions(project_dir))
    group_meta = ensure_group_ids(
        merge_project_groups(group_meta, existing_project), project_name
    )
    state = build_state(project_name, group_meta, sessions)
    carry_previous_verification(state, project_dir / "state.json")

    brief_path = project_dir / "brief.md"
    manual_read, manual_problem = read_manual_for_rebuild(brief_path)
    if manual_problem:
        print(f"[警告] {manual_problem}")
    manual = manual_read if not dry_run else (manual_read or DEFAULT_MANUAL)
    brief = (
        None
        if manual_problem
        else render_brief(project_name, group_meta, sessions, state, manual)
    )
    changelog = render_changelog(project_name, sessions)
    handoff = render_handoff(
        project_name, group_meta, sessions, state, manual=manual_read
    )

    if dry_run:
        print(f"=== 迁移预览：{project_name}（未写入任何文件）===")
        for group in group_meta:
            print(f"目录匹配：{group['name']} ｜ 工作目录={group['workspace'] or '未知'}")
        print(f"会话：{len(sessions)} 个")
        for session in sessions:
            counts = session.get("counts") or {}
            tools = counts.get("tool_use") or {}
            print(
                f"  - {session['session_id'][:8]} ｜ {short(session.get('title',''), 40)}"
                f" ｜ {fmt_date(session.get('last_at',''))}"
                f" ｜ 人类轮次 {counts.get('human',0)}"
                f" ｜ 工具 {', '.join(f'{k}:{v}' for k, v in sorted(tools.items(), key=lambda kv: kv[1], reverse=True)[:5]) or '无'}"
                f"{' ｜ 缺 transcript' if session.get('missing_transcript') else ''}"
            )
        print(
            f"\nbrief.md：{len(brief) if brief is not None else 0} 字符 ｜ "
            f"handoff.md：{len(handoff)} 字符"
            f" ｜ changelog.md：{len(changelog)} 字符"
        )
        print(f"目标：{short(state.get('goal',''), 200)}")
        print(f"待办：{len(state.get('todos') or [])} 条 ｜ 决策：{len(state.get('decisions') or [])} 条 ｜ 文件：{len(state.get('files') or [])} 个")
        print("\n--- brief.md 预览 ---\n")
        print(brief if brief is not None else "（保留原 brief.md，不重写）")
        return 0

    if not (DATA_DIR / "config.json").exists():
        atomic_write_json(DATA_DIR / "config.json", DEFAULT_CONFIG)
    project_dir.mkdir(parents=True, exist_ok=True)
    (project_dir / "sessions").mkdir(parents=True, exist_ok=True)

    created_at = existing_project.get("created_at") or now_iso()
    aliases: list[str] = []
    for alias in existing_project.get("aliases") or []:
        alias = clean_alias(alias)
        if not alias:
            continue
        if norm_name(alias) in {norm_name(item) for item in aliases}:
            continue
        if norm_name(alias) == norm_name(display_name):
            continue
        aliases.append(alias)
    project_doc = {
        **existing_project,
        "version": VERSION,
        "name": display_name,
        "created_at": created_at,
        "updated_at": now_iso(),
        "aliases": aliases,
        "groups": group_meta,
        "session_ids": [s.get("session_id", "") for s in sessions],
    }
    atomic_write_json(project_dir / "project.json", project_doc)
    atomic_write_json(project_dir / "state.json", state)
    if brief is not None:
        atomic_write_text(project_dir / "brief.md", brief)
    atomic_write_text(project_dir / "handoff.md", handoff)
    atomic_write_text(project_dir / "changelog.md", changelog)
    for session in sessions:
        sid = session.get("session_id") or "unknown"
        atomic_write_json(
            project_dir / "sessions" / f"{sid}.json",
            {"version": VERSION, **session},
        )
    update_index(display_name, state, project_dir)

    print(f"[完成] 已生成 {project_dir}")
    if brief is not None:
        print(f"  brief.md     {len(brief)} 字符")
    else:
        print("  brief.md     保留原文件（未重写）")
    print(f"  state.json   {len(state.get('sessions') or [])} 个会话")
    print(f"  changelog.md {len(sessions)} 条记录")
    return 0


CAPTURE_LOCK_NAME = ".capture.lock"
# Kept for diagnostics only. Mutual exclusion uses the OS file lock, which the
# OS releases the moment the process dies, so a killed hook cannot block a
# capture for two minutes the way a bare lock file did.
CAPTURE_LOCK_STALE_SECONDS = 20


def norm_path(path: str) -> str:
    return str(path or "").replace("\\", "/").rstrip("/").lower()


def is_broad_workspace(workspace: str) -> bool:
    """A workshop shared by many projects identifies none.

    Mirrors the plugin's guard: a drive root, a user's home, or an ancestor of
    the memory directory itself (such as D:\\demo) would otherwise claim
    every session under it.
    """
    path = norm_path(workspace)
    if not path or re.fullmatch(r"[a-z]:", path):
        return True
    if re.fullmatch(r"[a-z]:/users/[^/]+", path):
        return True
    for memory_root in {norm_path(str(DATA_DIR)), norm_path(str(DEFAULT_DATA_DIR))}:
        if memory_root == path or memory_root.startswith(path + "/"):
            return True
    return False


def iter_project_docs():
    projects_dir = DATA_DIR / "projects"
    if not projects_dir.is_dir():
        return
    for project_json in sorted(projects_dir.glob("*/project.json")):
        doc = load_json(project_json)
        if isinstance(doc, dict):
            yield project_json.parent, doc


def find_project_matches(name: str) -> list[tuple[Path, dict]]:
    """Every project whose name or alias equals `name`, in index order."""
    wanted = norm_name(name)
    if not wanted:
        return []
    matches: list[tuple[Path, dict]] = []
    for project_dir, doc in iter_project_docs():
        names = (
            [doc.get("name")]
            + list(doc.get("aliases") or [])
            + project_group_names(doc)
            + [project_dir.name]
        )
        if any(norm_name(item) == wanted for item in names if item):
            matches.append((project_dir, doc))
    return matches


def find_project_doc(name: str) -> tuple[Path, dict] | None:
    matches = find_project_matches(name)
    return matches[0] if matches else None


def project_name_claims(project_dir: Path, doc: dict) -> set[str]:
    """Every name that can resolve to this project, except its folder name."""
    claims = {norm_name(doc.get("name")), norm_name(project_dir.name)}
    claims.update(norm_name(alias) for alias in doc.get("aliases") or [] if alias)
    claims.update(norm_name(label) for label in project_group_names(doc))
    return {claim for claim in claims if claim}


def name_owner(text: str, exclude_dir: Path | None = None):
    """The first project other than `exclude_dir` claiming this name."""
    wanted = norm_name(text)
    if not wanted:
        return None
    for project_dir, doc in iter_project_docs():
        if exclude_dir is not None and project_dir == exclude_dir:
            continue
        if wanted in project_name_claims(project_dir, doc):
            return project_dir, doc
    return None


def validate_alias(value: str, project_name: str) -> tuple[str, str]:
    alias = clean_alias(value)
    if not alias:
        return "", "别名不能为空。"
    if len(alias) > 80:
        return "", "别名太长（最多 80 个字符）。"
    if any(ord(char) < 32 or ord(char) == 127 for char in alias):
        return "", "别名不能包含控制字符。"
    if any(token in alias for token in ("=>", "->", "→")):
        return "", "别名不能包含 =>、-> 或 →。"
    if alias.startswith("-"):
        return "", "别名不能以 - 开头。"
    if norm_name(alias) == norm_name(project_name):
        return "", "别名不能和项目名相同。"
    return alias, ""


def link_names(project_dir: Path, doc: dict) -> set[str]:
    """Names a link may use for this project, including aliases."""
    names = {norm_name(doc.get("name")), norm_name(project_dir.name)}
    names.update(norm_name(alias) for alias in doc.get("aliases") or [] if alias)
    names.update(norm_name(label) for label in project_group_names(doc))
    return {name for name in names if name}


def link_targets_project(link, project_dir: Path, doc: dict) -> bool:
    if not isinstance(link, dict):
        return False
    wanted = norm_name(link.get("project"))
    if not wanted:
        return False
    if wanted in link_names(project_dir, doc):
        return True
    found = find_project_doc(str(link.get("project") or ""))
    return bool(found and found[0] == project_dir)


def drop_archived_link(project_dir: Path, session_id: str) -> None:
    """Keep a session that moved out from coming back on unarchive."""
    doc = load_json(project_dir / "project.json")
    if not isinstance(doc, dict):
        return
    links = doc.get("archived_links")
    if not isinstance(links, dict) or session_id not in links:
        return
    links.pop(session_id, None)
    doc["archived_links"] = links
    atomic_write_json(project_dir / "project.json", doc)


def resolve_capture_match(session_id: str, cwd: str):
    """Capture-side resolution (allows private); returns (kind, dir, doc)."""
    links, _links_error = load_links_doc()
    if links:
        link = (links.get("links") or {}).get(session_id)
        if isinstance(link, dict) and link.get("project"):
            found = find_project_doc(str(link["project"]))
            if found and not is_archived(found[1]):
                return "link", found[0], found[1]

    best: tuple[str, Path, dict] | None = None
    for project_dir, doc in iter_project_docs():
        if is_archived(doc):
            continue
        if session_id not in (doc.get("session_ids") or []):
            continue
        stamp = str(doc.get("updated_at") or "")
        if best is None or stamp > best[0]:
            best = (stamp, project_dir, doc)
    if best:
        return "session", best[1], best[2]

    cwd_norm = norm_path(cwd)
    if cwd_norm:
        # A session explicitly moved out must not be pulled back in by its old
        # workspace. An explicit link or id above still wins, and a different
        # project's workspace can still claim it.
        removed_names = set(removed_session_projects(session_id))
        best = None
        best_length = -1
        for project_dir, doc in iter_project_docs():
            if is_archived(doc) or project_dir.name in removed_names:
                continue
            for group in doc.get("groups") or []:
                if not isinstance(group, dict):
                    continue
                workspace = norm_path(group.get("workspace") or "")
                if not workspace or is_broad_workspace(workspace):
                    continue
                if cwd_norm != workspace and not cwd_norm.startswith(workspace + "/"):
                    continue
                stamp = str(doc.get("updated_at") or "")
                if len(workspace) > best_length or (
                    len(workspace) == best_length and best and stamp > best[0]
                ):
                    best = (stamp, project_dir, doc)
                    best_length = len(workspace)
        if best:
            return "cwd", best[1], best[2]
    return None


def resolve_capture_project(session_id: str, cwd: str) -> tuple[Path, dict] | None:
    """Find the project a live session belongs to: link, id, then workspace."""
    found = resolve_capture_match(session_id, cwd)
    return (found[1], found[2]) if found else None


# ---------------------------------------------------------------- panel resolve / prompt match

_JS_WS_RE = re.compile(r"[\s﻿]+")
_HAN_RUN_RE = re.compile(r"[㐀-鿿]{3,}")
_LATIN_RE = re.compile(r"[a-z0-9]")


def _prompt_normalize(text: str) -> str:
    return _JS_WS_RE.sub("", str(text or "")).lower()


def _prompt_boundary_ok(text: str, start: int, end: int) -> bool:
    if start > 0:
        prev = text[start - 1]
        if _LATIN_RE.fullmatch(prev):
            return False
        if prev in "-_" and start > 1 and _LATIN_RE.fullmatch(text[start - 2]):
            return False
    if end < len(text):
        nxt = text[end]
        if _LATIN_RE.fullmatch(nxt):
            return False
        if nxt in "-_" and end + 1 < len(text) and _LATIN_RE.fullmatch(text[end + 1]):
            return False
    return True


def _find_occurrences(text: str, needle: str) -> list[int]:
    out: list[int] = []
    if not needle:
        return out
    start = 0
    while start <= len(text) - len(needle):
        at = text.find(needle, start)
        if at < 0:
            break
        out.append(at)
        start = at + 1
    return out


def _han_prefix_of(keyword: str) -> str:
    match = _HAN_RUN_RE.search(keyword)
    return match.group(0)[:3] if match else ""


def _prompt_entry_hits(keywords: list[str], text: str) -> list[dict]:
    hits: list[dict] = []
    seen: set[str] = set()
    for raw_keyword in keywords:
        keyword = _prompt_normalize(raw_keyword)
        if not keyword or keyword in seen:
            continue
        seen.add(keyword)
        has_latin = bool(_LATIN_RE.search(keyword))
        minimum = 2 if has_latin else 3
        if len(keyword) < minimum:
            continue
        short_latin = has_latin and len(keyword) <= 2
        for at in _find_occurrences(text, keyword):
            if has_latin and not _prompt_boundary_ok(
                text, at, at + len(keyword)
            ):
                continue
            hits.append(
                {
                    "tier": "fuzzy" if short_latin else "exact",
                    "keyword": keyword,
                    "matched": keyword,
                    "length": len(keyword),
                    "start": at,
                    "end": at + len(keyword),
                    "rank": 2 if short_latin else 3,
                }
            )
        prefix = _han_prefix_of(keyword)
        if prefix and prefix != keyword:
            for at in _find_occurrences(text, prefix):
                hits.append(
                    {
                        "tier": "fuzzy",
                        "keyword": keyword,
                        "matched": prefix,
                        "length": len(prefix),
                        "start": at,
                        "end": at + len(prefix),
                        "rank": 1,
                    }
                )
    return hits


def _prompt_better(a: dict, b: dict) -> bool:
    if a["rank"] != b["rank"]:
        return a["rank"] > b["rank"]
    return a["length"] > b["length"]


def _prompt_best_of(hits: list[dict]) -> dict | None:
    best = None
    for hit in hits:
        if best is None or _prompt_better(hit, best):
            best = hit
    return best


def match_prompt_projects(inputs: list[dict], prompt: str) -> dict:
    """Port of hooks/project-match.ts matchPromptProjects (same rules)."""
    text = _prompt_normalize(prompt)
    if not text:
        return {"kind": "none", "hits": []}
    all_hits: list[list[dict]] = []
    chosen: list[tuple[int, dict]] = []
    for index, item in enumerate(inputs):
        hits = _prompt_entry_hits(list(item.get("keywords") or []), text)
        all_hits.append(hits)
        best = _prompt_best_of(hits)
        if best is not None:
            chosen.append((index, best))
    if not chosen:
        return {"kind": "none", "hits": []}

    kept: list[tuple[int, dict]] = []
    for index, raw in chosen:
        contained = False
        for other, spans in enumerate(all_hits):
            if other == index:
                continue
            for span in spans:
                if span["length"] <= raw["length"]:
                    continue
                if span["start"] <= raw["start"] and span["end"] >= raw["end"]:
                    contained = True
                    break
            if contained:
                break
        if not contained:
            kept.append((index, raw))

    hits = []
    for index, raw in kept:
        hits.append(
            {
                "index": index,
                "name": str(inputs[index].get("name") or ""),
                "tier": raw["tier"],
                "keyword": raw["keyword"],
                "matched": raw["matched"],
                "length": raw["length"],
                "start": raw["start"],
                "end": raw["end"],
            }
        )
    if len(hits) == 1:
        return {"kind": "unique", "hits": hits}
    if len(hits) > 1:
        return {"kind": "ambiguous", "hits": hits}
    return {"kind": "none", "hits": []}


def _project_last_active(project_dir: Path, doc: dict) -> str:
    state = load_json(project_dir / "state.json", {})
    sessions = state.get("sessions") if isinstance(state, dict) else []
    if isinstance(sessions, list) and sessions and isinstance(sessions[0], dict):
        value = str(sessions[0].get("last_at") or "")
        if value:
            return value
    return str(doc.get("updated_at") or "")


def _iso_time_value(value: str) -> float:
    text = str(value or "").strip()
    if not text:
        return 0.0
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.astimezone()
        return dt.timestamp()
    except Exception:
        return 0.0


def collect_panel_projects(
    session_id: str = "", include_hidden: bool = False
) -> list[dict]:
    """Projects for panel-style matching (hidden projects skipped by default)."""
    entries: list[dict] = []
    projects_dir = DATA_DIR / "projects"
    if not projects_dir.is_dir():
        return entries
    for project_json in sorted(projects_dir.glob("*/project.json")):
        doc = load_json(project_json)
        if not isinstance(doc, dict):
            continue
        if not include_hidden and project_is_hidden(doc):
            continue
        project_dir = project_json.parent
        dir_name = project_dir.name
        name = str(doc.get("name") or dir_name)
        raw_names: list[str] = [name]
        for alias in doc.get("aliases") or []:
            cleaned = clean_alias(alias)
            if cleaned:
                raw_names.append(cleaned)
        raw_names.extend(project_group_names(doc))
        raw_names.append(dir_name)
        match_names: list[str] = []
        seen_names: set[str] = set()
        for item in raw_names:
            key = str(item).strip().lower()
            if key and key not in seen_names:
                seen_names.add(key)
                match_names.append(str(item))
        keywords: list[str] = []
        seen_keywords: set[str] = set()
        for item in raw_names:
            normalized = _prompt_normalize(item)
            if len(normalized) < 2 or normalized in seen_keywords:
                continue
            seen_keywords.add(normalized)
            keywords.append(normalized)
        last_active = _project_last_active(project_dir, doc)
        removed = bool(session_id) and (
            project_dir / "removed" / f"{session_id}.json"
        ).is_file()
        entries.append(
            {
                "dir": project_dir,
                "doc": doc,
                "dir_name": dir_name,
                "name": name,
                "match_names": match_names,
                "keywords": keywords,
                "last_active": last_active,
                "last_active_value": _iso_time_value(last_active),
                "removed": removed,
                "hidden": bool(project_is_hidden(doc)),
                "private": bool(doc.get("private")),
                "archived": bool(doc.get("archived")),
            }
        )
    entries.sort(key=lambda item: (-item["last_active_value"], item["name"]))
    return entries


def _panel_find_by_name(entries: list[dict], wanted: str) -> dict | None:
    key = str(wanted or "").strip().lower()
    if not key:
        return None
    exact = [
        entry
        for entry in entries
        if any(str(name).strip().lower() == key for name in entry["match_names"])
    ]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        return None
    partial = [
        entry
        for entry in entries
        if any(key in str(name).strip().lower() for name in entry["match_names"])
    ]
    return partial[0] if len(partial) == 1 else None


def _empty_match() -> dict:
    return {
        "kind": "none",
        "project": "",
        "path": "",
        "hidden": False,
        "private": False,
        "archived": False,
        "missing_name": "",
    }


def _entry_match(kind: str, entry: dict) -> dict:
    return {
        "kind": kind,
        "project": entry["name"],
        "path": entry["dir"].relative_to(DATA_DIR).as_posix(),
        "hidden": False,
        "private": bool(entry["doc"].get("private")),
        "archived": bool(entry["doc"].get("archived")),
        "missing_name": "",
    }


def resolve_project_info(
    session_id: str = "",
    cwd: str = "",
    prompt: str = "",
    mode: str = "panel",
) -> dict:
    """Read-only project resolution for the Core API.

    mode=panel mirrors the plugin panels: private/archived projects are hidden,
    removed/ markers block every automatic path, and prompt matching runs when
    link/session/cwd found nothing. mode=capture mirrors capture ownership:
    private projects still resolve, removed/ only blocks workspace matching.
    """
    session_id = str(session_id or "").strip()
    cwd = str(cwd or "")
    result = {
        "session_id": session_id,
        "cwd": cwd,
        "mode": mode,
        "match": _empty_match(),
        "prompt": {"kind": "none", "hits": []},
        "candidates": [],
        "removed_in": [],
        "links_error": "",
        "warnings": [],
    }
    links, links_error = load_links_doc()
    result["links_error"] = links_error
    if links_error:
        result["warnings"].append("links.json 解析失败，本次忽略关联记录。")

    if mode == "capture":
        found = resolve_capture_match(session_id, cwd)
        if found:
            kind, project_dir, doc = found
            result["match"] = {
                "kind": kind,
                "project": str(doc.get("name") or project_dir.name),
                "path": project_dir.relative_to(DATA_DIR).as_posix(),
                "hidden": bool(project_is_hidden(doc)),
                "private": bool(doc.get("private")),
                "archived": bool(doc.get("archived")),
                "missing_name": "",
            }
        return result

    entries = collect_panel_projects(session_id)
    result["removed_in"] = [entry["name"] for entry in entries if entry["removed"]]
    matched: dict | None = None
    matched_kind = ""

    if session_id and links:
        link = (links.get("links") or {}).get(session_id)
        if isinstance(link, dict):
            wanted = str(link.get("project") or "")
            if wanted:
                entry = _panel_find_by_name(entries, wanted)
                if entry is not None:
                    if not entry["removed"]:
                        matched = entry
                        matched_kind = "link"
                    # A stale link left behind after a removal must not
                    # re-inject the project; fall through to session/cwd.
                else:
                    result["match"] = {
                        **_empty_match(),
                        "kind": "link",
                        "missing_name": wanted,
                    }
                    matched_kind = "linked-missing"

    if matched is None and matched_kind != "linked-missing":
        if session_id:
            best = None
            for entry in entries:
                if entry["removed"]:
                    continue
                ids = [str(item) for item in entry["doc"].get("session_ids") or []]
                if session_id not in ids:
                    continue
                if (
                    best is None
                    or entry["last_active_value"] > best["last_active_value"]
                ):
                    best = entry
            if best is not None:
                matched = best
                matched_kind = "session"

        if matched is None and norm_path(cwd):
            cwd_norm = norm_path(cwd)
            best = None
            best_length = -1
            for entry in entries:
                if entry["removed"]:
                    continue
                for group in entry["doc"].get("groups") or []:
                    if not isinstance(group, dict):
                        continue
                    workspace = norm_path(group.get("workspace") or "")
                    if not workspace or is_broad_workspace(workspace):
                        continue
                    if (
                        cwd_norm != workspace
                        and not cwd_norm.startswith(workspace + "/")
                    ):
                        continue
                    if len(workspace) > best_length or (
                        len(workspace) == best_length
                        and best is not None
                        and entry["last_active_value"] > best["last_active_value"]
                    ):
                        best = entry
                        best_length = len(workspace)
            if best is not None:
                matched = best
                matched_kind = "cwd"

    if matched is not None:
        result["match"] = _entry_match(matched_kind, matched)
    if matched is None and prompt:
        # The plugin tries prompt matching when no link/session/cwd matched,
        # including a stale link whose project no longer exists.
        pool = [entry for entry in entries if not entry["removed"]]
        inputs = [{"name": entry["name"], "keywords": entry["keywords"]} for entry in pool]
        prompt_result = match_prompt_projects(inputs, prompt)
        hits = []
        for hit in prompt_result["hits"]:
            entry = pool[int(hit["index"])]
            hits.append(
                {
                    "project": entry["name"],
                    "tier": hit["tier"],
                    "keyword": hit["keyword"],
                    "matched": hit["matched"],
                    "length": hit["length"],
                    "start": hit["start"],
                    "end": hit["end"],
                }
            )
        result["prompt"] = {"kind": prompt_result["kind"], "hits": hits}
        result["candidates"] = [hit["project"] for hit in hits]
    return result


def acquire_capture_lock(wait: float = 3.0) -> tuple[Path, object] | None:
    """One capture at a time across sessions and processes; skip if busy.

    The reservation itself is an OS byte-range lock, not a bare lock file: if a
    hook is killed, Windows or POSIX releases it immediately. The file keeps
    pid/owner metadata so `/mem doctor` can explain who held it last.
    """
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    lock = DATA_DIR / CAPTURE_LOCK_NAME
    deadline = time.monotonic() + max(0.1, wait)
    while True:
        try:
            handle = lock.open("a+b")
        except OSError:
            return None
        try:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            if time.monotonic() >= deadline:
                return None
            time.sleep(0.1)
            continue

        try:
            owner = {
                "pid": os.getpid(),
                "token": uuid.uuid4().hex,
                "created_at": now_iso(),
                "owner": "memory_engine",
            }
            handle.seek(0)
            handle.truncate()
            handle.write(json.dumps(owner, ensure_ascii=False).encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        except OSError:
            pass
        return lock, handle


def release_capture_lock(lock: tuple[Path, object] | None) -> None:
    if not lock:
        return
    _path, handle = lock
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass
    finally:
        try:
            handle.close()
        except OSError:
            pass


def learn_workspace(
    groups: list[dict],
    cwd: str,
    project_name: str,
    optouts: tuple[str, ...] | list[str] = (),
) -> list[dict]:
    """Remember the narrow folder a project actually works in.

    Older data may contain only broad workspaces like D:\\demo, which the
    matcher deliberately ignores. Learning the real cwd makes the next session
    start in that folder auto-claim correctly. A workspace removed through
    setdir goes into workspace_optouts so capture does not learn it back.
    """
    workspace = normalize_file_path(cwd)
    if not workspace or is_broad_workspace(workspace):
        return groups
    wanted = norm_path(workspace)
    for optout in optouts:
        blocked = norm_path(str(optout or ""))
        if blocked and (wanted == blocked or wanted.startswith(blocked + "/")):
            return groups
    known = {
        norm_path(str(group.get("workspace") or ""))
        for group in groups
        if isinstance(group, dict)
    }
    if norm_path(workspace) in known:
        return groups
    groups.append(
        {
            "id": uuid.uuid4().hex,
            "name": project_name,
            "workspace": workspace,
            "source": "capture",
            "learned_at": now_iso(),
        }
    )
    return groups


def capture_session(
    session_id: str,
    project_name: str = "",
    cwd: str = "",
    transcript_path: str = "",
    event: str = "",
    force: bool = False,
    quiet: bool = False,
    json_mode: bool = False,
) -> int:
    """Update one project archive from a live session's transcript.

    Cheap when nothing changed: the session record keeps the transcript's size
    and mtime, so a second event in the same moment skips without parsing.
    Everything that decides ownership or freshness happens under the lock, so a
    link/move finishing at the same moment cannot make this write to the wrong
    project or with a stale marker.
    """
    def say(text: str) -> None:
        if not quiet and not json_mode:
            print(text)

    warnings: list[str] = []
    current_project = ""
    current_path = ""

    def finish(
        code: int,
        *,
        reason: str = "",
        error: str = "",
        error_code: str = "",
        status: str = "captured",
        sessions_count: int = 0,
        human_turns: int = 0,
        updated_at: str = "",
    ) -> int:
        if not json_mode:
            return code
        if code == EXIT_OK:
            emit_core(
                core_ok(
                    "capture",
                    status="captured",
                    skipped=False,
                    reason="",
                    project=current_project,
                    path=current_path,
                    session_id=session_id,
                    event=event,
                    sessions=sessions_count,
                    human_turns=human_turns,
                    updated_at=updated_at,
                    warnings=warnings,
                )
            )
        else:
            payload = core_error(
                "capture",
                error_code or reason or "capture_failed",
                error,
                skipped=(code == EXIT_SKIP),
                reason=reason,
                warnings=warnings,
                session_id=session_id,
                event=event,
                project=current_project,
                path=current_path,
            )
            if status:
                payload["status"] = status
            emit_core(payload)
        return code

    session_id = (session_id or "").strip()
    if not session_id:
        say("[跳过] 没有会话 id。")
        return finish(
            EXIT_SKIP,
            reason="no_session",
            error="没有会话 id。",
            error_code="no_session",
            status="skipped",
        )

    transcript = Path(transcript_path) if transcript_path else find_transcript(session_id)
    if transcript is None or not transcript.is_file():
        say(f"[跳过] 找不到会话 {session_id[:8]} 的 transcript。")
        return finish(
            EXIT_SKIP,
            reason="transcript_missing",
            error=f"找不到会话 {session_id[:8]} 的 transcript。",
            error_code="transcript_missing",
            status="skipped",
        )

    lock = acquire_capture_lock()
    if lock is None:
        say("[跳过] 另一个捕获正在进行，请稍后重试。")
        return finish(
            EXIT_SKIP,
            reason="lock_busy",
            error="另一个捕获正在进行，请稍后重试。",
            error_code="busy",
            status="skipped",
        )

    try:
        try:
            stat = transcript.stat()
        except OSError as exc:
            say(f"[跳过] 读取 transcript 失败：{exc}")
            return finish(
                EXIT_SKIP,
                reason="transcript_unreadable",
                error=f"读取 transcript 失败：{exc}",
                error_code="io_error",
                status="skipped",
            )

        # Resolve after taking the lock: a move that just finished must win.
        if project_name:
            project = find_project_doc(project_name)
            if not project:
                say(f"[跳过] 找不到项目「{project_name}」。")
                return finish(
                    EXIT_SKIP,
                    reason="project_not_found",
                    error=f"找不到项目「{project_name}」。",
                    error_code="project_not_found",
                    status="skipped",
                )
        else:
            project = resolve_capture_project(session_id, cwd)
            if not project:
                say(f"[跳过] 会话 {session_id[:8]} 未归属任何项目。")
                return finish(
                    EXIT_SKIP,
                    reason="unowned",
                    error=f"会话 {session_id[:8]} 未归属任何项目。",
                    error_code="unowned",
                    status="skipped",
                )
        project_dir, project_doc = project
        current_project = str(project_doc.get("name") or project_dir.name)
        current_path = project_dir.relative_to(DATA_DIR).as_posix()
        if is_archived(project_doc):
            say(
                f"[跳过] 项目「{project_doc.get('name') or project_dir.name}」"
                "已归档，未自动捕获；先 /mem archive <项目> off 再继续。"
            )
            return finish(
                EXIT_SKIP,
                reason="archived",
                error=(
                    f"项目「{project_doc.get('name') or project_dir.name}」"
                    "已归档，未自动捕获；先 /mem archive <项目> off 再继续。"
                ),
                error_code="archived",
                status="skipped",
            )
        sessions_dir = project_dir / "sessions"

        def load_session_records() -> dict[str, dict]:
            records: dict[str, dict] = {}
            if not sessions_dir.is_dir():
                return records
            for session_file in sorted(sessions_dir.glob("*.json")):
                record = load_json(session_file)
                if not isinstance(record, dict):
                    continue
                sid = str(record.get("session_id") or session_file.stem)
                if sid:
                    records[sid] = record
            return records

        def already_captured(previous: dict) -> bool:
            marker = previous.get("capture")
            if force or not isinstance(marker, dict):
                return False
            return (
                marker.get("transcript_size") == stat.st_size
                and marker.get("transcript_mtime_ns") == stat.st_mtime_ns
            )

        records = load_session_records()
        if already_captured(records.get(session_id) or {}):
            say(f"[跳过] transcript 未变化：{session_id[:8]}")
            return finish(
                EXIT_SKIP,
                reason="unchanged",
                error=f"transcript 未变化：{session_id[:8]}",
                error_code="unchanged",
                status="skipped",
            )

        previous = records.get(session_id) or {}
        record = parse_transcript(transcript)
        now = now_iso()
        name = str(project_doc.get("name") or project_dir.name)

        groups = ensure_group_ids(
            [
                group
                for group in project_doc.get("groups") or []
                if isinstance(group, dict)
            ],
            name,
        )
        groups = learn_workspace(
            groups,
            cwd or record.get("cwd") or "",
            name,
            project_doc.get("workspace_optouts") or [],
        )
        group_names = [
            str(group.get("name"))
            for group in groups
            if group.get("name")
        ]

        record["missing_transcript"] = False
        record["groups"] = group_names or list(previous.get("groups") or [])
        record["workspace"] = (
            cwd or record.get("cwd") or previous.get("workspace") or ""
        )
        record["status"] = "active"
        record["last_event"] = event or "capture"
        record["group_updated_at"] = now
        record["group_title"] = previous.get("group_title") or ""
        record["group_last_user"] = previous.get("group_last_user") or ""
        record["group_last_assistant"] = previous.get("group_last_assistant") or ""
        if not record.get("title"):
            record["title"] = previous.get("title") or session_id[:8]
        record["capture"] = {
            "event": event or "capture",
            "captured_at": now,
            "transcript_size": stat.st_size,
            "transcript_mtime_ns": stat.st_mtime_ns,
        }
        records[session_id] = record

        sessions = sorted(
            records.values(),
            key=lambda item: str(
                item.get("last_at") or item.get("group_updated_at") or ""
            ),
            reverse=True,
        )
        state = build_state(name, groups, sessions)
        carry_previous_verification(state, project_dir / "state.json")
        aliases = sorted(
            {
                clean_alias(alias)
                for alias in project_doc.get("aliases") or []
                if clean_alias(alias)
            }
        )
        state["aliases"] = sorted(
            set(aliases) | set(project_group_names(project_doc))
        )

        brief_path = project_dir / "brief.md"
        manual, manual_problem = read_manual_for_rebuild(brief_path)
        if manual_problem:
            if json_mode:
                warnings.append(manual_problem)
            else:
                say(f"[警告] {manual_problem}")
            brief = None
        else:
            brief = render_brief(name, groups, sessions, state, manual)
        changelog = render_changelog(name, sessions)
        handoff = render_handoff(name, groups, sessions, state, manual=manual)

        ordered_ids = [
            str(item.get("session_id"))
            for item in sessions
            if item.get("session_id")
        ]
        for old_id in project_doc.get("session_ids") or []:
            old_id = str(old_id)
            if old_id and old_id not in ordered_ids:
                ordered_ids.append(old_id)

        project_doc = {
            **project_doc,
            "version": VERSION,
            "name": name,
            "updated_at": now,
            "last_capture_at": now,
            "last_capture_event": event or "capture",
            "aliases": aliases,
            "groups": groups,
            "session_ids": ordered_ids,
        }
        sessions_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_json(project_dir / "project.json", project_doc)
        atomic_write_json(project_dir / "state.json", state)
        if brief is not None:
            atomic_write_text(brief_path, brief)
        atomic_write_text(project_dir / "handoff.md", handoff)
        atomic_write_text(project_dir / "changelog.md", changelog)
        atomic_write_json(
            sessions_dir / f"{session_id}.json",
            {"version": VERSION, **record},
        )
        update_index(name, state, project_dir)
        if search_db_path().is_file():
            try:
                sync_search_index()
            except Exception:
                pass
    except Exception as exc:  # a hook must never break the turn
        say(f"[失败] 更新项目档案失败：{exc}")
        if json_mode:
            emit_core(
                core_error(
                    "capture",
                    "internal",
                    f"更新项目档案失败：{exc}",
                    skipped=False,
                    reason="error",
                    warnings=warnings,
                    session_id=session_id,
                    event=event,
                    project=current_project,
                    path=current_path,
                )
            )
        return EXIT_ERROR
    finally:
        release_capture_lock(lock)

    say(
        f"[完成] {name} · 会话 {session_id[:8]} · 用户轮次 "
        f"{(record.get('counts') or {}).get('human', 0)} · "
        f"{len(sessions)} 个会话"
    )
    return finish(
        EXIT_OK,
        sessions_count=len(sessions),
        human_turns=(record.get("counts") or {}).get("human", 0),
        updated_at=state.get("updated_at", ""),
    )


def move_session(
    session_id: str,
    project_name: str,
    cwd: str = "",
    quiet: bool = False,
    no_capture: bool = False,
    record: bool = True,
    auto: bool = False,
) -> int:
    """Make `project_name` the one project that owns a session.

    Archives in other projects are moved here (or set aside under backups/ when
    this one already has a copy); their ids are dropped and both sides rebuilt.
    The link is rewritten so later captures keep filing the session here.
    """
    def say(text: str) -> None:
        if not quiet:
            print(text)

    session_id = (session_id or "").strip()
    if not session_id:
        say("[跳过] 没有会话 id。")
        return EXIT_SKIP

    lock = acquire_capture_lock()
    if lock is None:
        say("[跳过] 另一个捕获正在进行，请稍后重试。")
        return EXIT_SKIP

    source_names: list[str] = []
    target_name = ""
    previous_link = None
    try:
        target = find_project_doc(project_name)
        if not target:
            say(f"[失败] 找不到项目「{project_name}」。")
            return EXIT_ERROR
        target_dir, target_doc = target
        target_name = str(target_doc.get("name") or target_dir.name)
        if is_archived(target_doc):
            say(
                f"[失败] 项目「{target_name}」已归档；"
                f"先 /mem archive {target_name} off 再关联。"
            )
            return EXIT_ERROR

        links, link_error = load_links_doc()
        if link_error:
            say(f"[失败] {link_error}，未改动任何文件。")
            return EXIT_ERROR
        previous_link = links["links"].get(session_id)

        if auto:
            # Automatic claims only adopt a session nobody owns yet. A link or
            # archive owned by another project (including private/archived ones
            # hidden from the index) or a removed marker must not be taken over.
            if isinstance(previous_link, dict):
                linked_project = str(previous_link.get("project") or "")
                if linked_project and linked_project != target_name:
                    say(
                        f"[跳过] 会话 {session_id[:8]} 已关联「{linked_project}」，"
                        "自动认领不迁移。"
                    )
                    return EXIT_SKIP
            owners_elsewhere = [
                str(doc.get("name") or project_dir.name)
                for project_dir, doc in projects_holding_session(session_id)
                if project_dir != target_dir
            ]
            if owners_elsewhere:
                say(
                    f"[跳过] 会话 {session_id[:8]} 已有归属"
                    f"（{'、'.join(owners_elsewhere)}），自动认领不迁移。"
                )
                return EXIT_SKIP
            removed_anywhere = [
                project_dir.name
                for project_dir, _doc in iter_project_docs()
                if (project_dir / "removed" / f"{session_id}.json").is_file()
            ]
            if removed_anywhere:
                say(
                    f"[跳过] 会话 {session_id[:8]} 已被移出"
                    f"（{'、'.join(removed_anywhere)}），自动认领不迁移。"
                )
                return EXIT_SKIP

        owners = projects_holding_session(session_id)
        target_archive = target_dir / "sessions" / f"{session_id}.json"
        target_archive.parent.mkdir(parents=True, exist_ok=True)

        for project_dir, doc in owners:
            if project_dir == target_dir:
                continue
            source_names.append(str(doc.get("name") or project_dir.name))
            archive = project_dir / "sessions" / f"{session_id}.json"
            if archive.is_file():
                if target_archive.exists():
                    stash_archive(archive, project_dir.name)
                else:
                    shutil.move(str(archive), str(target_archive))
            drop_archived_link(project_dir, session_id)
            rebuild_project(project_dir, drop_ids=[session_id])

        # Any removed/ archive is a stale ownership marker once the session is
        # explicitly linked here, including one left in the target project.
        for project_dir, _ in iter_project_docs():
            removed_archive = project_dir / "removed" / f"{session_id}.json"
            if removed_archive.is_file():
                stash_archive(removed_archive, f"{project_dir.name}-removed")

        # Learn the narrow working folder before rebuilding, so the next
        # session started there matches without another explicit link.
        target_groups = ensure_group_ids(
            [
                group
                for group in target_doc.get("groups") or []
                if isinstance(group, dict)
            ],
            target_name,
        )
        target_groups = learn_workspace(
            target_groups,
            cwd,
            target_name,
            target_doc.get("workspace_optouts") or [],
        )
        if target_groups != (target_doc.get("groups") or []):
            target_doc = {**target_doc, "groups": target_groups}
            atomic_write_json(target_dir / "project.json", target_doc)

        # Ensure the target id is present; the capture below refreshes the
        # record from the transcript when one exists.
        rebuild_project(target_dir, add_ids=[session_id])

        links["links"][session_id] = {
            "project": target_name,
            "at": now_iso(),
            "cwd": cwd,
        }
        write_links_doc(links)

        previous_project = (
            str(previous_link.get("project") or "")
            if isinstance(previous_link, dict)
            else ""
        )
        changed = (
            bool(source_names)
            or not isinstance(previous_link, dict)
            or previous_project != target_name
        )
        if record and changed:
            summary = (
                f"把会话 {session_id[:8]} 从「"
                + "、".join(source_names)
                + f"」移到「{target_name}」"
                if source_names
                else f"把会话 {session_id[:8]} 关联到「{target_name}」"
            )
            record_operation(
                "move",
                summary,
                {
                    "session_id": session_id,
                    "from": source_names,
                    "to": target_name,
                    "previous_link": previous_link,
                    "cwd": cwd,
                },
            )
    except Exception as exc:
        say(f"[失败] 移动会话失败：{exc}")
        return EXIT_ERROR
    finally:
        release_capture_lock(lock)

    capture_rc = EXIT_SKIP
    transcript = find_transcript(session_id) if not no_capture else None
    if transcript and transcript.is_file():
        capture_rc = capture_session(
            session_id,
            project_name=target_name,
            cwd=cwd,
            event="move",
            force=True,
            quiet=True,
        )

    if source_names:
        say(
            f"[完成] 已把会话 {session_id[:8]} 从「"
            + "、".join(source_names)
            + f"」移到「{target_name}」。"
        )
    else:
        say(f"[完成] 已把会话 {session_id[:8]} 关联到「{target_name}」。")
    if capture_rc == EXIT_ERROR:
        say("[提示] 归属已更新，但刷新档案失败；下次捕获会自动重试。")
    elif capture_rc == EXIT_SKIP and not no_capture and not transcript:
        say("[提示] 找不到 transcript，只迁移了已有档案。")
    return EXIT_OK


def remove_session(
    session_id: str,
    quiet: bool = False,
    record: bool = True,
) -> int:
    """Take a session out of every project, keeping its archive in removed/.

    The transcript is never touched. `restore` can put the archive back and
    re-parse the transcript, so nothing is lost.
    """
    def say(text: str) -> None:
        if not quiet:
            print(text)

    session_id = (session_id or "").strip()
    if not session_id:
        say("[跳过] 没有会话 id。")
        return EXIT_SKIP

    lock = acquire_capture_lock()
    if lock is None:
        say("[跳过] 另一个捕获正在进行，请稍后重试。")
        return EXIT_SKIP

    removed_from: list[str] = []
    link_removed = False
    previous_link = None
    try:
        links, link_error = load_links_doc()
        if link_error:
            say(f"[失败] {link_error}，未改动任何文件。")
            return EXIT_ERROR
        previous_link = links["links"].get(session_id)

        for project_dir, doc in projects_holding_session(session_id):
            name = str(doc.get("name") or project_dir.name)
            archive = project_dir / "sessions" / f"{session_id}.json"
            if archive.is_file():
                removed_dir = project_dir / "removed"
                removed_dir.mkdir(parents=True, exist_ok=True)
                dst = removed_dir / f"{session_id}.json"
                if dst.exists():
                    stash_archive(dst, f"{project_dir.name}-removed")
                shutil.move(str(archive), str(dst))
            drop_archived_link(project_dir, session_id)
            rebuild_project(project_dir, drop_ids=[session_id])
            removed_from.append(name)

        if session_id in links["links"]:
            del links["links"][session_id]
            write_links_doc(links)
            link_removed = True
    except Exception as exc:
        say(f"[失败] 移除会话失败：{exc}")
        return EXIT_ERROR
    finally:
        release_capture_lock(lock)

    if record and (removed_from or link_removed):
        summary = (
            f"把会话 {session_id[:8]} 移出「"
            + "、".join(removed_from)
            + "」"
            if removed_from
            else f"取消会话 {session_id[:8]} 的项目关联"
        )
        record_operation(
            "remove",
            summary,
            {
                "session_id": session_id,
                "from": removed_from,
                "previous_link": previous_link,
            },
        )

    if removed_from:
        say(
            f"[完成] 已把会话 {session_id[:8]} 移出「"
            + "、".join(removed_from)
            + "」；档案保留在 removed/，transcript 未删除。"
        )
        return EXIT_OK
    if link_removed:
        say(f"[完成] 已取消会话 {session_id[:8]} 的项目关联。")
        return EXIT_OK
    say(f"[跳过] 会话 {session_id[:8]} 未归属任何项目。")
    return EXIT_SKIP


def restore_session(
    session_id: str,
    project_name: str = "",
    quiet: bool = False,
    record: bool = True,
) -> int:
    """Put a removed archive back and relink the session to its project."""
    def say(text: str) -> None:
        if not quiet:
            print(text)

    session_id = (session_id or "").strip()
    if not session_id:
        say("[跳过] 没有会话 id。")
        return EXIT_SKIP

    lock = acquire_capture_lock()
    if lock is None:
        say("[跳过] 另一个捕获正在进行，请稍后重试。")
        return EXIT_SKIP

    project_dir: Path | None = None
    project_name_resolved = ""
    link_cwd = ""
    try:
        links, link_error = load_links_doc()
        if link_error:
            say(f"[失败] {link_error}，未改动任何文件。")
            return EXIT_ERROR

        candidates = [
            (path.parent.parent, load_json(path.parent.parent / "project.json") or {}, path)
            for path in (DATA_DIR / "projects").glob(f"*/removed/{session_id}.json")
            if path.is_file()
        ]
        if project_name:
            wanted = project_name.strip().lower()
            candidates = [
                item
                for item in candidates
                if wanted
                in {
                    str(item[1].get("name") or "").lower(),
                    *[str(alias).lower() for alias in item[1].get("aliases") or []],
                }
            ]
        if not candidates:
            say(f"[跳过] 没有找到会话 {session_id[:8]} 的 removed 档案。")
            return EXIT_SKIP
        if len(candidates) > 1:
            names = "、".join(
                str(doc.get("name") or directory.name)
                for directory, doc, _ in candidates
            )
            say(
                f"[跳过] 会话 {session_id[:8]} 在多个项目里都有 removed 档案："
                f"{names}；请用 --project 指定。"
            )
            return EXIT_SKIP

        project_dir, project_doc, removed = candidates[0]
        project_name_resolved = str(project_doc.get("name") or project_dir.name)
        if is_archived(project_doc):
            say(
                f"[跳过] 项目「{project_name_resolved}」已归档；"
                f"先 /mem archive {project_name_resolved} off 再放回。"
            )
            return EXIT_SKIP
        record = load_json(removed) or {}
        link_cwd = str(record.get("workspace") or record.get("cwd") or "")

        groups = ensure_group_ids(
            [
                group
                for group in project_doc.get("groups") or []
                if isinstance(group, dict)
            ],
            project_name_resolved,
        )
        groups = learn_workspace(
            groups,
            link_cwd,
            project_name_resolved,
            project_doc.get("workspace_optouts") or [],
        )
        if groups != (project_doc.get("groups") or []):
            project_doc = {**project_doc, "groups": groups}
            atomic_write_json(project_dir / "project.json", project_doc)

        sessions_dir = project_dir / "sessions"
        sessions_dir.mkdir(parents=True, exist_ok=True)
        live = sessions_dir / f"{session_id}.json"
        if live.exists():
            stash_archive(removed, f"{project_dir.name}-restore")
        else:
            shutil.move(str(removed), str(live))
        rebuild_project(project_dir, add_ids=[session_id])

        links["links"][session_id] = {
            "project": project_name_resolved,
            "at": now_iso(),
            "cwd": link_cwd,
        }
        write_links_doc(links)
    except Exception as exc:
        say(f"[失败] 恢复会话失败：{exc}")
        return EXIT_ERROR
    finally:
        release_capture_lock(lock)

    transcript = find_transcript(session_id)
    if transcript and transcript.is_file():
        capture_session(
            session_id,
            project_name=project_name_resolved,
            cwd=link_cwd,
            event="restore",
            force=True,
            quiet=True,
        )

    if record:
        record_operation(
            "restore",
            f"把会话 {session_id[:8]} 放回「{project_name_resolved}」",
            {"session_id": session_id, "project": project_name_resolved},
        )
    say(f"[完成] 已把会话 {session_id[:8]} 放回「{project_name_resolved}」。")
    return EXIT_OK


def init_project(
    project_name: str,
    cwd: str = "",
    private: bool = False,
    record: bool = True,
) -> int:
    """Create an empty project archive so a new session can start from it."""
    project_name = (project_name or "").strip()
    if not project_name:
        print("[失败] 项目名不能为空。")
        return EXIT_ERROR

    lock = acquire_capture_lock()
    if lock is None:
        print("[跳过] 另一个捕获正在进行，请稍后重试。")
        return EXIT_SKIP

    try:
        existing = find_project_doc(project_name)
        if existing:
            print(f"[跳过] 项目「{project_name}」已存在：{existing[0]}")
            return EXIT_SKIP

        project_dir = DATA_DIR / "projects" / safe_name(project_name)
        if project_dir.exists():
            print(
                f"[失败] 目录已存在但没有可用的 project.json：{project_dir}\n"
                "为避免覆盖，请先检查或移走该目录。"
            )
            return EXIT_ERROR

        groups = learn_workspace([], cwd, project_name)
        if cwd and not groups:
            print(f"[提示] 工作目录太宽，未写入目录匹配：{cwd}")
        now = now_iso()
        sessions: list[dict] = []
        state = build_state(project_name, groups, sessions)
        state["aliases"] = []

        brief = render_brief(project_name, groups, sessions, state, DEFAULT_MANUAL)
        changelog = render_changelog(project_name, sessions)
        handoff = render_handoff(project_name, groups, sessions, state)

        project_dir.mkdir(parents=True, exist_ok=True)
        (project_dir / "sessions").mkdir(parents=True, exist_ok=True)
        project_doc = {
            "version": VERSION,
            "name": project_name,
            "created_at": now,
            "updated_at": now,
            "aliases": [],
            "groups": groups,
            "session_ids": [],
            "private": bool(private),
        }
        atomic_write_json(project_dir / "project.json", project_doc)
        atomic_write_json(project_dir / "state.json", state)
        atomic_write_text(project_dir / "brief.md", brief)
        atomic_write_text(project_dir / "handoff.md", handoff)
        atomic_write_text(project_dir / "changelog.md", changelog)
        update_index(project_name, state, project_dir)
    except Exception as exc:
        print(f"[失败] 创建项目失败：{exc}")
        return EXIT_ERROR
    finally:
        release_capture_lock(lock)

    if record:
        record_operation(
            "init",
            f"创建项目「{project_name}」",
            {"name": project_name, "created_at": now},
        )
    print(f"[完成] 已创建项目「{project_name}」：{project_dir}")
    if groups:
        print(f"  目录匹配：{groups[0].get('workspace')}")
    if private:
        print("  已标记为私密：不进入索引，也不会自动注入。")
    print(f"  下一步：/mem link {project_name} 把这个会话接进去。")
    return EXIT_OK


def refresh_handoffs() -> tuple[int, list[str]]:
    """Regenerate injection cards from each project's existing state.json."""
    refreshed, failed = 0, []
    for project_dir, doc in iter_project_docs():
        if is_archived(doc):
            continue
        state = load_json(project_dir / "state.json")
        if not isinstance(state, dict):
            failed.append(str(doc.get("name") or project_dir.name))
            continue
        name = str(doc.get("name") or project_dir.name)
        manual, _manual_problem = read_manual_for_rebuild(project_dir / "brief.md")
        text = render_handoff(
            name,
            list(doc.get("groups") or []),
            list(state.get("sessions") or []),
            state,
            manual=manual,
        )
        atomic_write_text(project_dir / "handoff.md", text)
        refreshed += 1
    return refreshed, failed


def reindex_projects() -> int:
    """Rebuild index.json and refresh handoffs; refuse on a broken project.json."""
    entries, broken = collect_index_entries()
    if broken:
        print("[失败] 以下 project.json 无法读取，拒绝用残缺数据重建索引：")
        for name in broken:
            print(f"  - {name}")
        print("请修复这些文件（或整个目录）后重试。")
        return EXIT_ERROR
    index = {
        "version": VERSION,
        "updated_at": now_iso(),
        "rebuilt_at": now_iso(),
        "projects": entries,
    }
    atomic_write_json(DATA_DIR / "index.json", index)
    refreshed, failed = refresh_handoffs()
    print(f"[完成] 已从 {len(entries)} 个项目重建 index.json，刷新 {refreshed} 份 handoff.md。")
    if failed:
        print("[提醒] 以下项目缺少可读的 state.json，未刷新接续卡片：")
        for name in failed:
            print(f"  - {name}")
    return EXIT_OK


def set_project_private(
    project_name: str,
    enabled: bool,
    quiet: bool = False,
    record: bool = True,
) -> int:
    """Private projects are neither indexed nor injected, but still capture."""
    lock = acquire_capture_lock()
    if lock is None:
        print("[跳过] 另一个捕获正在进行，请稍后重试。")
        return EXIT_SKIP
    previous = False
    resolved = project_name
    changed = False
    try:
        found = find_project_doc(project_name)
        if not found:
            print(f"[失败] 找不到项目「{project_name}」。")
            return EXIT_ERROR
        project_dir, doc = found
        resolved = str(doc.get("name") or project_dir.name)
        previous = bool(doc.get("private"))
        changed = previous != bool(enabled)
        doc["private"] = bool(enabled)
        doc["updated_at"] = now_iso()
        atomic_write_json(project_dir / "project.json", doc)
        state = load_json(project_dir / "state.json", {})
        if not isinstance(state, dict):
            state = build_state(resolved, doc.get("groups") or [], [])
        update_index(resolved, state, project_dir)
        if enabled:
            purge_search_project(resolved)
    except Exception as exc:
        print(f"[失败] 修改私密标记失败：{exc}")
        return EXIT_ERROR
    finally:
        release_capture_lock(lock)
    if record and changed:
        record_operation(
            "private",
            f"把「{resolved}」{'设为私密' if enabled else '取消私密'}",
            {"name": resolved, "previous": previous},
        )
    if not quiet:
        print(
            f"[完成] 「{resolved}」已{'设为私密（不索引、不注入）' if enabled else '取消私密'}。"
        )
    return EXIT_OK


def set_project_alias(
    project_name: str,
    alias: str = "",
    action: str = "list",
    quiet: bool = False,
    record: bool = True,
) -> int:
    """Add, remove or list explicit project aliases.

    Group names remain routable but are not stored in `aliases`; removing an
    explicit alias therefore stays removed after the next capture/rebuild.
    """
    action = (action or "list").lower()
    if action not in ("add", "remove", "list"):
        print("[失败] 别名操作只能是 add、remove 或 list。")
        return EXIT_ERROR

    if action == "list":
        found = find_project_doc(project_name)
        if not found:
            print(f"[失败] 找不到项目「{project_name}」。")
            return EXIT_ERROR
        project_dir, doc = found
        name = str(doc.get("name") or project_dir.name)
        aliases = [clean_alias(item) for item in doc.get("aliases") or [] if clean_alias(item)]
        groups = project_group_names(doc)
        print(f"「{name}」的显式别名：" + ("、".join(aliases) if aliases else "无"))
        print(f"目录匹配名（仍可精确匹配）：" + ("、".join(groups) if groups else "无"))
        return EXIT_OK

    lock = acquire_capture_lock()
    if lock is None:
        print("[跳过] 另一个捕获正在进行，请稍后重试。")
        return EXIT_SKIP

    resolved = project_name
    created_at = ""
    previous_aliases: list[str] = []
    added: list[str] = []
    removed: list[str] = []
    links_before: dict[str, dict] = {}
    links_after: dict[str, dict] = {}
    group_kept = False

    try:
        matches = find_project_matches(project_name)
        if not matches:
            print(f"[失败] 找不到项目「{project_name}」。")
            return EXIT_ERROR
        if len(matches) > 1:
            names = "、".join(
                str(doc.get("name") or directory.name)
                for directory, doc in matches
            )
            print(f"[失败]「{project_name}」同时匹配多个项目：{names}；请写完整名称。")
            return EXIT_ERROR

        project_dir, doc = matches[0]
        resolved = str(doc.get("name") or project_dir.name)
        created_at = str(doc.get("created_at") or "")
        previous_aliases = [
            clean_alias(item) for item in doc.get("aliases") or [] if clean_alias(item)
        ]
        current = list(previous_aliases)
        groups = project_group_names(doc)

        if action == "add":
            display, error = validate_alias(alias, resolved)
            if error:
                print(f"[失败] {error}")
                return EXIT_ERROR
            if any(norm_name(item) == norm_name(display) for item in current):
                print(f"[跳过] 「{resolved}」已经有别名「{display}」。")
                return EXIT_SKIP
            if any(norm_name(item) == norm_name(display) for item in groups):
                print(f"[跳过] 「{display}」已经是「{resolved}」的目录匹配名，无需再加别名。")
                return EXIT_SKIP
            owner = name_owner(display, exclude_dir=project_dir)
            if owner is not None:
                owner_name = str(owner[1].get("name") or owner[0].name)
                print(f"[失败] 「{display}」已被项目「{owner_name}」使用。")
                return EXIT_ERROR
            current.append(display)
            added = [display]
            doc = {**doc, "aliases": current, "updated_at": now_iso()}
            atomic_write_json(project_dir / "project.json", doc)
            rebuild_project(project_dir)
        else:
            wanted = clean_alias(alias)
            matched = [
                item for item in current if norm_name(item) == norm_name(wanted)
            ]
            if not matched:
                if any(norm_name(item) == norm_name(wanted) for item in groups):
                    print(
                        f"[失败]「{wanted}」是目录匹配名，不是显式别名；"
                        f"要移除目录匹配请用 /mem setdir {resolved} --remove <目录>。"
                    )
                else:
                    print(f"[失败]「{resolved}」没有别名「{wanted}」。")
                return EXIT_ERROR
            removed_alias = matched[0]
            group_kept = any(
                norm_name(item) == norm_name(removed_alias) for item in groups
            )

            links, link_error = load_links_doc()
            if link_error:
                print(f"[失败] {link_error}，未改动任何文件。")
                return EXIT_ERROR
            for sid, link in (links.get("links") or {}).items():
                if not isinstance(link, dict):
                    continue
                if norm_name(link.get("project")) != norm_name(removed_alias):
                    continue
                if not link_targets_project(link, project_dir, doc):
                    continue
                links_before[str(sid)] = dict(link)
                link["project"] = resolved
                links_after[str(sid)] = {"project": resolved}
            current = [
                item for item in current if norm_name(item) != norm_name(removed_alias)
            ]
            if links_before:
                write_links_doc(links)
            doc = {**doc, "aliases": current, "updated_at": now_iso()}
            atomic_write_json(project_dir / "project.json", doc)
            rebuild_project(project_dir)
            removed = [removed_alias]
    except Exception as exc:
        print(f"[失败] 修改别名失败：{exc}")
        return EXIT_ERROR
    finally:
        release_capture_lock(lock)

    if record and (added or removed):
        record_operation(
            "alias",
            (
                f"给「{resolved}」添加别名「{added[0]}」"
                if added
                else f"删除「{resolved}」的别名「{removed[0]}」"
            ),
            {
                "name": resolved,
                "created_at": created_at,
                "previous_aliases": previous_aliases,
                "added": added,
                "removed": removed,
                "links_before": links_before,
                "links_after": links_after,
            },
        )

    if not quiet:
        if added:
            print(f"[完成] 已给「{resolved}」添加别名「{added[0]}」。")
        elif removed:
            print(f"[完成] 已删除「{resolved}」的别名「{removed[0]}」。")
            if group_kept:
                print(
                    f"  [提示]「{removed[0]}」仍是目录匹配名，仍可用于精确匹配；"
                    "要移除目录路由请用 /mem setdir。"
                )
            if links_before:
                print(f"  已把 {len(links_before)} 条旧关联改回规范名「{resolved}」。")
    return EXIT_OK


def normalize_workspace_input(
    directory: str,
    allow_broad: bool = False,
) -> tuple[str, str, str]:
    """Return (normalized path, error, warning) for a setdir argument."""
    raw = str(directory or "").strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ("'", '"'):
        raw = raw[1:-1].strip()
    if not raw:
        return "", "目录不能为空。", ""
    expanded = os.path.expandvars(os.path.expanduser(raw))
    if not os.path.isabs(expanded):
        return "", "请写绝对路径，例如 C:\\work\\示例项目。", ""
    normalized = normalize_file_path(os.path.normpath(expanded))
    key = norm_path(normalized)
    if not allow_broad:
        if is_broad_workspace(normalized):
            return (
                "",
                "这个目录太宽（盘符根目录、用户主目录或记忆数据目录的上级），"
                "不能作为项目目录。",
                "",
            )
        data_root = norm_path(str(DATA_DIR))
        if key == data_root or key.startswith(data_root + "/"):
            return "", "不能把记忆数据目录本身设为项目目录。", ""
    if os.path.isfile(normalized):
        return "", "这是一个文件，不是目录。", ""
    warning = "" if os.path.isdir(normalized) else "目录当前不存在，已按原样保存。"
    return normalized, "", warning


def dedupe_workspaces(values) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values or []:
        text = str(value or "").strip()
        key = norm_path(text)
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(text)
    return result


def workspace_owner(workspace: str, exclude_dir: Path):
    """Another project that already matches this exact directory."""
    wanted = norm_path(workspace)
    if not wanted:
        return None
    for project_dir, doc in iter_project_docs():
        if project_dir == exclude_dir:
            continue
        for group in doc.get("groups") or []:
            if not isinstance(group, dict):
                continue
            current = norm_path(group.get("workspace") or "")
            if current and current == wanted:
                return project_dir, doc
    return None


def _resolve_single_project(project_name: str):
    matches = find_project_matches(project_name)
    if not matches:
        return None, "", f"找不到项目「{project_name}」。"
    if len(matches) > 1:
        names = "、".join(
            str(doc.get("name") or directory.name) for directory, doc in matches
        )
        return None, "", f"「{project_name}」同时匹配多个项目：{names}；请写完整名称。"
    project_dir, doc = matches[0]
    return (project_dir, doc), str(doc.get("name") or project_dir.name), ""


def _write_project_workspaces(
    project_dir: Path,
    doc: dict,
    groups: list[dict],
    optouts: list[str],
) -> None:
    doc = {**doc, "groups": groups, "updated_at": now_iso()}
    cleaned_optouts = dedupe_workspaces(optouts)
    if cleaned_optouts:
        doc["workspace_optouts"] = cleaned_optouts
    else:
        doc.pop("workspace_optouts", None)
    atomic_write_json(project_dir / "project.json", doc)
    rebuild_project(project_dir)


def set_project_dir(
    project_name: str,
    directory: str = "",
    mode: str = "add",
    quiet: bool = False,
    record: bool = True,
) -> int:
    """List or change the folders that route sessions to a project.

    Removing a folder also records it in `workspace_optouts`, otherwise the
    next capture would learn the same cwd back from the session.
    """
    mode = (mode or "add").lower()
    if mode not in ("add", "replace", "remove", "clear", "list"):
        print("[失败] 目录操作只能是 add、replace、remove、clear 或 list。")
        return EXIT_ERROR

    resolved = project_name
    created_at = ""
    previous_groups: list[dict] = []
    previous_optouts: list[str] = []
    added_group_ids: list[str] = []
    removed_groups: list[dict] = []
    added_optouts: list[str] = []
    removed_optouts: list[str] = []

    if mode == "list":
        resolved_matches = _resolve_single_project(project_name)
        if resolved_matches[0] is None:
            print(f"[失败] {resolved_matches[2]}")
            return EXIT_ERROR
        (project_dir, doc) = resolved_matches[0]
        resolved = resolved_matches[1]
        groups = [
            group
            for group in ensure_group_ids(doc.get("groups") or [], resolved)
            if group.get("workspace")
        ]
        print(f"「{resolved}」的目录匹配：")
        if not groups:
            print("  无（只按项目名、别名、目录匹配名和会话关联匹配）")
        for group in groups:
            workspace = str(group.get("workspace") or "")
            label = str(group.get("name") or resolved)
            suffix = "  [太宽，匹配时忽略]" if is_broad_workspace(workspace) else ""
            print(f"  - {workspace}（名称：{label}）{suffix}")
        optouts = dedupe_workspaces(doc.get("workspace_optouts") or [])
        print("已排除的目录（自动捕获不会重新学习）：" + ("、".join(optouts) if optouts else "无"))
        return EXIT_OK

    lock = acquire_capture_lock()
    if lock is None:
        print("[跳过] 另一个捕获正在进行，请稍后重试。")
        return EXIT_SKIP

    try:
        found = _resolve_single_project(project_name)
        if found[0] is None:
            print(f"[失败] {found[2]}")
            return EXIT_ERROR
        project_dir, doc = found[0]
        resolved = found[1]
        created_at = str(doc.get("created_at") or "")
        groups = ensure_group_ids(
            [dict(group) for group in doc.get("groups") or [] if isinstance(group, dict)],
            resolved,
        )
        previous_groups = [dict(group) for group in groups]
        optouts = dedupe_workspaces(doc.get("workspace_optouts") or [])
        previous_optouts = list(optouts)

        workspace = ""
        if mode in ("add", "replace", "remove"):
            workspace, error, warning = normalize_workspace_input(
                directory, allow_broad=(mode == "remove")
            )
            if error:
                print(f"[失败] {error}")
                return EXIT_ERROR
            if warning and not quiet:
                print(f"[提示] {warning}")
            if mode in ("add", "replace"):
                owner = workspace_owner(workspace, exclude_dir=project_dir)
                if owner is not None:
                    owner_name = str(owner[1].get("name") or owner[0].name)
                    print(f"[失败] 目录「{workspace}」已属于项目「{owner_name}」。")
                    return EXIT_ERROR

        if mode == "add":
            key = norm_path(workspace)
            if any(norm_path(group.get("workspace") or "") == key for group in groups):
                print(f"[跳过] 「{resolved}」已经匹配目录「{workspace}」。")
                return EXIT_SKIP
            group = {"id": uuid.uuid4().hex, "name": resolved, "workspace": workspace}
            groups.append(group)
            added_group_ids = [group["id"]]
            removed_optouts = [
                item
                for item in optouts
                if norm_path(item) == key
                or key.startswith(norm_path(item) + "/")
                or norm_path(item).startswith(key + "/")
            ]
            optouts = [item for item in optouts if item not in removed_optouts]
        elif mode == "replace":
            key = norm_path(workspace)
            workspace_groups = [
                group for group in groups if group.get("workspace")
            ]
            if (
                len(workspace_groups) == 1
                and norm_path(workspace_groups[0].get("workspace") or "") == key
            ):
                print(f"[跳过] 「{resolved}」已经只匹配目录「{workspace}」。")
                return EXIT_SKIP
            removed_groups = [dict(group) for group in workspace_groups]
            groups = [group for group in groups if not group.get("workspace")]
            group = {"id": uuid.uuid4().hex, "name": resolved, "workspace": workspace}
            groups.append(group)
            added_group_ids = [group["id"]]
            for old in removed_groups:
                old_key = norm_path(old.get("workspace") or "")
                if old_key and old_key != key:
                    optouts.append(str(old.get("workspace") or ""))
            removed_optouts = [
                item
                for item in optouts
                if norm_path(item) == key
                or key.startswith(norm_path(item) + "/")
                or norm_path(item).startswith(key + "/")
            ]
            optouts = [item for item in optouts if item not in removed_optouts]
        elif mode == "remove":
            key = norm_path(workspace)
            matched = [
                group for group in groups if norm_path(group.get("workspace") or "") == key
            ]
            if not matched:
                print(f"[跳过] 「{resolved}」没有匹配目录「{workspace}」。")
                return EXIT_SKIP
            removed_groups = [dict(group) for group in matched]
            groups = [
                group for group in groups if norm_path(group.get("workspace") or "") != key
            ]
            if not is_broad_workspace(workspace):
                optouts.append(workspace)
        else:  # clear
            matched = [group for group in groups if group.get("workspace")]
            if not matched:
                print(f"[跳过] 「{resolved}」没有目录匹配。")
                return EXIT_SKIP
            removed_groups = [dict(group) for group in matched]
            for group in matched:
                old = str(group.get("workspace") or "")
                if old and not is_broad_workspace(old):
                    optouts.append(old)
            groups = [group for group in groups if not group.get("workspace")]

        cleaned_optouts = dedupe_workspaces(optouts)
        added_optouts = [
            item
            for item in cleaned_optouts
            if not any(norm_path(old) == norm_path(item) for old in previous_optouts)
        ]
        removed_optouts = [
            item
            for item in previous_optouts
            if not any(norm_path(old) == norm_path(item) for old in cleaned_optouts)
        ]
        _write_project_workspaces(project_dir, doc, groups, cleaned_optouts)
    except Exception as exc:
        print(f"[失败] 修改目录失败：{exc}")
        return EXIT_ERROR
    finally:
        release_capture_lock(lock)

    summary = ""
    if mode == "add":
        summary = f"给「{resolved}」增加目录「{workspace}」"
    elif mode == "replace":
        summary = f"把「{resolved}」的目录改为「{workspace}」"
    elif mode == "remove":
        summary = f"从「{resolved}」移除目录「{workspace}」"
    else:
        summary = f"清空「{resolved}」的目录匹配"
    if record:
        record_operation(
            "setdir",
            summary,
            {
                "name": resolved,
                "created_at": created_at,
                "previous_groups": previous_groups,
                "previous_optouts": previous_optouts,
                "added_group_ids": added_group_ids,
                "removed_groups": removed_groups,
                "added_optouts": added_optouts,
                "removed_optouts": removed_optouts,
            },
        )

    if not quiet:
        print(f"[完成] {summary}。")
        if mode in ("add", "replace"):
            print(f"  以后在「{workspace}」下新建的会话会自动归到「{resolved}」。")
        if mode in ("remove", "clear"):
            print("  已把移除的目录加入排除列表，自动捕获不会重新学习。")
        print("  /mem undo 可撤回。")
    return EXIT_OK


def set_project_manual(
    project_name: str,
    action: str = "show",
    text: str = "",
    quiet: bool = False,
    record: bool = True,
    json_mode: bool = False,
    redacted: bool = False,
    sanitize_paths: bool = True,
) -> int:
    """Show or edit the hand-written MANUAL block in a project's brief.md.

    The AUTO sections are generated; only the MANUAL block is user-owned. Set
    and append require text, clear restores the built-in placeholder. Every
    write is undoable, and undo refuses to overwrite a later manual edit.
    """
    def relative_brief(project_dir: Path) -> str:
        try:
            return (project_dir / "brief.md").relative_to(DATA_DIR).as_posix()
        except ValueError:
            return f"projects/{project_dir.name}/brief.md"

    def resolve_code(message: str) -> str:
        return "ambiguous" if "同时匹配多个项目" in message else "not_found"

    def fail(
        code: int,
        error_code: str,
        message: str,
        *,
        skipped: bool = False,
        reason: str = "",
        extra: dict | None = None,
    ) -> int:
        if json_mode:
            fields = dict(extra or {})
            emit_core(
                core_error(
                    "manual",
                    error_code,
                    message,
                    skipped=skipped,
                    reason=reason,
                    warnings=[],
                    changed=False,
                    **fields,
                )
            )
        else:
            print(("[跳过] " if skipped else "[失败] ") + message)
        return code

    aliases = {
        "show": "show",
        "list": "show",
        "view": "show",
        "set": "set",
        "replace": "set",
        "append": "append",
        "add": "append",
        "clear": "clear",
        "reset": "clear",
    }
    wanted_action = (action or "show").lower()
    if wanted_action not in aliases:
        return fail(
            EXIT_ERROR,
            "invalid_args",
            "手写备注操作只能是 show、set、append 或 clear。",
        )
    action = aliases[wanted_action]

    if action == "show":
        found = _resolve_single_project(project_name)
        if found[0] is None:
            return fail(EXIT_ERROR, resolve_code(found[2]), found[2])
        project_dir, _doc = found[0]
        resolved = found[1]
        current = read_manual(project_dir / "brief.md")
        is_default = not current or current.strip() == DEFAULT_MANUAL.strip()
        shown = redact(current) if redacted else current
        if sanitize_paths and shown:
            state_raw = load_json(project_dir / "state.json")
            roots = _project_workspace_roots(
                _doc if isinstance(_doc, dict) else {},
                state_raw if isinstance(state_raw, dict) else None,
            )
            shown = sanitize_export_text(shown, roots)
        if json_mode:
            emit_core(
                core_ok(
                    "manual",
                    project=resolved,
                    action="show",
                    manual=shown,
                    is_default=is_default,
                    redacted=bool(redacted),
                    changed=False,
                    path=relative_brief(project_dir),
                    warnings=[],
                )
            )
            return EXIT_OK
        print(f"「{resolved}」的手写备注（brief.md 的 MANUAL 区）：")
        if is_default:
            print("  （暂无手写内容，档案里显示默认提示）")
        else:
            print(shown)
        print(f"  文件：{project_dir / 'brief.md'}")
        return EXIT_OK

    clean = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if action in ("set", "append") and not clean:
        return fail(
            EXIT_ERROR,
            "invalid_args",
            "手写内容不能为空；要清空请用 --clear。",
        )
    error = _manual_error(clean)
    if error:
        error_code = "too_long" if "太长" in error else "invalid_marker"
        return fail(EXIT_ERROR, error_code, error)

    lock = acquire_capture_lock()
    if lock is None:
        return fail(
            EXIT_SKIP,
            "busy",
            "另一个捕获正在进行，请稍后重试。",
            skipped=True,
            reason="lock_busy",
            extra={"project": project_name, "action": action},
        )

    resolved = project_name
    resolved_dir: Path | None = None
    created_at = ""
    previous_manual = ""
    new_manual = ""
    try:
        found = _resolve_single_project(project_name)
        if found[0] is None:
            return fail(EXIT_ERROR, resolve_code(found[2]), found[2])
        project_dir, doc = found[0]
        resolved_dir = project_dir
        resolved = found[1]
        created_at = str(doc.get("created_at") or "")
        brief_path = project_dir / "brief.md"
        previous_manual = read_manual(brief_path)

        if action == "set":
            target = clean
        elif action == "append":
            base = (
                ""
                if not previous_manual
                or previous_manual.strip() == DEFAULT_MANUAL.strip()
                else previous_manual
            )
            target = f"{base}\n\n{clean}".strip() if base else clean
        else:
            target = ""
        error = _manual_error(target)
        if error:
            error_code = "too_long" if "太长" in error else "invalid_marker"
            return fail(EXIT_ERROR, error_code, error)
        if target.strip() == previous_manual.strip():
            return fail(
                EXIT_SKIP,
                "unchanged",
                f"「{resolved}」的手写备注没有变化。",
                skipped=True,
                reason="unchanged",
                extra={
                    "project": resolved,
                    "action": action,
                    "path": relative_brief(project_dir),
                },
            )

        write_manual(brief_path, target)
        rebuild_project(project_dir, quiet=json_mode)
        new_manual = read_manual(brief_path)
    except Exception as exc:
        if json_mode:
            emit_core(
                core_error(
                    "manual",
                    "io_error",
                    f"修改手写备注失败：{exc}",
                    warnings=[],
                    changed=False,
                    project=resolved,
                    action=action,
                )
            )
            return EXIT_ERROR
        print(f"[失败] 修改手写备注失败：{exc}")
        return EXIT_ERROR
    finally:
        release_capture_lock(lock)

    summary = f"修改「{resolved}」的手写备注"
    if record:
        record_operation(
            "manual",
            summary,
            {
                "name": resolved,
                "created_at": created_at,
                "previous_manual": previous_manual,
                "new_manual": new_manual,
            },
        )
    if json_mode:
        shown_manual = redact(new_manual) if redacted else new_manual
        if sanitize_paths and shown_manual and resolved_dir is not None:
            state_raw = load_json(resolved_dir / "state.json")
            doc_raw = load_json(resolved_dir / "project.json")
            roots = _project_workspace_roots(
                doc_raw if isinstance(doc_raw, dict) else {},
                state_raw if isinstance(state_raw, dict) else None,
            )
            shown_manual = sanitize_export_text(shown_manual, roots)
        emit_core(
            core_ok(
                "manual",
                project=resolved,
                action=action,
                manual=shown_manual,
                is_default=(
                    not new_manual
                    or new_manual.strip() == DEFAULT_MANUAL.strip()
                ),
                redacted=bool(redacted),
                changed=True,
                path=(
                    relative_brief(resolved_dir)
                    if resolved_dir is not None
                    else ""
                ),
                warnings=[],
            )
        )
        return EXIT_OK
    if not quiet:
        print(f"[完成] {summary}。")
        print("  内容写在 brief.md 的 MANUAL 区，重新生成档案时保留。")
        print("  /mem undo 可撤回。")
    return EXIT_OK


def _same_directory(first: Path, second: Path) -> bool:
    try:
        return os.path.samefile(str(first), str(second))
    except OSError:
        return os.path.normcase(os.path.realpath(str(first))) == os.path.normcase(
            os.path.realpath(str(second))
        )


def name_owner_excluding(text: str, excluded_dirs: set[Path]):
    wanted = norm_name(text)
    if not wanted:
        return None
    for project_dir, doc in iter_project_docs():
        if project_dir in excluded_dirs:
            continue
        if wanted in project_name_claims(project_dir, doc):
            return project_dir, doc
    return None


def workspace_owner_excluding(workspace: str, excluded_dirs: set[Path]):
    wanted = norm_path(workspace)
    if not wanted:
        return None
    for project_dir, doc in iter_project_docs():
        if project_dir in excluded_dirs:
            continue
        for group in doc.get("groups") or []:
            if not isinstance(group, dict):
                continue
            if norm_path(group.get("workspace") or "") == wanted:
                return project_dir, doc
    return None


def merge_backup_destination(source_name: str) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    base = DATA_DIR / "backups" / "merged" / f"{stamp}-{safe_name(source_name)}"
    candidate = base
    counter = 2
    while candidate.exists():
        candidate = base.with_name(f"{base.name}-{counter}")
        counter += 1
    candidate.parent.mkdir(parents=True, exist_ok=True)
    return candidate


def _data_relative(value: str) -> Path | None:
    """Resolve a payload path that must stay inside the memory data folder."""
    text = str(value or "").strip()
    if not text:
        return None
    path = Path(text)
    if path.is_absolute():
        return None
    root = DATA_DIR.resolve()
    resolved = (DATA_DIR / path).resolve()
    if resolved == root or root not in resolved.parents:
        return None
    return resolved


def merge_projects(
    source_name: str,
    target_name: str,
    yes: bool = False,
    include_archived: bool = False,
    allow_private: bool = False,
    quiet: bool = False,
    record: bool = True,
) -> int:
    """Merge one project into another, archiving the source under backups/.

    Without `yes` this only previews and returns EXIT_SKIP, like forget. The
    whole operation holds the capture lock once and never calls another
    lock-taking command. Sessions already owned by the target win; sessions
    held by a third project are excluded. The source folder itself is moved to
    backups/merged/ as the commit point, which also makes undo possible.
    """
    def say(text: str) -> None:
        if not quiet:
            print(text)

    lock = acquire_capture_lock()
    if lock is None:
        say("[跳过] 另一个捕获正在进行，请稍后重试。")
        return EXIT_SKIP

    payload: dict | None = None
    summary = ""
    try:
        source_found = _resolve_single_project(source_name)
        target_found = _resolve_single_project(target_name)
        if source_found[0] is None:
            say(f"[失败] {source_found[2]}")
            return EXIT_ERROR
        if target_found[0] is None:
            say(f"[失败] {target_found[2]}")
            return EXIT_ERROR
        source_dir, source_doc = source_found[0]
        target_dir, target_doc = target_found[0]
        source_resolved = source_found[1]
        target_resolved = target_found[1]

        if _same_directory(source_dir, target_dir):
            say("[失败] 源项目和目标项目是同一个项目，不能合并。")
            return EXIT_ERROR
        if is_archived(target_doc):
            say(
                f"[失败] 目标项目「{target_resolved}」已归档；"
                f"先 /mem archive {target_resolved} off 再合并。"
            )
            return EXIT_ERROR
        if is_archived(source_doc) and not include_archived:
            say(
                f"[失败] 源项目「{source_resolved}」已归档；"
                "确认要合并请加 --include-archived。"
            )
            return EXIT_ERROR
        if (
            bool(source_doc.get("private"))
            and not bool(target_doc.get("private"))
            and not allow_private
        ):
            say(
                f"[失败] 源项目「{source_resolved}」是私密的，目标是公开项目；"
                "确认要合并请加 --allow-private。"
            )
            return EXIT_ERROR

        links, link_error = load_links_doc()
        if link_error:
            say(f"[失败] {link_error}，未改动任何文件。")
            return EXIT_ERROR

        now = now_iso()
        source_removed_ids = {
            path.stem
            for path in (source_dir / "removed").glob("*.json")
            if path.is_file()
        }
        source_ids = {
            str(item) for item in source_doc.get("session_ids") or [] if str(item)
        }
        source_ids.update(
            path.stem
            for path in (source_dir / "sessions").glob("*.json")
            if path.is_file()
        )
        archived_links = (
            source_doc.get("archived_links")
            if isinstance(source_doc.get("archived_links"), dict)
            else {}
        )
        source_ids.update(str(item) for item in archived_links)
        source_ids -= source_removed_ids

        target_ids = {
            str(item) for item in target_doc.get("session_ids") or [] if str(item)
        }
        target_ids.update(
            path.stem
            for path in (target_dir / "sessions").glob("*.json")
            if path.is_file()
        )
        target_previous_ids = [
            str(item) for item in target_doc.get("session_ids") or [] if str(item)
        ]

        copy_new: list[str] = []
        copy_fill: list[str] = []
        duplicate: list[str] = []
        doc_only: list[str] = []
        foreign: list[str] = []
        for sid in sorted(source_ids):
            source_archive = source_dir / "sessions" / f"{sid}.json"
            target_archive = target_dir / "sessions" / f"{sid}.json"
            if sid in target_ids:
                duplicate.append(sid)
                if source_archive.is_file() and not target_archive.is_file():
                    copy_fill.append(sid)
                continue
            owners = [
                project_dir
                for project_dir, _doc in projects_holding_session(sid)
                if project_dir != source_dir and project_dir != target_dir
            ]
            linked = links["links"].get(sid)
            if isinstance(linked, dict) and linked.get("project"):
                linked_owner = find_project_doc(str(linked.get("project")))
                if (
                    linked_owner is not None
                    and linked_owner[0] != source_dir
                    and linked_owner[0] != target_dir
                ):
                    owners.append(linked_owner[0])
            if owners:
                foreign.append(sid)
            elif source_archive.is_file():
                copy_new.append(sid)
            else:
                doc_only.append(sid)

        merged_ids = list(
            dict.fromkeys(copy_new + copy_fill + duplicate + doc_only)
        )
        copied_file_ids = list(dict.fromkeys(copy_new + copy_fill))
        target_added_ids = [
            sid
            for sid in dict.fromkeys(copy_new + doc_only)
            if sid not in target_previous_ids
        ]

        target_aliases = [
            clean_alias(item)
            for item in target_doc.get("aliases") or []
            if clean_alias(item)
        ]
        target_alias_keys = {norm_name(item) for item in target_aliases}
        added_aliases: list[str] = []
        skipped_aliases: list[str] = []
        excluded_dirs = {source_dir, target_dir}
        for candidate in [source_resolved] + [
            clean_alias(item)
            for item in source_doc.get("aliases") or []
            if clean_alias(item)
        ]:
            alias, error = validate_alias(candidate, target_resolved)
            if error:
                skipped_aliases.append(f"{candidate}（{error}）")
                continue
            key = norm_name(alias)
            if key in target_alias_keys or key in {
                norm_name(label) for label in project_group_names(target_doc)
            }:
                continue
            owner = name_owner_excluding(alias, excluded_dirs)
            if owner is not None:
                owner_name = str(owner[1].get("name") or owner[0].name)
                skipped_aliases.append(f"{alias}（已被「{owner_name}」使用）")
                continue
            target_aliases.append(alias)
            target_alias_keys.add(key)
            added_aliases.append(alias)

        target_groups = ensure_group_ids(
            [
                dict(group)
                for group in target_doc.get("groups") or []
                if isinstance(group, dict)
            ],
            target_resolved,
        )
        source_groups = ensure_group_ids(
            [
                dict(group)
                for group in source_doc.get("groups") or []
                if isinstance(group, dict)
            ],
            source_resolved,
        )
        group_keys = {
            (
                str(group.get("name") or target_resolved),
                norm_path(group.get("workspace") or ""),
            )
            for group in target_groups
        }
        group_ids = {str(group.get("id") or "") for group in target_groups}
        added_group_ids: list[str] = []
        skipped_groups: list[str] = []
        for group in source_groups:
            key = (
                str(group.get("name") or source_resolved),
                norm_path(group.get("workspace") or ""),
            )
            if key in group_keys:
                continue
            workspace = str(group.get("workspace") or "")
            if workspace and workspace_owner_excluding(workspace, excluded_dirs):
                skipped_groups.append(workspace)
                continue
            restored = dict(group)
            label = str(restored.get("name") or source_resolved)
            if name_owner_excluding(label, excluded_dirs) is not None:
                restored["name"] = target_resolved
            if not restored.get("id") or str(restored["id"]) in group_ids:
                restored["id"] = uuid.uuid4().hex
            target_groups.append(restored)
            group_keys.add(key)
            group_ids.add(str(restored["id"]))
            added_group_ids.append(str(restored["id"]))

        target_optouts = dedupe_workspaces(
            target_doc.get("workspace_optouts") or []
        )
        previous_optouts = list(target_optouts)
        merged_optouts = dedupe_workspaces(
            target_optouts + list(source_doc.get("workspace_optouts") or [])
        )
        added_optouts = [
            item
            for item in merged_optouts
            if not any(norm_path(old) == norm_path(item) for old in previous_optouts)
        ]
        removed_optouts = [
            item
            for item in previous_optouts
            if not any(norm_path(old) == norm_path(item) for old in merged_optouts)
        ]

        new_target_ids = list(target_previous_ids)
        seen_target_ids = set(target_previous_ids)
        for sid in merged_ids:
            if sid not in seen_target_ids:
                new_target_ids.append(sid)
                seen_target_ids.add(sid)

        links_before: dict[str, dict] = {}
        links_added: list[str] = []
        links_skipped: list[str] = []
        for sid in merged_ids:
            old = links["links"].get(sid)
            if old is None:
                link = {"project": target_resolved, "at": now}
                parked = archived_links.get(sid)
                if isinstance(parked, dict) and parked.get("cwd"):
                    link["cwd"] = str(parked.get("cwd"))
                links["links"][sid] = link
                links_added.append(sid)
            elif link_targets_project(old, source_dir, source_doc):
                links_before[sid] = dict(old)
                rewritten = dict(old)
                rewritten["project"] = target_resolved
                rewritten["at"] = now
                links["links"][sid] = rewritten
            elif link_targets_project(old, target_dir, target_doc):
                continue
            else:
                links_skipped.append(sid)

        if not yes:
            say(f"[预览] 合并「{source_resolved}」→「{target_resolved}」（未写入任何文件）")
            say(f"  源目录：{source_dir}")
            say(f"  目标目录：{target_dir}")
            say(
                f"  会话：复制 {len(copy_new)} 个"
                f" ｜ 补回档案 {len(copy_fill)} 个"
                f" ｜ 目标已有 {len(duplicate)} 个"
                f" ｜ 仅档案条目 {len(doc_only)} 个"
                f" ｜ 其他项目占用 {len(foreign)} 个（排除）"
            )
            if source_removed_ids:
                say(f"  源项目 removed/ 里的 {len(source_removed_ids)} 条记录随源目录归档。")
            if added_aliases:
                say("  新别名：" + "、".join(added_aliases))
            if skipped_aliases:
                say("  跳过别名：" + "、".join(skipped_aliases))
            if added_group_ids:
                say(f"  并入目录匹配 {len(added_group_ids)} 个")
            if skipped_groups:
                say("  跳过目录（已被其他项目使用）：" + "、".join(skipped_groups))
            if links_skipped:
                say(f"  {len(links_skipped)} 条会话关联仍指向其他项目，未改动。")
            say("  源项目会整体移到 backups/merged/，可 /mem undo 恢复。")
            say("  源项目 brief.md 的手写备注只随源目录保存在备份，不会并入目标。")
            say("  确认执行请加 --yes。")
            return EXIT_SKIP

        target_sessions = target_dir / "sessions"
        target_sessions.mkdir(parents=True, exist_ok=True)
        for sid in copied_file_ids:
            source_archive = source_dir / "sessions" / f"{sid}.json"
            target_archive = target_sessions / f"{sid}.json"
            if source_archive.is_file() and not target_archive.exists():
                shutil.copy2(str(source_archive), str(target_archive))

        stashed_removed: list[dict] = []
        for sid in merged_ids:
            marker = target_dir / "removed" / f"{sid}.json"
            if not marker.is_file():
                continue
            stashed = stash_archive(marker, f"{target_dir.name}-removed")
            if stashed is not None:
                stashed_removed.append(
                    {
                        "path": marker.relative_to(DATA_DIR).as_posix(),
                        "backup": stashed.relative_to(DATA_DIR).as_posix(),
                    }
                )

        new_target_doc = {
            **target_doc,
            "aliases": target_aliases,
            "groups": target_groups,
            "session_ids": new_target_ids,
            "updated_at": now,
        }
        if merged_optouts:
            new_target_doc["workspace_optouts"] = merged_optouts
        else:
            new_target_doc.pop("workspace_optouts", None)
        atomic_write_json(target_dir / "project.json", new_target_doc)
        _name, _sessions, target_state = rebuild_project(
            target_dir, add_ids=target_added_ids
        )

        if links_before or links_added:
            write_links_doc(links)

        backup_dir = merge_backup_destination(source_resolved)
        shutil.move(str(source_dir), str(backup_dir))

        payload = {
            "source": source_resolved,
            "target": target_resolved,
            "source_path": source_dir.relative_to(DATA_DIR).as_posix(),
            "source_backup": backup_dir.relative_to(DATA_DIR).as_posix(),
            "target_created_at": str(target_doc.get("created_at") or ""),
            "target_previous_session_ids": target_previous_ids,
            "target_added_ids": target_added_ids,
            "copied_file_ids": copied_file_ids,
            "previous_aliases": [
                clean_alias(item)
                for item in target_doc.get("aliases") or []
                if clean_alias(item)
            ],
            "added_aliases": added_aliases,
            "added_group_ids": added_group_ids,
            "previous_optouts": previous_optouts,
            "added_optouts": added_optouts,
            "removed_optouts": removed_optouts,
            "links_before": links_before,
            "links_added": links_added,
            "links_skipped": links_skipped,
            "foreign_sessions": foreign,
            "stashed_removed": stashed_removed,
            "skipped_aliases": skipped_aliases,
            "skipped_groups": skipped_groups,
        }
        summary = (
            f"把「{source_resolved}」合并到「{target_resolved}」"
            f"（会话 {len(copy_new) + len(copy_fill) + len(doc_only)} 个）"
        )
        try:
            update_index(target_resolved, target_state, target_dir)
        except Exception as exc:
            say(f"[提示] 合并已完成，但刷新索引失败：{exc}")
    except Exception as exc:
        say(f"[失败] 合并项目失败：{exc}")
        return EXIT_ERROR
    finally:
        release_capture_lock(lock)

    if record and payload is not None:
        record_operation("merge", summary, payload)
    if not quiet:
        print(f"[完成] {summary}。")
        if payload:
            print(
                f"  复制 {len(copy_new)} 个 ｜ 补回 {len(copy_fill)} 个"
                f" ｜ 目标已有 {len(duplicate)} 个"
                f" ｜ 仅档案条目 {len(doc_only)} 个"
                f" ｜ 其他项目占用 {len(foreign)} 个"
            )
            print(f"  源项目已归档到：{DATA_DIR / payload['source_backup']}")
            print("  源项目的手写备注仅随备份保存，未并入目标。")
            if payload["added_aliases"]:
                print("  新别名：" + "、".join(payload["added_aliases"]))
            if skipped_aliases:
                print("  跳过别名：" + "、".join(skipped_aliases))
            if skipped_groups:
                print("  跳过目录：" + "、".join(skipped_groups))
        print("  /mem undo 可撤回。")
    return EXIT_OK


def forget_project(
    project_name: str,
    yes: bool = False,
    record: bool = True,
) -> int:
    """Remove a project archive without touching the original transcripts.

    The archive is moved under backups/deleted/ so `undo` can bring it back.
    Requires `--yes`: without it this only prints what would happen and
    returns the skip code, so the plugin can ask the person first.
    """
    found = find_project_doc(project_name)
    if not found:
        print(f"[失败] 找不到项目「{project_name}」。")
        return EXIT_ERROR
    project_dir, doc = found
    name = str(doc.get("name") or project_dir.name)
    sessions = load_project_sessions(project_dir)
    removed = len(list((project_dir / "removed").glob("*.json"))) if (project_dir / "removed").is_dir() else 0
    tag = "[执行]" if yes else "[预览]"
    verb = "正在移入备份" if yes else "将移入备份"
    print(f"{tag} {verb}：项目「{name}」的档案目录 {project_dir}")
    print(
        f"  会话 {len(sessions)} 个 ｜ removed 档案 {removed} 个 ｜ "
        "原始 transcript 不受影响。"
    )
    if not yes:
        print("  未改动任何文件；确认后加 --yes 再执行（会先移入 backups/deleted/）。")
        return EXIT_SKIP

    lock = acquire_capture_lock()
    if lock is None:
        print("[跳过] 另一个捕获正在进行，请稍后重试。")
        return EXIT_SKIP
    backup: Path | None = None
    links_captured: dict = {}
    try:
        found = find_project_doc(name)
        if not found:
            print(f"[跳过] 项目「{name}」已经被删除。")
            return EXIT_SKIP
        project_dir, _doc = found
        backup = _deleted_backup_dir(name)
        shutil.move(str(project_dir), str(backup))
        links, link_error = load_links_doc()
        if not link_error:
            links_captured = {
                sid: link
                for sid, link in (links.get("links") or {}).items()
                if link_targets_project(link, project_dir, _doc)
            }
            links["links"] = {
                sid: link
                for sid, link in (links.get("links") or {}).items()
                if sid not in links_captured
            }
            write_links_doc(links)
        atomic_write_json(
            backup.parent / f"{backup.name}.json",
            {
                "name": name,
                "deleted_at": now_iso(),
                "backup": str(backup),
                "links": links_captured,
            },
        )
        reindex_projects()
        purge_search_project(name)
    except Exception as exc:
        print(f"[失败] 删除项目失败：{exc}")
        return EXIT_ERROR
    finally:
        release_capture_lock(lock)

    if record and backup is not None:
        record_operation(
            "forget",
            f"删除项目「{name}」（已备份）",
            {
                "name": name,
                "backup": str(backup),
                "links": links_captured,
            },
        )
    print(f"[完成] 已把项目「{name}」移入备份：{backup}")
    print("  原始 transcript 未动；/mem undo 可以放回。")
    return EXIT_OK


def rename_project(
    old_name: str,
    new_name: str,
    quiet: bool = False,
    record: bool = True,
) -> int:
    """Rename a project, move its folder and keep the old name as an alias.

    The old name is resolved through aliases first, so `rename 记忆 新名字`
    works when `记忆` is only an alias. Every check runs under the capture lock;
    links are rewritten by the canonical old display name, not the query text.
    """
    cleaned, error = validate_project_name(new_name)
    if error:
        print(f"[失败] {error}")
        return EXIT_ERROR
    new_name = cleaned
    query = (old_name or "").strip()
    if not query:
        print("[失败] 旧项目名不能为空。")
        return EXIT_ERROR

    lock = acquire_capture_lock()
    if lock is None:
        print("[跳过] 另一个捕获正在进行，请稍后重试。")
        return EXIT_SKIP

    old_display = ""
    previous_aliases: list[str] = []
    old_path = new_path = ""
    kept_alias = False
    changed_links: list[str] = []
    created_at = ""
    session_count = 0
    link_warning = ""
    rebuild_warning = ""

    try:
        matches = find_project_matches(query)
        if not matches:
            print(f"[失败] 找不到项目「{query}」。")
            return EXIT_ERROR
        if len(matches) > 1:
            names = "、".join(
                str(doc.get("name") or directory.name)
                for directory, doc in matches
            )
            print(f"[失败] 「{query}」同时匹配多个项目：{names}；请用完整名称。")
            return EXIT_ERROR

        project_dir, doc = matches[0]
        old_display = str(doc.get("name") or project_dir.name)
        previous_aliases = [
            str(alias) for alias in doc.get("aliases") or [] if alias
        ]
        created_at = str(doc.get("created_at") or "")
        if old_display == new_name:
            print(f"[跳过] 项目已经叫「{new_name}」。")
            return EXIT_SKIP

        for other_dir, other_doc in find_project_matches(new_name):
            if other_dir != project_dir:
                other_name = str(other_doc.get("name") or other_dir.name)
                print(f"[失败] 名称「{new_name}」已被项目「{other_name}」占用。")
                return EXIT_ERROR

        old_dir = project_dir
        new_dir = DATA_DIR / "projects" / safe_name(new_name)
        exact_same = str(old_dir) == str(new_dir)
        case_only = os.path.normcase(str(old_dir)) == os.path.normcase(str(new_dir))
        if not exact_same and not case_only and os.path.lexists(str(new_dir)):
            print(f"[失败] 项目目录已存在，未改动：{new_dir}")
            return EXIT_ERROR

        aliases = [
            alias
            for alias in previous_aliases
            if norm_name(alias) != norm_name(new_name)
        ]
        alias_owner = any(
            other_dir != project_dir
            and norm_name(old_display)
            in {
                norm_name(other_doc.get("name")),
                *(norm_name(alias) for alias in other_doc.get("aliases") or []),
            }
            for other_dir, other_doc in iter_project_docs()
        )
        if norm_name(old_display) != norm_name(new_name) and not alias_owner:
            if all(norm_name(alias) != norm_name(old_display) for alias in aliases):
                aliases.append(old_display)
                kept_alias = True

        old_names = {
            norm_name(old_display),
            *(norm_name(alias) for alias in previous_aliases),
        }
        old_names.discard("")
        old_path = old_dir.relative_to(DATA_DIR).as_posix()
        new_path = new_dir.relative_to(DATA_DIR).as_posix()
        session_count = len(load_project_sessions(old_dir))

        if not exact_same:
            try:
                move_project_dir(old_dir, new_dir)
            except Exception as exc:
                print(f"[失败] 移动项目目录失败：{exc}")
                return EXIT_ERROR

        doc = {
            **doc,
            "version": VERSION,
            "name": new_name,
            "aliases": aliases,
            "updated_at": now_iso(),
        }
        archived_links = doc.get("archived_links")
        if isinstance(archived_links, dict):
            for link in archived_links.values():
                if isinstance(link, dict) and norm_name(link.get("project")) in old_names:
                    link["project"] = new_name
        atomic_write_json(new_dir / "project.json", doc)

        links, link_error = load_links_doc()
        if link_error:
            link_warning = link_error
        else:
            for sid, link in (links.get("links") or {}).items():
                if isinstance(link, dict) and norm_name(link.get("project")) in old_names:
                    link["project"] = new_name
                    changed_links.append(str(sid))
            if changed_links:
                try:
                    write_links_doc(links)
                except Exception as exc:
                    link_warning = f"links.json 未更新：{exc}"

        try:
            rebuild_project(new_dir)
        except Exception as exc:
            rebuild_warning = str(exc)
        purge_search_project(old_display)
    finally:
        release_capture_lock(lock)

    summary = (
        f"把「{old_display}」改名为「{new_name}」"
        + ("（旧名保留为别名）" if kept_alias else "")
    )
    if record:
        record_operation(
            "rename",
            summary,
            {
                "old": old_display,
                "new": new_name,
                "old_path": old_path,
                "new_path": new_path,
                "previous_aliases": previous_aliases,
                "created_at": created_at,
                "links": changed_links,
            },
        )

    if quiet:
        return EXIT_OK
    print(f"[完成] {summary}：{DATA_DIR / new_path}")
    print(f"  会话 {session_count} 个 ｜ 链接更新 {len(changed_links)} 条")
    if kept_alias:
        print(f"  旧名「{old_display}」仍可用（已保留为别名）。")
    elif norm_name(old_display) != norm_name(new_name):
        print(f"  [提示] 旧名「{old_display}」已被其他项目使用，未保留为别名。")
    if link_warning:
        print(f"  [提醒] {link_warning}")
    if rebuild_warning:
        print(f"  [提醒] 档案已改名，但重建索引/档案失败：{rebuild_warning}")
        print("         可运行 /mem refresh 或 /mem doctor 检查。")
    print("  /mem undo 可撤回。")
    return EXIT_OK


def set_project_archived(
    project_name: str,
    enabled: bool,
    quiet: bool = False,
    record: bool = True,
    expected_created_at: str = "",
) -> int:
    """Archive a project without deleting anything.

    Archived projects stay under projects/, but leave index.json, prompt
    injection and automatic capture. Their links are parked in project.json as
    `archived_links` and restored when the archive is turned off.
    """
    lock = acquire_capture_lock()
    if lock is None:
        print("[跳过] 另一个捕获正在进行，请稍后重试。")
        return EXIT_SKIP

    enabled = bool(enabled)
    resolved = project_name
    previous = False
    changed = False
    created_at = ""
    skipped_links = 0
    restored_links = 0

    try:
        found = find_project_doc(project_name)
        if not found:
            print(f"[失败] 找不到项目「{project_name}」。")
            return EXIT_ERROR
        project_dir, doc = found
        resolved = str(doc.get("name") or project_dir.name)
        previous = bool(doc.get("archived"))
        created_at = str(doc.get("created_at") or "")
        if expected_created_at and created_at != expected_created_at:
            print("[失败] 项目已被重新创建，未改动。")
            return EXIT_ERROR
        changed = previous != enabled
        if not changed:
            if not quiet:
                state_label = "已经归档" if enabled else "没有归档"
                print(f"[跳过] 项目「{resolved}」{state_label}。")
            return EXIT_SKIP

        links, link_error = load_links_doc()
        if link_error:
            print(f"[失败] {link_error}，未改动任何文件。")
            return EXIT_ERROR

        if enabled:
            captured = {
                str(sid): link
                for sid, link in (links.get("links") or {}).items()
                if link_targets_project(link, project_dir, doc)
            }
            doc = {
                **doc,
                "archived": True,
                "archived_at": now_iso(),
                "archived_links": captured,
                "updated_at": now_iso(),
            }
            # Write the snapshot before removing links: a crash in between
            # leaves the links recoverable, never lost.
            atomic_write_json(project_dir / "project.json", doc)
            if captured:
                links["links"] = {
                    sid: link
                    for sid, link in (links.get("links") or {}).items()
                    if sid not in captured
                }
                try:
                    write_links_doc(links)
                except Exception:
                    doc.pop("archived", None)
                    doc.pop("archived_at", None)
                    doc.pop("archived_links", None)
                    atomic_write_json(project_dir / "project.json", doc)
                    raise
            state = load_json(project_dir / "state.json", {})
            try:
                update_index(resolved, state if isinstance(state, dict) else {}, project_dir)
            except Exception as exc:
                if not quiet:
                    print(f"[提醒] 已归档，但刷新索引失败：{exc}")
            purge_search_project(resolved)
        else:
            captured = (
                doc.get("archived_links")
                if isinstance(doc.get("archived_links"), dict)
                else {}
            )
            session_ids = {str(item) for item in doc.get("session_ids") or []}
            for raw_sid, link in captured.items():
                sid = str(raw_sid)
                if not isinstance(link, dict):
                    continue
                if sid in links["links"]:
                    continue
                if session_ids and sid not in session_ids:
                    skipped_links += 1
                    continue
                if (project_dir / "removed" / f"{sid}.json").is_file():
                    skipped_links += 1
                    continue
                links["links"][sid] = link
                restored_links += 1
            if restored_links:
                write_links_doc(links)
            doc = {
                key: value
                for key, value in doc.items()
                if key not in ("archived", "archived_at", "archived_links")
            }
            doc["updated_at"] = now_iso()
            atomic_write_json(project_dir / "project.json", doc)
            try:
                rebuild_project(project_dir)
            except Exception as exc:
                if not quiet:
                    print(f"[提醒] 已取消归档，但重建档案失败：{exc}")

        if record:
            record_operation(
                "archive",
                f"把「{resolved}」{'归档' if enabled else '取消归档'}",
                {
                    "name": resolved,
                    "previous": previous,
                    "created_at": created_at,
                },
            )
    except Exception as exc:
        print(f"[失败] {'归档' if enabled else '取消归档'}失败：{exc}")
        return EXIT_ERROR
    finally:
        release_capture_lock(lock)

    if not quiet:
        if enabled:
            print(f"[完成] 「{resolved}」已归档：不索引、不注入、不自动捕获。")
            print(f"  档案仍在：{project_dir}")
            print(f"  恢复：/mem archive {resolved} off")
        else:
            print(f"[完成] 「{resolved}」已取消归档，重新进入索引和自动接续。")
            if restored_links:
                print(f"  已放回 {restored_links} 条会话关联。")
            if skipped_links:
                print(f"  [提示] {skipped_links} 条关联未放回（会话已移出或已另行关联）。")
    return EXIT_OK


def _dir_size(path: Path) -> int:
    try:
        return sum(
            item.stat().st_size
            for item in path.rglob("*")
            if item.is_file()
        )
    except OSError:
        return 0


_BACKUP_TIME_RE = re.compile(r"(\d{8}-\d{6})")
DEFAULT_BACKUP_KEEP = 5


def _file_tree_size(path: Path) -> int:
    if path.is_file():
        try:
            return path.stat().st_size
        except OSError:
            return 0
    return _dir_size(path)


def _human_size(size: int) -> str:
    if size >= 1024 * 1024:
        return f"{size / 1024 / 1024:.2f} MiB"
    if size >= 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size} B"


def _backup_entry_time(path: Path) -> datetime:
    match = _BACKUP_TIME_RE.search(path.name)
    if match:
        try:
            return datetime.strptime(match.group(1), "%Y%m%d-%H%M%S")
        except ValueError:
            pass
    try:
        return datetime.fromtimestamp(path.stat().st_mtime)
    except (OSError, ValueError, OverflowError):
        return datetime.min


def _collect_backup_entries(backups: Path) -> tuple[list[dict], list[str]]:
    """List engine-created backup entries; unknown entries are left untouched.

    Recognized: groups-*, before-*, legacy flat merged-*, notes-*.md,
    index-before-*.json, merged/<stamp>-*, deleted/<stamp>-* (plus its
    .json sidecar). Session-archives are intentionally excluded: they are
    small and pending undo may still need them.
    """
    entries: list[dict] = []
    unknown: list[str] = []
    if not backups.is_dir():
        return entries, unknown

    def add(path: Path, family: str) -> None:
        entry = {
            "path": path,
            "label": str(path.relative_to(backups)),
            "family": family,
            "time": _backup_entry_time(path),
            "size": _file_tree_size(path),
        }
        if family == "deleted":
            sidecar = path.parent / f"{path.name}.json"
            if sidecar.is_file():
                entry["sidecar"] = sidecar
                entry["size"] += _file_tree_size(sidecar)
        entries.append(entry)

    for child in sorted(backups.iterdir(), key=lambda item: item.name):
        name = child.name
        if child.is_symlink():
            unknown.append(name)
            continue
        if child.is_dir():
            if name in ("merged", "deleted"):
                for sub in sorted(child.iterdir(), key=lambda item: item.name):
                    if sub.is_dir() and not sub.is_symlink() and _BACKUP_TIME_RE.search(sub.name):
                        add(sub, "deleted" if name == "deleted" else "merged")
                    elif sub.is_file() and name == "deleted":
                        continue
                    else:
                        unknown.append(f"{name}/{sub.name}")
            elif name == "session-archives":
                continue
            elif name.startswith(("groups-", "before-")):
                add(child, "snapshot")
            elif name.startswith("merged-"):
                add(child, "merged")
            else:
                unknown.append(name)
        elif child.is_file():
            if name.startswith(("notes-", "index-before-")):
                add(child, "file")
            else:
                unknown.append(name)
    return entries, unknown


def _iter_json_strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _iter_json_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _iter_json_strings(item)


def _prune_protected_paths() -> set[str]:
    """Backup paths that the undo stack or operation log may still need."""
    docs: list[dict] = list(load_undo_stack())
    history = history_path()
    if history.is_file():
        try:
            for line in history.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                if isinstance(item, dict):
                    docs.append(item)
        except OSError:
            pass

    backups_root = (DATA_DIR / "backups").resolve()
    protected: set[str] = set()
    for doc in docs:
        for text in _iter_json_strings(doc):
            raw = text.strip()
            if not raw:
                continue
            try:
                raw_path = Path(raw)
                candidates = [raw_path] if raw_path.is_absolute() else [
                    DATA_DIR / raw,
                    DATA_DIR / "backups" / raw,
                ]
                for candidate in candidates:
                    resolved = candidate.resolve()
                    if backups_root in resolved.parents:
                        protected.add(os.path.normcase(str(resolved)))
            except (OSError, ValueError, RuntimeError):
                continue
    return protected


def _entry_is_protected(entry: dict, protected: set[str]) -> bool:
    try:
        resolved = os.path.normcase(str(entry["path"].resolve()))
    except OSError:
        return True
    if resolved in protected:
        return True
    prefix = resolved + os.sep
    if any(item.startswith(prefix) for item in protected):
        return True
    sidecar = entry.get("sidecar")
    if sidecar is not None:
        try:
            return os.path.normcase(str(sidecar.resolve())) in protected
        except OSError:
            return True
    return False


def _plan_backup_prune(keep: int) -> tuple[list[dict], list[dict], list[str], int]:
    backups = DATA_DIR / "backups"
    entries, unknown = _collect_backup_entries(backups)
    entries.sort(key=lambda item: (item["time"], str(item["path"])), reverse=True)
    protected_paths = _prune_protected_paths()
    candidates: list[dict] = []
    protected: list[dict] = []
    for entry in entries[keep:]:
        if _entry_is_protected(entry, protected_paths):
            protected.append(entry)
        else:
            candidates.append(entry)
    return candidates, protected, unknown, len(entries)


def _delete_backup_entry(entry: dict) -> bool:
    path = entry["path"]
    backups_root = (DATA_DIR / "backups").resolve()
    try:
        resolved = path.resolve()
    except OSError:
        return False
    if resolved == backups_root or backups_root not in resolved.parents or path.is_symlink():
        return False
    try:
        if path.is_dir():
            shutil.rmtree(path)
        elif path.is_file():
            path.unlink()
        else:
            return False
    except OSError as exc:
        print(f"  [提醒] 删除 {entry['label']} 失败：{exc}")
        return False
    sidecar = entry.get("sidecar")
    if sidecar is not None and sidecar.is_file() and not sidecar.is_symlink():
        try:
            sidecar.unlink()
        except OSError as exc:
            print(f"  [提醒] 删除 {sidecar.name} 失败：{exc}")
    return True


def prune_backups(keep: int = DEFAULT_BACKUP_KEEP, yes: bool = False) -> int:
    """Preview or remove old entries under backups/ only.

    Projects, brief.md (including MANUAL), sessions and links are never
    touched. Entries referenced by the undo stack or operation log are kept.
    """
    if keep < 1:
        print("[失败] --keep 至少为 1。")
        return EXIT_ERROR
    backups = DATA_DIR / "backups"
    if not backups.is_dir():
        print("[完成] 没有 backups 目录，无需清理。")
        return EXIT_OK

    candidates, protected, unknown, total = _plan_backup_prune(keep)

    if yes:
        lock = acquire_capture_lock()
        if lock is None:
            print("[跳过] 另一个操作正在进行，请稍后重试。")
            return EXIT_SKIP
        removed = 0
        freed = 0
        failed = 0
        try:
            candidates, protected, unknown, total = _plan_backup_prune(keep)
            protected_paths = _prune_protected_paths()
            for entry in candidates:
                if _entry_is_protected(entry, protected_paths):
                    protected.append(entry)
                    continue
                if _delete_backup_entry(entry):
                    removed += 1
                    freed += entry["size"]
                else:
                    failed += 1
        finally:
            release_capture_lock(lock)
        if removed:
            print(f"[完成] 已清理 {removed} 份旧备份，释放 {_human_size(freed)}。")
        else:
            print(f"[完成] 没有删除任何备份（识别到 {total} 份）。")
        if failed:
            print(f"  [提醒] {failed} 份删除失败，已保留。")
        if protected:
            print(f"  受撤销或历史引用保护，保留 {len(protected)} 份。")
        if unknown:
            print(f"  未识别，保留 {len(unknown)} 项。")
        return EXIT_OK

    if not candidates:
        print(
            f"[完成] 识别到 {total} 份历史备份，没有超过保留数量"
            f"（保留最近 {keep} 份）。"
        )
        if protected:
            print(f"  受撤销或历史引用保护，保留 {len(protected)} 份。")
        if unknown:
            print(f"  未识别，保留 {len(unknown)} 项。")
        return EXIT_OK

    print(f"备份清理预览（识别到 {total} 份，保留最近 {keep} 份）：")
    print("  将删除：")
    for entry in candidates:
        print(f"    - {entry['label']}  {_human_size(entry['size'])}")
    if protected:
        print("  受撤销或历史引用保护（不删）：")
        for entry in protected:
            print(f"    - {entry['label']}  {_human_size(entry['size'])}")
    if unknown:
        print("  未识别（保留）：")
        for name in unknown[:5]:
            print(f"    - {name}")
        if len(unknown) > 5:
            print(f"    …另有 {len(unknown) - 5} 项")
    if any(entry["family"] == "merged" for entry in candidates):
        print("  注意：merged 备份里可能有源项目的手写备注，删除后无法从目标项目找回。")
    if any(entry["family"] == "deleted" for entry in candidates):
        print("  注意：deleted 备份是已删除项目档案的唯一副本。")
    print(f"  预计释放：{_human_size(sum(entry['size'] for entry in candidates))}")
    print("  确认执行：/mem doctor --prune --yes")
    return EXIT_SKIP


def doctor(
    prune: bool = False,
    yes: bool = False,
    keep: int = DEFAULT_BACKUP_KEEP,
) -> int:
    """Check the data layer and print actionable warnings."""
    if yes and not prune:
        print("[失败] --yes 只能配合 --prune 使用。")
        return EXIT_ERROR
    if prune:
        return prune_backups(keep, yes)
    print("记忆管家 · 诊断")
    print(f"版本：{VERSION} ｜ 数据目录：{DATA_DIR}")
    problems: list[str] = []
    warnings: list[str] = []

    if not DATA_DIR.is_dir():
        print("[错误] 数据目录不存在。")
        return EXIT_ERROR

    config = load_json(DATA_DIR / "config.json")
    if config is None:
        warnings.append("config.json 缺失或损坏")
    elif not isinstance(config, dict):
        problems.append("config.json 不是 JSON 对象")

    links, link_error = load_links_doc()
    if link_error:
        problems.append(link_error)
    else:
        print(f"links.json：{len(links.get('links') or {})} 条关联")

    index_doc = load_json(DATA_DIR / "index.json")
    if not isinstance(index_doc, dict) or not isinstance(index_doc.get("projects"), list):
        warnings.append("index.json 缺失或损坏，下次写入会自动重建")
    else:
        print(f"index.json：{len(index_doc.get('projects') or [])} 个项目")

    project_dirs = sorted((DATA_DIR / "projects").glob("*/project.json"))
    if not project_dirs:
        warnings.append("还没有任何项目档案")
    print(f"\n项目档案：{len(project_dirs)} 个")
    all_names: dict[str, str] = {}
    visible_names: dict[str, str] = {}
    for project_json in project_dirs:
        project_dir = project_json.parent
        doc = load_json(project_json)
        if not isinstance(doc, dict):
            problems.append(f"project.json 损坏：{project_dir.name}")
            print(f"- [错误] {project_dir.name}：project.json 无法读取")
            continue
        name = str(doc.get("name") or project_dir.name)
        archived = is_archived(doc)
        all_names[norm_name(name)] = name
        if not archived and not doc.get("private"):
            visible_names[norm_name(name)] = name
        sessions = load_project_sessions(project_dir)
        state = load_json(project_dir / "state.json", {})
        groups = doc.get("groups") or []
        brief = project_dir / "brief.md"
        handoff = project_dir / "handoff.md"
        flags = []
        if doc.get("private"):
            flags.append("私密")
        if archived:
            stored = doc.get("archived_links")
            stored_count = len(stored) if isinstance(stored, dict) else 0
            flags.append(f"已归档 ｜ 暂存关联 {stored_count} 条")
        if not brief.is_file():
            warnings.append(f"{name} 缺少 brief.md")
            flags.append("缺 brief")
        if not handoff.is_file():
            warnings.append(f"{name} 缺少 handoff.md（新会话注入会退回 brief）")
            flags.append("缺 handoff")
        if isinstance(state, dict) and not state.get("goal") and not archived:
            warnings.append(f"{name} 的目标为空")
            flags.append("目标为空")
        if sessions and not archived:
            latest = sessions[0]
            latest_at = str(latest.get("last_at") or "")
            if latest.get("missing_transcript"):
                warnings.append(f"{name} 的最近会话缺少 transcript")
            if brief.is_file() and latest_at:
                try:
                    latest_dt = datetime.fromisoformat(latest_at.replace("Z", "+00:00"))
                    if latest_dt.tzinfo is None:
                        latest_dt = latest_dt.astimezone()
                    brief_dt = datetime.fromtimestamp(brief.stat().st_mtime).astimezone()
                    if brief_dt < latest_dt:
                        warnings.append(
                            f"{name} 的档案比最近会话旧 {fmt_time(latest_at)}"
                        )
                        flags.append("档案滞后")
                except (OSError, ValueError):
                    pass
        print(
            f"- {name}：会话 {len(sessions)} ｜ 目录 {len(groups)} ｜ "
            + ("、".join(flags) if flags else "正常")
        )

    if isinstance(index_doc, dict) and isinstance(index_doc.get("projects"), list):
        index_names = {
            norm_name(item.get("name"))
            for item in index_doc.get("projects") or []
            if isinstance(item, dict) and item.get("name")
        }
        missing_in_index = sorted(
            visible_names[key] for key in visible_names.keys() - index_names
        )
        missing_in_docs = sorted(index_names - all_names.keys())
        if missing_in_index:
            warnings.append(
                "index.json 缺少项目：" + "、".join(missing_in_index)
                + "（运行 /mem refresh 可重建）"
            )
        if missing_in_docs:
            warnings.append("index.json 指向不存在的项目：" + "、".join(missing_in_docs))

    archived_links: list[str] = []
    stale_links: list[str] = []
    if not link_error:
        for sid, link in (links.get("links") or {}).items():
            if not isinstance(link, dict):
                continue
            target = str(link.get("project") or "")
            if not target:
                continue
            found = find_project_doc(target)
            if not found:
                stale_links.append(f"{sid[:8]} → {target}")
            elif is_archived(found[1]):
                archived_links.append(f"{sid[:8]} → {target}")
        if stale_links:
            warnings.append(
                f"links.json 有 {len(stale_links)} 条关联指向不存在的项目："
                + "、".join(stale_links[:3])
                + (" 等" if len(stale_links) > 3 else "")
            )
        if archived_links:
            warnings.append(
                f"links.json 有 {len(archived_links)} 条关联指向已归档项目（不会自动捕获）："
                + "、".join(archived_links[:3])
                + (" 等" if len(archived_links) > 3 else "")
            )

    lock_path = DATA_DIR / CAPTURE_LOCK_NAME
    if lock_path.is_file():
        owner = load_json(lock_path, {})
        print(
            f"\n锁文件：{lock_path.name} ｜ 上次持有者 "
            f"{owner.get('pid', '?')} ｜ {fmt_time(str(owner.get('created_at') or ''))}"
        )
        print("  文件存在不代表被锁；互斥由系统文件锁完成，进程退出即释放。")

    print(
        f"\n占用：总计 {_dir_size(DATA_DIR) / 1024 / 1024:.2f} MiB ｜ "
        f"backups {_dir_size(DATA_DIR / 'backups') / 1024 / 1024:.2f} MiB"
    )
    if problems:
        print("\n[错误]")
        for item in problems:
            print(f"  - {item}")
    if warnings:
        print("\n[提醒]")
        for item in warnings:
            print(f"  - {item}")
    if not problems and not warnings:
        print("\n[完成] 未发现问题。")
    elif not problems:
        print("\n[完成] 没有严重错误；提醒项可按需处理。")
    return EXIT_ERROR if problems else EXIT_OK


def list_projects() -> int:
    projects, broken = collect_index_entries()
    projects.sort(key=lambda item: item.get("last_active", ""), reverse=True)
    archived = [
        {
            "name": str(doc.get("name") or project_dir.name),
            "sessions": len(load_project_sessions(project_dir)),
            "archived_at": str(doc.get("archived_at") or ""),
            "links": len(doc.get("archived_links") or {})
            if isinstance(doc.get("archived_links"), dict)
            else 0,
        }
        for project_dir, doc in iter_project_docs()
        if is_archived(doc)
    ]
    archived.sort(key=lambda item: item["archived_at"], reverse=True)

    if not projects and not archived:
        print("尚无项目档案。先运行：python scripts\\memory_engine.py init --project <名称>")
        if broken:
            print("损坏的项目：" + "、".join(broken))
        return EXIT_ERROR

    if projects:
        print(f"{'项目':<20} {'会话':>4}  {'最近活动':<16} 别名")
        print("-" * 70)
        for item in projects:
            print(
                f"{item.get('name',''):<20} {item.get('sessions',0):>4}  "
                f"{fmt_date(item.get('last_active','')):<16} "
                f"{'、'.join(item.get('aliases') or [])}"
            )
    else:
        print("没有进行中的项目。")

    if archived:
        print("\n已归档（不索引、不注入、不自动捕获）：")
        for item in archived:
            print(
                f"- {item['name']}：会话 {item['sessions']} ｜ "
                f"归档于 {fmt_date(item['archived_at'])} ｜ "
                f"暂存关联 {item['links']} 条"
            )
        print("  恢复：/mem archive <项目> off")

    if broken:
        print("\n[提醒] 损坏、未纳入索引的项目：" + "、".join(broken))
    return 0


def list_sessions(project_name: str, current: str = "", limit: int = 20) -> int:
    """List a project's captured sessions, newest first."""
    found = find_project_doc(project_name)
    if not found:
        names = [
            str(doc.get("name") or project_dir.name)
            for project_dir, doc in iter_project_docs()
        ]
        print(f"没有找到项目「{project_name}」。现有：" + "、".join(names))
        return EXIT_ERROR

    project_dir, doc = found
    name = str(doc.get("name") or project_dir.name)
    sessions = load_project_sessions(project_dir)
    sessions.sort(
        key=lambda item: str(item.get("last_at") or item.get("group_updated_at") or ""),
        reverse=True,
    )
    removed_dir = project_dir / "removed"
    removed = len(list(removed_dir.glob("*.json"))) if removed_dir.is_dir() else 0

    print(f"{name} · 会话 {len(sessions)} 个")
    if not sessions:
        print("  （还没有捕获过会话）")
    for index, session in enumerate(sessions[: max(1, limit)], 1):
        sid = str(session.get("session_id") or "")
        counts = session.get("counts") or {}
        turns = counts.get("human")
        if not isinstance(turns, int):
            turns = human_count(session)
        title = short(str(session.get("title") or sid[:8] or "未命名"), 60)
        flags = []
        if session.get("missing_transcript"):
            flags.append("缺 transcript")
        if current and sid == current:
            flags.append("← 当前")
        suffix = (" · " + " · ".join(flags)) if flags else ""
        print(
            f"  {index:>2}. {fmt_time(str(session.get('last_at') or '')):<16} "
            f"{turns:>3} 轮  {sid[:8]:<8}  {title}{suffix}"
        )
    if len(sessions) > max(1, limit):
        print(f"  …还有 {len(sessions) - max(1, limit)} 个会话")
    if removed:
        print(f"\n已移出：{removed} 个（/mem restore 可放回）")
    return EXIT_OK


def show_project(name: str) -> int:
    path = DATA_DIR / "projects" / safe_name(name) / "brief.md"
    if not path.is_file():
        candidates = []
        for project_json in (DATA_DIR / "projects").glob("*/project.json"):
            doc = load_json(project_json) or {}
            label = doc.get("name") or project_json.parent.name
            candidates.append(label)
            if name in (doc.get("aliases") or []):
                path = project_json.parent / "brief.md"
                break
        if not path.is_file():
            print(f"没有找到项目「{name}」。现有：" + "、".join(candidates))
            return 1
    print(path.read_text(encoding="utf-8"))
    return 0


def backup_groups() -> int:
    src = DATA_DIR / "groups"
    if not src.is_dir():
        print(f"[错误] 找不到 {src}")
        return 1
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dst = DATA_DIR / "backups" / f"groups-{stamp}"
    counter = 2
    while dst.exists():
        dst = DATA_DIR / "backups" / f"groups-{stamp}-{counter}"
        counter += 1
    shutil.copytree(src, dst)
    notes = DATA_DIR / "notes.md"
    if notes.is_file():
        shutil.copy2(notes, dst.parent / f"notes-{stamp}.md")
    print(f"[完成] 已备份到 {dst}")
    return 0


def migrate_all(dry_run: bool) -> int:
    """Migrate every project named by the current group rules, one by one."""
    config = load_config()
    names: list[str] = []
    for group in discover_groups():
        name = project_name_for(group, config)
        if name not in names:
            names.append(name)
    if not names:
        print("[错误] 没有找到可迁移的旧版数据。")
        return 1

    failed = 0
    for index, name in enumerate(names, 1):
        print(f"\n===== [{index}/{len(names)}] {name} =====")
        if migrate_project(name, dry_run) != 0:
            failed += 1
    if failed:
        print(f"\n[完成] {len(names) - failed}/{len(names)} 个项目成功，{failed} 个失败。")
        return 1
    print(f"\n[完成] 已处理 {len(names)} 个项目。")
    return 0


# ---------------------------------------------------------------- Core API commands

CORE_HANDOFF_LIMIT = 8000


def _read_optional_text(path: Path) -> tuple[str, str]:
    try:
        if not path.is_file():
            return "", ""
        return path.read_text(encoding="utf-8", errors="replace"), ""
    except OSError as exc:
        return "", f"读取 {path.name} 失败：{exc}"


def _core_verification_projection(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    status = str(raw.get("status") or "")
    default_label = (
        "已验证"
        if status == "verified"
        else "待核对"
        if status == "stale"
        else "无法验证"
    )
    projected = {
        "status": status,
        "label": str(raw.get("label") or default_label),
        "checked_at": str(raw.get("checked_at") or ""),
        "summary": str(raw.get("summary") or ""),
        "reasons": [
            str(item) for item in (raw.get("reasons") or []) if item is not None
        ][:20],
    }
    for key in ("git_dirty", "head_changed"):
        if isinstance(raw.get(key), bool):
            projected[key] = raw[key]
    return projected


def _core_state_projection(
    state: dict,
    *,
    workspace_roots: list[str] | None = None,
    sanitize_paths: bool = True,
) -> dict:
    """Project state for Core JSON; absolute paths are relativized by default."""
    result: dict = {}
    for key in (
        "project",
        "updated_at",
        "aliases",
        "goal",
        "current_work",
        "next_step",
        "pending_text",
        "concepts",
        "errors",
        "problems",
    ):
        if key in state:
            result[key] = state.get(key)
    result["pending_stale"] = bool(state.get("pending_stale"))
    raw_todos = state.get("todos")
    result["todos"] = (
        [str(item) for item in raw_todos if str(item).strip()]
        if isinstance(raw_todos, list)
        else []
    )

    def pick_list(key: str, fields: tuple[str, ...]) -> list[dict]:
        output: list[dict] = []
        raw = state.get(key)
        if not isinstance(raw, list):
            return output
        for item in raw:
            if not isinstance(item, dict):
                continue
            output.append(
                {field: item.get(field) for field in fields if field in item}
            )
        return output

    result["todo_items"] = pick_list(
        "todo_items", ("content", "status", "source", "session", "at")
    )
    result["decisions"] = pick_list(
        "decisions", ("at", "session", "question", "answer", "source", "status")
    )
    result["decision_candidates"] = pick_list(
        "decision_candidates", ("text", "kind", "at", "session", "status")
    )
    result["files"] = pick_list("files", ("path", "edits", "sessions", "source"))
    if sanitize_paths:
        roots = list(workspace_roots or [])
        for item in result["files"]:
            if "path" in item:
                item["path"] = sanitize_export_path(str(item.get("path") or ""), roots)
        for key, value in list(result.items()):
            if key == "files":
                continue
            result[key] = _sanitize_export_value(value, roots)
    result["sessions"] = pick_list(
        "sessions",
        (
            "session_id",
            "title",
            "status",
            "first_at",
            "last_at",
            "human_turns",
            "has_compact",
            "missing_transcript",
        ),
    )
    verification = _core_verification_projection(state.get("verification"))
    if verification is not None:
        result["verification"] = (
            _sanitize_export_value(verification, list(workspace_roots or []))
            if sanitize_paths
            else verification
        )
    if sanitize_paths:
        roots = list(workspace_roots or [])
        result["sessions"] = _sanitize_export_value(result["sessions"], roots)
        result["todos"] = _sanitize_export_value(result["todos"], roots)
        for key in ("todo_items", "decisions", "decision_candidates"):
            result[key] = _sanitize_export_value(result[key], roots)
    return result


def _core_meta(project_dir: Path, doc: dict) -> dict:
    aliases: list[str] = []
    for alias in list(doc.get("aliases") or []) + project_group_names(doc):
        cleaned = clean_alias(alias)
        if cleaned and cleaned not in aliases:
            aliases.append(cleaned)
    return {
        "name": str(doc.get("name") or project_dir.name),
        "aliases": sorted(aliases),
        "private": bool(doc.get("private")),
        "archived": bool(doc.get("archived")),
        "created_at": str(doc.get("created_at") or ""),
        "updated_at": str(doc.get("updated_at") or ""),
        "last_capture_at": str(doc.get("last_capture_at") or ""),
        "last_capture_event": str(doc.get("last_capture_event") or ""),
        "sessions": len(doc.get("session_ids") or []),
    }


def _core_project_block(
    entry: dict, *, sanitize_paths: bool = True
) -> tuple[dict, str]:
    project_dir = entry["dir"]
    doc = entry["doc"]
    state_path = project_dir / "state.json"
    state = None
    state_error = ""
    status = "ready"
    if state_path.is_file():
        raw = load_json(state_path)
        if isinstance(raw, dict):
            roots = _project_workspace_roots(doc, raw)
            state = _core_state_projection(
                raw, workspace_roots=roots, sanitize_paths=sanitize_paths
            )
        else:
            state_error = "state.json 解析失败"
            status = "error"
    else:
        state_error = "缺少 state.json"
        status = "project-missing"
    block = {
        "name": entry["name"],
        "path": project_dir.relative_to(DATA_DIR).as_posix(),
        "meta": _core_meta(project_dir, doc),
        "state": state,
        "state_error": state_error,
        "files": {
            "project": True,
            "state": state_path.is_file(),
            "brief": (project_dir / "brief.md").is_file(),
            "handoff": (project_dir / "handoff.md").is_file(),
        },
    }
    return block, status


def _core_index_info() -> dict:
    index_path = DATA_DIR / "index.json"
    exists = index_path.is_file()
    doc = load_json(index_path) if exists else None
    broken: list[str] = []
    projects_dir = DATA_DIR / "projects"
    if projects_dir.is_dir():
        for project_json in sorted(projects_dir.glob("*/project.json")):
            if not isinstance(load_json(project_json), dict):
                broken.append(project_json.parent.name)
    rows = (
        doc.get("projects")
        if isinstance(doc, dict) and isinstance(doc.get("projects"), list)
        else []
    )
    return {
        "exists": exists,
        "ok": bool(isinstance(doc, dict)),
        "updated_at": str(doc.get("updated_at") or "") if isinstance(doc, dict) else "",
        "projects": len(rows),
        "broken_projects": broken,
    }


def _snapshot_find_project(entries: list[dict], query: str):
    wanted = str(query or "").strip().lower()
    if not wanted:
        return None, "not_found"
    exact = [
        entry
        for entry in entries
        if any(str(name).strip().lower() == wanted for name in entry["match_names"])
    ]
    if len(exact) == 1:
        return exact[0], ""
    if len(exact) > 1:
        return None, "ambiguous"
    partial = [
        entry
        for entry in entries
        if any(wanted in str(name).strip().lower() for name in entry["match_names"])
    ]
    if len(partial) == 1:
        return partial[0], ""
    return None, ("ambiguous" if len(partial) > 1 else "not_found")


def snapshot_info(
    session_id: str = "",
    cwd: str = "",
    project_query: str = "",
    include_hidden: bool = False,
    *,
    sanitize_paths: bool = True,
) -> tuple[dict, int]:
    """Read-only snapshot of projects, index, links, match and one project."""
    session_id = str(session_id or "").strip()
    entries = collect_panel_projects(session_id, include_hidden=include_hidden)
    warnings: list[str] = []
    if session_id or cwd:
        resolved = resolve_project_info(session_id, cwd, "", "panel")
    else:
        resolved = {
            "match": _empty_match(),
            "removed_in": [],
            "links_error": "",
            "warnings": [],
        }
    warnings.extend(resolved.get("warnings") or [])
    index_info = _core_index_info()
    if not index_info["exists"]:
        warnings.append("index.json 不存在（只读快照不重建）")

    selected = None
    if project_query:
        selected, problem = _snapshot_find_project(entries, project_query)
        if selected is None:
            if problem == "ambiguous":
                message = f"「{project_query}」同时匹配多个项目；请写完整名称。"
            else:
                message = f"找不到项目「{project_query}」。"
            return core_error("snapshot", problem, message, warnings=warnings), EXIT_ERROR
    elif resolved["match"].get("project"):
        wanted_name = resolved["match"]["project"]
        for entry in entries:
            if entry["name"] == wanted_name:
                selected = entry
                break

    project_block = None
    if selected is not None:
        project_block, status = _core_project_block(
            selected, sanitize_paths=sanitize_paths
        )
    elif resolved["match"].get("kind") == "link" and resolved["match"].get("missing_name"):
        status = "linked-missing"
    elif not entries:
        status = "empty"
    else:
        status = "no-match"

    projects: list[dict] = []
    for entry in sorted(
        entries, key=lambda item: str(item.get("last_active") or ""), reverse=True
    ):
        row = project_index_entry(entry["dir"], entry["doc"])
        row["private"] = bool(entry["private"])
        row["archived"] = bool(entry["archived"])
        row["last_capture_at"] = str(entry["doc"].get("last_capture_at") or "")
        projects.append(row)

    payload = core_ok(
        "snapshot",
        status=status,
        index=index_info,
        projects=projects,
        links={
            "ok": not resolved.get("links_error"),
            "error": resolved.get("links_error") or "",
        },
        match=resolved["match"],
        removed_in=resolved.get("removed_in") or [],
        project=project_block,
        warnings=warnings,
    )
    return payload, EXIT_OK


def status_info() -> dict:
    """Read-only health/count summary for the Core API."""
    docs: list[tuple[Path, dict]] = []
    broken: list[str] = []
    session_ids: set[str] = set()
    projects_dir = DATA_DIR / "projects"
    if projects_dir.is_dir():
        for project_json in sorted(projects_dir.glob("*/project.json")):
            doc = load_json(project_json)
            if not isinstance(doc, dict):
                broken.append(project_json.parent.name)
                continue
            docs.append((project_json.parent, doc))
            for sid in doc.get("session_ids") or []:
                if str(sid):
                    session_ids.add(str(sid))
    index_info = _core_index_info()
    links_exists = (DATA_DIR / "links.json").is_file()
    _links, links_error = load_links_doc()
    lock_path = DATA_DIR / CAPTURE_LOCK_NAME
    lock_info = {"present": lock_path.is_file(), "owner": None}
    if lock_info["present"]:
        owner = load_json(lock_path, {})
        if isinstance(owner, dict):
            lock_info["owner"] = {
                "pid": owner.get("pid"),
                "created_at": str(owner.get("created_at") or ""),
            }
    return core_ok(
        "status",
        data_version=VERSION,
        search_schema_version=SEARCH_SCHEMA_VERSION,
        counts={
            "projects": len(docs),
            "visible": sum(1 for _, doc in docs if not project_is_hidden(doc)),
            "private": sum(1 for _, doc in docs if bool(doc.get("private"))),
            "archived": sum(1 for _, doc in docs if bool(doc.get("archived"))),
            "sessions": len(session_ids),
        },
        index=index_info,
        links={"exists": links_exists, "ok": not links_error, "error": links_error},
        search={
            "exists": search_db_path().is_file(),
            "schema_version": SEARCH_SCHEMA_VERSION,
        },
        lock=lock_info,
        warnings=[],
    )


def _verification_injection_line(record: dict) -> str:
    label = str(record.get("label") or "无法验证").strip()
    summary = str(record.get("summary") or "").strip()
    line = f"{label}：{summary}" if summary and summary != label else label
    checked = str(record.get("checked_at") or "")
    if checked:
        line += f" · {_fmt_short_time(checked)}"
    return line


def _render_state_injection(state: dict) -> str:
    parts: list[str] = []
    verification = state.get("verification")
    if isinstance(verification, dict):
        parts.append(f"## 现场核对\n{_verification_injection_line(verification)}")
    goal = str(state.get("goal") or "")
    if goal:
        parts.append(f"## 项目目标\n{goal}")
    current = str(state.get("current_work") or "")
    if current:
        parts.append(f"## 当前进展\n{current}")
    next_step = str(state.get("next_step") or "")
    if next_step:
        parts.append(f"## 可选下一步\n{next_step}")
    raw_todos = state.get("todos")
    todos = (
        [str(item) for item in raw_todos if str(item).strip()]
        if isinstance(raw_todos, list)
        else []
    )
    if todos:
        header = (
            "## 待办（可能已过期，先核对）"
            if state.get("pending_stale") is True
            else "## 待办"
        )
        parts.append(header + "\n" + "\n".join(f"- {item}" for item in todos))
    decision_lines: list[str] = []
    raw_decisions = state.get("decisions")
    if isinstance(raw_decisions, list):
        for item in raw_decisions:
            if not isinstance(item, dict):
                continue
            question = str(item.get("question") or "")
            answer = str(item.get("answer") or "")
            decision_lines.append(f"- {question} → {answer}")
    if decision_lines:
        parts.append("## 关键决策\n" + "\n".join(decision_lines))
    body = redact("\n\n".join(part for part in parts if part.strip()))
    return body.strip()


def render_handoff_info(
    project_name: str,
    limit: int = CORE_HANDOFF_LIMIT,
    source: str = "auto",
    *,
    sanitize_paths: bool = True,
) -> tuple[dict, int]:
    """Read-only injection body (handoff -> brief -> state fallback)."""
    found = _resolve_single_project(project_name)
    if found[0] is None:
        code = "ambiguous" if "同时匹配多个项目" in found[2] else "not_found"
        return core_error("render-handoff", code, found[2]), EXIT_ERROR
    project_dir, project_doc = found[0]
    name = found[1]
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        return core_error("render-handoff", "invalid_args", "limit 必须是整数。"), EXIT_ERROR
    if limit < 1:
        return core_error("render-handoff", "invalid_args", "limit 必须大于 0。"), EXIT_ERROR
    limit = min(limit, CORE_HANDOFF_LIMIT)

    warnings: list[str] = []
    handoff_path = project_dir / "handoff.md"
    brief_path = project_dir / "brief.md"
    state_path = project_dir / "state.json"
    state_raw = load_json(state_path) if state_path.is_file() else None
    if state_path.is_file() and not isinstance(state_raw, dict):
        warnings.append("state.json 解析失败")

    content = ""
    used = "none"
    if source in ("auto", "handoff"):
        raw, err = _read_optional_text(handoff_path)
        if err:
            warnings.append(err)
        text = raw.strip()
        if text:
            content = redact(text)
            used = "handoff"
    if not content and source in ("auto", "brief"):
        raw, err = _read_optional_text(brief_path)
        if err:
            warnings.append(err)
        text = raw.strip()
        if text:
            content = redact(text)
            used = "brief"
    if not content and source in ("auto", "state") and isinstance(state_raw, dict):
        body = _render_state_injection(state_raw)
        if body:
            content = body
            used = "state"

    if sanitize_paths and content:
        roots = _project_workspace_roots(
            project_doc, state_raw if isinstance(state_raw, dict) else None
        )
        content = sanitize_export_text(content, roots)
    truncated = False
    if content and len(content) > limit:
        content = content[:limit].rstrip() + "…"
        truncated = True
    verification = (
        _core_verification_projection(state_raw.get("verification"))
        if isinstance(state_raw, dict)
        else None
    )
    payload = core_ok(
        "render-handoff",
        project=name,
        path=project_dir.relative_to(DATA_DIR).as_posix(),
        source=used,
        body=content,
        chars=len(content),
        truncated=truncated,
        limit=limit,
        files={
            "handoff": handoff_path.is_file(),
            "brief": brief_path.is_file(),
            "state": state_path.is_file(),
        },
        verification=verification,
        warnings=warnings,
    )
    return payload, EXIT_OK


def resolve_cmd(args) -> int:
    prompt = args.prompt or ""
    if args.prompt_stdin:
        if prompt:
            payload = core_error(
                "resolve", "invalid_args", "--prompt 和 --prompt-stdin 只能二选一。"
            )
            if args.json:
                emit_core(payload)
            else:
                print(f"[失败] {payload['error']}")
            return EXIT_ERROR
        prompt = sys.stdin.read()
    if not any([args.session, args.cwd, prompt]):
        payload = core_error(
            "resolve", "invalid_args", "至少需要 --session、--cwd 或 --prompt 之一。"
        )
        if args.json:
            emit_core(payload)
        else:
            print(f"[失败] {payload['error']}")
        return EXIT_ERROR
    info = resolve_project_info(args.session, args.cwd, prompt, args.mode)
    if args.json:
        emit_core(core_ok("resolve", **info))
        return EXIT_OK
    match = info["match"]
    if match.get("project"):
        print(f"{match['project']}（{match['kind']}）")
    elif match.get("missing_name"):
        print(f"关联指向不存在的项目：{match['missing_name']}")
    else:
        print("未匹配到项目。")
    return EXIT_OK


def snapshot_cmd(args) -> int:
    payload, code = snapshot_info(
        args.session,
        args.cwd,
        args.project,
        args.include_hidden,
        sanitize_paths=not bool(getattr(args, "local_paths", False)),
    )
    if args.json:
        emit_core(payload)
        return code
    if not payload.get("ok"):
        print(f"[失败] {payload.get('error', '')}")
        return code
    print(f"状态：{payload.get('status')} ｜ 项目 {len(payload.get('projects') or [])} 个")
    match = payload.get("match") or {}
    if match.get("project"):
        print(f"匹配：{match['project']}（{match['kind']}）")
    project = payload.get("project")
    if isinstance(project, dict):
        state = project.get("state") or {}
        print(f"{project.get('name')}：{state.get('goal') or '（暂无目标）'}")
    return code


def status_cmd(args) -> int:
    payload = status_info()
    if args.json:
        emit_core(payload)
        return EXIT_OK
    counts = payload.get("counts") or {}
    print(
        f"项目 {counts.get('projects', 0)} 个（可见 {counts.get('visible', 0)}"
        f" ｜ 私密 {counts.get('private', 0)} ｜ 归档 {counts.get('archived', 0)}）"
        f" ｜ 会话 {counts.get('sessions', 0)} 个"
    )
    return EXIT_OK


def render_handoff_cmd(args) -> int:
    payload, code = render_handoff_info(
        args.project,
        args.limit,
        args.source,
        sanitize_paths=not bool(getattr(args, "local_paths", False)),
    )
    if args.json:
        emit_core(payload)
        return code
    if not payload.get("ok"):
        print(f"[失败] {payload.get('error', '')}")
        return code
    body = payload.get("body") or ""
    if body:
        print(body)
    else:
        print("（没有可注入的记忆内容）")
    return code


def manual_cmd(args) -> int:
    action = (
        "set"
        if args.set is not None
        else "append"
        if args.append is not None
        else "clear"
        if args.clear
        else "show"
    )
    text = (
        args.set
        if args.set is not None
        else (args.append if args.append is not None else "")
    )
    if args.text_stdin:
        if action == "show" or args.clear:
            payload = core_error(
                "manual", "invalid_args", "--text-stdin 只能配合 --set 或 --append 使用。"
            )
            if args.json:
                emit_core(payload)
            else:
                print(f"[失败] {payload['error']}")
            return EXIT_ERROR
        if text:
            payload = core_error(
                "manual",
                "invalid_args",
                "使用 --text-stdin 时不要再传 --set/--append 的文本。",
            )
            if args.json:
                emit_core(payload)
            else:
                print(f"[失败] {payload['error']}")
            return EXIT_ERROR
        text = sys.stdin.read()
    return set_project_manual(
        args.project,
        action,
        text or "",
        json_mode=args.json,
        redacted=args.redacted,
        sanitize_paths=not bool(getattr(args, "local_paths", False)),
    )


class _CoreArgumentParser(argparse.ArgumentParser):
    json_errors = False
    json_command = ""

    def error(self, message):
        if self.json_errors:
            emit_core(
                core_error(
                    self.json_command or "unknown", "invalid_args", str(message)
                )
            )
            raise SystemExit(EXIT_ERROR)
        super().error(message)


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    _CoreArgumentParser.json_errors = "--json" in raw_argv
    _CoreArgumentParser.json_command = next(
        (item for item in raw_argv if not item.startswith("-")), ""
    )
    parser = _CoreArgumentParser(description="记忆管家 · 记忆引擎")
    sub = parser.add_subparsers(dest="command")

    p_backup = sub.add_parser("backup", help="备份旧版记忆数据到 backups/")
    p_backup.set_defaults(func=lambda _: backup_groups())

    p_migrate = sub.add_parser("migrate", help="把旧版会话记录/transcript 生成项目档案")
    target = p_migrate.add_mutually_exclusive_group(required=True)
    target.add_argument("--project", help="项目名，例如 示例项目")
    target.add_argument("--all", action="store_true", help="按 config.json 迁移全部项目")
    p_migrate.add_argument("--dry-run", action="store_true", help="只预览，不写文件")
    p_migrate.set_defaults(
        func=lambda a: migrate_all(a.dry_run)
        if a.all
        else migrate_project(a.project, a.dry_run)
    )

    p_capture = sub.add_parser("capture", help="从当前会话的 transcript 更新项目档案")
    p_capture.add_argument("--session", required=True, help="会话 id")
    p_capture.add_argument("--project", default="", help="项目名；省略则自动匹配")
    p_capture.add_argument("--cwd", default="", help="会话工作目录，用于自动匹配")
    p_capture.add_argument("--transcript", default="", help="直接指定 transcript 路径")
    p_capture.add_argument("--event", default="", help="触发事件，例如 turn.complete")
    p_capture.add_argument("--force", action="store_true", help="transcript 未变也重写")
    p_capture.add_argument("--quiet", action="store_true", help="不打印摘要")
    p_capture.add_argument("--json", action="store_true", help="输出 Core JSON")
    p_capture.set_defaults(
        func=lambda a: capture_session(
            a.session,
            a.project,
            a.cwd,
            a.transcript,
            a.event,
            a.force,
            a.quiet or a.json,
            a.json,
        )
    )

    p_move = sub.add_parser("move", help="把会话移到另一个项目，并清理旧项目")
    p_move.add_argument("--session", required=True, help="会话 id")
    p_move.add_argument("--project", required=True, help="目标项目名")
    p_move.add_argument("--cwd", default="", help="会话工作目录，写进关联记录")
    p_move.add_argument("--quiet", action="store_true", help="不打印摘要")
    p_move.add_argument(
        "--no-capture",
        action="store_true",
        help="只改归属和关联，不立即解析 transcript",
    )
    p_move.add_argument(
        "--auto",
        action="store_true",
        help="自动认领：仅当会话尚无归属时迁移，已有归属则跳过",
    )
    p_move.set_defaults(
        func=lambda a: move_session(
            a.session, a.project, a.cwd, a.quiet, a.no_capture, auto=a.auto
        )
    )

    p_remove = sub.add_parser("remove", help="把会话移出所有项目，档案保留在 removed/")
    p_remove.add_argument("--session", required=True, help="会话 id")
    p_remove.add_argument("--quiet", action="store_true", help="不打印摘要")
    p_remove.set_defaults(func=lambda a: remove_session(a.session, a.quiet))

    p_restore = sub.add_parser("restore", help="把 removed/ 里的会话放回项目")
    p_restore.add_argument("--session", required=True, help="会话 id")
    p_restore.add_argument("--project", default="", help="项目名；省略则自动查找")
    p_restore.add_argument("--quiet", action="store_true", help="不打印摘要")
    p_restore.set_defaults(
        func=lambda a: restore_session(a.session, a.project, a.quiet)
    )

    p_history = sub.add_parser("history", help="查看最近的操作记录")
    p_history.add_argument("--limit", type=int, default=10, help="显示几条")
    p_history.set_defaults(func=lambda a: show_history(a.limit))

    p_undo = sub.add_parser("undo", help="撤回最后一次可撤销的操作")
    p_undo.set_defaults(func=lambda _: undo_last())

    p_list = sub.add_parser("list", help="列出已有项目档案")
    p_list.set_defaults(func=lambda _: list_projects())

    p_show = sub.add_parser("show", help="打印项目 brief.md")
    p_show.add_argument("name")
    p_show.set_defaults(func=lambda a: show_project(a.name))

    p_sessions = sub.add_parser("sessions", help="列出一个项目的会话")
    p_sessions.add_argument("--project", required=True, help="项目名")
    p_sessions.add_argument("--current", default="", help="当前会话 id，用于标记")
    p_sessions.add_argument("--limit", type=int, default=20, help="最多显示几条")
    p_sessions.set_defaults(
        func=lambda a: list_sessions(a.project, a.current, a.limit)
    )

    p_search = sub.add_parser("search", help="全文搜索项目档案与会话")
    p_search.add_argument("--query", required=True, help="关键词；多个词用空格分隔")
    p_search.add_argument("--project", default="", help="只搜某个项目")
    p_search.add_argument(
        "--limit", type=int, default=SEARCH_DEFAULT_LIMIT, help="最多返回几条"
    )
    p_search.add_argument("--json", action="store_true", help="输出 JSON")
    p_search.add_argument("--quiet", action="store_true", help="不打印提示")
    p_search.add_argument("--no-sync", action="store_true", help="不同步索引")
    p_search.add_argument("--rebuild", action="store_true", help="重建搜索索引")
    p_search.add_argument(
        "--readonly",
        action="store_true",
        help="严格只读：不创建/同步/重建索引，只查已有 memory.db",
    )
    p_search.add_argument(
        "--local-paths",
        action="store_true",
        help="保留命中文本里的本机绝对路径（默认对外脱敏为相对路径）",
    )
    p_search.set_defaults(func=lambda a: search_cmd(a))

    p_verify = sub.add_parser("verify", help="核对项目现场：git 分支/HEAD/工作区与关键文件")
    p_verify.add_argument("--project", required=True, help="项目名")
    p_verify.add_argument("--cwd", default="", help="当前会话工作目录")
    p_verify.add_argument("--session", default="", help="当前会话 id")
    p_verify.add_argument("--workspace", default="", help="显式指定要核对的工作目录")
    p_verify.add_argument(
        "--timeout", type=float, default=VERIFY_GIT_TIMEOUT, help="单条 git 命令超时秒数"
    )
    p_verify.add_argument(
        "--total-timeout",
        type=float,
        default=None,
        help="核对总预算秒数（默认至少 2.5，或单命令超时的 1.25 倍）",
    )
    p_verify.add_argument(
        "--local-paths",
        action="store_true",
        help="保留 verification 里的本机绝对路径（默认对外脱敏）",
    )
    p_verify.add_argument("--json", action="store_true", help="输出 JSON")
    p_verify.add_argument("--quiet", action="store_true", help="不打印摘要")
    p_verify.add_argument(
        "--no-write", action="store_true", help="只核对，不写 state.json/handoff.md"
    )
    p_verify.set_defaults(
        func=lambda a: verify_project(
            a.project,
            a.cwd,
            a.session,
            a.workspace,
            a.quiet,
            a.json,
            a.no_write,
            a.timeout,
            a.total_timeout,
            a.local_paths,
        )
    )

    p_init = sub.add_parser("init", help="新建一个空项目档案")
    p_init.add_argument("--project", required=True, help="项目名")
    p_init.add_argument("--cwd", default="", help="当前工作目录，窄目录会写入匹配")
    p_init.add_argument("--private", action="store_true", help="私密项目：不索引、不注入")
    p_init.set_defaults(
        func=lambda a: init_project(a.project, a.cwd, a.private)
    )

    p_reindex = sub.add_parser("reindex", help="从 projects/*/project.json 重建索引")
    p_reindex.set_defaults(func=lambda _: reindex_projects())

    p_doctor = sub.add_parser("doctor", help="检查数据目录、档案与锁状态；可清理旧备份")
    p_doctor.add_argument("--prune", action="store_true", help="预览清理 backups/ 下的旧备份（不删除）")
    p_doctor.add_argument("--yes", action="store_true", help="配合 --prune 确认执行删除")
    p_doctor.add_argument(
        "--keep",
        type=int,
        default=DEFAULT_BACKUP_KEEP,
        help=f"保留最近 N 份备份（默认 {DEFAULT_BACKUP_KEEP}）",
    )
    p_doctor.set_defaults(func=lambda a: doctor(a.prune, a.yes, a.keep))

    p_private = sub.add_parser("private", help="设置项目是否私密（不索引、不注入）")
    p_private.add_argument("--project", required=True, help="项目名")
    private_group = p_private.add_mutually_exclusive_group()
    private_group.add_argument("--on", action="store_true", help="设为私密")
    private_group.add_argument("--off", action="store_true", help="取消私密")
    p_private.set_defaults(
        func=lambda a: set_project_private(a.project, not a.off)
    )

    p_alias = sub.add_parser("alias", help="添加、删除或查看项目别名")
    p_alias.add_argument("--project", required=True, help="项目名")
    alias_group = p_alias.add_mutually_exclusive_group()
    alias_group.add_argument("--add", help="添加别名")
    alias_group.add_argument("--remove", help="删除别名")
    alias_group.add_argument("--list", action="store_true", help="查看别名")
    p_alias.set_defaults(
        func=lambda a: set_project_alias(
            a.project,
            a.add or a.remove or "",
            "add" if a.add else ("remove" if a.remove else "list"),
        )
    )

    p_setdir = sub.add_parser("setdir", help="查看或修改项目的目录匹配")
    p_setdir.add_argument("--project", required=True, help="项目名")
    setdir_group = p_setdir.add_mutually_exclusive_group()
    setdir_group.add_argument("--dir", help="添加一个目录（已有则跳过）")
    setdir_group.add_argument("--replace", help="替换全部目录匹配")
    setdir_group.add_argument("--remove", help="移除一个目录，并阻止自动捕获重新学习")
    setdir_group.add_argument("--clear", action="store_true", help="移除全部目录匹配")
    setdir_group.add_argument("--list", action="store_true", help="查看目录匹配")
    p_setdir.set_defaults(
        func=lambda a: set_project_dir(
            a.project,
            a.dir or a.replace or a.remove or "",
            (
                "add"
                if a.dir
                else "replace"
                if a.replace
                else "remove"
                if a.remove
                else "clear"
                if a.clear
                else "list"
            ),
        )
    )

    p_manual = sub.add_parser("manual", help="查看或修改项目的手写备注（brief.md MANUAL 区）")
    p_manual.add_argument("--project", required=True, help="项目名")
    manual_group = p_manual.add_mutually_exclusive_group()
    manual_group.add_argument("--show", action="store_true", help="查看手写备注（默认）")
    manual_group.add_argument(
        "--set", nargs="?", const="", help="替换全部手写备注（配合 --text-stdin 时不带值）"
    )
    manual_group.add_argument(
        "--append", nargs="?", const="", help="在现有手写备注后追加（配合 --text-stdin 时不带值）"
    )
    manual_group.add_argument("--clear", action="store_true", help="清空手写备注，恢复默认提示")
    p_manual.add_argument(
        "--text-stdin", action="store_true", help="从 stdin 读取 --set/--append 的正文"
    )
    p_manual.add_argument("--redacted", action="store_true", help="show 时脱敏输出")
    p_manual.add_argument(
        "--local-paths",
        action="store_true",
        help="show 时保留本机绝对路径（默认对外脱敏为相对路径）",
    )
    p_manual.add_argument("--json", action="store_true", help="输出 Core JSON")
    p_manual.set_defaults(func=lambda a: manual_cmd(a))

    p_resolve = sub.add_parser("resolve", help="只读解析会话/目录/提示词对应的项目（Core API）")
    p_resolve.add_argument("--session", default="", help="会话 id")
    p_resolve.add_argument("--cwd", default="", help="会话工作目录")
    p_resolve.add_argument("--prompt", default="", help="用户提示词（面板模式匹配项目名）")
    p_resolve.add_argument("--prompt-stdin", action="store_true", help="从 stdin 读取提示词")
    p_resolve.add_argument(
        "--mode", choices=("panel", "capture"), default="panel", help="匹配语义"
    )
    p_resolve.add_argument("--json", action="store_true", help="输出 Core JSON")
    p_resolve.set_defaults(func=lambda a: resolve_cmd(a))

    p_snapshot = sub.add_parser("snapshot", help="只读项目/索引/匹配快照（Core API）")
    p_snapshot.add_argument("--session", default="", help="当前会话 id")
    p_snapshot.add_argument("--cwd", default="", help="当前工作目录")
    p_snapshot.add_argument("--project", default="", help="查看指定项目")
    p_snapshot.add_argument(
        "--include-hidden", action="store_true", help="包含私密/归档项目"
    )
    p_snapshot.add_argument("--json", action="store_true", help="输出 Core JSON")
    p_snapshot.add_argument(
        "--local-paths",
        action="store_true",
        help="保留本机绝对路径（默认对外脱敏为相对路径）",
    )
    p_snapshot.set_defaults(func=lambda a: snapshot_cmd(a))

    p_status = sub.add_parser("status", help="只读数据目录健康摘要（Core API）")
    p_status.add_argument("--json", action="store_true", help="输出 Core JSON")
    p_status.set_defaults(func=lambda a: status_cmd(a))

    p_render = sub.add_parser("render-handoff", help="只读生成可注入的接续内容（Core API）")
    p_render.add_argument("--project", required=True, help="项目名")
    p_render.add_argument(
        "--limit", type=int, default=CORE_HANDOFF_LIMIT, help="最大字符数（上限 8000）"
    )
    p_render.add_argument(
        "--source", choices=("auto", "handoff", "brief", "state"), default="auto"
    )
    p_render.add_argument("--json", action="store_true", help="输出 Core JSON")
    p_render.add_argument(
        "--local-paths",
        action="store_true",
        help="保留正文中的本机绝对路径（默认对外脱敏为相对路径）",
    )
    p_render.set_defaults(func=lambda a: render_handoff_cmd(a))

    p_merge = sub.add_parser("merge", help="把一个项目合并到另一个项目")
    p_merge.add_argument("--source", required=True, help="要并入的项目")
    p_merge.add_argument("--target", required=True, help="保留的项目")
    p_merge.add_argument("--yes", action="store_true", help="确认执行；不加只预览")
    p_merge.add_argument(
        "--include-archived",
        action="store_true",
        help="允许合并已归档的源项目",
    )
    p_merge.add_argument(
        "--allow-private",
        action="store_true",
        help="允许把私密项目合并进公开项目",
    )
    p_merge.add_argument("--quiet", action="store_true", help="不打印摘要")
    p_merge.set_defaults(
        func=lambda a: merge_projects(
            a.source,
            a.target,
            a.yes,
            a.include_archived,
            a.allow_private,
            a.quiet,
        )
    )

    p_rename = sub.add_parser("rename", help="给项目改名（旧名保留为别名）")
    p_rename.add_argument("--old", required=True, help="旧项目名或别名")
    p_rename.add_argument("--new", required=True, help="新项目名")
    p_rename.set_defaults(func=lambda a: rename_project(a.old, a.new))

    p_archive = sub.add_parser("archive", help="归档项目：不索引、不注入、不自动捕获")
    p_archive.add_argument("--project", required=True, help="项目名")
    archive_group = p_archive.add_mutually_exclusive_group()
    archive_group.add_argument("--on", action="store_true", help="归档")
    archive_group.add_argument("--off", action="store_true", help="取消归档")
    p_archive.set_defaults(
        func=lambda a: set_project_archived(a.project, not a.off)
    )

    p_unarchive = sub.add_parser("unarchive", help="取消归档（archive --off 的简写）")
    p_unarchive.add_argument("--project", required=True, help="项目名")
    p_unarchive.set_defaults(
        func=lambda a: set_project_archived(a.project, False)
    )

    p_forget = sub.add_parser("forget", help="删除项目档案（不动原始 transcript）")
    p_forget.add_argument("--project", required=True, help="项目名")
    p_forget.add_argument("--yes", action="store_true", help="确认删除；不加只预览")
    p_forget.set_defaults(func=lambda a: forget_project(a.project, a.yes))

    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 1
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
