#!/usr/bin/env python3
"""Discord REST API helper for Muse's dedicated bot.

Auth: Bot token stored in custom.discord, stored WITH the "Bot " prefix
(Discord requires `Authorization: Bot <token>` and the secure store sends
the stored value verbatim as the Authorization header). Uses curl (not
urllib) because urllib's proxy handling breaks the Authorization header
on this VM. The hsurr: surrogate is passed to curl; authd swaps it for
the real stored value on egress. Never print the token or the surrogate.
Usage:
  python3 discord.py get /users/@me
  python3 discord.py get /guilds/<guild_id>/channels
  python3 discord.py post /channels/<channel_id>/messages '{"content": "..."}'
"""
import json
import subprocess
import sys

sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
from dynamic_credentials import dynamic_credential_entry

BASE = "https://discord.com/api/v10"


def call(method, path, body=None):
    entry = dynamic_credential_entry("custom.discord", "access_token")
    surrogate = str(entry["surrogate"]).strip()
    cmd = [
        "curl", "-s", "-m", "30",
        "-H", f"Authorization: {surrogate}",
        "-H", "User-Agent: DiscordBot (Muse, 1.0)",
        "-X", method.upper(),
        BASE + path,
    ]
    if body is not None:
        cmd += ["-H", "Content-Type: application/json", "--data", json.dumps(body)]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=40)
    if result.returncode != 0:
        raise RuntimeError(f"curl failed rc={result.returncode}: {result.stderr[:300]}")
    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError:
        raise RuntimeError(f"non-JSON response: {result.stdout[:300]}")
    if isinstance(data, dict) and "code" in data and "message" in data:
        raise RuntimeError(f"Discord API error: {data}")
    return data


if __name__ == "__main__":
    method = sys.argv[1]
    path = sys.argv[2]
    body = json.loads(sys.argv[3]) if len(sys.argv) > 3 else None
    print(json.dumps(call(method, path, body), ensure_ascii=False, indent=2))
