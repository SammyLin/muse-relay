# muse-relay listener (MVP)

Listens to the Discord Gateway and answers fast. No polling: Discord
pushes new messages over a WebSocket, so a reply in a thread is seen
in well under a second instead of whenever someone happens to check.

## What it does today

- Connects to the Discord Gateway (`wss://gateway.discord.gg`, API v10).
- Listens only to the `3mi-dev` channel (`1579363446653329521`) and
  its threads. Thread parents are learned from `THREAD_CREATE`
  events, seeded at runtime, and resolved through the REST API when
  unknown.
- Ignores messages from bots (including itself) and de-duplicates
  by message id, so a reconnect does not double-reply.
- Logs every in-scope message to `listener.log` (JSON-ish lines).
- Posts one short acknowledgement back into the same thread:
  「收到，我看一下。」

## What it does NOT do yet

- It does not turn a message into a Rex task. That is the next step
  (see `../DESIGN.md`): parse which Linear card the thread belongs
  to, `rex send` into the matching session, `rex capture` for
  progress, and post the result back.
- It does not listen to Hermes, and it does not reply to bot messages.

## Files

- `listener.py` — the listener. Standard library only, no pip install.
- `test_listener.py` — tests with a mock Gateway on localhost.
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

The test starts a fake Gateway on `127.0.0.1:18765`, sends Hello,
READY, THREAD_CREATE and three MESSAGE_CREATE events (one human
message, one bot message, one duplicate), and checks that exactly
one dry-run reply is recorded. Expected output ends with
`ALL TESTS PASSED`.

To see the reply path without the mock, run with
`LISTENER_DRY_RUN=1` and a fake token against a local Gateway, or
just run the tests.

## Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `DISCORD_BOT_TOKEN` | (required) | Bot token, no prefix |
| `DISCORD_GUILD_ID` | `1320784060892708904` | 太空MI |
| `DISCORD_CHANNEL_ID` | `1579363446653329521` | 3mi-dev |
| `DISCORD_GATEWAY_URL` | `wss://gateway.discord.gg/?v=10&encoding=json` | Override for tests |
| `LISTENER_LOG` | `listener.log` | Log file |
| `LISTENER_STATE` | `.listener-state.json` | Resume/dedupe state |
| `LISTENER_REPLY` | `收到，我看一下。` | Acknowledgement text |
| `LISTENER_DRY_RUN` | unset | `1` = log replies, do not post |
