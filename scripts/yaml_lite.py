"""Minimal YAML-subset parser (M7, WS-A).

The project has no PyYAML dependency (requirements.txt is stdlib +
Pillow + piper + requests + pytest only), and the style system needs
nested YAML (``config/styles/*.yaml``). This module parses the small
subset the project actually writes:

- nested mappings by indentation (2 spaces)
- sequences with ``- `` items (scalars or mappings)
- scalars: quoted strings, ints, floats, booleans, null
- inline lists ``[a, b]`` and inline maps ``{k: v}``
- ``#`` comments and blank lines

It is deliberately NOT a general YAML parser. Anything it cannot
parse raises ``ValueError`` with the line number, instead of silently
misreading a style definition.
"""
from __future__ import annotations

from pathlib import Path


def _scalar(text: str):
    text = text.strip()
    if text in ("", "~", "null", "Null", "NULL"):
        return None
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        return text[1:-1]
    if text.startswith("[") and text.endswith("]"):
        inner = text[1:-1].strip()
        if not inner:
            return []
        return [_scalar(item) for item in _split_top_level(inner)]
    if text.startswith("{") and text.endswith("}"):
        inner = text[1:-1].strip()
        out = {}
        if inner:
            for item in _split_top_level(inner):
                k, _, v = item.partition(":")
                out[k.strip().strip("'\"")] = _scalar(v)
        return out
    low = text.lower()
    if low in ("true", "yes"):
        return True
    if low in ("false", "no"):
        return False
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        pass
    return text


def _split_top_level(text: str) -> list[str]:
    parts, depth, cur, quote = [], 0, "", None
    for ch in text:
        if quote:
            cur += ch
            if ch == quote:
                quote = None
            continue
        if ch in ("'", '"'):
            quote, cur = ch, cur + ch
        elif ch in ("[", "{"):
            depth, cur = depth + 1, cur + ch
        elif ch in ("]", "}"):
            depth, cur = depth - 1, cur + ch
        elif ch == "," and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    if cur.strip():
        parts.append(cur)
    return parts


def _strip_comment(line: str) -> str:
    # A '#' starts a comment only when preceded by whitespace or at start,
    # so hex colours like #F59E0B (quoted in our files) survive.
    in_quote = None
    for i, ch in enumerate(line):
        if in_quote:
            if ch == in_quote:
                in_quote = None
        elif ch in ("'", '"'):
            in_quote = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            return line[:i]
    return line


def parse_yaml(text: str) -> dict:
    """Parse the supported YAML subset into a dict (top level must be a map)."""
    lines = []
    for lineno, raw in enumerate(text.splitlines(), 1):
        if "\t" in raw[: len(raw) - len(raw.lstrip())]:
            raise ValueError(f"line {lineno}: tabs are not allowed for indentation")
        stripped = _strip_comment(raw).rstrip()
        if not stripped.strip():
            continue
        lines.append((len(stripped) - len(stripped.lstrip(" ")), stripped.strip(), lineno))
    if not lines:
        return {}
    data, _ = _parse_block(lines, 0, lines[0][0])
    if not isinstance(data, dict):
        raise ValueError("top-level YAML must be a mapping")
    return data


def _parse_block(lines, idx, indent):
    """Parse a block at `indent`; returns (value, next_index)."""
    if idx >= len(lines) or lines[idx][0] < indent:
        return None, idx
    if lines[idx][1].startswith("- "):
        items = []
        while idx < len(lines) and lines[idx][0] == indent and lines[idx][1].startswith("- "):
            item_text = lines[idx][1][2:].strip()
            item_indent = indent + 2
            if not item_text:
                val, idx = _parse_block(lines, idx + 1, item_indent)
                items.append(val)
            elif ":" in item_text and not item_text.startswith(("[", "{", "'", '"')):
                # Inline mapping start: "- key: value" — re-parse as a block
                # whose first line is the item text at item_indent.
                sub = [(item_indent, item_text, lines[idx][2])]
                idx += 1
                while idx < len(lines) and lines[idx][0] > indent:
                    sub.append(lines[idx])
                    idx += 1
                val, _ = _parse_block(sub, 0, item_indent)
                items.append(val)
            else:
                items.append(_scalar(item_text))
                idx += 1
        return items, idx
    mapping: dict = {}
    while idx < len(lines) and lines[idx][0] == indent:
        text, lineno = lines[idx][1], lines[idx][2]
        if text.startswith("- "):
            break
        if ":" not in text:
            raise ValueError(f"line {lineno}: expected 'key: value', got {text!r}")
        key, _, rest = text.partition(":")
        key = key.strip().strip("'\"")
        rest = rest.strip()
        idx += 1
        if rest:
            mapping[key] = _scalar(rest)
        else:
            if idx < len(lines) and lines[idx][0] > indent:
                val, idx = _parse_block(lines, idx, lines[idx][0])
                mapping[key] = val
            else:
                mapping[key] = None
    return mapping, idx


def load_yaml(path: str | Path) -> dict:
    """Load a YAML-subset file. Missing file -> {} (same as providers config)."""
    path = Path(path)
    if not path.exists():
        return {}
    return parse_yaml(path.read_text(encoding="utf-8"))


def load_flat_config(path: str | Path) -> dict:
    """Flat ``key: value`` reader (same behaviour as run_job.load_providers_config)."""
    path = Path(path)
    config: dict = {}
    if not path.exists():
        return config
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        key, _, value = line.partition(":")
        config[key.strip()] = value.strip().strip("\"'")
    return config
