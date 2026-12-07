# Discord

- `custom.discord` connects Muse to Discord through the Discord REST API v10. It authenticates with a bot token stored in the registered connection and calls only `discord.com`.

- The bot is Muse, application id 1579359698484994131, in Sammy's server 太空MI (guild 1320784060892708904). Its role had permissions 309237730304 at first; Sammy re-authorized 2026-12-07 with permissions 3460150141647984 (Manage Server, Manage Roles, Manage Channels, Manage Nicknames, Manage Emojis, Manage Webhooks, View Channel, plus the text permissions above; no Administrator).

- Helpers live in `~/workspace/custom-connectors/custom.discord/bin/`. `discord.py` runs one REST call. It uses curl, not urllib, because urllib proxy handling breaks the Authorization header on this VM.

## Connect

- The connection was registered with `credentials.request_api_access` and these details. Reuse them to reconnect.

```json
{
  "provider": "discord",
  "auth_scheme": "api_key",
  "placement": "custom_header:Authorization",
  "api_hosts": ["discord.com"]
}
```

- The stored credential value must start with `Bot ` followed by the bot token, because the store sends the value verbatim as the Authorization header and Discord requires `Authorization: Bot <token>`. A bare token without the prefix returns 401.

- The bot application was created in the Discord Developer Portal. Message Content Intent is on. The bot was invited with scope `bot` and permissions 309237730304.

- Before the first change in a conversation, prove access with a harmless read:

```text
python3 ~/workspace/custom-connectors/custom.discord/bin/discord.py get /users/@me
```

## Credentials

- The registered connection holds the credential. Helpers import `/opt/muse/skills/custom-connector-setup/bin/dynamic_credentials.py`, which returns an `hsurr:` surrogate and places it where the provider reads the key. Muse swaps in the real credential only on an approved request to a registered host.

- Never put a key, token, password or cookie in this doc, a helper, a command argument, an environment variable or a log. Never ask the user to paste one in chat.

- Keep redirects disabled on authenticated requests.

- On a 401 or 403, check the request first. Confirm that the helper attached the credential, that the host is registered and that the placement and scopes match.

- Only when a request that carried the credential is still rejected, call `credentials.request_api_access` with the details above and `"reconnect": true`.

## Read the bot user

- Returns the bot's own user object. Use it to prove the token works.

```text
python3 ~/workspace/custom-connectors/custom.discord/bin/discord.py get /users/@me
```

- Read the `id`, `username` and `bot` fields. Verified 2026-12-07: id 1579359698484994131, username Muse, bot true.

## List guild channels

- Lists every channel in a server, including categories (type 4) and text channels (type 0).

```text
python3 ~/workspace/custom-connectors/custom.discord/bin/discord.py get /guilds/1320784060892708904/channels
```

- Read `id`, `type`, `name` and `parent_id` for each channel. Verified 2026-12-07: 25 channels in 太空MI, including app-訂閱 (1570567132121661500), app-回報 (1576146279925416046) and app-costco (1576899189156216842) under the 斜槓 category.

## Read a channel

- Returns one channel's details.

```text
python3 ~/workspace/custom-connectors/custom.discord/bin/discord.py get /channels/1570567132121661500
```

## Create a channel

- Creates a channel in a server. This changes data, so only create after the user approves the name and category.

```text
python3 ~/workspace/custom-connectors/custom.discord/bin/discord.py post /guilds/1320784060892708904/channels '{"name":"3mi-dev","type":0,"parent_id":"1486313384852062299","topic":"..."}'
```

- Read the returned `id` and `name`. Verified 2026-12-07: created 3mi-dev, id 1579363446653329521, under the 斜槓 category (1486313384852062299). Creating a channel needs the Manage Channels permission; without it Discord returns 50013 Missing Permissions.

## Send a message

- Posts a message to a channel. This changes data, so only send after the user approves the exact text.

```text
python3 ~/workspace/custom-connectors/custom.discord/bin/discord.py post /channels/<channel_id>/messages '{"content": "..."}'
```

- Untested: sending a message has not been run yet.

## Create a thread

- Creates a public thread on a message. The thread id is the message id.

```text
python3 ~/workspace/custom-connectors/custom.discord/bin/discord.py post /channels/<channel_id>/messages/<message_id>/threads '{"name":"OTT-406 AdMob 接入 admin.3mi.ai","auto_archive_duration":1440}'
```

- Read the returned `id`, `type` (11 for a public thread) and `parent_id`. Verified 2026-12-07: created thread OTT-406 AdMob 接入 admin.3mi.ai on message 1579363635199737970 in 3mi-dev (1579363446653329521). Sending a message into a thread uses the same send endpoint with the thread id as the channel id, verified 2026-12-07.

## Recover from errors

- 401 Unauthorized means the token is wrong or the stored value lacks the `Bot ` prefix. Reconnect with the correct value, including the prefix.

- 403 Forbidden means the bot lacks permission in that channel or server. Fix the role or channel overrides, then retest.

- After a failed or timed-out change, check the current state with a read before trying again, because the first request may have completed.

## Limits

- This connector uses the REST API only. It does not hold a Gateway connection, so it cannot listen live for new messages. Reading new messages needs polling.

- Discord rate limits apply. Do not retry a 429 in a loop.

## Related skills

- Use `muse.skill_search` to find other skills and `muse.connector_search` to find other connectors.
