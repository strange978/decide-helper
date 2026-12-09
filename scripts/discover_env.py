#!/usr/bin/env python3
"""Cross-agent skill and model discovery for guide.

Zero third-party dependencies (Python 3.10+ stdlib only).
Reads only non-sensitive skill frontmatter and public/cached model catalogs.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

try:
    import tomllib  # Python 3.11+
except ModuleNotFoundError:  # pragma: no cover - Python 3.10 fallback
    tomllib = None  # type: ignore[assignment]


SELF_SKILL_NAME = "guide"
DEFAULT_EFFORT_TIERS = ["low", "medium", "high", "xhigh", "max"]
MAX_READ_BYTES = 4 * 1024 * 1024
STARTER_AGENTS = {
    "antigravity": [{"id": "gemini-4-hydrogen", "display_name": "Gemini 4 Hydrogen", "aliases": ["Gemini 4 Hydrogen"], "reasoning_levels": ["low", "medium", "high", "xhigh"], "notes": "Example entry - edit to match your Antigravity model selector"}],
    "claude_code": [{"id": "claude-sonnet-4-6", "display_name": "Claude Sonnet 4.6", "aliases": ["sonnet"], "reasoning_levels": ["low", "medium", "high", "max"]}],
}
SIGNAL_GROUPS = (
    ("antigravity-cli", ("ANTIGRAVITY_CLI", "AGY_SESSION_ID", "AGY_HOME")),
    ("antigravity", ("ANTIGRAVITY_LS_ADDRESS", "ANTIGRAVITY_CONVERSATION_ID", "ANTIGRAVITY_PROJECT_ID", "ANTIGRAVITY_AGENT")),
    ("codex", ("CODEX_HOME", "CODEX_THREAD_ID", "CODEX_CI", "CODEX_SANDBOX")),
    ("claude_code", ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_ID", "CLAUDE_PROJECT_DIR", "CLAUDE_SESSION_ID")),
    ("cursor", ("CURSOR_TRACE_ID", "CURSOR_AGENT", "CURSOR_CLI")),
    ("gemini_cli", ("GEMINI_CLI", "GEMINI_CLI_SESSION_ID")),
)

# Protected or credential-bearing filenames we never read.
FORBIDDEN_FILENAMES = frozenset({
    "auth.json",
    "auth.json.lock",
    ".secret.key",
    "config.json",
    "antigravity_state.pbtxt",
    "jetski_state.pbtxt",
})

KNOWN_AGENTS = (
    "antigravity",
    "antigravity-cli",
    "codex",
    "claude_code",
    "cursor",
    "gemini_cli",
)

# Relative directories searched from cwd up to repository root per agent.
WORKSPACE_SKILL_DIRS: dict[str, list[str]] = {
    "antigravity": [".agents/skills", ".agent/skills", "_agents/skills", "_agent/skills", ".gemini/skills"],
    "antigravity-cli": [".agents/skills", ".agent/skills", ".gemini/skills"],
    "codex": [".agents/skills", ".codex/skills"],
    "claude_code": [".claude/skills", ".agents/skills"],
    "cursor": [".cursor/skills", ".agents/skills"],
    "gemini_cli": [".gemini/skills", ".agents/skills"],
    "unknown": [".agents/skills", ".agent/skills", ".claude/skills", ".codex/skills", ".cursor/skills", ".gemini/skills"],
}


def _configure_std_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):
            pass


def detect_agent(explicit: str | None = None, env: dict[str, str] | None = None, home: Path | None = None) -> dict[str, Any]:
    """Detect the active coding agent, disclosing concrete signal names."""
    if explicit and explicit != "auto":
        normalized = explicit.lower().replace("-", "_")
        aliases = {"agy": "antigravity-cli", "antigravity_cli": "antigravity-cli", "claude": "claude_code", "gemini": "gemini_cli", "gemini_cli": "gemini_cli", "all": "unknown"}
        return {"agent": aliases.get(normalized, explicit), "detected_by": "explicit"}
    environ = env if env is not None else os.environ
    for agent, names in SIGNAL_GROUPS:
        hits = [name for name in names if name in environ]
        if hits:
            return {"agent": agent, "detected_by": "env", "signals": hits}
    result: dict[str, Any] = {"agent": "unknown", "detected_by": "fallback", "signals": []}
    root = home if home is not None else Path.home()
    hints = [("claude_code", ".claude"), ("codex", ".codex"), ("gemini_cli", ".gemini"), ("cursor", ".cursor")]
    result["hint_agents"] = [agent for agent, dirname in hints if (root / dirname).exists()]
    return result


def _to_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool): return value
    if isinstance(value, int): return value != 0
    if isinstance(value, str):
        v = value.strip().lower()
        if v in {"true", "yes", "on", "1"}: return True
        if v in {"false", "no", "off", "0"}: return False
    return default


def _strip_line_comment(text: str) -> str:
    quote = None
    escaped = False
    for i, char in enumerate(text):
        if escaped:
            escaped = False
            continue
        if char == "\\" and quote == '"':
            escaped = True
        elif quote:
            if char == quote: quote = None
        elif char in ('"', "'"):
            quote = char
        elif char == "#" and (i == 0 or text[i - 1].isspace()):
            return text[:i].rstrip()
    return text.rstrip()


def _strip_quotes(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    return value


def _parse_scalar(raw: str) -> Any:
    text = raw.strip()
    if not text:
        return ""
    lower = text.lower()
    if lower == "true":
        return True
    if lower == "false":
        return False
    if lower in ("null", "~"):
        return None
    if text.startswith("[") and text.endswith("]"):
        inner = text[1:-1]
        parts, buf, quote, escaped = [], [], None, False
        for char in inner:
            if escaped: buf.append(char); escaped = False; continue
            if char == "\\" and quote == '"': escaped = True; buf.append(char); continue
            if quote:
                if char == quote: quote = None
            elif char in ('"', "'"): quote = char
            if char == "," and quote is None:
                parts.append("".join(buf)); buf = []; continue
            buf.append(char)
        parts.append("".join(buf))
        return [_strip_quotes(part.strip()) for part in parts if part.strip()]
    return _strip_quotes(text)


def parse_frontmatter(content: str) -> dict[str, Any]:
    """Parse a useful YAML frontmatter subset without third-party dependencies."""
    lines = content.lstrip("\ufeff").splitlines()
    if not lines or lines[0].strip() != "---": return {}
    end_idx = next((i for i in range(1, min(len(lines), 200)) if lines[i].strip() in ("---", "...")), None)
    fallback_warning = False
    if end_idx is None:
        end_idx = next((i for i in range(1, len(lines)) if lines[i].strip() in ("---", "...")), None)
        fallback_warning = end_idx is not None
    if end_idx is None: return {}
    fm_lines = lines[1:end_idx]
    result: dict[str, Any] = {}
    i = 0
    while i < len(fm_lines):
        raw_line = fm_lines[i]
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            i += 1; continue
        match = re.match(r"^([A-Za-z0-9_.-]+)\s*:\s*(.*)$", raw_line)
        if not match:
            i += 1; continue
        key, rest = match.group(1), _strip_line_comment(match.group(2).strip())
        block = re.match(r"^([>|])(?:([+-])([0-9])?|([0-9])([+-])?)?$", rest)
        if block:
            style = block.group(1)
            chomp = block.group(2) or block.group(5) or ""
            indent_hint = block.group(3) or block.group(4) or ""
            i += 1
            body: list[str] = []
            base_indent: int | None = None
            while i < len(fm_lines):
                nxt = fm_lines[i]
                if not nxt.strip():
                    body.append("")
                    i += 1
                    continue
                nindent = len(nxt) - len(nxt.lstrip(" \t"))
                if nindent == 0:
                    break
                if base_indent is None:
                    base_indent = int(indent_hint) if indent_hint else nindent
                cut = min(base_indent, nindent)
                body.append(nxt[cut:])
                i += 1
            trailing_blanks = 0
            while body and body[-1] == "":
                body.pop()
                trailing_blanks += 1
            if style == ">":
                out_parts: list[str] = []
                for part in body:
                    if part == "":
                        out_parts.append("\n")
                    else:
                        if out_parts and out_parts[-1] != "\n":
                            out_parts.append(" ")
                        out_parts.append(part)
                val = "".join(out_parts)
            else:
                val = "\n".join(body)
            if chomp == "-":
                val = val.rstrip("\n")
            elif chomp == "+":
                val = (val + "\n" * (1 + trailing_blanks)) if body else ("\n" * trailing_blanks)
            else:
                val = (val + "\n") if body else ""
            result[key] = val
            continue
        if rest == "":
            items = []
            nested = {}
            i += 1
            while i < len(fm_lines):
                nxt = fm_lines[i]
                ns = nxt.strip()
                if not ns:
                    i += 1
                    continue
                if not nxt.startswith((" ", "\t")) and not ns.startswith("- "):
                    break
                if ns.startswith("- "):
                    items.append(_strip_quotes(_strip_line_comment(ns[2:])))
                else:
                    sm = re.match(r"^\s+([A-Za-z0-9_.-]+)\s*:\s*(.*)$", nxt)
                    if sm:
                        nested[sm.group(1)] = _parse_scalar(_strip_line_comment(sm.group(2)))
                i += 1
            result[key] = items if items else (nested if nested else "")
            continue
        # Simple unquoted continuation lines (never swallow nested maps or list items)
        vals = [rest]
        j = i + 1
        while (
            j < len(fm_lines)
            and fm_lines[j].strip()
            and fm_lines[j].startswith((" ", "\t"))
            and not re.match(r"^\s*-\s", fm_lines[j])
            and not re.match(r"^\s+[A-Za-z0-9_.-]+\s*:", fm_lines[j])
        ):
            vals.append(_strip_line_comment(fm_lines[j].strip()))
            j += 1
        result[key] = _parse_scalar(" ".join(vals))
        i = j
    return result


def _is_forbidden_path(path: Path) -> bool:
    checks = [path]
    try: checks.append(path.resolve())
    except OSError: pass
    for candidate in checks:
        name = candidate.name.lower()
        if name in FORBIDDEN_FILENAMES or name in {"credentials.json", "tokens.json", "secrets.json", "oauth.json"} or name.startswith(".env") or candidate.suffix.lower() in {".key", ".pem", ".p12", ".pfx"}:
            return True
    return False


def _safe_read_text(
    path: Path,
    warnings: list[str],
    max_lines: int | None = None,
    warn_frontmatter: bool = False,
) -> str | None:
    if _is_forbidden_path(path):
        warnings.append(f"Skipped protected file: {path}")
        return None
    try:
        if path.stat().st_size > MAX_READ_BYTES:
            warnings.append(f"Skipped oversized file: {path}")
            return None
        text = path.read_text(encoding="utf-8", errors="replace")
        if max_lines is not None:
            lines = text.splitlines(keepends=True)
            if len(lines) > max_lines:
                first = lines[0].lstrip("\ufeff").strip() if lines else ""
                if warn_frontmatter and first == "---" and not any(line.strip() in ("---", "...") for line in lines[1:max_lines]):
                    warnings.append("frontmatter exceeds 200 lines; full file read")
                    return text
                return "".join(lines[:max_lines])
        return text
    except PermissionError:
        warnings.append(f"Permission denied reading {path}")
    except OSError as exc:
        warnings.append(f"Cannot read {path}: {exc}")
    return None


def _safe_read_json(path: Path, warnings: list[str]) -> Any:
    raw = _safe_read_text(path, warnings)
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        warnings.append(f"Invalid JSON in {path}: {exc}")
        return None


def _find_repo_ancestors(cwd: Path) -> list[Path]:
    """Return directories from cwd up to git root (inclusive), highest priority first."""
    resolved = cwd.resolve()
    ancestors: list[Path] = []
    current = resolved
    while True:
        ancestors.append(current)
        if (current / ".git").exists():
            break
        parent = current.parent
        if parent == current:
            # No .git found; limit workspace traversal to cwd only to avoid scanning drive root.
            return [resolved]
        current = parent
    return ancestors


def _resolve_config_path(raw_path: str, base_dir: Path, repo_root: Path, home: Path) -> Path:
    if raw_path.startswith("~/") or raw_path.startswith("~\\"):
        return (home / raw_path[2:]).expanduser()
    candidate = Path(raw_path)
    if candidate.is_absolute():
        return candidate
    rel_to_base = (base_dir / raw_path).resolve()
    if rel_to_base.exists():
        return rel_to_base
    return (repo_root / raw_path).resolve()


def _matches_any_pattern(name: str, patterns: list[str]) -> bool:
    for pat in patterns:
        try:
            if re.fullmatch(pat, name) or pat == name:
                return True
        except re.error:
            if pat == name:
                return True
    return False


def _expand_skills_json(
    json_path: Path,
    repo_root: Path,
    home: Path,
    warnings: list[str],
    visited: set[Path] | None = None,
) -> list[tuple[Path, list[str], list[str]]]:
    """Resolve skills.json entries and inherits recursively without loops."""
    seen = visited if visited is not None else set()
    try:
        canon = json_path.resolve()
    except OSError:
        canon = json_path
    if canon in seen or not json_path.is_file():
        return []
    seen.add(canon)

    data = _safe_read_json(json_path, warnings)
    if not isinstance(data, dict):
        return []

    dot_parent = json_path.parent.parent if json_path.parent.name.startswith((".", "_")) else json_path.parent
    top_excludes = [str(x) for x in data.get("exclude", []) if isinstance(x, str)]
    resolved_dirs: list[tuple[Path, list[str], list[str]]] = []

    for inh in data.get("inherits", []):
        if not isinstance(inh, dict) or not inh.get("path"):
            continue
        inh_path = _resolve_config_path(str(inh["path"]), dot_parent, repo_root, home)
        inc = [str(x) for x in inh.get("include_only", []) if isinstance(x, str)]
        exc = top_excludes + [str(x) for x in inh.get("exclude", []) if isinstance(x, str)]
        for dir_path, sub_inc, sub_exc in _expand_skills_json(inh_path, repo_root, home, warnings, seen):
            merged_inc = ([inc] + sub_inc) if inc else sub_inc
            resolved_dirs.append((dir_path, merged_inc, exc + sub_exc))

    for entry in data.get("entries", []):
        if not isinstance(entry, dict) or not entry.get("path"):
            continue
        entry_dir = _resolve_config_path(str(entry["path"]), dot_parent, repo_root, home)
        inc = [str(x) for x in entry.get("include_only", []) if isinstance(x, str)]
        exc = top_excludes + [str(x) for x in entry.get("exclude", []) if isinstance(x, str)]
        resolved_dirs.append((entry_dir, [inc] if inc else [], exc))

    return resolved_dirs


def _classify_skill(fm: dict[str, Any], dir_name: str, scope: str, path: Path, agent: str) -> dict[str, Any]:
    name = str(fm.get("name") or dir_name).strip()
    description = str(fm.get("description") or "").strip()
    disable_model = _to_bool(fm.get("disable-model-invocation"), False)
    user_invocable = _to_bool(fm.get("user-invocable"), True)
    disable_slash = _to_bool(fm.get("disable-slash-command"), False)

    if disable_model and not user_invocable:
        mode = "disabled"
    elif disable_model:
        mode = "manual-only"
    elif not user_invocable:
        mode = "agent-only"
    else:
        mode = "auto"

    if not user_invocable or disable_slash:
        syntax = "(auto-triggered only)"
    elif agent == "codex":
        syntax = f"${name} (or /{name})"
    else:
        syntax = f"/{name}"

    self_by_name = name.lower() == SELF_SKILL_NAME
    self_by_path = False
    try:
        self_by_path = path.resolve().parent == Path(__file__).resolve().parent.parent
    except OSError:
        self_by_path = False

    return {
        "name": name,
        "description": description,
        "invocation_mode": mode,
        "disable_model_invocation": disable_model,
        "user_invocable": bool(user_invocable),
        "invocation_syntax": syntax,
        "scope": scope,
        "path": str(path),
        "is_self": self_by_name or self_by_path,
    }


def _scan_skill_dir(
    root_dir: Path,
    scope: str,
    agent: str,
    warnings: list[str],
    include_only: list[list[str]] | list[str] | None = None,
    exclude: list[str] | None = None,
) -> list[dict[str, Any]]:
    if not root_dir.is_dir():
        return []
    inc = include_only or []
    inc_groups: list[list[str]] = inc if (inc and isinstance(inc[0], list)) else ([inc] if inc else [])  # type: ignore[assignment]
    exc = exclude or []
    found: list[dict[str, Any]] = []

    try:
        children = sorted(root_dir.iterdir(), key=lambda p: p.name.lower())
    except PermissionError:
        warnings.append(f"Permission denied listing {root_dir}")
        return []
    except OSError as exc_err:
        warnings.append(f"Cannot list {root_dir}: {exc_err}")
        return []

    for child in children:
        if not child.is_dir():
            continue
        cname = child.name
        if cname.startswith("."):
            continue
        if exc and _matches_any_pattern(cname, exc):
            continue
        if inc_groups and not all(_matches_any_pattern(cname, grp) for grp in inc_groups):
            continue

        skill_md = child / "SKILL.md"
        if not skill_md.is_file():
            continue
        raw = _safe_read_text(skill_md, warnings, max_lines=200, warn_frontmatter=True)
        if raw is None:
            continue
        fm = parse_frontmatter(raw)
        found.append(_classify_skill(fm, cname, scope, skill_md, agent))

    return found


def _scan_skill_subdirs(
    root: Path,
    subpath_parts: tuple[str, ...],
    scope: str,
    agent: str,
    warnings: list[str],
) -> list[dict[str, Any]]:
    if not root.is_dir():
        return []
    results: list[dict[str, Any]] = []
    try:
        children = sorted(root.iterdir(), key=lambda p: p.name.lower())
    except OSError as exc:
        warnings.append(f"Cannot list {root}: {exc}")
        return []
    for child in children:
        if not child.is_dir():
            continue
        target = child.joinpath(*subpath_parts)
        if target.is_dir():
            results.extend(_scan_skill_dir(target, scope, agent, warnings))
    return results


def _scan_plugins_dir(plugins_dir: Path, scope: str, agent: str, warnings: list[str]) -> list[dict[str, Any]]:
    if not plugins_dir.is_dir():
        return []
    results: list[dict[str, Any]] = []
    try:
        plugin_dirs = sorted(plugins_dir.iterdir(), key=lambda p: p.name.lower())
    except OSError as exc:
        warnings.append(f"Cannot list plugins in {plugins_dir}: {exc}")
        return []

    for pdir in plugin_dirs:
        if not pdir.is_dir():
            continue
        manifest = pdir / "plugin.json"
        if manifest.is_file():
            meta = _safe_read_json(manifest, warnings)
            if isinstance(meta, dict) and meta.get("disabled") is True:
                continue
        skills_sub = pdir / "skills"
        if skills_sub.is_dir():
            results.extend(_scan_skill_dir(skills_sub, scope, agent, warnings))
    return results


def discover_skills(agent: str, cwd: Path, home: Path) -> dict[str, Any]:
    """Inventory all skills visible to the active agent (auto + manual-only)."""
    warnings: list[str] = []
    ancestors = _find_repo_ancestors(cwd)
    repo_root = ancestors[-1]
    raw_candidates: list[dict[str, Any]] = []

    # 1. Workspace hierarchical skills (highest priority near cwd)
    rel_roots = WORKSPACE_SKILL_DIRS.get(agent, WORKSPACE_SKILL_DIRS["unknown"])
    for anc in ancestors:
        for rel in rel_roots:
            raw_candidates.extend(_scan_skill_dir(anc / rel, "workspace", agent, warnings))
        for dot in (".agents", ".agent"):
            sjson = anc / dot / "skills.json"
            for entry_dir, inc, exc in _expand_skills_json(sjson, repo_root, home, warnings):
                raw_candidates.extend(_scan_skill_dir(entry_dir, "workspace_config", agent, warnings, inc, exc))
            raw_candidates.extend(_scan_plugins_dir(anc / dot / "plugins", "workspace_plugin", agent, warnings))

    # 2. Global declared skills.json (Antigravity / shared)
    if agent in ("antigravity", "antigravity-cli", "unknown"):
        global_sjson = home / ".gemini" / "config" / "skills.json"
        for entry_dir, inc, exc in _expand_skills_json(global_sjson, repo_root, home, warnings):
            raw_candidates.extend(_scan_skill_dir(entry_dir, "global_config", agent, warnings, inc, exc))

    # 3. Agent global directories
    global_roots_by_agent: dict[str, list[tuple[Path, str]]] = {
        "antigravity": [
            (home / ".gemini" / "config" / "skills", "global"),
            (home / ".gemini" / "skills", "global"),
            (home / ".agents" / "skills", "global"),
        ],
        "antigravity-cli": [
            (home / ".gemini" / "config" / "skills", "global"),
            (home / ".gemini" / "skills", "global"),
            (home / ".agents" / "skills", "global"),
        ],
        "codex": [
            (home / ".codex" / "skills", "global"),
            (home / ".agents" / "skills", "global"),
        ],
        "claude_code": [
            (home / ".claude" / "skills", "global"),
            (home / ".agents" / "skills", "global"),
        ],
        "cursor": [
            (home / ".cursor" / "skills", "global"),
            (home / ".cursor" / "skills-cursor", "builtin"),
            (home / ".agents" / "skills", "global"),
        ],
        "gemini_cli": [
            (home / ".gemini" / "skills", "global"),
            (home / ".agents" / "skills", "global"),
        ],
        "unknown": [
            (home / ".agents" / "skills", "global"),
            (home / ".gemini" / "config" / "skills", "global"),
            (home / ".gemini" / "skills", "global"),
            (home / ".claude" / "skills", "global"),
            (home / ".codex" / "skills", "global"),
            (home / ".cursor" / "skills", "global"),
        ],
    }
    for gdir, scope in global_roots_by_agent.get(agent, global_roots_by_agent["unknown"]):
        raw_candidates.extend(_scan_skill_dir(gdir, scope, agent, warnings))

    # 4. Agent global plugins & built-in skills
    if agent in ("antigravity", "antigravity-cli", "unknown"):
        raw_candidates.extend(_scan_plugins_dir(home / ".gemini" / "config" / "plugins", "global_plugin", agent, warnings))
    if agent in ("antigravity", "unknown"):
        raw_candidates.extend(_scan_skill_dir(home / ".gemini" / "antigravity" / "builtin" / "skills", "builtin", agent, warnings))
    if agent == "antigravity-cli":
        raw_candidates.extend(_scan_skill_dir(home / ".gemini" / "antigravity-cli" / "builtin" / "skills", "builtin", agent, warnings))
    if agent in ("codex", "unknown"):
        raw_candidates.extend(_scan_skill_dir(home / ".codex" / "skills" / ".system", "builtin", agent, warnings))
        raw_candidates.extend(_scan_plugins_dir(home / ".codex" / "plugins", "global_plugin", agent, warnings))
    if agent in ("gemini_cli", "unknown"):
        raw_candidates.extend(_scan_skill_subdirs(home / ".gemini" / "extensions", ("skills",), "global_plugin", agent, warnings))
    if agent == "claude_code":
        installed = home / ".claude" / "plugins" / "installed_plugins.json"
        if installed.is_file():
            pdata = _safe_read_json(installed, warnings)
            if isinstance(pdata, dict) and isinstance(pdata.get("plugins"), dict):
                for entries in pdata["plugins"].values():
                    if not isinstance(entries, list):
                        continue
                    for item in entries:
                        ip = item.get("installPath") if isinstance(item, dict) else None
                        if ip:
                            raw_candidates.extend(_scan_skill_dir(Path(ip) / "skills", "global_plugin", agent, warnings))

    # Deduplicate by skill name (first seen wins per precedence) and resolved path
    seen_names: dict[str, str] = {}
    seen_paths: set[str] = set()
    deduped: list[dict[str, Any]] = []
    shadowed: list[dict[str, str]] = []
    for item in raw_candidates:
        try:
            canon_path = str(Path(item["path"]).resolve())
        except OSError:
            canon_path = item["path"]
        if canon_path in seen_paths:
            continue
        key = item["name"].lower()
        if key in seen_names:
            if len(shadowed) < 50:
                shadowed.append({
                    "name": item["name"],
                    "path": item["path"],
                    "shadowed_by": seen_names[key],
                })
            continue
        seen_names[key] = item["path"]
        seen_paths.add(canon_path)
        deduped.append(item)

    counts = {
        "total": len([s for s in deduped if not s["is_self"]]),
        "auto": len([s for s in deduped if not s["is_self"] and s["invocation_mode"] in ("auto", "agent-only")]),
        "manual_only": len([s for s in deduped if not s["is_self"] and s["invocation_mode"] == "manual-only"]),
    }

    return {
        "agent": agent,
        "counts": counts,
        "skills": deduped,
        "shadowed": shadowed,
        "warnings": warnings,
    }


def _parse_simple_toml(text: str) -> dict[str, Any]:
    """Parse top-level scalar TOML keys when Python < 3.11 lacks tomllib."""
    if tomllib is not None:
        return tomllib.loads(text)
    out: dict[str, Any] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("["):
            break
        stripped = _strip_line_comment(stripped)
        m = re.match(r'^([A-Za-z0-9_]+)\s*=\s*(.+)$', stripped)
        if m: out[m.group(1)] = _parse_scalar(m.group(2))
    return out


def _read_user_profile(home: Path, warnings: list[str]) -> tuple[Path, dict[str, Any] | None]:
    profile_path = home / ".agents" / "guide" / "models.json"
    if not profile_path.is_file():
        return profile_path, None
    data = _safe_read_json(profile_path, warnings)
    return profile_path, data if isinstance(data, dict) else None


def _normalize_profile_models(entries: Any) -> list[dict[str, Any]]:
    models: list[dict[str, Any]] = []
    if not isinstance(entries, list):
        return models
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        mid = str(entry.get("id") or entry.get("slug") or entry.get("display_name") or "").strip()
        if not mid:
            continue
        levels = entry.get("reasoning_levels") or entry.get("supported_reasoning_levels") or []
        models.append({
            "id": mid,
            "display_name": str(entry.get("display_name") or mid),
            "aliases": [str(a) for a in entry.get("aliases", []) if a],
            "reasoning_levels": [str(lvl) for lvl in levels if lvl],
            "default_reasoning_level": entry.get("default_reasoning_level"),
            "source": "user_profile",
            "notes": entry.get("notes", ""),
        })
    return models


def _probe_codex_models(home: Path, warnings: list[str]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    codex_dir = home / ".codex"
    active: dict[str, Any] = {}
    catalog_paths = [codex_dir / "models_cache.json"]

    cfg_path = codex_dir / "config.toml"
    if cfg_path.is_file():
        raw_cfg = _safe_read_text(cfg_path, warnings)
        if raw_cfg is not None:
            try:
                cfg = _parse_simple_toml(raw_cfg)
                if cfg.get("model"):
                    active["model"] = cfg["model"]
                if cfg.get("model_reasoning_effort"):
                    active["reasoning_effort"] = cfg["model_reasoning_effort"]
                extra_cat = cfg.get("model_catalog_json")
                if isinstance(extra_cat, str) and extra_cat.strip():
                    p = Path(extra_cat)
                    catalog_paths.append(p if p.is_absolute() else codex_dir / p)
            except Exception as exc:  # pragma: no cover - defensive
                warnings.append(f"Cannot parse {cfg_path}: {exc}")

    by_slug: dict[str, dict[str, Any]] = {}
    for cpath in catalog_paths:
        if not cpath.is_file():
            continue
        data = _safe_read_json(cpath, warnings)
        if not isinstance(data, dict) or not isinstance(data.get("models"), list):
            continue
        for m in data["models"]:
            if not isinstance(m, dict):
                continue
            slug = str(m.get("slug") or m.get("id") or "").strip()
            if not slug:
                continue
            if m.get("visibility") == "hide" and slug != active.get("model"):
                continue
            levels_raw = m.get("supported_reasoning_levels") or []
            levels = [
                str(lvl["effort"]) if isinstance(lvl, dict) and "effort" in lvl else str(lvl)
                for lvl in levels_raw
            ]
            candidate = {
                "id": slug,
                "display_name": str(m.get("display_name") or slug),
                "aliases": [],
                "reasoning_levels": levels,
                "default_reasoning_level": m.get("default_reasoning_level"),
                "context_window": m.get("context_window"),
                "description": m.get("description", ""),
                "source": cpath.name,
            }
            if slug not in by_slug or (not by_slug[slug]["reasoning_levels"] and levels):
                by_slug[slug] = candidate

    return list(by_slug.values()), active


def _probe_antigravity_cli_models(home: Path, warnings: list[str]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    settings_path = home / ".gemini" / "antigravity-cli" / "settings.json"
    if not settings_path.is_file():
        return [], {}
    data = _safe_read_json(settings_path, warnings)
    if not isinstance(data, dict):
        return [], {}

    active: dict[str, Any] = {}
    if data.get("model"):
        active["model"] = data["model"]
    custom = (data.get("customModelsConfig") or {}).get("customModels") or {}
    models: list[dict[str, Any]] = []
    if isinstance(custom, dict):
        for key, item in custom.items():
            if not isinstance(item, dict):
                continue
            mname = str(item.get("modelName") or key)
            label = str(item.get("label") or mname)
            models.append({
                "id": key,
                "display_name": label,
                "aliases": [mname],
                "reasoning_levels": DEFAULT_EFFORT_TIERS,
                "reasoning_levels_inferred": True,
                "default_reasoning_level": "medium",
                "source": "antigravity-cli/settings.json",
            })
    return models, active


def discover_models(agent: str, home: Path) -> dict[str, Any]:
    """Discover available models and reasoning effort levels without hallucinating."""
    warnings: list[str] = []
    profile_path, profile_data = _read_user_profile(home, warnings)
    profile_models: list[dict[str, Any]] = []
    profile_is_template = False
    template_count = 0
    if profile_data:
        flag = profile_data.get("is_template")
        profile_is_template = (flag is not False) and (profile_data.get("agents") == STARTER_AGENTS)
        agents_map = profile_data.get("agents") if isinstance(profile_data.get("agents"), dict) else profile_data
        if isinstance(agents_map, dict):
            template_count = sum(len(v) for v in agents_map.values() if isinstance(v, list))
            profile_models = _normalize_profile_models(agents_map.get(agent))

    probed_models: list[dict[str, Any]] = []
    active: dict[str, Any] = {}
    coverage = "profile_required"

    if agent == "codex":
        probed_models, active = _probe_codex_models(home, warnings)
        if probed_models or profile_models:
            coverage = "complete"
    elif agent == "antigravity-cli":
        probed_models, active = _probe_antigravity_cli_models(home, warnings)
        if profile_models:
            coverage = "complete"
        elif probed_models:
            coverage = "partial"
    elif agent == "claude_code":
        settings_path = home / ".claude" / "settings.json"
        if settings_path.is_file():
            sdata = _safe_read_json(settings_path, warnings)
            if isinstance(sdata, dict):
                if sdata.get("model"):
                    active["model"] = sdata["model"]
                if sdata.get("alwaysThinkingEnabled") is True:
                    active["thinking_enabled"] = True
        coverage = "complete" if profile_models else "profile_required"
    else:
        coverage = "complete" if profile_models else "profile_required"

    # Merge probed + confirmed user profile; starter examples are never candidates.
    if profile_is_template:
        if probed_models: coverage = "partial"
        else: coverage = "profile_required"
        warnings.append("models.json is the unconfirmed starter template; edit it (or set is_template=false) before treating its models as available.")
        profile_models = []
    merged: dict[str, dict[str, Any]] = {}
    for m in probed_models:
        merged[m["id"]] = m
    for pm in profile_models:
        if pm["id"] in merged:
            merged[pm["id"]].update({k: v for k, v in pm.items() if v})
        else:
            merged[pm["id"]] = pm

    return {
        "agent": agent,
        "coverage": coverage,
        "active": active,
        "profile_path": str(profile_path),
        "profile_exists": profile_path.is_file(),
        "profile_is_template": profile_is_template,
        "profile_template_model_count": template_count,
        "available_profile_agents": sorted((profile_data.get("agents") or {}).keys()) if agent == "unknown" and isinstance(profile_data, dict) and isinstance(profile_data.get("agents"), dict) else [],
        "models": list(merged.values()),
        "warnings": warnings,
    }


def write_starter_profile(home: Path, overwrite: bool = False) -> Path:
    """Create ~/.agents/guide/models.json template outside skill dir."""
    profile_path = home / ".agents" / "guide" / "models.json"
    if profile_path.exists() and not overwrite:
        return profile_path
    profile_path.parent.mkdir(parents=True, exist_ok=True)
    starter = {
        "schema_version": 1,
        "is_template": True,
        "note": "List only models and reasoning levels actually enabled in your agent UI.",
        "agents": STARTER_AGENTS,
    }
    profile_path.write_text(json.dumps(starter, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return profile_path


_IGNORED_TOP_LEVEL = frozenset({
    ".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".idea", ".vscode",
})


def _strip_md(text: str) -> str:
    cleaned = re.sub(r"!\[[^\]]*\]\([^)]+\)", "", text)
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", cleaned)
    cleaned = re.sub(r"[`*_~]+", "", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def discover_context(cwd: Path) -> dict[str, Any]:
    """Inspect workspace docs, manifests, layout, and git status without running build/test commands."""
    root = cwd.resolve()
    warnings: list[str] = []

    guide_docs: list[dict[str, Any]] = []
    for doc_name in ("AGENTS.md", "CLAUDE.md", "README.md"):
        doc_path = root / doc_name
        if not doc_path.is_file():
            continue
        raw = _safe_read_text(doc_path, warnings, max_lines=30)
        if raw is None:
            continue
        headings: list[str] = []
        summary = ""
        in_fence = False
        for line in raw.splitlines():
            s = line.strip()
            if s.startswith("```"):
                in_fence = not in_fence
                continue
            if in_fence or not s:
                continue
            if s.startswith("#"):
                if len(headings) < 10:
                    h = _strip_md(s.lstrip("#").strip())
                    if h:
                        headings.append(h)
            elif not summary and not re.fullmatch(r"[-=*_]{3,}", s):
                cand = _strip_md(s)
                if cand:
                    summary = cand[:280]
        guide_docs.append({"path": str(doc_path), "headings": headings, "summary": summary})

    manifests: list[dict[str, Any]] = []
    seen_commands: set[str] = set()
    total_commands = 0

    def add_cmd(bucket: list[dict[str, str]], command: str, source: Path) -> None:
        nonlocal total_commands
        if total_commands >= 6 or command in seen_commands:
            return
        seen_commands.add(command)
        bucket.append({"command": command, "source": str(source)})
        total_commands += 1

    pkg_path = root / "package.json"
    if pkg_path.is_file():
        pkg = _safe_read_json(pkg_path, warnings)
        if isinstance(pkg, dict):
            cmds: list[dict[str, str]] = []
            scripts = pkg.get("scripts")
            if isinstance(scripts, dict):
                for key in ("test", "lint", "build"):
                    if key in scripts:
                        add_cmd(cmds, f"npm run {key}", pkg_path)
            manifests.append({
                "path": str(pkg_path),
                "kind": "package.json",
                "name": str(pkg.get("name") or ""),
                "commands": cmds,
            })

    for py_cfg in ("pyproject.toml", "pytest.ini", "tox.ini", "setup.cfg"):
        p = root / py_cfg
        if not p.is_file():
            continue
        raw = _safe_read_text(p, warnings)
        if raw is None:
            continue
        snippet = raw[:65536]
        low = snippet.lower()
        name_m = re.search(r'^\s*name\s*=\s*["\']([^"\']+)["\']', snippet, re.MULTILINE)
        cmds = []
        if "pytest" in low:
            add_cmd(cmds, "python -m pytest", p)
        if "unittest" in low:
            add_cmd(cmds, "python -m unittest discover -s tests", p)
        if "ruff" in low:
            add_cmd(cmds, "ruff check .", p)
        if "mypy" in low:
            add_cmd(cmds, "mypy .", p)
        manifests.append({
            "path": str(p),
            "kind": py_cfg,
            "name": name_m.group(1) if name_m else "",
            "commands": cmds,
        })

    cargo_path = root / "Cargo.toml"
    if cargo_path.is_file():
        raw = _safe_read_text(cargo_path, warnings) or ""
        name_m = re.search(r'^\s*name\s*=\s*["\']([^"\']+)["\']', raw[:65536], re.MULTILINE)
        cmds = []
        add_cmd(cmds, "cargo test", cargo_path)
        add_cmd(cmds, "cargo build", cargo_path)
        manifests.append({"path": str(cargo_path), "kind": "Cargo.toml", "name": name_m.group(1) if name_m else "", "commands": cmds})

    gomod_path = root / "go.mod"
    if gomod_path.is_file():
        raw = _safe_read_text(gomod_path, warnings) or ""
        mod_m = re.search(r"^\s*module\s+(\S+)", raw[:65536], re.MULTILINE)
        cmds = []
        add_cmd(cmds, "go test ./...", gomod_path)
        add_cmd(cmds, "go build ./...", gomod_path)
        manifests.append({"path": str(gomod_path), "kind": "go.mod", "name": mod_m.group(1) if mod_m else "", "commands": cmds})

    pom_path = root / "pom.xml"
    if pom_path.is_file():
        cmds = []
        add_cmd(cmds, "mvn test", pom_path)
        add_cmd(cmds, "mvn -q package", pom_path)
        manifests.append({"path": str(pom_path), "kind": "pom.xml", "name": "", "commands": cmds})

    for gradle_name in ("build.gradle", "build.gradle.kts"):
        gp = root / gradle_name
        if gp.is_file():
            cmds = []
            add_cmd(cmds, "gradle test", gp)
            add_cmd(cmds, "gradle build", gp)
            manifests.append({"path": str(gp), "kind": gradle_name, "name": "", "commands": cmds})

    make_path = root / "Makefile"
    if make_path.is_file():
        raw = _safe_read_text(make_path, warnings) or ""
        cmds = []
        for target in ("test", "lint", "build"):
            if re.search(rf"^{target}\s*:", raw[:65536], re.MULTILINE):
                add_cmd(cmds, f"make {target}", make_path)
        manifests.append({"path": str(make_path), "kind": "Makefile", "name": "", "commands": cmds})

    tests_dir = root / "tests"
    has_test_cmd = any("test" in c for c in seen_commands)
    if tests_dir.is_dir() and not has_test_cmd:
        has_unittest = (tests_dir / "__init__.py").is_file() or any(tests_dir.glob("test_*.py"))
        cmds = []
        add_cmd(
            cmds,
            "python -m unittest discover -s tests" if has_unittest else "python -m pytest",
            tests_dir,
        )
        if cmds:
            manifests.append({"path": str(tests_dir), "kind": "tests/", "name": "", "commands": cmds})

    dirs: list[str] = []
    files: list[str] = []
    try:
        for entry in sorted(root.iterdir(), key=lambda p: p.name.lower()):
            if entry.name.startswith(".") or entry.name in _IGNORED_TOP_LEVEL:
                continue
            if entry.is_dir():
                if len(dirs) < 30:
                    dirs.append(entry.name)
            else:
                if len(files) < 30:
                    files.append(entry.name)
    except OSError as exc:
        warnings.append(f"Cannot list workspace root {root}: {exc}")

    git_info: dict[str, Any] = {"available": False, "entries": [], "truncated": False, "error": None}
    try:
        proc = subprocess.run(
            ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "status", "--short"],
            cwd=str(root),
            timeout=2,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
        if proc.returncode == 0:
            lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
            git_info = {
                "available": True,
                "entries": lines[:30],
                "truncated": len(lines) > 30,
                "error": None,
            }
        else:
            git_info["error"] = "not a git repository"
    except FileNotFoundError:
        git_info["error"] = "git not installed"
    except subprocess.TimeoutExpired:
        git_info["error"] = "git status timed out"
    except OSError as exc:
        git_info["error"] = str(exc)

    return {
        "root": str(root),
        "guide_docs": guide_docs,
        "manifests": manifests,
        "top_level": {"dirs": dirs, "files": files},
        "git": git_info,
    }


def _lexical_tokens(text: str) -> set[str]:
    low = (text or "").lower()
    tokens: set[str] = set(re.findall(r"[a-z0-9]+", low))
    for run in re.findall(r"[\u4e00-\u9fff]+", low):
        if len(run) == 1:
            tokens.add(run)
        else:
            for i in range(len(run) - 1):
                tokens.add(run[i : i + 2])
    return tokens


def rank_skills_for_task(skills_payload: dict[str, Any], task: str) -> dict[str, Any]:
    """Annotate top-8 positively matching skills with relevance_rank/relevance_score without dropping any skill."""
    task_tokens = _lexical_tokens(task)
    norm_task = re.sub(r"\s+", " ", (task or "").strip().lower())
    skills = skills_payload.get("skills") or []
    scored: list[tuple[int, str, dict[str, Any]]] = []
    for skill in skills:
        if skill.get("is_self"):
            continue
        name = str(skill.get("name") or "")
        desc = str(skill.get("description") or "")
        name_tokens = _lexical_tokens(name)
        desc_tokens = _lexical_tokens(desc)
        score = 0
        for tok in task_tokens:
            if tok in name_tokens:
                score += 3
            if tok in desc_tokens:
                score += 1
        if norm_task and norm_task in re.sub(r"\s+", " ", desc.lower()):
            score += 2
        if score > 0:
            scored.append((score, name.lower(), skill))
    scored.sort(key=lambda item: (-item[0], item[1]))
    for rank, (score, _, skill) in enumerate(scored[:8], start=1):
        skill["relevance_rank"] = rank
        skill["relevance_score"] = score
    return skills_payload


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 3)].rstrip() + "..."


def compact_payload(payload: dict[str, Any], has_task: bool = False) -> dict[str, Any]:
    """Project discovery payload to a compact high-signal shape while keeping every skill path."""
    out: dict[str, Any] = {}
    if "agent_detection" in payload:
        out["agent_detection"] = payload["agent_detection"]
    if "skills" in payload:
        s = payload["skills"]
        proj_skills: list[dict[str, Any]] = []
        for item in s.get("skills") or []:
            if item.get("is_self"):
                continue
            desc = str(item.get("description") or "")
            rank = item.get("relevance_rank")
            if has_task:
                desc_out = desc if (rank is not None and rank <= 8) else _truncate(desc, 100)
            else:
                desc_out = _truncate(desc, 200)
            entry: dict[str, Any] = {
                "name": item["name"],
                "mode": item["invocation_mode"],
                "syntax": item["invocation_syntax"],
                "scope": item["scope"],
                "desc": desc_out,
                "path": item["path"],
            }
            if rank is not None:
                entry["relevance_rank"] = rank
                entry["relevance_score"] = item.get("relevance_score")
            proj_skills.append(entry)
        skills_out: dict[str, Any] = {
            "agent": s.get("agent"),
            "counts": s.get("counts"),
            "skills": proj_skills,
            "warnings": s.get("warnings") or [],
        }
        if s.get("shadowed"):
            skills_out["shadowed"] = s["shadowed"][:20]
        out["skills"] = skills_out
    if "models" in payload:
        m = payload["models"]
        proj_models = [
            {
                "id": item.get("id"),
                "display_name": item.get("display_name"),
                "reasoning_levels": item.get("reasoning_levels"),
                "default_reasoning_level": item.get("default_reasoning_level"),
                "source": item.get("source"),
            }
            for item in (m.get("models") or [])
        ]
        out["models"] = {
            "agent": m.get("agent"),
            "coverage": m.get("coverage"),
            "active": m.get("active"),
            "profile_exists": m.get("profile_exists"),
            "profile_is_template": m.get("profile_is_template"),
            "profile_template_model_count": m.get("profile_template_model_count"),
            "available_profile_agents": m.get("available_profile_agents"),
            "models": proj_models,
            "warnings": m.get("warnings") or [],
        }
    if "workspace_context" in payload:
        out["workspace_context"] = payload["workspace_context"]
    return out


def main(argv: list[str] | None = None) -> int:
    _configure_std_streams()
    parser = argparse.ArgumentParser(description="Discover active agent skills and available models.")
    parser.add_argument("--agent", default="auto", help="Target agent (auto, all, antigravity, antigravity-cli, codex, claude_code, cursor, gemini_cli)")
    parser.add_argument("--cwd", default=".", help="Workspace directory")
    parser.add_argument("--home", default=None, help="Override home directory (primarily for tests)")
    parser.add_argument("--skills", action="store_true", help="Discover skills (auto + manual-only)")
    parser.add_argument("--models", action="store_true", help="Discover available models and reasoning levels")
    parser.add_argument("--all", action="store_true", help="Discover both skills and models (default if neither flag passed)")
    parser.add_argument("--init-profile", action="store_true", help="Create starter ~/.agents/guide/models.json if absent")
    parser.add_argument("--context", action="store_true", help="Inspect workspace files without executing commands")
    parser.add_argument("--compact", action="store_true", help="Emit a compact high-signal projection")
    parser.add_argument("--task", default=None, help="Task text used to rank skill relevance")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)
    home = Path(args.home).expanduser() if args.home else Path.home()
    cwd = Path(args.cwd).resolve()

    if args.init_profile:
        p0 = home / ".agents" / "guide" / "models.json"
        existed = p0.exists()
        p = write_starter_profile(home)
        if args.json:
            print(json.dumps({"profile_path": str(p), "created": not existed}, ensure_ascii=False))
        else:
            print(f"Profile {'already exists' if existed else 'created'} at {p}")
        return 0

    run_skills = args.skills or args.all or (not args.skills and not args.models)
    run_models = args.models or args.all or (not args.skills and not args.models)

    agent_info = detect_agent(args.agent, home=home)
    agent = agent_info["agent"]

    payload: dict[str, Any] = {"agent_detection": agent_info}
    if run_skills:
        skills_data = discover_skills(agent, cwd, home)
        if args.task:
            rank_skills_for_task(skills_data, args.task)
        payload["skills"] = skills_data
    if run_models:
        payload["models"] = discover_models(agent, home)
    if args.context:
        payload["workspace_context"] = discover_context(cwd)

    if args.compact:
        output_payload = compact_payload(payload, has_task=bool(args.task))
    else:
        output_payload = payload

    if args.json:
        if args.compact:
            print(json.dumps(output_payload, ensure_ascii=False, separators=(",", ":")))
        else:
            print(json.dumps(output_payload, indent=2, ensure_ascii=False))
    else:
        print(f"Agent: {agent} ({agent_info['detected_by']})")
        if "skills" in payload:
            s = payload["skills"]
            print(f"Skills: {s['counts']['total']} total ({s['counts']['auto']} auto, {s['counts']['manual_only']} manual-only)")
        if "models" in payload:
            m = payload["models"]
            print(f"Models: {len(m['models'])} found (coverage: {m['coverage']})")
        if "workspace_context" in payload:
            wc = payload["workspace_context"]
            print(f"Workspace: {wc['root']} (git={'ok' if wc['git']['available'] else 'unavailable'}, manifests={len(wc['manifests'])})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
