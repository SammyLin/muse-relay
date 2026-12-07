# muse-relay listener (v1)

Listens to the Discord Gateway and hands every human message in the
`3mi-dev` channel and its threads to Muse through a queue file. No
polling: Discord pushes new messages over a WebSocket, so a message is
in the queue well under a second after it is posted. Muse reads the
queue over SSH every 2 minutes, answers in the thread and dispatches
work to Rex (see `../DESIGN.md`).

## What it does

- Connects to the Discord Gateway (`wss://gateway.discord.gg`, API v10).
- Listens only to the `3mi-dev` channel (`1579363446653329521`) and
  its threads. Thread parents and names are learned from
  `THREAD_CREATE` / `THREAD_UPDATE` events and resolved through the
  REST API when unknown.
- Ignores messages from bots (including itself) and de-duplicates by
  message id, so a reconnect or restart does not queue a message twice.
- Appends one JSON line per message to the inbox queue
  (`~/.local/share/muse-relay/inbox.jsonl`). The format, the
  de-duplication rule and how to read it are in `../DESIGN.md`,
  section "Inbox queue".
- Does **not** reply. The only thing it ever posts is a one-time notice
  in the thread when the queue cannot be written; it keeps the message
  and retries every 30 seconds.

## What it does NOT do

- It does not decide anything and does not touch Rex. Muse does.
- It does not queue edits, deletions, reactions or bot messages.

## Files

- `listener.py` — the listener. Standard library only, no pip install.
- `test_listener.py` — tests: filter, queue format, write failure, mock Gateway.
- `requirements.txt` — empty on purpose: standard library only.

## Run it

```bash
export DISCORD_BOT_TOKEN='...'   # bot token, WITHOUT the "Bot " prefix
python3 listener.py
```

Stop with Ctrl-C. State (Gateway session id, sequence number, seen
message ids) is saved to `.listener-state.json`, so a restart resumes
instead of replaying old messages.

## Test it (no real Discord needed)

```bash
python3 test_listener.py
```

The tests use a temporary directory for the queue, state and log. They
check the filter (bot, duplicate, other channel), the queue line format,
that a failed write is kept, persisted, announced once and flushed in
order, and run a fake Gateway on `127.0.0.1:18765` (Hello, READY,
THREAD_CREATE and three MESSAGE_CREATE events: one human, one bot, one
duplicate) that must produce exactly one queue line and no Discord post.
Expected output ends with `ALL TESTS PASSED`.

## Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `DISCORD_BOT_TOKEN` | (required) | Bot token, no prefix |
| `DISCORD_GUILD_ID` | `1320784060892708904` | 太空MI |
| `DISCORD_CHANNEL_ID` | `1579363446653329521` | 3mi-dev |
| `DISCORD_GATEWAY_URL` | `wss://gateway.discord.gg/?v=10&encoding=json` | Override for tests |
| `DISCORD_OWNER_ID` | `598355002972700738` | Sammy; sets `is_sammy` |
| `LISTENER_INBOX` | `~/.local/share/muse-relay/inbox.jsonl` | Queue file Muse reads |
| `LISTENER_LOG` | `listener.log` | Log file |
| `LISTENER_STATE` | `.listener-state.json` | Resume/dedupe state |
| `LISTENER_DRY_RUN` | unset | `1` = log Discord posts, do not send |
