#!/usr/bin/env python3
"""Generate a dark-themed SVG chart of GitHub commit activity by hour (UTC+1)."""

from __future__ import annotations

import json
import math
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

USERNAME = os.environ.get("GITHUB_USERNAME", "rubenillob-dot")
UTC_OFFSET_HOURS = int(os.environ.get("UTC_OFFSET_HOURS", "1"))
OUTPUT_PATH = Path(__file__).resolve().parent.parent / "assets" / "stats" / "productive-time.svg"


def fetch_json(url: str, token: str | None = None, body: dict | None = None) -> dict | list:
    headers = {
        "User-Agent": f"{USERNAME}-profile-stats",
        "Accept": "application/vnd.github+json",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    data = json.dumps(body).encode("utf-8") if body is not None else None
    if data is not None:
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_hours_via_graphql(username: str, token: str, offset_hours: int) -> list[int]:
    query = """
    query($login: String!, $after: String) {
      user(login: $login) {
        id
        repositories(
          first: 50,
          after: $after,
          ownerAffiliations: OWNER,
          isFork: false,
          orderBy: {field: PUSHED_AT, direction: DESC}
        ) {
          pageInfo {
            hasNextPage
            endCursor
          }
          nodes {
            name
            defaultBranchRef {
              target {
                ... on Commit {
                  history(first: 100) {
                    nodes {
                      committedDate
                      author {
                        user {
                          login
                        }
                      }
                    }
                  }
                }
              }
            }
          }
        }
      }
    }
    """
    counts = [0] * 24
    tz = timezone(timedelta(hours=offset_hours))
    cursor = None

    for _ in range(5):
        payload = fetch_json(
            "https://api.github.com/graphql",
            token=token,
            body={"query": query, "variables": {"login": username, "after": cursor}},
        )
        if not isinstance(payload, dict) or "errors" in payload:
            raise RuntimeError(f"GraphQL error: {payload}")

        user = payload.get("data", {}).get("user")
        if not user:
            raise RuntimeError("User not found in GraphQL response")

        repos_conn = user["repositories"]
        for repo in repos_conn.get("nodes") or []:
            branch = repo.get("defaultBranchRef")
            if not branch:
                continue
            target = branch.get("target") or {}
            history = target.get("history") or {}
            for commit in history.get("nodes") or []:
                author_user = (commit.get("author") or {}).get("user")
                if author_user and author_user.get("login", "").lower() != username.lower():
                    continue
                iso_date = commit.get("committedDate")
                if not iso_date:
                    continue
                dt = datetime.fromisoformat(iso_date.replace("Z", "+00:00")).astimezone(tz)
                counts[dt.hour] += 1

        page_info = repos_conn.get("pageInfo") or {}
        if not page_info.get("hasNextPage"):
            break
        cursor = page_info.get("endCursor")

    if sum(counts) == 0:
        raise RuntimeError("No commits collected via GraphQL")
    return counts


def fetch_hours_via_summary_card(username: str, offset_hours: int) -> list[int]:
    url = (
        "https://github-profile-summary-cards.vercel.app/api/cards/productive-time"
        f"?username={username}&theme=github_dark&utcOffset={offset_hours}"
    )
    req = urllib.request.Request(url, headers={"User-Agent": f"{USERNAME}-profile-stats"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        svg = resp.read().decode("utf-8")

    # Extract Y-axis ticks (e.g., 0, 10, ..., 70) to recover exact commit counts.
    tick_values = [
        int(m.group(1))
        for m in re.finditer(r'<text[^>]*x="-9"[^>]*>(\d+)</text>', svg)
    ]
    y_max = max(tick_values) if tick_values else 100

    bar_heights = [
        float(m.group(1))
        for m in re.finditer(r'<rect class="bar"[^>]*height="([0-9.]+)"', svg)
    ]
    if len(bar_heights) != 24:
        raise RuntimeError(f"Unexpected bar count from summary card: {len(bar_heights)}")

    return [round((h / 100.0) * y_max) for h in bar_heights]


def nice_y_max(max_val: int) -> tuple[int, int]:
    if max_val <= 10:
        return 10, 2
    if max_val <= 20:
        return 20, 5
    if max_val <= 50:
        top = math.ceil(max_val / 10) * 10
        return top, 10
    step = 20 if max_val > 80 else 15 if max_val > 60 else 10
    top = math.ceil(max_val / step) * step
    return top, step


def format_offset(offset_hours: int) -> str:
    sign = "+" if offset_hours >= 0 else ""
    return f"UTC{sign}{offset_hours}"


def render_svg(counts: list[int], offset_hours: int) -> str:
    width = 380
    height = 215
    total = sum(counts)
    max_count = max(counts) if counts else 0
    peak_hour = counts.index(max_count) if max_count > 0 else 16
    peak_next = (peak_hour + 1) % 24

    y_top, y_step = nice_y_max(max_count)

    # Chart plotting box inside 380x215 card (matches top-langs dimensions exactly)
    left = 42.0
    right = 360.0
    top = 56.0
    bottom = 166.0
    chart_w = right - left
    chart_h = bottom - top

    slot_w = chart_w / 24.0
    bar_w = slot_w * 0.68
    bar_pad = (slot_w - bar_w) / 2.0

    # Grid lines & Y-axis ticks
    grid_parts: list[str] = []
    tick = 0
    while tick <= y_top:
        y = bottom - (tick / y_top) * chart_h
        stroke = "#30363d" if tick == 0 else "#21262d"
        dash = "" if tick == 0 else ' stroke-dasharray="3 3"'
        grid_parts.append(
            f'    <line x1="{left:.1f}" y1="{y:.1f}" x2="{right:.1f}" y2="{y:.1f}" '
            f'stroke="{stroke}" stroke-width="1"{dash}/>'
        )
        grid_parts.append(
            f'    <text x="{left - 8:.1f}" y="{y + 3.5:.1f}" text-anchor="end" '
            f'fill="#8b949e" font-size="9.5">{tick}</text>'
        )
        tick += y_step

    # Bars
    bar_parts: list[str] = []
    peak_threshold = max_count * 0.90 if max_count > 0 else 1
    for hour, count in enumerate(counts):
        x = left + hour * slot_w + bar_pad
        if count <= 0:
            bar_parts.append(
                f'    <rect x="{x:.2f}" y="{bottom - 1.5:.2f}" width="{bar_w:.2f}" height="1.5" '
                f'rx="0.75" fill="#21262d"><title>{hour:02d}:00 - 0 commits</title></rect>'
            )
            continue

        bh = max(3.0, (count / y_top) * chart_h)
        y = bottom - bh
        fill = "url(#barPeak)" if count >= peak_threshold else "url(#barGrad)"
        bar_parts.append(
            f'    <rect x="{x:.2f}" y="{y:.2f}" width="{bar_w:.2f}" height="{bh:.2f}" '
            f'rx="2.5" fill="{fill}"><title>{hour:02d}:00 - {count} commits</title></rect>'
        )

    # X-axis labels
    x_ticks = [0, 4, 8, 12, 16, 20, 23]
    x_parts: list[str] = []
    for hr in x_ticks:
        cx = left + hr * slot_w + slot_w / 2.0
        x_parts.append(
            f'    <text x="{cx:.2f}" y="{bottom + 15:.1f}" text-anchor="middle" '
            f'fill="#8b949e" font-size="9.5">{hr:02d}h</text>'
        )

    offset_label = format_offset(offset_hours)
    peak_label = f"Pico {peak_hour:02d}h–{peak_next:02d}h"

    return f'''<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}" fill="none" xmlns="http://www.w3.org/2000/svg" role="img" aria-labelledby="titleId descId">
  <title id="titleId">Horas de mayor productividad de {USERNAME} ({offset_label})</title>
  <desc id="descId">Distribución de {total} commits por hora del día en horario local ({offset_label}). Pico de actividad entre las {peak_hour:02d}:00 y las {peak_next:02d}:00.</desc>
  <defs>
    <linearGradient id="barGrad" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#818cf8"/>
      <stop offset="100%" stop-color="#4f46e5"/>
    </linearGradient>
    <linearGradient id="barPeak" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#22d3ee"/>
      <stop offset="100%" stop-color="#6366f1"/>
    </linearGradient>
  </defs>
  <style>
    .title {{ font: 600 14px 'Segoe UI', Ubuntu, 'Helvetica Neue', Sans-Serif; fill: #818cf8; }}
    .badge {{ font: 600 10px 'Segoe UI', Ubuntu, 'Helvetica Neue', Sans-Serif; fill: #22d3ee; }}
    .axis {{ font: 400 9.5px 'Segoe UI', Ubuntu, 'Helvetica Neue', Sans-Serif; }}
    .footer {{ font: 400 10px 'Segoe UI', Ubuntu, 'Helvetica Neue', Sans-Serif; fill: #8b949e; }}
  </style>

  <!-- Card frame -->
  <rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="10" fill="#0d1117" stroke="#30363d"/>

  <!-- Header -->
  <text x="20" y="30" class="title">Horas de mayor productividad</text>
  <rect x="278" y="16" width="82" height="20" rx="10" fill="#161b22" stroke="#30363d"/>
  <text x="319" y="29.5" text-anchor="middle" class="badge">{peak_label}</text>

  <!-- Grid & Y-axis -->
  <g class="axis">
{chr(10).join(grid_parts)}
  </g>

  <!-- Hourly commit bars -->
  <g>
{chr(10).join(bar_parts)}
  </g>

  <!-- X-axis -->
  <g class="axis">
{chr(10).join(x_parts)}
  </g>

  <!-- Footer -->
  <text x="20" y="201" class="footer">{total} commits registrados</text>
  <text x="360" y="201" text-anchor="end" class="footer">Hora local Madrid ({offset_label})</text>
</svg>
'''


def main() -> int:
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    counts: list[int] | None = None

    if token:
        try:
            counts = fetch_hours_via_graphql(USERNAME, token, UTC_OFFSET_HOURS)
            print(f"Collected {sum(counts)} commits via GitHub GraphQL API.")
        except Exception as exc:  # noqa: BLE001
            print(f"GraphQL fetch failed ({exc}), falling back to summary card...", file=sys.stderr)

    if counts is None:
        counts = fetch_hours_via_summary_card(USERNAME, UTC_OFFSET_HOURS)
        print(f"Collected {sum(counts)} commits via summary card fallback.")

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    svg = render_svg(counts, UTC_OFFSET_HOURS)
    OUTPUT_PATH.write_text(svg, encoding="utf-8")
    print(f"Wrote {OUTPUT_PATH} ({len(svg)} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
