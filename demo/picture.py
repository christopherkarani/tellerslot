#!/usr/bin/env python3
"""Draws README.md's picture from what the demo really prints. The first part is there from the start, the rest shows line by line, and all of it stays.

usage: docker run --rm -e COLOR=1 -e FAST=1 tellerslot-demo | demo/picture.py > demo/demo.svg
"""
import html
import re
import sys

COLORS = {"0": "#c9d1d9", "1": "#ffffff", "31": "#ff7b72", "32": "#7ee787", "36": "#79c0ff"}
lines = sys.stdin.read().rstrip("\n").split("\n")
wide, high = 920, 22 * len(lines) + 74
out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {wide} {high}" font-family="ui-monospace,SFMono-Regular,Menlo,Consolas,monospace" font-size="14">',
       "<title>The Tellerslot demo in a terminal</title>",
       "<style>g{animation:show .01s both}@keyframes show{from{opacity:0}}@media(prefers-reduced-motion:reduce){g{animation:none}}</style>",
       f'<rect width="{wide}" height="{high}" rx="10" fill="#0d1117"/>',
       *(f'<circle cx="{x}" cy="22" r="6" fill="{c}"/>' for x, c in ((24, "#ff5f57"), (44, "#febc2e"), (64, "#28c840")))]
when = 0
for i, line in enumerate(lines):
    # Slower where there is something to read.
    if "2. " in line or when:
        when += 0.9 if "agent>" in line else 0.25
    parts = re.split(r"\033\[(\d+)m", line)
    text = "".join(f'<tspan fill="{COLORS[c]}"{" font-weight=" + chr(34) + "700" + chr(34) if c == "1" else ""}>{html.escape(part)}</tspan>'
                   for c, part in zip(["0", *parts[1::2]], parts[::2]) if part)
    shown = f'<text x="22" y="{60 + 22 * i}" xml:space="preserve">{text}</text>'
    out.append(f'<g style="animation-delay:{when + 1:.2f}s">{shown}</g>' if when else shown)
print("\n".join([*out, "</svg>"]))
