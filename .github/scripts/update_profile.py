#!/usr/bin/env python3
"""Refresh the generated blocks in the GitHub profile README.

The README carries two generated sections, each fenced by HTML comment markers.
This script rewrites the contents between the markers so the page stays
accurate without a human editing it:

    <!-- PROJECTS:START --> ... <!-- PROJECTS:END -->
    <!-- OSS:START -->      ... <!-- OSS:END -->

Everything outside the markers is hand-written prose and is never touched.

If the GitHub API is unreachable or rate-limited, each block is left exactly
as it was, so a failed run can never make the README worse.

Run by .github/workflows/update-profile.yml. Local dry run:

    python .github/scripts/update_profile.py --dry-run
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

USER = os.environ.get("GH_USER", "rishabhx29")
TOKEN = os.environ.get("GITHUB_TOKEN", "")
API = "https://api.github.com"
README = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "README.md")

# ---------------------------------------------------------------------------
# Configuration. To add a project or an upstream project, edit here and the
# README follows on the next run.
# ---------------------------------------------------------------------------

FEATURED = [
    {
        "repo": "tessera",
        "blurb": "Offline search for images and docs via OCR + SigLIP.",
        "stack": "Rust · Tauri · ONNX · SQLite",
    },
    {
        "repo": "todoke",
        "blurb": "Cross-platform LAN file sharing with BLAKE3 receipts.",
        "stack": "Rust · Tauri · Svelte · TypeScript",
    },
    {
        "repo": "Traceon",
        "blurb": "AST codebase analyzer with interactive dependency graphs.",
        "stack": "Next.js · TypeScript · React Flow",
    },
    {
        "repo": "velokey",
        "blurb": "Real-time multiplayer typing races with server anti-cheat.",
        "stack": "Next.js · TypeScript · PartyKit",
    },
]

# Only upstream projects worth naming on a profile go in this list. Class
# projects, forks and personal experiments are deliberately excluded.
WATCHED = [
    {
        "repo": "mantinedev/mantine",
        "label": "Mantine",
        "note": "React component library",
    },
    {
        "repo": "pingdotgg/t3code",
        "label": "T3 Code",
        "note": "Open-source AI coding agent",
    },
    {
        "repo": "celery/celery",
        "label": "Celery",
        "note": "Distributed task queue for Python",
    },
    {
        "repo": "metacall/metassr",
        "label": "MetaSSR",
        "note": "Rust &amp; MetaCall SSR framework",
    },
]


# ---------------------------------------------------------------------------
# GitHub API
# ---------------------------------------------------------------------------


def api_get(path: str, params: dict | None = None, attempts: int = 3) -> dict | list | None:
    """GET a GitHub API path. Returns None on any failure, never raises.

    A single flaky connection must not take the whole run down, so transport
    errors are retried a few times and then reported as "no data" rather than
    as a crash. The caller keeps the previous block content in that case.
    """
    url = f"{API}{path}"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "profile-readme-bot",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if TOKEN:
        headers["Authorization"] = f"Bearer {TOKEN}"

    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            request = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.loads(response.read().decode("utf-8"))
        except (urllib.error.HTTPError, urllib.error.URLError) as exc:
            last_error = exc
            # A rate limit or a server error is worth another try; a 404 or
            # 401 will not become a 200 on the next attempt.
            status = getattr(exc, "code", None)
            if status and status not in (403, 429, 500, 502, 503, 504):
                break
        except (OSError, http.client.HTTPException, TimeoutError, json.JSONDecodeError) as exc:
            last_error = exc
        if attempt < attempts:
            time.sleep(2 * attempt)

    print(f"  ! GET {path} failed: {last_error}", file=sys.stderr)
    return None


def repo_stats(owner: str, repo: str) -> dict | None:
    return api_get(f"/repos/{owner}/{repo}")


def merged_pr_count(query: str) -> int:
    result = api_get("/search/issues", {"q": query, "per_page": 1})
    if not isinstance(result, dict):
        return -1
    return int(result.get("total_count", -1))


# ---------------------------------------------------------------------------
# Block rendering
# ---------------------------------------------------------------------------


def render_projects(user: str) -> str | None:
    """Render the four featured projects as side-by-side HTML table cards."""
    cells = []
    for entry in FEATURED:
        stats = repo_stats(user, entry["repo"])
        if stats is None:
            return None
        stars = stats.get("stargazers_count", 0)
        url = f"https://github.com/{user}/{entry['repo']}"
        cells.append(
            f'    <td width="25%" valign="top">\n'
            f'      <strong><a href="{url}">{entry["repo"]}</a></strong> &nbsp;<sub>★ {stars}</sub><br /><br />\n'
            f'      {entry["blurb"]}<br /><br />\n'
            f'      <sub>{entry["stack"]}</sub>\n'
            f'    </td>'
        )
    return "<table>\n  <tr>\n" + "\n".join(cells) + "\n  </tr>\n</table>"


def render_oss(user: str) -> str | None:
    """Render the upstream open-source contributions summary table."""
    rows = []
    for entry in WATCHED:
        count = merged_pr_count(f"author:{user} type:pr is:merged repo:{entry['repo']}")
        if count < 0:
            return None
        url = f"https://github.com/{entry['repo']}"
        rows.append(
            f'| [{entry["label"]}]({url}) '
            f'| {entry["note"]} '
            f'| {count} |'
        )
    header = "| Upstream project | What it is | Merged PRs |\n| --- | --- | --- |"
    return header + "\n" + "\n".join(rows)


# ---------------------------------------------------------------------------
# README rewriting
# ---------------------------------------------------------------------------

BLOCKS = {
    "PROJECTS": render_projects,
    "OSS": render_oss,
}


def replace_block(readme: str, name: str, content: str) -> str:
    pattern = re.compile(
        rf"(<!--\s*{name}:START\s*-->)(.*?)(<!--\s*{name}:END\s*-->)",
        re.DOTALL,
    )
    if not pattern.search(readme):
        print(f"  ! markers for {name} not found, skipping", file=sys.stderr)
        return readme
    return pattern.sub(lambda m: f"{m.group(1)}\n{content}\n{m.group(3)}", readme, count=1)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="print the result instead of writing it")
    args = parser.parse_args()

    if not os.path.exists(README):
        print(f"README not found at {README}", file=sys.stderr)
        return 1

    with open(README, "r", encoding="utf-8") as handle:
        readme = handle.read()

    updated = readme
    for name, renderer in BLOCKS.items():
        try:
            content = renderer(USER)
        except Exception as exc:  # never let one block take the run down
            print(f"  ! {name}: {exc}", file=sys.stderr)
            content = None
        if content is None:
            print(f"  = {name}: keeping the previous content (API unavailable)")
            continue
        updated = replace_block(updated, name, content)
        print(f"  + {name}: refreshed")

    if updated == readme:
        print("README already up to date")
        return 0

    if args.dry_run:
        print(updated)
        return 0

    with open(README, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(updated)
    print(f"README updated: {README}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
