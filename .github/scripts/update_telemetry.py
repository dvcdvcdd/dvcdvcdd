#!/usr/bin/env python3
"""Generate Copland OS Enterprise telemetry SVG from live GitHub stats."""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import urllib.error
import urllib.request
from pathlib import Path

OWNER = os.environ.get("GITHUB_OWNER", "dvcdvcdd")
TOKEN = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
OUT_PATH = Path(__file__).resolve().parents[2] / "assets" / "wired-telemetry.svg"

COPLAND_LANG_COLORS = {
    "Dart": "#7FD8E8",
    "TypeScript": "#628BBB",
    "JavaScript": "#F5B74F",
    "PHP": "#9D8DF1",
    "Python": "#4ADE80",
    "HTML": "#FF4D6D",
    "Blade": "#FB7185",
    "CSS": "#38BDF8",
    "C++": "#A3F5FA",
    "Other": "#4E6B8E",
}
FALLBACK_PALETTE = ["#7FD8E8", "#628BBB", "#F5B74F", "#4ADE80", "#9D8DF1", "#38BDF8"]


def github_graphql(query: str, variables: dict[str, str]) -> dict:
    payload = json.dumps({"query": query, "variables": variables}).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "navi-wired-telemetry",
    }
    if TOKEN:
        headers["Authorization"] = f"Bearer {TOKEN}"
    req = urllib.request.Request("https://api.github.com/graphql", data=payload, headers=headers)
    with urllib.request.urlopen(req, timeout=20) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    if "errors" in body:
        raise RuntimeError(f"GraphQL error: {body['errors']}")
    return body["data"]


def github_rest(path: str) -> object:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "navi-wired-telemetry",
    }
    if TOKEN:
        headers["Authorization"] = f"Bearer {TOKEN}"
    req = urllib.request.Request(f"https://api.github.com/{path.lstrip('/')}", headers=headers)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def parse_user_payload(data: dict) -> dict:
    repos = data["repositories"]["nodes"]
    lang_bytes: dict[str, int] = {}
    stars = 0
    for repo in repos:
        stars += int(repo.get("stargazerCount", 0))
        for edge in repo.get("languages", {}).get("edges", []):
            name = edge["node"]["name"]
            lang_bytes[name] = lang_bytes.get(name, 0) + int(edge["size"])
    return {
        "public_repos": int(data["repositories"]["totalCount"]),
        "stars": stars,
        "followers": int(data["followers"]["totalCount"]),
        "contributions": int(data["contributionsCollection"]["contributionCalendar"]["totalContributions"]),
        "lang_bytes": lang_bytes,
    }


def fetch_metrics(from_json: str | None = None) -> dict:
    if from_json:
        raw = json.loads(Path(from_json).read_text(encoding="utf-8-sig"))
        payload = raw.get("data", raw)
        user_obj = payload.get("user") or payload.get("viewer")
        return parse_user_payload(user_obj)

    if TOKEN:
        query = """
        query($login: String!) {
          user(login: $login) {
            followers { totalCount }
            repositories(first: 100, ownerAffiliations: OWNER, privacy: PUBLIC, isFork: false) {
              totalCount
              nodes {
                stargazerCount
                languages(first: 10, orderBy: {field: SIZE, direction: DESC}) {
                  edges {
                    size
                    node { name }
                  }
                }
              }
            }
            contributionsCollection {
              contributionCalendar { totalContributions }
            }
          }
        }
        """
        data = github_graphql(query, {"login": OWNER})["user"]
        return parse_user_payload(data)

    # Unauthenticated REST fallback
    user = github_rest(f"users/{OWNER}")
    repos = github_rest(f"users/{OWNER}/repos?per_page=100&type=owner")
    lang_bytes = {}
    stars = 0
    public_count = 0
    for repo in repos:
        if repo.get("fork"):
            continue
        public_count += 1
        stars += int(repo.get("stargazers_count", 0))
        lang = repo.get("language")
        if lang:
            lang_bytes[lang] = lang_bytes.get(lang, 0) + max(int(repo.get("size", 1)), 1)
    return {
        "public_repos": public_count,
        "stars": stars,
        "followers": int(user.get("followers", 0)),
        "contributions": 0,
        "lang_bytes": lang_bytes,
    }


