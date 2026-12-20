"""Post a GitHub release's notes to Discord #releases, in the bot's /release look.

Reads from the environment (the workflow sets them):
  DISCORD_WEBHOOK   the #releases webhook URL (unset = print the message instead)
  RELEASE_NAME, RELEASE_TAG, RELEASE_URL, RELEASE_BODY

In the release notes: [no-discord] skips the post, [ping] pings @everyone.
"""
from __future__ import annotations

import json
import os
import re
import urllib.request

YELLOW = 0xF0C945
STOP = ("everything from", "everyone whose work", "## install")
LIMIT = 4000  # Discord allows 4096 in an embed description


def notes(body: str) -> str:
    out: list[str] = []
    for raw in body.replace("\r\n", "\n").split("\n"):
        line = raw.rstrip()
        if line.lower().lstrip().startswith(STOP):
            break
        heading = re.match(r"#{1,6}\s+(.*)", line)
        if heading:
            if out and out[-1]:
                out.append("")
            out.append(f"**{heading.group(1).strip()}**")
            continue
        bullet = re.match(r"\s*[-*]\s+(.*)", line)
        out.append(f"• {bullet.group(1)}" if bullet else line)
    text = "\n".join(out).strip()
    text = re.sub(r"\n{3,}", "\n\n", text)
    if len(text) > LIMIT:
        text = text[:LIMIT].rsplit("\n", 1)[0] + "\n…"
    return text


def main() -> None:
    body = os.environ.get("RELEASE_BODY", "")
    if "[no-discord]" in body:
        print("[no-discord] in the notes: not posting.")
        return
    ping = "[ping]" in body
    body = body.replace("[ping]", "")

    tag = os.environ.get("RELEASE_TAG", "")
    name = os.environ.get("RELEASE_NAME") or f"Mastery {tag.lstrip('v')}"
    url = os.environ.get("RELEASE_URL") or "https://github.com/zteriox/mastery/releases/latest"

    payload = {
        "username": "Mastery",
        "content": "@everyone" if ping else None,
        "allowed_mentions": {"parse": ["everyone"] if ping else []},
        "embeds": [{
            "title": name,
            "url": url,
            "color": YELLOW,
            "description": notes(body) or "See the release page.",
            "fields": [{"name": "Download", "value": url, "inline": False}],
        }],
    }

    hook = os.environ.get("DISCORD_WEBHOOK", "").strip()
    if not hook:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        print("DISCORD_WEBHOOK not set: printed instead of posting.")
        return
    req = urllib.request.Request(
        hook, data=json.dumps(payload).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json", "User-Agent": "mastery-release-post/1.0"})
    with urllib.request.urlopen(req) as resp:
        print(f"Posted to Discord ({resp.status}).")


if __name__ == "__main__":
    main()
