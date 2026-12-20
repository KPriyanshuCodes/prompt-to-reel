"""Template content generator (M7, WS-A; C5 topic-aware) — free/local
default AI provider.

Deterministic, no network, no paid LLM: picks a domain from the topic
(``config/topics/<domain>.yaml``) and builds a valid 10-scene
storyboard from that domain's data using the locked structure (hook,
stake, promise, 5 tools, payoff, CTA) and the five tools already
verified in the M2 storyboards (ChatGPT, Notion AI, Grammarly,
Perplexity, Otter) with only their generic, already-verified
capabilities. Same tool order, same demo templates, same speakers
as storyboards/essays.json — only the content source changes: the
domain YAML is the source of truth, not a hardcoded script.

Domain files are parsed with the project's stdlib YAML-subset parser
(``scripts.yaml_lite`` — the project has no PyYAML dependency). The
storyboard schema and the renderer are untouched: every domain
produces scenes in exactly the shape the old hardcoded template
produced (``n, bg, speaker, spose, tpose, sub, sub2_at, est_dur,
demo{template, params}``, optional ``sub3/sub3_at``, ``tool`` on the
five tool scenes).

Domain selection is keyword matching on the normalized topic
(lowercase, punctuation stripped, word boundaries): domains are
checked in priority order (``priority`` in the YAML, lower first)
and the first domain with a matching keyword wins. "learning a new
language" selects ``language`` (priority 10) before ``students``
(priority 80); "planning a trip" selects ``travel`` (20) before
``productivity`` (70, which also matches "planning"). A topic with no
matching keyword falls back to ``generic``, which weaves the topic
words (``{topic}`` placeholder) into neutral phrasing and never
contains study-specific lines.

Placeholders substituted into domain data: ``{topic}`` is the topic
with the "5 AI tools for" prefix stripped (e.g. "planning a trip"),
``{tag}`` is the old short tag (first four words minus "5", e.g.
"AI tools for students"). The students domain keeps ``{tag}`` so its
output is unchanged from the pre-C5 template.

A domain may also carry a ``caption`` field with the full caption
text (a string, or a list of lines — the YAML-subset parser has no
block scalars). When present it is used verbatim for that domain
instead of the caption built from scenes; the students domain uses
it for the approved hand-authored caption. Domains without the field
keep building the caption from scenes as before.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from scripts.yaml_lite import load_yaml

from .base import ContentGenerator

TOOLS = ("ChatGPT", "Notion AI", "Grammarly", "Perplexity", "Otter")

TOPICS_DIR = Path(__file__).resolve().parents[2] / "config" / "topics"

# Demo template each scene number must use (the locked storyboard
# structure — a domain may adapt params, never the template per scene).
_SCENE_TEMPLATES = {
    1: "hook", 2: "stake", 3: "promise", 4: "chat_steps",
    5: "messy_clean", 6: "corrections", 7: "search_sources",
    8: "waves_search", 9: "payoff", 10: "cta",
}

_TOPIC_PREFIXES = (
    r"^5\s+ai\s+tools\s+for\s+",
    r"^5\s+ai\s+tools\s+",
    r"^ai\s+tools\s+for\s+",
    r"^ai\s+tools\s+",
    r"^5\s+tools\s+for\s+",
)

_CACHE: dict[str, dict] | None = None


def _short_tag(topic: str) -> str:
    words = [w for w in topic.replace("5", "").split() if w.strip()]
    return " ".join(words[:4]) or topic


def _normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def topic_core(topic: str) -> str:
    """Topic with the "5 AI tools for" prefix stripped, e.g. a trip topic
    becomes "planning a trip". Used for the ``{topic}`` placeholder."""
    core = topic.strip()
    lowered = core.lower()
    for prefix in _TOPIC_PREFIXES:
        if re.match(prefix, lowered):
            core = core[len(re.match(prefix, lowered).group(0)):]
            break
    return core.strip() or topic.strip()


def _substitute(value, mapping: dict[str, str]):
    """Recursively replace ``{topic}`` / ``{tag}`` in strings, building
    new containers so the cached domain data is never mutated."""
    if isinstance(value, str):
        out = value
        for key, replacement in mapping.items():
            out = out.replace("{" + key + "}", replacement)
        return out
    if isinstance(value, list):
        return [_substitute(item, mapping) for item in value]
    if isinstance(value, dict):
        return {key: _substitute(item, mapping) for key, item in value.items()}
    return value


def _validate_domain(name: str, domain: dict) -> None:
    if domain.get("domain") != name:
        raise ValueError(f"topic file {name}.yaml declares domain "
                         f"{domain.get('domain')!r}")
    if not isinstance(domain.get("priority"), int):
        raise ValueError(f"domain {name!r}: priority must be an int")
    keywords = domain.get("keywords")
    if not isinstance(keywords, list) or not all(isinstance(k, str) for k in keywords):
        raise ValueError(f"domain {name!r}: keywords must be a list of strings")
    if list(domain.get("tools") or []) != list(TOOLS):
        raise ValueError(f"domain {name!r}: tools must be exactly {list(TOOLS)}")
    hashtags = domain.get("hashtags")
    if (not isinstance(hashtags, list) or len(hashtags) != 5
            or not all(isinstance(h, str) and h.startswith("#") for h in hashtags)):
        raise ValueError(f"domain {name!r}: hashtags must be 5 '#...' strings")
    ask = domain.get("caption_ask")
    if not isinstance(ask, str) or "Save this" not in ask:
        raise ValueError(f"domain {name!r}: caption_ask must contain 'Save this'")
    caption = domain.get("caption")
    if caption is not None and not (
            isinstance(caption, str) and caption.strip()
            or isinstance(caption, list) and caption
            and all(isinstance(line, str) and line.strip() for line in caption)):
        raise ValueError(f"domain {name!r}: caption must be a non-empty "
                         "string or a list of non-empty strings")
    scenes = domain.get("scenes")
    if not isinstance(scenes, list) or len(scenes) != 10:
        raise ValueError(f"domain {name!r}: scenes must be a list of 10")
    for scene in scenes:
        if not isinstance(scene, dict):
            raise ValueError(f"domain {name!r}: each scene must be a mapping")
        n = scene.get("n")
        if n not in _SCENE_TEMPLATES:
            raise ValueError(f"domain {name!r}: scene n must be 1..10, got {n!r}")
        if scene.get("bg") not in ("yellow", "blue"):
            raise ValueError(f"domain {name!r} scene {n}: unknown bg")
        if scene.get("speaker") not in ("student", "teacher"):
            raise ValueError(f"domain {name!r} scene {n}: unknown speaker")
        sub = scene.get("sub")
        if not isinstance(sub, list) or len(sub) != 2 or not all(
                isinstance(line, str) and line.strip() for line in sub):
            raise ValueError(f"domain {name!r} scene {n}: sub must be 2 non-empty lines")
        if not isinstance(scene.get("sub2_at"), (int, float)):
            raise ValueError(f"domain {name!r} scene {n}: sub2_at must be a number")
        if not isinstance(scene.get("est_dur"), (int, float)):
            raise ValueError(f"domain {name!r} scene {n}: est_dur must be a number")
        demo = scene.get("demo") or {}
        if demo.get("template") != _SCENE_TEMPLATES[n]:
            raise ValueError(f"domain {name!r} scene {n}: demo template must be "
                             f"{_SCENE_TEMPLATES[n]!r}, got {demo.get('template')!r}")
        if not isinstance(demo.get("params"), dict):
            raise ValueError(f"domain {name!r} scene {n}: demo params must be a mapping")
        if 4 <= n <= 8 and scene.get("tool") != TOOLS[n - 4]:
            raise ValueError(f"domain {name!r} scene {n}: tool must be "
                             f"{TOOLS[n - 4]!r}")


def load_domains(topics_dir: str | Path | None = None) -> dict[str, dict]:
    """Load + validate every domain in ``config/topics/`` (cached).

    Returns {domain_name: domain_dict} in priority order (lower
    ``priority`` first). A missing directory or a malformed file fails
    loudly — a broken domain must never silently fall back to the
    students script.
    """
    global _CACHE
    if _CACHE is not None and topics_dir is None:
        return _CACHE
    directory = Path(topics_dir) if topics_dir else TOPICS_DIR
    if not directory.is_dir():
        raise ValueError(f"topics directory not found: {directory}")
    domains: dict[str, dict] = {}
    for path in sorted(directory.glob("*.yaml")):
        domain = load_yaml(path)
        _validate_domain(path.stem, domain)
        domain["_keywords_normalized"] = [_normalize(k) for k in domain["keywords"]]
        domains[path.stem] = domain
    if "generic" not in domains:
        raise ValueError("topics directory is missing the generic fallback domain")
    ordered = dict(sorted(domains.items(), key=lambda kv: kv[1]["priority"]))
    if topics_dir is None:
        _CACHE = ordered
    return ordered


def select_domain(topic: str, domains: dict[str, dict] | None = None) -> str:
    """Domain name for `topic`: first priority-ordered domain whose
    keywords match the normalized topic on word boundaries; ``generic``
    when nothing matches."""
    domains = domains if domains is not None else load_domains()
    normalized = _normalize(topic)
    for name, domain in domains.items():
        if name == "generic":
            continue
        for keyword in domain["_keywords_normalized"]:
            if keyword and re.search(r"\b" + re.escape(keyword) + r"\b", normalized):
                return name
    return "generic"


def _scene_narration(scene: dict) -> str:
    lines = list(scene.get("sub") or [])
    if scene.get("sub3"):
        lines = lines + [str(scene["sub3"])]
    return " ".join(str(line).strip() for line in lines if str(line).strip())


def _domain_caption(domain: dict) -> str | None:
    """A domain's full-caption override, verbatim, or None.

    When a domain YAML carries a ``caption`` field (a string, or a list
    of lines — the YAML-subset parser has no block scalars, so the
    students domain stores one line per list item), that text is the
    caption for the domain, used exactly as written: no placeholder
    substitution, no rebuilding from scenes. Domains without the field
    keep the built caption from ``_build_caption``. The returned text
    always ends with exactly one trailing newline (matching what
    ``_build_caption`` produces and what ``caption.txt`` holds)."""
    caption = domain.get("caption")
    if caption is None:
        return None
    if isinstance(caption, list):
        text = "\n".join(str(line) for line in caption)
    else:
        text = str(caption)
    return text.rstrip("\n") + "\n"


def _build_caption(topic: str, domain: dict, scenes: list[dict]) -> str:
    """Caption from the domain: topic + hook + tool lines + the domain's
    single ask + the domain's hashtags. (Same shape as
    scripts/run_job.build_caption, but with the domain's ask instead
    of the hardcoded study-session line.)"""
    hook = _scene_narration(scenes[0])
    tool_scenes = [s for s in scenes if s.get("tool")]
    lines = [f"{topic}", "", hook, ""]
    for s in tool_scenes:
        narration = _scene_narration(s)
        prefix = f"{s['tool']} — "
        if narration.startswith(prefix):
            narration = narration[len(prefix):]
        lines.append(f"• {s['tool']} — {narration}")
    lines += ["", domain["caption_ask"], ""]
    lines.append(" ".join(domain["hashtags"]))
    return "\n".join(lines) + "\n"


class TemplateContentGenerator(ContentGenerator):
    """Deterministic storyboard generation from a topic (no LLM needed)."""

    def name(self) -> str:
        return "template"

    def research(self, topic: str) -> dict:
        domain = load_domains()[select_domain(topic)]
        return {"topic": topic,
                "angle": domain["angle"],
                "tools": list(domain["tools"]),
                "domain": domain["domain"],
                "note": ("Template research: the five tools and their generic "
                         "capabilities are the ones verified in the M2 storyboards; "
                         "no new claims are made about any tool.")}

    def generate_storyboard(self, topic: str, research: dict | None = None,
                            storyboard_path: str | Path | None = None) -> dict:
        if storyboard_path is not None:
            return json.loads(Path(storyboard_path).read_text(encoding="utf-8"))
        domains = load_domains()
        domain = domains[select_domain(topic, domains)]
        mapping = {"topic": topic_core(topic), "tag": _short_tag(topic)}
        scenes = _substitute(domain["scenes"], mapping)
        caption = _domain_caption(domain)
        if caption is None:
            caption = _build_caption(topic, domain, scenes)
        return {"domain": domain["domain"],
                "topic": topic, "title": "5 AI TOOLS",
                "caption": caption,
                "hashtags": list(domain["hashtags"]),
                "scenes": scenes}