def build_svg(metrics: dict) -> str:
    now_utc = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d UTC")
    lang_bytes: dict[str, int] = metrics["lang_bytes"]
    total_bytes = sum(lang_bytes.values()) or 1

    sorted_langs = sorted(lang_bytes.items(), key=lambda item: item[1], reverse=True)
    top_langs = sorted_langs[:5]
    other_bytes = sum(size for _, size in sorted_langs[5:])
    if other_bytes > 0:
        top_langs.append(("Other", other_bytes))

    # Build stacked bar segments inside x=24..876 (width 852)
    bar_x = 24.0
    bar_w = 852.0
    bar_segments = []
    legend_items = []

    cursor_x = bar_x
    for idx, (name, size) in enumerate(top_langs):
        pct = (size / total_bytes) * 100.0
        seg_w = (size / total_bytes) * bar_w
        if idx == len(top_langs) - 1:
            seg_w = (bar_x + bar_w) - cursor_x
        color = COPLAND_LANG_COLORS.get(name, FALLBACK_PALETTE[idx % len(FALLBACK_PALETTE)])
        bar_segments.append(
            f'<rect x="{cursor_x:.2f}" y="150" width="{max(seg_w, 1.0):.2f}" height="12" fill="{color}"/>'
        )
        cursor_x += seg_w

        col = idx % 3
        row = idx // 3
        lx = 24 + col * 290
        ly = 186 + row * 24
        safe_name = html.escape(name)
        legend_items.append(
            f'<rect x="{lx}" y="{ly - 9}" width="9" height="9" rx="2" fill="{color}"/>'
            f'<text x="{lx + 16}" y="{ly}" class="mono" font-size="11.5" fill="#EDF7FF">{safe_name}</text>'
            f'<text x="{lx + 132}" y="{ly}" class="mono" font-size="11.5" fill="#8BA8C8">{pct:.1f}%</text>'
        )

    kpis = [
        ("PUBLIC_REPOS", str(metrics["public_repos"]), "#7FD8E8"),
        ("YEAR_CONTRIBS", str(metrics["contributions"]) if metrics["contributions"] > 0 else "--", "#A3F5FA"),
        ("TOTAL_STARS", str(metrics["stars"]), "#F5B74F"),
        ("FOLLOWERS", str(metrics["followers"]), "#4ADE80"),
    ]
    kpi_cards = []
    for idx, (label, value, accent) in enumerate(kpis):
        kx = 24 + idx * 216
        kpi_cards.append(
            f'<rect x="{kx}" y="46" width="204" height="68" rx="5" fill="#081024" stroke="#253D6E" stroke-width="1"/>'
            f'<text x="{kx + 14}" y="68" class="mono" font-size="10.5" fill="#8BA8C8" letter-spacing="1">{label}</text>'
            f'<text x="{kx + 14}" y="99" class="mono" font-size="24" font-weight="700" fill="{accent}">{html.escape(value)}</text>'
        )

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="900" height="232" viewBox="0 0 900 232" role="img" aria-label="NAVI Wired Telemetry">
  <defs>
    <clipPath id="barClip">
      <rect x="24" y="150" width="852" height="12" rx="4"/>
    </clipPath>
    <pattern id="grid3" width="24" height="24" patternUnits="userSpaceOnUse">
      <path d="M 24 0 L 0 0 0 24" fill="none" stroke="#13213F" stroke-width="0.6" opacity="0.5"/>
    </pattern>
    <style>
      .mono {{ font-family: 'JetBrains Mono', 'Fira Code', 'Cascadia Mono', Consolas, monospace; }}
    </style>
  </defs>

  <rect width="900" height="232" rx="8" fill="#00000B"/>
  <rect width="900" height="232" rx="8" fill="url(#grid3)"/>
  <rect x="1" y="1" width="898" height="230" rx="7" fill="none" stroke="#253D6E" stroke-width="1.2"/>

  <!-- Top Bar -->
  <rect x="1" y="1" width="898" height="30" rx="7" fill="#081024"/>
  <rect x="1" y="21" width="898" height="10" fill="#081024"/>
  <line x1="1" y1="31" x2="899" y2="31" stroke="#253D6E" stroke-width="1"/>
  <text x="18" y="20" class="mono" font-size="11.5" font-weight="700" fill="#7FD8E8" letter-spacing="1.2">LAYER 03 // WIRED_TELEMETRY</text>
  <text x="882" y="20" text-anchor="end" class="mono" font-size="10.5" fill="#4ADE80">SYNC :: {now_utc}</text>

  <!-- KPI Cells -->
  {"".join(kpi_cards)}

  <!-- Language Spectrum -->
  <text x="24" y="139" class="mono" font-size="10.5" fill="#8BA8C8" letter-spacing="1">PUBLIC_LANGUAGE_SPECTRUM</text>
  <text x="876" y="139" text-anchor="end" class="mono" font-size="10" fill="#4E6B8E">SOURCE: NON-FORK PUBLIC REPOS</text>
  <rect x="24" y="150" width="852" height="12" rx="4" fill="#081024" stroke="#253D6E" stroke-width="1"/>
  <g clip-path="url(#barClip)">
    {"".join(bar_segments)}
  </g>

  <!-- Legend -->
  {"".join(legend_items)}
</svg>
"""


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate wired-telemetry.svg")
    parser.add_argument("--from-json", help="Optional path to pre-fetched GraphQL JSON")
    args = parser.parse_args()

    metrics = fetch_metrics(from_json=args.from_json)
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(build_svg(metrics), encoding="utf-8")
    print(f"Wrote {OUT_PATH} ({metrics['public_repos']} public repos, {metrics['contributions']} contribs)")


if __name__ == "__main__":
    main()
