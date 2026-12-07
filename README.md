# muse-relay

Discord thread workspace for 3mi.ai: the Muse bot listens in Discord
threads, dispatches work to Rex sessions on OttoMacmini, and reports
results back to the thread.

## The idea

One Linear card, one Discord thread, one Rex session.

- A Linear card gets a thread in the `3mi-dev` Discord channel.
- Discussion, diagrams and the merge decision all happen in that thread.
- Code work runs in a Rex session on the Mac mini (OttoMacmini) with
  Claude Code. PR links and screenshots come back to the thread.
- Sammy decides in the thread: approach, merge, and when to submit
  for review.

## Status (2026-12-07)

- Discord bot **Muse** is connected and verified: application id
  `1579359698484994131`, in server 太空MI, channel `3mi-dev`
  (`1579363446653329521`).
- The bot can read channels, send messages, create channels and
  create threads via the REST API. See `discord/CONNECTOR.md`.
- First thread is live: OTT-406 (AdMob into admin.3mi.ai).
- Not yet built: the listener. The bot is REST-only today, so it
  cannot hear new messages in a thread on its own. The plan is a
  small resident listener on the Mac mini (Gateway WebSocket, in the
  style of [openab](https://github.com/openabdev/openab)) that
  forwards thread messages to the right Rex session and posts
  progress back.

## Layout

- `README.md` — this file.
- `discord/CONNECTOR.md` — how the Discord connector works, with
  verified operations.
- `discord/connector.yaml` — connector descriptor.
- `discord/bin/discord.py` — one-call REST helper (`get` / `post`).

## Setup notes

- The bot token is stored in Muse's secure connection, never in
  this repo. It must be stored **with the `Bot ` prefix**, because
  the store sends the value verbatim as the `Authorization` header
  and Discord requires `Authorization: Bot <token>`. A bare token
  returns 401.
- Message Content Intent is on. The bot was invited with scope
  `bot` and permissions `3460150141647984` (Manage Server, Manage
  Roles, Manage Channels, plus the usual text permissions; no
  Administrator).
- The helper uses curl, not urllib: urllib's proxy handling breaks
  the `Authorization` header on the Muse VM.
