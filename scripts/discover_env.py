#!/usr/bin/env python3
"""Cross-agent skill and model discovery for decide-helper.

Zero third-party dependencies (Python 3.10+ stdlib only).
Reads only non-sensitive skill frontmatter and public/cached model catalogs.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

try:
    import tomllib  # Python 3.11+
except ModuleNotFoundError:  # pragma: no cover - Python 3.10 fallback
    tomllib = None  # type: ignore[assignment]


SELF_SKILL_NAME = "decide-helper"
DEFAULT_EFFORT_TIERS = ["low", "medium", "high", "xhigh", "max"]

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


def detect_agent(explicit: str | None = None, env: dict[str, str] | None = None) -> dict[str, Any]:
    """Detect the active coding agent from CLI override or environment variables."""
    if explicit and explicit != "auto":
        normalized = explicit.lower().replace("-", "_")
        alias_map = {
            "antigravity": "antigravity",
            "antigravity_cli": "antigravity-cli",
            "agy": "antigravity-cli",
            "codex": "codex",
            "claude": "claude_code",
            "claude_code": "claude_code",
            "cursor": "cursor",
            "gemini": "gemini_cli",
            "gemini_cli": "gemini_cli",
        }
        agent = alias_map.get(normalized, explicit)
        return {"agent": agent, "detected_by": "explicit"}

    environ = env if env is not None else os.environ
    signals: list[str] = []

    if any(k in environ for k in ("ANTIGRAVITY_LS_ADDRESS", "ANTIGRAVITY_CONVERSATION_ID", "ANTIGRAVITY_PROJECT_ID")):
        signals.append("ANTIGRAVITY_* env")
        return {"agent": "antigravity", "detected_by": "env", "signals": signals}
    if any(k in environ for k in ("CODEX_HOME", "CODEX_THREAD_ID", "CODEX_CI")):
        signals.append("CODEX_* env")
        return {"agent": "codex", "detected_by": "env", "signals": signals}
    if any(k in environ for k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")):
        signals.append("CLAUDE* env")
        return {"agent": "claude_code", "detected_by": "env", "signals": signals}
    if any(k in environ for k in ("CURSOR_TRACE_ID", "CURSOR_AGENT")):
        signals.append("CURSOR_* env")
        return {"agent": "cursor", "detected_by": "env", "signals": signals}
    if "GEMINI_CLI" in environ:
        signals.append("GEMINI_CLI env")
        return {"agent": "gemini_cli", "detected_by": "env", "signals": signals}

    return {"agent": "unknown", "detected_by": "fallback", "signals": signals}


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
        inner = text[1:-1].strip()
        if not inner:
            return []
        return [_strip_quotes(part) for part in inner.split(",") if part.strip()]
    return _strip_quotes(text)


def parse_frontmatter(content: str) -> dict[str, Any]:
    """Parse YAML frontmatter from SKILL.md without third-party dependencies."""
    cleaned = content.lstrip("\ufeff")
    lines = cleaned.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}

    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() in ("---", "..."):
            end_idx = idx
            break
    if end_idx is None:
        return {}

    fm_lines = lines[1:end_idx]
    result: dict[str, Any] = {}
    i = 0
    while i < len(fm_lines):
        line = fm_lines[i]
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue

        match = re.match(r"^([A-Za-z0-9_.-]+)\s*:\s*(.*)$", line)
        if not match:
            i += 1
            continue

        key = match.group(1)
        rest = match.group(2).strip()

        # Multiline block scalars: >, >-, |, |-
        if rest in (">", ">-", "|", "|-"):
            fold = rest.startswith(">")
            block_lines: list[str] = []
            i += 1
            while i < len(fm_lines):
                nxt = fm_lines[i]
                if nxt.strip() == "":
                    block_lines.append("")
                    i += 1
                    continue
                if nxt.startswith((" ", "\t")):
                    block_lines.append(nxt.strip() if fold else nxt.lstrip(" "))
                    i += 1
                else:
                    break
            joined = " ".join(part for part in block_lines if part) if fold else "\n".join(block_lines).strip()
            result[key] = joined.strip()
            continue

        # YAML list or nested block on subsequent indented lines
        if rest == "":
            items: list[str] = []
            nested: dict[str, Any] = {}
            i += 1
            while i < len(fm_lines):
                nxt = fm_lines[i]
                nxt_stripped = nxt.strip()
                if not nxt_stripped:
                    i += 1
                    continue
                if not nxt.startswith((" ", "\t")) and not nxt_stripped.startswith("- "):
                    break
                if nxt_stripped.startswith("- "):
                    items.append(_strip_quotes(nxt_stripped[2:]))
                else:
                    sub_match = re.match(r"^\s+([A-Za-z0-9_.-]+)\s*:\s*(.*)$", nxt)
                    if sub_match:
                        nested[sub_match.group(1)] = _parse_scalar(sub_match.group(2))
                i += 1
            if items:
                result[key] = items
            elif nested:
                result[key] = nested
            else:
                result[key] = ""
            continue

        # Handle quoted multi-line string continuation if unclosed quote
        if (rest.startswith('"') and not rest.endswith('"')) or (rest.startswith("'") and not rest.endswith("'")):
            quote = rest[0]
            parts = [rest[1:]]
            i += 1
            while i < len(fm_lines):
                nxt = fm_lines[i].strip()
                if nxt.endswith(quote):
                    parts.append(nxt[:-1])
                    i += 1
                    break
                parts.append(nxt)
                i += 1
            result[key] = " ".join(p for p in parts if p).strip()
            continue

        result[key] = _parse_scalar(rest)
        i += 1

    return result


def _safe_read_text(path: Path, warnings: list[str]) -> str | None:
    if path.name.lower() in FORBIDDEN_FILENAMES:
        warnings.append(f"Skipped protected file: {path}")
        return None
    try:
        return path.read_text(encoding="utf-8", errors="replace")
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
            merged_inc = inc if inc else sub_inc
            resolved_dirs.append((dir_path, merged_inc, exc + sub_exc))

    for entry in data.get("entries", []):
        if not isinstance(entry, dict) or not entry.get("path"):
            continue
        entry_dir = _resolve_config_path(str(entry["path"]), dot_parent, repo_root, home)
        inc = [str(x) for x in entry.get("include_only", []) if isinstance(x, str)]
        exc = top_excludes + [str(x) for x in entry.get("exclude", []) if isinstance(x, str)]
        resolved_dirs.append((entry_dir, inc, exc))

    return resolved_dirs


def _classify_skill(fm: dict[str, Any], dir_name: str, scope: str, path: Path, agent: str) -> dict[str, Any]:
    name = str(fm.get("name") or dir_name).strip()
    description = str(fm.get("description") or "").strip()
    disable_model = bool(fm.get("disable-model-invocation", False))
    user_invocable = fm.get("user-invocable", True)
    if isinstance(user_invocable, str):
        user_invocable = user_invocable.lower() != "false"
    disable_slash = bool(fm.get("disable-slash-command", False))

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

    return {
        "name": name,
        "description": description,
        "invocation_mode": mode,
        "disable_model_invocation": disable_model,
        "user_invocable": bool(user_invocable),
        "invocation_syntax": syntax,
        "scope": scope,
        "path": str(path),
        "is_self": name == SELF_SKILL_NAME,
    }


def _scan_skill_dir(
    root_dir: Path,
    scope: str,
    agent: str,
    warnings: list[str],
    include_only: list[str] | None = None,
    exclude: list[str] | None = None,
) -> list[dict[str, Any]]:
    if not root_dir.is_dir():
        return []
    inc = include_only or []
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
        if cname.startswith(".") and cname not in (".", ".."):
            continue
        if exc and _matches_any_pattern(cname, exc):
            continue
        if inc and not _matches_any_pattern(cname, inc):
            continue

        skill_md = child / "SKILL.md"
        if not skill_md.is_file():
            continue
        raw = _safe_read_text(skill_md, warnings)
        if raw is None:
            continue
        fm = parse_frontmatter(raw)
        found.append(_classify_skill(fm, cname, scope, skill_md, agent))

    return found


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
    if agent in ("antigravity", "unknown"):
        raw_candidates.extend(_scan_plugins_dir(home / ".gemini" / "config" / "plugins", "global_plugin", agent, warnings))
        raw_candidates.extend(_scan_skill_dir(home / ".gemini" / "antigravity" / "builtin" / "skills", "builtin", agent, warnings))
    if agent == "antigravity-cli":
        raw_candidates.extend(_scan_skill_dir(home / ".gemini" / "antigravity-cli" / "builtin" / "skills", "builtin", agent, warnings))
    if agent == "codex":
        raw_candidates.extend(_scan_plugins_dir(home / ".codex" / "plugins", "global_plugin", agent, warnings))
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
    seen_names: set[str] = set()
    seen_paths: set[str] = set()
    deduped: list[dict[str, Any]] = []
    for item in raw_candidates:
        try:
            canon_path = str(Path(item["path"]).resolve())
        except OSError:
            canon_path = item["path"]
        key = item["name"].lower()
        if key in seen_names or canon_path in seen_paths:
            continue
        seen_names.add(key)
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
        m = re.match(r'^([A-Za-z0-9_]+)\s*=\s*(.+)$', stripped)
        if m:
            out[m.group(1)] = _parse_scalar(m.group(2))
    return out


def _read_user_profile(home: Path, warnings: list[str]) -> tuple[Path, dict[str, Any] | None]:
    profile_path = home / ".agents" / "decide-helper" / "models.json"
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
                "default_reasoning_level": "medium",
                "source": "antigravity-cli/settings.json",
            })
    return models, active


def discover_models(agent: str, home: Path) -> dict[str, Any]:
    """Discover available models and reasoning effort levels without hallucinating."""
    warnings: list[str] = []
    profile_path, profile_data = _read_user_profile(home, warnings)
    profile_models: list[dict[str, Any]] = []
    if profile_data:
        agents_map = profile_data.get("agents") if isinstance(profile_data.get("agents"), dict) else profile_data
        if isinstance(agents_map, dict):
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

    # Merge probed + user profile, preferring user profile metadata if same id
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
        "models": list(merged.values()),
        "warnings": warnings,
    }


def write_starter_profile(home: Path, overwrite: bool = False) -> Path:
    """Create ~/.agents/decide-helper/models.json template outside skill dir."""
    profile_path = home / ".agents" / "decide-helper" / "models.json"
    if profile_path.exists() and not overwrite:
        return profile_path
    profile_path.parent.mkdir(parents=True, exist_ok=True)
    starter = {
        "schema_version": 1,
        "note": "List only models and reasoning levels actually enabled in your agent UI.",
        "agents": {
            "antigravity": [
                {
                    "id": "gemini-4-hydrogen",
                    "display_name": "Gemini 4 Hydrogen",
                    "aliases": ["Gemini 4 Hydrogen"],
                    "reasoning_levels": ["low", "medium", "high", "xhigh"],
                    "notes": "Example entry - edit to match your Antigravity model selector"
                }
            ],
            "claude_code": [
                {
                    "id": "claude-sonnet-4-6",
                    "display_name": "Claude Sonnet 4.6",
                    "aliases": ["sonnet"],
                    "reasoning_levels": ["low", "medium", "high", "max"]
                }
            ]
        },
    }
    profile_path.write_text(json.dumps(starter, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return profile_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Discover active agent skills and available models.")
    parser.add_argument("--agent", default="auto", help="Target agent (auto, antigravity, antigravity-cli, codex, claude_code, cursor, gemini_cli)")
    parser.add_argument("--cwd", default=".", help="Workspace directory")
    parser.add_argument("--home", default=None, help="Override home directory (primarily for tests)")
    parser.add_argument("--skills", action="store_true", help="Discover skills (auto + manual-only)")
    parser.add_argument("--models", action="store_true", help="Discover available models and reasoning levels")
    parser.add_argument("--all", action="store_true", help="Discover both skills and models (default if neither flag passed)")
    parser.add_argument("--init-profile", action="store_true", help="Create starter ~/.agents/decide-helper/models.json if absent")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    home = Path(args.home).expanduser() if args.home else Path.home()
    cwd = Path(args.cwd).resolve()

    if args.init_profile:
        p = write_starter_profile(home)
        if args.json:
            print(json.dumps({"profile_path": str(p), "created": True}, ensure_ascii=False))
        else:
            print(f"Profile ready at {p}")
        return 0

    run_skills = args.skills or args.all or (not args.skills and not args.models)
    run_models = args.models or args.all or (not args.skills and not args.models)

    agent_info = detect_agent(args.agent)
    agent = agent_info["agent"]

    payload: dict[str, Any] = {"agent_detection": agent_info}
    if run_skills:
        payload["skills"] = discover_skills(agent, cwd, home)
    if run_models:
        payload["models"] = discover_models(agent, home)

    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(f"Agent: {agent} ({agent_info['detected_by']})")
        if "skills" in payload:
            s = payload["skills"]
            print(f"Skills: {s['counts']['total']} total ({s['counts']['auto']} auto, {s['counts']['manual_only']} manual-only)")
        if "models" in payload:
            m = payload["models"]
            print(f"Models: {len(m['models'])} found (coverage: {m['coverage']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
