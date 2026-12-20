#!/usr/bin/env python3
"""Generalised animated Reel renderer — flat-vector 2D whiteboard explainer.

Takes a storyboard JSON (not hard-coded literals) and renders a vertical
1080x1920 MP4 with Pillow + FFmpeg. Characters, colours, whiteboard layout
and animation style are the m2 designs (original, not reference copies).

Storyboard schema:
  {"topic": str, "title": str, "scenes": [
     {"n": 1, "bg": "yellow"|"blue", "dur": float, "speaker": "student"|"teacher",
      "spose": "raise"|"head"|"lean"|"nod"|"tall"|"celebrate",
      "tpose": "nod"|"point"|"open"|"celebrate",
      "sub": ["line 1", "line 2"], "sub2_at": 1.6,
      "sub3": "optional line 3", "sub3_at": 5.6,
      "demo": {"template": "hook"|"stake"|"promise"|"chat_steps"|"messy_clean"
                           |"corrections"|"search_sources"|"waves_search"
                           |"payoff"|"cta", "params": {...}}}]}

Usage:
  python -m scripts.video.animated --storyboard storyboard.json \
      --voice-dir voice/ --out video.mp4
  Voice files: voice/scene01.mp3 ... sceneNN.mp3, durations read from the
  storyboard (dur per scene) and verified against the audio with ffprobe.
  A temporary frames directory is used unless --frames-dir is given.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from scripts.fonts import resolve_font_path  # noqa: E402
from scripts.video import styles as style_mod  # noqa: E402
from scripts import media_bins

ROOT = Path(__file__).resolve().parents[2]
W, H, FPS = 1080, 1920, 30
YELLOW = (242, 194, 48)
BLUE = (168, 208, 240)
WHITE = (255, 255, 255)
BLACK = (20, 20, 20)
RED = (232, 68, 46)
SKIN_S = (242, 196, 155)
SKIN_T = (198, 138, 94)
HOODIE = (232, 68, 46)
HOODIE_D = (198, 52, 36)
JEANS = (46, 92, 168)
COAT = (245, 239, 224)
GREEN = (30, 138, 110)
DARK = (52, 52, 52)
BLUSH = (244, 150, 150)
GREY = (90, 90, 90)
FONT_HAND = str(ROOT / "assets" / "characters" / "Caveat-Bold.ttf")
FONT_HAND2 = str(ROOT / "assets" / "characters" / "PatrickHand.ttf")
# Subtitle font: DejaVu Sans Bold where installed (searched
# cross-platform by scripts/fonts.py), else the bundled PatrickHand
# from assets/characters/ — never a bare Linux-only path.
FONT_SUB = str(resolve_font_path("DejaVuSans-Bold.ttf", bold=True)
               or (ROOT / "assets" / "characters" / "PatrickHand.ttf"))
BG_COLOURS = {"yellow": YELLOW, "blue": BLUE}
FLOOR_COLOURS = {"yellow": (217, 164, 28), "blue": (140, 180, 215)}
BOARD_FILL = WHITE
SUBTITLE_BAR = (20, 20, 20)
PAUSE = 0.45
LEAD = 0.25
CURRENT_STYLE = "whiteboard"


def set_style(name: str) -> dict:
    """Apply a style definition (M7, §2.4) by reassigning the renderer's
    colour globals from config/styles/<name>.yaml + characters.yaml.

    The whiteboard values are exactly the hardcoded values this module
    used before styles existed, so the default look is unchanged.
    Timing (LEAD/PAUSE/FPS) is FROZEN by the core-engine contract and
    is never taken from a style file.
    """
    global BG_COLOURS, FLOOR_COLOURS, BOARD_FILL, SUBTITLE_BAR
    global SKIN_S, SKIN_T, HOODIE, HOODIE_D, JEANS, COAT, GREEN
    global CURRENT_STYLE
    style = style_mod.load_style(name)
    palette = style["palette"]
    BG_COLOURS = {k: tuple(v) for k, v in palette["backgrounds"].items()}
    FLOOR_COLOURS = {k: tuple(v) for k, v in palette.get("floor", {}).items()}
    BOARD_FILL = tuple(palette.get("board_fill", list(WHITE)))
    SUBTITLE_BAR = tuple(palette.get("subtitle_bar", [20, 20, 20]))
    chars = style["characters_def"]
    SKIN_S = tuple(chars["student"]["skin"])
    HOODIE = tuple(chars["student"]["hoodie"])
    HOODIE_D = tuple(chars["student"]["hoodie_dark"])
    JEANS = tuple(chars["student"]["jeans"])
    SKIN_T = tuple(chars["teacher"]["skin"])
    COAT = tuple(chars["teacher"]["coat"])
    GREEN = tuple(chars["teacher"]["accent"])
    CURRENT_STYLE = name
    return style


def font(path, size):
    try:
        return ImageFont.truetype(path, max(12, int(size)))
    except OSError:
        return ImageFont.truetype(FONT_SUB, max(12, int(size)))


def ease_out(t):
    t = max(0.0, min(1.0, t))
    return 1 - (1 - t) ** 3


def pop(t):
    t = max(0.0, min(1.0, t))
    if t < 0.7:
        return ease_out(t / 0.7)
    return 1.0 + 0.10 * math.sin((t - 0.7) / 0.3 * math.pi) * (1 - (t - 0.7) / 0.3)


def rrect(d, box, r, fill=None, outline=None, width=1):
    d.rounded_rectangle(box, radius=r, fill=fill, outline=outline, width=width)


def curve_pts(p0, p1, p2, n=7):
    pts = []
    for i in range(n + 1):
        u = i / n
        x = (1 - u) ** 2 * p0[0] + 2 * (1 - u) * u * p1[0] + u * u * p2[0]
        y = (1 - u) ** 2 * p0[1] + 2 * (1 - u) * u * p1[1] + u * u * p2[1]
        pts.append((x, y))
    return pts


def limb(d, pts, color, width):
    """Curved thick limb: black outline under, colour over, round joints."""
    d.line(pts, fill=BLACK, width=width + 10, joint="curve")
    d.line(pts, fill=color, width=width, joint="curve")
    for x, y in (pts[0], pts[len(pts) // 2], pts[-1]):
        d.ellipse([x - width // 2 - 5, y - width // 2 - 5, x + width // 2 + 5, y + width // 2 + 5], fill=BLACK)
        d.ellipse([x - width // 2, y - width // 2, x + width // 2, y + width // 2], fill=color)


def hand(d, x, y, skin, r=26):
    d.ellipse([x - r, y - r, x + r, y + r], fill=skin, outline=BLACK, width=5)
    for dx in (-10, 0, 10):
        d.line([(x + dx, y + 4), (x + dx, y + r - 4)], fill=BLACK, width=3)


def draw_student(d, cx, base_y, t, pose, speaking):
    bob = -6 * math.sin(t * 2.2) if pose in ("raise", "celebrate") else 0
    for dx in (-58, 28):
        rrect(d, [cx + dx, base_y - 150, cx + dx + 62, base_y - 8], 22, fill=JEANS, outline=BLACK, width=6)
    for dx in (-72, 22):
        d.ellipse([cx + dx, base_y - 28, cx + dx + 78, base_y + 6], fill=DARK, outline=BLACK, width=5)
    rrect(d, [cx - 135, base_y - 430, cx + 135, base_y - 140], 55, fill=HOODIE, outline=BLACK, width=7)
    d.ellipse([cx - 95, base_y - 470, cx + 95, base_y - 380], fill=HOODIE_D, outline=BLACK, width=6)
    rrect(d, [cx - 85, base_y - 260, cx + 85, base_y - 165], 18, fill=HOODIE_D, outline=BLACK, width=5)
    d.line([(cx - 28, base_y - 420), (cx - 34, base_y - 330)], fill=WHITE, width=7)
    d.line([(cx + 28, base_y - 420), (cx + 34, base_y - 330)], fill=WHITE, width=7)
    if pose == "raise":
        a = ease_out((t - 0.3) / 1.0)
        hx, hy = cx + 150 - 40 * a, base_y - 190 - 330 * a
        limb(d, curve_pts((cx + 128, base_y - 400), (cx + 195, base_y - 320), (hx, hy)), HOODIE, 52)
        hand(d, hx, hy, SKIN_S)
        limb(d, curve_pts((cx - 128, base_y - 400), (cx - 170, base_y - 300), (cx - 158, base_y - 150)), HOODIE, 52)
        hand(d, cx - 158, base_y - 150, SKIN_S)
    elif pose == "head":
        limb(d, curve_pts((cx - 128, base_y - 400), (cx - 160, base_y - 480), (cx - 70, base_y - 540)), HOODIE, 52)
        hand(d, cx - 70, base_y - 540, SKIN_S)
        limb(d, curve_pts((cx + 128, base_y - 400), (cx + 160, base_y - 480), (cx + 70, base_y - 540)), HOODIE, 52)
        hand(d, cx + 70, base_y - 540, SKIN_S)
    elif pose == "celebrate":
        a = ease_out((t - 0.2) / 0.8)
        for sgn in (-1, 1):
            hx, hy = cx + sgn * 170, base_y - 430 - 170 * a
            limb(d, curve_pts((cx + sgn * 128, base_y - 400), (cx + sgn * 190, base_y - 480), (hx, hy)), HOODIE, 52)
            hand(d, hx, hy, SKIN_S)
    else:
        limb(d, curve_pts((cx - 128, base_y - 400), (cx - 170, base_y - 300), (cx - 158, base_y - 150)), HOODIE, 52)
        hand(d, cx - 158, base_y - 150, SKIN_S)
        limb(d, curve_pts((cx + 128, base_y - 400), (cx + 170, base_y - 300), (cx + 158, base_y - 150)), HOODIE, 52)
        hand(d, cx + 158, base_y - 150, SKIN_S)
    hy = base_y - 560 + bob
    d.ellipse([cx - 105, hy - 105, cx + 105, hy + 105], fill=SKIN_S, outline=BLACK, width=7)
    d.pieslice([cx - 108, hy - 118, cx + 108, hy + 10], 180, 360, fill=BLACK)
    d.polygon([(cx - 55, hy - 92), (cx - 5, hy - 128), (cx + 38, hy - 90)], fill=BLACK)
    d.ellipse([cx - 108, hy - 60, cx - 70, hy + 10], fill=BLACK)
    d.ellipse([cx + 70, hy - 60, cx + 108, hy + 10], fill=BLACK)
    d.ellipse([cx - 118, hy - 25, cx - 96, hy + 15], fill=SKIN_S, outline=BLACK, width=4)
    d.ellipse([cx + 96, hy - 25, cx + 118, hy + 15], fill=SKIN_S, outline=BLACK, width=4)
    d.ellipse([cx - 88, hy + 28, cx - 52, hy + 52], fill=BLUSH)
    d.ellipse([cx + 52, hy + 28, cx + 88, hy + 52], fill=BLUSH)
    if pose == "head":
        for ex in (-48, 48):
            d.line([(cx + ex - 26, hy - 5), (cx + ex + 26, hy - 5)], fill=BLACK, width=6)
            d.arc([cx + ex - 26, hy - 20, cx + ex + 26, hy + 10], 0, 180, fill=BLACK, width=5)
    elif pose == "celebrate":
        for ex in (-48, 48):
            d.arc([cx + ex - 26, hy - 25, cx + ex + 26, hy + 15], 180, 360, fill=BLACK, width=6)
    else:
        ew = 30 if pose == "raise" else 26
        for ex in (-48, 48):
            d.ellipse([cx + ex - ew, hy - 28, cx + ex + ew, hy + 22], fill=WHITE, outline=BLACK, width=5)
            d.ellipse([cx + ex - 11, hy - 12, cx + ex + 11, hy + 10], fill=BLACK)
    d.line([(cx - 74, hy - 52), (cx - 22, hy - 58)], fill=BLACK, width=7)
    d.line([(cx + 22, hy - 58), (cx + 74, hy - 52)], fill=BLACK, width=7)
    if speaking:
        o = 0.45 + 0.45 * math.sin(t * 22)
        r = 10 + 12 * o
        d.ellipse([cx - r, hy + 48, cx + r, hy + 48 + r * 1.3], fill=(120, 40, 40), outline=BLACK, width=5)
    elif pose == "head":
        d.arc([cx - 30, hy + 55, cx + 30, hy + 85], 180, 360, fill=BLACK, width=6)
    else:
        d.arc([cx - 42, hy + 30, cx + 42, hy + 95], 15, 165, fill=BLACK, width=7)


def draw_teacher(d, cx, base_y, t, pose, speaking):
    nod = 5 * math.sin(t * 3.0) if pose in ("nod", "point") else 0
    for dx in (-58, 28):
        rrect(d, [cx + dx, base_y - 150, cx + dx + 62, base_y - 8], 22, fill=DARK, outline=BLACK, width=6)
    for dx in (-72, 22):
        d.ellipse([cx + dx, base_y - 28, cx + dx + 78, base_y + 6], fill=(30, 30, 30), outline=BLACK, width=5)
    rrect(d, [cx - 135, base_y - 430, cx + 135, base_y - 140], 55, fill=COAT, outline=BLACK, width=7)
    d.polygon([(cx - 55, base_y - 430), (cx + 55, base_y - 430), (cx, base_y - 280)], fill=GREEN, outline=BLACK, width=5)
    d.line([(cx - 55, base_y - 430), (cx - 55, base_y - 150)], fill=BLACK, width=5)
    d.line([(cx + 55, base_y - 430), (cx + 55, base_y - 150)], fill=BLACK, width=5)
    for by in (-360, -300, -240):
        d.ellipse([cx - 8, base_y + by - 7, cx + 8, base_y + by + 7], fill=BLACK)
    rrect(d, [cx + 68, base_y - 350, cx + 108, base_y - 310], 6, fill=RED, outline=BLACK, width=4)
    if pose == "point":
        p = ease_out((t - 0.2) / 0.8)
        hx, hy = cx + 150, base_y - 430 - 220 * p
        limb(d, curve_pts((cx + 128, base_y - 400), (cx + 190, base_y - 480), (hx, hy)), COAT, 52)
        hand(d, hx, hy, SKIN_T)
        limb(d, curve_pts((cx - 128, base_y - 400), (cx - 170, base_y - 300), (cx - 158, base_y - 150)), COAT, 52)
        hand(d, cx - 158, base_y - 150, SKIN_T)
    elif pose == "open":
        for sgn in (-1, 1):
            hx, hy = cx + sgn * 185, base_y - 260
            limb(d, curve_pts((cx + sgn * 128, base_y - 400), (cx + sgn * 185, base_y - 330), (hx, hy)), COAT, 52)
            hand(d, hx, hy, SKIN_T)
    elif pose == "celebrate":
        a = ease_out((t - 0.2) / 0.8)
        for sgn in (-1, 1):
            hx, hy = cx + sgn * 170, base_y - 430 - 170 * a
            limb(d, curve_pts((cx + sgn * 128, base_y - 400), (cx + sgn * 190, base_y - 480), (hx, hy)), COAT, 52)
            hand(d, hx, hy, SKIN_T)
    else:
        limb(d, curve_pts((cx - 128, base_y - 400), (cx - 170, base_y - 300), (cx - 150, base_y - 170)), COAT, 52)
        hand(d, cx - 150, base_y - 170, SKIN_T)
        limb(d, curve_pts((cx + 128, base_y - 400), (cx + 170, base_y - 300), (cx + 150, base_y - 170)), COAT, 52)
        hand(d, cx + 150, base_y - 170, SKIN_T)
    hy = base_y - 560 + nod
    d.ellipse([cx - 105, hy - 105, cx + 105, hy + 105], fill=SKIN_T, outline=BLACK, width=7)
    d.pieslice([cx - 108, hy - 118, cx + 108, hy - 20], 180, 360, fill=BLACK)
    d.line([(cx - 55, hy - 100), (cx - 25, hy - 112)], fill=(170, 170, 170), width=7)
    d.line([(cx + 25, hy - 112), (cx + 55, hy - 100)], fill=(170, 170, 170), width=7)
    d.pieslice([cx - 88, hy + 10, cx + 88, hy + 108], 0, 180, fill=BLACK)
    d.ellipse([cx - 45, hy + 42, cx - 5, hy + 62], fill=BLACK)
    d.ellipse([cx + 5, hy + 42, cx + 45, hy + 62], fill=BLACK)
    for ex in (-48, 48):
        d.ellipse([cx + ex - 34, hy - 42, cx + ex + 34, hy + 8], outline=BLACK, width=6)
        d.ellipse([cx + ex - 10, hy - 24, cx + ex + 10, hy - 4], fill=BLACK)
    d.line([(cx - 14, hy - 22), (cx + 14, hy - 22)], fill=BLACK, width=6)
    d.line([(cx - 78, hy - 62), (cx - 20, hy - 66)], fill=BLACK, width=6)
    d.line([(cx + 20, hy - 66), (cx + 78, hy - 62)], fill=BLACK, width=6)
    d.ellipse([cx - 88, hy + 18, cx - 58, hy + 38], fill=(210, 130, 110))
    d.ellipse([cx + 58, hy + 18, cx + 88, hy + 38], fill=(210, 130, 110))
    if speaking:
        o = 0.45 + 0.45 * math.sin(t * 20)
        r = 8 + 9 * o
        d.ellipse([cx - r, hy + 52, cx + r, hy + 52 + r], fill=(90, 30, 30), outline=BLACK, width=4)
    else:
        d.arc([cx - 22, hy + 38, cx + 22, hy + 68], 15, 165, fill=BLACK, width=6)


# ---- whiteboard ----
def board_frame(d):
    rrect(d, [60, 90, 1020, 1080], 28, fill=BOARD_FILL, outline=BLACK, width=10)
    rrect(d, [80, 1080, 1000, 1122], 10, fill=(210, 210, 210), outline=BLACK, width=6)
    for i, col in enumerate([(200, 40, 30), (20, 20, 20), (30, 90, 200)]):
        rrect(d, [400 + i * 90, 1090, 400 + i * 90 + 70, 1112], 6, fill=col, outline=BLACK, width=3)


def tick(d, x, y, s=1.0):
    d.line([(x - 18 * s, y), (x - 4 * s, y + 16 * s), (x + 22 * s, y - 18 * s)], fill=GREEN, width=10)


def check_box(d, x, y, label, done, t, appear):
    if t < appear:
        return
    s = pop((t - appear) / 0.4)
    rrect(d, [x, y, x + 54, y + 54], 8, fill=WHITE, outline=BLACK, width=5)
    if done:
        tick(d, x + 27, y + 27, s)
    d.text((x + 68, y + 2), label, font=font(FONT_HAND2, 44), fill=BLACK)


def _fh(sz):
    return font(FONT_HAND, sz)


def _fh2(sz):
    return font(FONT_HAND2, sz)


def board(d, demo, t):
    """Draw the whiteboard for one scene from a demo template + params.

    Every template is parameterised by text only — no topic is hard-coded
    here. New topics compose scenes from these templates.
    """
    board_frame(d)
    template = demo.get("template", "promise")
    p = demo.get("params", {})
    if template == "hook":
        # params: strike_a, strike_b, big_a, big_b, on, tag
        if t >= 0.3:
            s = pop((t - 0.3) / 0.4)
            f = _fh(int(118 * s)) if s > 0.2 else _fh(24)
            d.text((130, 210), p.get("strike_a", "Ghisna"), font=f, fill=BLACK)
            d.text((430, 210), p.get("strike_b", "BAND"), font=f, fill=RED)
        if t >= 0.9:
            pr = ease_out((t - 0.9) / 0.6)
            d.line([(120, 300), (120 + int(520 * pr), 285)], fill=RED, width=12)
        if t >= 1.5:
            s = pop((t - 1.5) / 0.4)
            f = _fh(int(128 * s)) if s > 0.2 else _fh(24)
            d.text((130, 470), p.get("big_a", "SMART"), font=f, fill=BLACK)
            d.text((510, 470), p.get("big_b", "tools"), font=f, fill=BLACK)
        if t >= 2.2:
            s = pop((t - 2.2) / 0.4)
            f = _fh(int(190 * s)) if s > 0.2 else _fh(24)
            d.text((130, 700), p.get("on", "ON"), font=f, fill=RED)
            pr = ease_out((t - 2.2) / 0.5)
            d.line([(700, 560), (700, 560 + int(140 * pr))], fill=BLACK, width=10)
            d.polygon([(680, 700), (720, 700), (700, 740)], fill=BLACK)
            cx, cy, r = 850, 760, int(70 * s)
            for a in range(0, 360, 45):
                d.line([(cx, cy), (cx + int(r * math.cos(math.radians(a))), cy + int(r * math.sin(math.radians(a))))], fill=(242, 180, 30), width=12)
            d.ellipse([cx - 26, cy - 26, cx + 26, cy + 26], fill=(242, 180, 30), outline=BLACK, width=5)
        if t >= 2.9:
            d.text((640, 950), p.get("tag", "5 AI tools, 2026"), font=_fh2(54), fill=GREY)
    elif template == "stake":
        # params: heading, pile_label, alert, clock_label, fried_label
        if t >= 0.2:
            s = pop((t - 0.2) / 0.5)
            d.text((120, 150), p.get("heading", "Notes ka pahad"), font=_fh(int(96 * s)), fill=BLACK)
            # Four-sheet pile, scribbled like real notes, so the board reads
            # full from the first beat instead of a bare heading + blank paper.
            for i in range(4):
                rrect(d, [140 + i * 18, 330 - i * 22, 420 + i * 18, 400 - i * 22], 10, fill=(255, 240, 170) if i % 2 == 0 else (200, 225, 250), outline=BLACK, width=5)
            for j in range(3):
                d.line([(210, 285 + j * 16), (450, 280 + j * 16)], fill=GREY, width=4)
        if t >= 1.0:
            s = pop((t - 1.0) / 0.5)
            d.text((120, 470), p.get("alert", "Deadlines!"), font=_fh(int(96 * s)), fill=RED)
            rrect(d, [140, 600, 420, 760], 14, fill=WHITE, outline=BLACK, width=6)
            for i in range(7):
                d.ellipse([160 + i * 36, 640, 184 + i * 36, 664], outline=BLACK, width=3)
            for (cx0, cy0) in [(200, 700), (310, 700)]:
                d.ellipse([cx0 - 22, cy0 - 22, cx0 + 22, cy0 + 22], outline=RED, width=6)
        if t >= 2.0:
            s = pop((t - 2.0) / 0.5)
            d.text((560, 470), p.get("clock_label", "3:00 baje"), font=_fh(int(88 * s)), fill=BLACK)
            d.ellipse([620, 600, 800, 780], fill=WHITE, outline=BLACK, width=6)
            d.line([(710, 690), (710, 630)], fill=BLACK, width=8)
            d.line([(710, 690), (760, 690)], fill=BLACK, width=8)
            d.text((560, 820), p.get("fried_label", "brain fried"), font=_fh(int(88 * s)), fill=RED)
            d.ellipse([640, 900, 760, 1010], fill=(255, 240, 170), outline=BLACK, width=5)
            d.ellipse([665, 935, 685, 955], fill=BLACK)
            d.ellipse([715, 935, 735, 955], fill=BLACK)
            d.arc([660, 950, 740, 1000], 0, 180, fill=BLACK, width=5)
    elif template == "promise":
        # params: title, items (list of "N Name")
        if t >= 0.2:
            s = pop((t - 0.2) / 0.4)
            d.text((120, 150), p.get("title", "5 TOOLS"), font=_fh(int(130 * s)), fill=BLACK)
        for i, lab in enumerate(p.get("items", [])):
            ap = 0.7 + i * 0.55
            if t >= ap:
                s = pop((t - ap) / 0.4)
                rrect(d, [120, 320 + i * 130, 900, 420 + i * 130], 18, fill=(220, 235, 250) if i % 2 == 0 else (255, 240, 170), outline=BLACK, width=5)
                d.text((150, 335 + i * 130), lab, font=_fh2(int(52 * s)), fill=BLACK)
    elif template == "chat_steps":
        # params: title, question (2 lines), steps (3 lines), plant (bool)
        if t >= 0.2:
            s = pop((t - 0.2) / 0.4)
            d.text((120, 150), p.get("title", "ChatGPT"), font=_fh(int(120 * s)), fill=BLACK)
            rrect(d, [120, 300, 900, 470], 20, fill=(220, 235, 250), outline=BLACK, width=5)
            q = p.get("question", ["Question?", "simple mein"])
            d.text((150, 320), q[0], font=_fh2(48), fill=BLACK)
            if len(q) > 1:
                d.text((150, 385), q[1], font=_fh2(48), fill=BLACK)
        for i, lab in enumerate(p.get("steps", [])):
            ap = 1.4 + i * 1.0
            if t >= ap:
                d.text((130, 470 + i * 110), lab, font=_fh2(52), fill=BLACK)
                tick(d, 850, 500 + i * 110, pop((t - ap) / 0.4))
        if t >= 4.5 and p.get("plant", True):
            d.ellipse([700, 830, 820, 950], fill=GREEN, outline=BLACK, width=5)
            d.line([(760, 950), (760, 1010)], fill=GREEN, width=10)
    elif template == "messy_clean":
        # params: title, messy_label, clean_label, checklist (3 items), ready
        if t >= 0.2:
            s = pop((t - 0.2) / 0.4)
            d.text((120, 150), p.get("title", "Notion AI"), font=_fh(int(120 * s)), fill=BLACK)
            d.text((120, 300), p.get("messy_label", "Messy notes"), font=_fh2(52), fill=RED)
            for i in range(4):
                d.line([(120, 400 + i * 40), (380, 390 + i * 40)], fill=BLACK, width=5)
            d.line([(110, 380), (390, 500)], fill=RED, width=10)
        if t >= 2.0:
            pr = ease_out((t - 2.0) / 0.6)
            d.line([(430, 430), (430 + int(150 * pr), 430)], fill=BLACK, width=10)
            d.polygon([(580, 410), (580, 450), (620, 430)], fill=BLACK)
        if t >= 2.6:
            d.text((640, 300), p.get("clean_label", "Clean guide"), font=_fh2(52), fill=GREEN)
            for i, lab in enumerate(p.get("checklist", ["Notes", "Summary", "Revision"])):
                check_box(d, 640, 400 + i * 90, lab, True, t, 2.8 + i * 0.6)
            if t >= 4.6:
                d.text((640, 700), p.get("ready", "Study guide ready!"), font=_fh(int(72 * pop((t - 4.6) / 0.4))), fill=GREEN)
    elif template == "corrections":
        # params: title, wrong (2 lines), correct, note, ready
        if t >= 0.2:
            s = pop((t - 0.2) / 0.4)
            d.text((120, 150), p.get("title", "Grammarly"), font=_fh(int(120 * s)), fill=BLACK)
            wrong = p.get("wrong", ["My essay is very good.", "I has went to school."])
            d.text((120, 300), wrong[0], font=_fh2(52), fill=BLACK)
            d.line([(120, 360), (420, 360)], fill=RED, width=8)
            if len(wrong) > 1:
                d.text((120, 400), wrong[1], font=_fh2(52), fill=BLACK)
                d.line([(120, 460), (450, 460)], fill=RED, width=8)
        if t >= 2.5:
            d.text((120, 540), p.get("correct", "I have gone to school."), font=_fh2(52), fill=GREEN)
            tick(d, 850, 570, pop((t - 2.5) / 0.4))
        if t >= 4.0:
            d.text((120, 660), p.get("note", "Mistakes catch kar lo"), font=_fh2(56), fill=BLACK)
        if t >= 5.0:
            s = pop((t - 5.0) / 0.4)
            d.text((120, 780), p.get("ready", "Submit-ready!"), font=_fh(int(110 * s)), fill=GREEN)
            tick(d, 850, 830, s)
    elif template == "search_sources":
        # params: title, search_hint, answer (2 lines), sources (3), note
        if t >= 0.2:
            s = pop((t - 0.2) / 0.4)
            d.text((120, 150), p.get("title", "Perplexity"), font=_fh(int(120 * s)), fill=BLACK)
            rrect(d, [120, 300, 900, 400], 30, fill=WHITE, outline=BLACK, width=5)
            d.text((150, 325), p.get("search_hint", "Question?  Search here"), font=_fh2(48), fill=GREY)
        if t >= 2.0:
            rrect(d, [120, 450, 900, 620], 18, fill=(220, 245, 220), outline=BLACK, width=5)
            ans = p.get("answer", ["Direct answer", "short + simple"])
            d.text((150, 470), ans[0], font=_fh2(56), fill=BLACK)
            if len(ans) > 1:
                d.text((150, 540), ans[1], font=_fh2(48), fill=GREY)
        if t >= 3.5:
            d.text((120, 680), "Sources:", font=_fh2(56), fill=BLACK)
            for i in range(3):
                ap = 3.7 + i * 0.7
                if t >= ap:
                    rrect(d, [120 + i * 270, 760, 340 + i * 270, 850], 14, fill=(220, 235, 250), outline=BLACK, width=5)
                    d.text((150 + i * 270, 775), f"Source {i + 1}", font=_fh2(44), fill=BLACK)
        if t >= 5.5:
            d.text((120, 900), p.get("note", "No bhatko, direct answer!"), font=_fh(int(72 * pop((t - 5.5) / 0.4))), fill=GREEN)
    elif template == "waves_search":
        # params: title, listen_label, notes_label, note_lines (3), search, highlight
        if t >= 0.2:
            s = pop((t - 0.2) / 0.4)
            d.text((120, 150), p.get("title", "Otter"), font=_fh(int(120 * s)), fill=BLACK)
            for i in range(5):
                hgt = 40 + 30 * abs(math.sin(i * 1.2))
                d.line([(180 + i * 90, 350 - hgt), (180 + i * 90, 350 + hgt)], fill=GREEN, width=10)
            d.text((120, 430), p.get("listen_label", "Lecture suno..."), font=_fh2(52), fill=BLACK)
        if t >= 2.0:
            d.text((120, 540), p.get("notes_label", "Notes ban gayi!"), font=_fh2(56), fill=BLACK)
            for i, lab in enumerate(p.get("note_lines", ["Photosynthesis", "Important points", "Exam topics"])):
                d.text((130, 620 + i * 80), lab, font=_fh2(48), fill=BLACK)
        if t >= 4.0:
            rrect(d, [120, 880, 900, 960], 14, fill=(255, 240, 170), outline=BLACK, width=5)
            d.text((150, 895), p.get("search", "Search: photosynthesis"), font=_fh2(48), fill=BLACK)
            if t >= 4.6:
                # Marker-swipe highlight: a rounded band sized to the text
                # that wipes in left-to-right like a highlighter stroke,
                # instead of a flat ellipse much wider than the words.
                # The words appear once the stroke has passed them, and a
                # small sparkle caps the end of the stroke.
                hl_text = p.get("highlight", "Searchable notes!")
                hl_font = _fh2(48)
                hl_y0, hl_y1 = 984, 1046
                hl_r = (hl_y1 - hl_y0) // 2
                hl_pad = 28
                hl_full = int(d.textlength(hl_text, font=hl_font) + 2 * hl_pad)
                hl_w = max(2 * hl_r, int(hl_full * ease_out((t - 4.6) / 0.5)))
                rrect(d, [130, hl_y0, 130 + hl_w, hl_y1], hl_r, fill=(255, 235, 120))
                if hl_w >= int(d.textlength(hl_text, font=hl_font)) + hl_pad:
                    d.text((130 + hl_pad, hl_y0 + 6), hl_text, font=hl_font, fill=BLACK)
                if hl_w >= hl_full:
                    sx, sy, sr = 130 + hl_full + 34, (hl_y0 + hl_y1) // 2, 16
                    d.polygon([(sx, sy - sr), (sx + 5, sy - 5), (sx + sr, sy),
                               (sx + 5, sy + 5), (sx, sy + sr), (sx - 5, sy + 5),
                               (sx - sr, sy), (sx - 5, sy - 5)],
                              fill=(242, 180, 30), outline=BLACK)
    elif template == "payoff":
        # params: heading, clock_label, better_label, tools (5 short labels)
        if t >= 0.2:
            s = pop((t - 0.2) / 0.4)
            d.text((120, 150), p.get("heading", "Toh scene simple hai"), font=_fh(int(96 * s)), fill=BLACK)
            d.ellipse([200, 320, 420, 540], fill=WHITE, outline=BLACK, width=6)
            d.line([(310, 430), (310, 360)], fill=BLACK, width=8)
            d.line([(310, 430), (360, 430)], fill=BLACK, width=8)
            if t >= 1.5:
                pr = ease_out((t - 1.5) / 0.5)
                d.line([(200, 320), (200 + int(220 * pr), 320 + int(220 * pr))], fill=RED, width=10)
        if t >= 2.2:
            s = pop((t - 2.2) / 0.4)
            d.text((560, 320), p.get("better_label", "Better tools"), font=_fh(int(96 * s)), fill=GREEN)
            rrect(d, [600, 480, 780, 820], 30, fill=DARK, outline=BLACK, width=6)
            rrect(d, [625, 510, 755, 790], 18, fill=(180, 220, 250), outline=BLACK, width=4)
            for i, lab in enumerate(p.get("tools", ["GPT", "Notion", "Gram.", "Perpl.", "Otter"])):
                ap = 2.6 + i * 0.4
                if t >= ap:
                    d.ellipse([130 + i * 170, 880, 230 + i * 170, 980], fill=(255, 240, 170), outline=BLACK, width=5)
                    d.text((140 + i * 170, 910), lab, font=_fh2(30), fill=BLACK)
    elif template == "cta":
        # params: stamp, line1, line2, tools_line (2 lines), closing
        if t >= 0.2:
            s = pop((t - 0.2) / 0.5)
            rrect(d, [140, 200, 940, 420], 24, fill=RED, outline=BLACK, width=8)
            d.text((540, 260), p.get("stamp", "SAVE THIS"), font=_fh(int(130 * s)), fill=WHITE, anchor="ma")
        if t >= 1.2:
            d.text((120, 480), p.get("line1", "Smart tools,"), font=_fh(int(110 * pop((t - 1.2) / 0.4))), fill=BLACK)
            d.text((120, 610), p.get("line2", "zyaada mehnat nahi."), font=_fh(int(100 * pop((t - 1.6) / 0.4))), fill=BLACK)
        if t >= 2.8:
            tools = p.get("tools_line", ["5 tools: ChatGPT, Notion AI,", "Grammarly, Perplexity, Otter"])
            d.text((120, 780), tools[0], font=_fh2(48), fill=GREY)
            if len(tools) > 1:
                d.text((120, 840), tools[1], font=_fh2(48), fill=GREY)
            d.text((120, 930), p.get("closing", "Next time ke liye!"), font=_fh2(52), fill=GREEN)
    else:
        raise ValueError(f"unknown board template: {template!r}")


def load_storyboard(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    scenes = data["scenes"]
    if not scenes:
        raise ValueError("storyboard has no scenes")
    for sc in scenes:
        if sc["bg"] not in BG_COLOURS:
            raise ValueError(f"scene {sc.get('n')}: unknown bg {sc['bg']!r}")
        if "demo" not in sc or "template" not in sc["demo"]:
            raise ValueError(f"scene {sc.get('n')}: missing demo template")
        if not sc.get("sub"):
            raise ValueError(f"scene {sc.get('n')}: missing subtitle lines")
    return data


def floor_col(bg):
    return FLOOR_COLOURS.get(bg, (217, 164, 28))


def fit_font(text, start=40, maxw=920):
    fs = start
    while fs > 24 and font(FONT_SUB, fs).getlength(text) > maxw:
        fs -= 2
    return font(FONT_SUB, fs)


def draw_subtitles(d, sc, t):
    lines = sc["sub"]
    rrect(d, [55, 1815, 1025, 1912], 22, fill=SUBTITLE_BAR, outline=BLACK, width=4)
    if t >= 0.10:
        d.text((540, 1824), lines[0], font=fit_font(lines[0]), fill=WHITE, anchor="ma")
    if t >= sc.get("sub2_at", 999):
        d.text((540, 1864), lines[1], font=fit_font(lines[1]), fill=WHITE, anchor="ma")
    if "sub3" in sc and t >= sc.get("sub3_at", 999):
        d.rectangle([60, 1858, 1020, 1908], fill=SUBTITLE_BAR)
        d.text((540, 1864), sc["sub3"], font=fit_font(sc["sub3"]), fill=WHITE, anchor="ma")


def scene_frame(sc, t):
    img = Image.new("RGB", (W, H), BG_COLOURS[sc["bg"]])
    d = ImageDraw.Draw(img)
    fc = floor_col(sc["bg"])
    d.rectangle([0, 1780, W, H], fill=fc)
    d.line([(0, 1780), (W, 1780)], fill=BLACK, width=4)
    board(d, sc["demo"], t)
    speaking = t < sc["dur"]
    s_speaking = speaking and sc["speaker"] == "student"
    t_speaking = speaking and sc["speaker"] == "teacher"
    draw_student(d, 330, 1815, t, sc["spose"], s_speaking)
    draw_teacher(d, 750, 1815, t, sc["tpose"], t_speaking)
    draw_subtitles(d, sc, t)
    return img


def probe_duration(path):
    proc = subprocess.run([media_bins.ffprobe(), "-v", "error", "-show_entries", "format=duration",
                           "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed for {path}: {proc.stderr}")
    return float(proc.stdout.strip())


def render(storyboard_path, voice_dir, out, frames_dir=None, style="whiteboard"):
    if style is not None:
        set_style(style)
    data = load_storyboard(storyboard_path)
    scenes = data["scenes"]
    voice_dir = Path(voice_dir)
    out = Path(out)
    # Verify voice files exist and durations match the storyboard (within 0.6 s).
    for sc in scenes:
        vf = voice_dir / f"scene{sc['n']:02d}.mp3"
        if not vf.exists():
            raise FileNotFoundError(f"missing voice file: {vf}")
        actual = probe_duration(vf)
        if abs(actual - sc["dur"]) > 0.6:
            raise ValueError(f"scene {sc['n']}: storyboard dur {sc['dur']}s != voice {actual:.2f}s")
    durs = [sc["dur"] + (1.0 if i == len(scenes) - 1 else PAUSE) for i, sc in enumerate(scenes)]
    total = LEAD + sum(durs)
    n = int(round(total * FPS))
    print(f"total {total:.2f}s, {n} frames", flush=True)
    tmp = None
    if frames_dir is None:
        tmp = tempfile.TemporaryDirectory()
        frames_dir = Path(tmp.name)
    else:
        frames_dir = Path(frames_dir)
        frames_dir.mkdir(parents=True, exist_ok=True)
    starts = []
    cur = LEAD
    for d in durs:
        starts.append(cur)
        cur += d
    for i in range(n):
        t = i / FPS
        if t < LEAD:
            sc, lt = scenes[0], 0.0
        else:
            sc, lt = scenes[-1], durs[-1]
            for j, st in enumerate(starts):
                if st <= t < st + durs[j]:
                    sc, lt = scenes[j], t - st
                    break
        scene_frame(sc, lt).save(frames_dir / f"f{i:04d}.png")
        if i % 300 == 0:
            print(f"frame {i}/{n} t={t:.1f}s scene {sc['n']}", flush=True)
    job_dir = out.parent
    job_dir.mkdir(parents=True, exist_ok=True)
    silence = job_dir / "silence.mp3"
    lead = job_dir / "lead.mp3"
    silence_end = job_dir / "silence_end.mp3"
    for path, dur in ((silence, PAUSE), (lead, LEAD), (silence_end, 1.30)):
        subprocess.run([media_bins.ffmpeg(), "-y", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
                        "-t", str(dur), "-q:a", "9", "-acodec", "libmp3lame", str(path)], check=True)
    audio_list = job_dir / "audio_list.txt"
    with open(audio_list, "w", encoding="utf-8") as f:
        f.write("file 'lead.mp3'\n")
        for i, sc in enumerate(scenes):
            f.write(f"file 'voice/scene{sc['n']:02d}.mp3'\n")
            if i < len(scenes) - 1:
                f.write("file 'silence.mp3'\n")
        f.write("file 'silence_end.mp3'\n")
    voiceover = job_dir / "voiceover-full.mp3"
    subprocess.run([media_bins.ffmpeg(), "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(audio_list),
                    "-c:a", "libmp3lame", str(voiceover)], check=True)
    subprocess.run([media_bins.ffmpeg(), "-y", "-v", "error", "-framerate", str(FPS), "-i", str(frames_dir / "f%04d.png"),
                    "-i", str(voiceover), "-map", "0:v", "-map", "1:a",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", str(FPS), "-c:a", "aac", "-b:a", "128k",
                    "-movflags", "+faststart", "-shortest", str(out)], check=True)
    if tmp is not None:
        tmp.cleanup()
    print(f"wrote {out}")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Render an animated Reel from a storyboard JSON.")
    ap.add_argument("--storyboard", required=True)
    ap.add_argument("--voice-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--frames-dir", default=None)
    ap.add_argument("--style", default="whiteboard",
                    help="visual style from config/styles/ (default whiteboard)")
    args = ap.parse_args(argv)
    try:
        render(args.storyboard, args.voice_dir, args.out, args.frames_dir,
               style=args.style)
    except (ValueError, FileNotFoundError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
