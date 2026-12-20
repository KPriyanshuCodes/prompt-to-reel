"""First-run setup wizard (M7, WS-A, §3.1).

Asks only where a default cannot exist: the user's B2 bucket name
and Meta app id (both non-secrets), plus visual style / TTS choice
(which have safe defaults). It NEVER asks for a secret: tokens and
keys go through the secure flow into the local .env only (0600),
and any secret-looking input is refused (see scripts/install.py).

Writes: .env placeholders (never overwrites existing secret values)
and config/providers.yaml keys (visual_style, tts, ai, storage) —
edited in place, so the file's comments, blank lines and key order
survive every run.
Prints the exact clicks for the three human steps (Meta app, B2
bucket, Instagram OAuth) from INSTALL.md.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.install import refuse_secret  # noqa: E402

HUMAN_STEPS = """Still needs you (one step at a time — full details in INSTALL.md):
  1. Meta app: developers.facebook.com -> My Apps -> Create App (Business type)
     -> add the Instagram product -> note your App ID (never the App Secret in chat).
  2. B2 bucket: Backblaze B2 -> create a private, encrypted bucket -> note its name.
     No card is needed for the free tier.
  3. Instagram OAuth: connect your Professional Instagram account and consent
     in the browser. The token is written to .env by the OAuth flow — never paste
     it in chat or into this wizard.
"""


def _write_env(root: Path, values: dict[str, str]) -> Path:
    env_path = root / ".env"
    existing: dict[str, str] = {}
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if line.strip() and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                existing[k.strip()] = v.strip()
    for key, value in values.items():
        existing.setdefault(key, value)
    lines = [f"{k}={v}" for k, v in existing.items()]
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.chmod(env_path, 0o600)
    return env_path


def _comment_start(line: str) -> int:
    """Index where a '#' starts a comment (-1 if none). Same rule as
    scripts/yaml_lite._strip_comment: '#' preceded by whitespace or at
    the start of the line, outside quotes — so a '#' inside a quoted
    value is not a comment."""
    in_quote = None
    for i, ch in enumerate(line):
        if in_quote:
            if ch == in_quote:
                in_quote = None
        elif ch in ("'", '"'):
            in_quote = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            return i
    return -1


def _update_flat_config_text(text: str, updates: dict[str, str]) -> str:
    """Replace values for `updates` keys in a flat YAML file, in place.

    Every other line is kept byte-for-byte: comment lines, blank lines,
    key order, and inline comments on updated lines all survive. Keys
    not already present are appended at the end. This is what stops
    the installer stripping the explanatory comments out of
    config/providers.yaml on every run (the old code re-serialised the
    parsed dict as bare `key: value` lines)."""
    lines = text.splitlines()
    seen: set[str] = set()
    out: list[str] = []
    for line in lines:
        cpos = _comment_start(line)
        code = line if cpos < 0 else line[:cpos]
        comment = "" if cpos < 0 else line[cpos:]
        if ":" not in code or not code.strip():
            out.append(line)
            continue
        key = code.split(":", 1)[0].strip()
        if key in updates:
            new = f"{key}: {updates[key]}"
            if comment:
                new += f" {comment}"
            out.append(new)
            seen.add(key)
        else:
            out.append(line)
    for key, value in updates.items():
        if key not in seen:
            out.append(f"{key}: {value}")
    return "\n".join(out) + "\n"


def _write_providers_config(root: Path, updates: dict[str, str]) -> None:
    path = root / "config" / "providers.yaml"
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    path.write_text(_update_flat_config_text(text, updates), encoding="utf-8")


def run_setup(root: Path = ROOT, non_interactive: bool = False,
              bucket: str | None = None, app_id: str | None = None,
              visual_style: str = "whiteboard", tts: str = "sarvam") -> dict:
    """Run the wizard. Interactive mode prompts; non-interactive mode
    takes safe defaults (used by the installer and by tests)."""
    root = Path(root)
    if bucket:
        refuse_secret(bucket, "B2 bucket name")
    if app_id:
        refuse_secret(app_id, "Meta App ID")
    if not non_interactive:
        bucket = bucket or input(
            "B2 bucket name (leave blank to fill in later): ").strip()
        app_id = app_id or input("Meta App ID (leave blank to fill in later): ").strip()
        style = input("Visual style [whiteboard/sunset, default whiteboard]: ").strip() or "whiteboard"
        visual_style = style
    bucket = bucket or ""
    if not bucket:
        print("WARNING: no B2 bucket configured (B2_BUCKET_NAME is empty). "
              "Publishing needs a bucket: set B2_BUCKET_NAME in .env or "
              "b2_bucket in config/instagram.yaml before publishing.")
    _write_env(root, {"B2_BUCKET_NAME": bucket,
                      "IG_APP_ID": app_id or "",
                      "IG_ACCESS_TOKEN": "", "B2_KEY_ID": "",
                      "B2_APPLICATION_KEY": ""})
    _write_providers_config(root, {"visual_style": visual_style, "tts": tts,
                                   "ai": "template", "storage": "b2",
                                   "video_renderer": "animated"})
    return {"bucket": bucket, "app_id_set": bool(app_id),
            "visual_style": visual_style, "tts": tts,
            "env": str(root / ".env")}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="First-run setup wizard.")
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--non-interactive", action="store_true")
    ap.add_argument("--bucket", default=None)
    ap.add_argument("--app-id", default=None)
    ap.add_argument("--visual-style", default="whiteboard")
    ap.add_argument("--tts", default="sarvam")
    args = ap.parse_args(argv)
    try:
        result = run_setup(Path(args.root), non_interactive=args.non_interactive,
                           bucket=args.bucket, app_id=args.app_id,
                           visual_style=args.visual_style, tts=args.tts)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"Setup done: bucket={result['bucket']}, style={result['visual_style']}, "
          f"tts={result['tts']}, .env={result['env']} (mode 0600)")
    print(HUMAN_STEPS)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
