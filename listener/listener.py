#!/usr/bin/env python3
"""muse-relay listener (MVP): hear Discord threads, answer fast.

Listens to the Discord Gateway (WebSocket, no polling) for new messages
in the 3mi-dev channel and its threads, logs them, and posts a short
acknowledgement back into the same thread.

Zero third-party dependencies: the WebSocket client is implemented with
the standard library (socket + ssl + struct + base64). That keeps the
deploy on the Mac mini simple: python3 is enough.

Config (environment variables):
  DISCORD_BOT_TOKEN   required. Bot token WITHOUT any prefix; the code
                      adds "Bot " itself. Never commit a token.
  DISCORD_GUILD_ID    default 1320784060892708904 (太空MI)
  DISCORD_CHANNEL_ID  default 1579363446653329521 (3mi-dev)
  DISCORD_GATEWAY_URL override for tests, e.g. ws://127.0.0.1:8765
  LISTENER_LOG        default listener.log
  LISTENER_STATE      default .listener-state.json
  LISTENER_REPLY      default "收到，我看一下。"
  LISTENER_DRY_RUN=1  log replies instead of posting (for tests)

Run:  DISCORD_BOT_TOKEN=... python3 listener.py
Stop: Ctrl-C. State (session id, sequence, seen message ids) is saved
so the next start resumes the Gateway session instead of replaying.
"""
import base64
import json
import logging
import os
import random
import socket
import ssl
import struct
import sys
import threading
import time

GUILD_ID = os.environ.get("DISCORD_GUILD_ID", "1320784060892708904")
CHANNEL_ID = os.environ.get("DISCORD_CHANNEL_ID", "1579363446653329521")
GATEWAY_URL = os.environ.get(
    "DISCORD_GATEWAY_URL", "wss://gateway.discord.gg/?v=10&encoding=json"
)
LOG_PATH = os.environ.get("LISTENER_LOG", "listener.log")
STATE_PATH = os.environ.get("LISTENER_STATE", ".listener-state.json")
REPLY_TEXT = os.environ.get("LISTENER_REPLY", "收到，我看一下。")
DRY_RUN = os.environ.get("LISTENER_DRY_RUN", "") == "1"
API_BASE = "https://discord.com/api/v10"

# Gateway intents: GUILDS (1) | GUILD_MESSAGES (1<<9) | MESSAGE_CONTENT (1<<15)
INTENTS = 1 | (1 << 9) | (1 << 15)

# Close codes that mean "stop, do not reconnect": bad token, bad intents.
FATAL_CLOSE_CODES = {4004, 4012, 4013, 4014}

log = logging.getLogger("muse-relay-listener")


def setup_logging():
    handler = logging.FileHandler(LOG_PATH, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    log.addHandler(handler)
    log.addHandler(console)
    log.setLevel(logging.INFO)


# --------------------------------------------------------------------------
# Minimal WebSocket client (RFC 6455, text frames only, stdlib only)
# --------------------------------------------------------------------------

def _mask_payload(mask_key, payload):
    return bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))


def encode_frame(payload, opcode=0x1):
    """Encode one masked client text frame."""
    header = bytearray([0x80 | opcode])
    length = len(payload)
    if length < 126:
        header.append(0x80 | length)
    elif length < 65536:
        header.append(0x80 | 126)
        header += struct.pack(">H", length)
    else:
        header.append(0x80 | 127)
        header += struct.pack(">Q", length)
    mask_key = os.urandom(4)
    header += mask_key
    return bytes(header) + _mask_payload(mask_key, payload)


def _read_exact(sock, n):
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("socket closed while reading frame")
        buf += chunk
    return buf


def decode_frames(sock, buf=b""):
    """Read one complete message from the socket.

    Returns (opcode, payload_bytes, remaining_buffer). Handles
    fragmented messages (continuation frames) and answers pings.
    Raises ConnectionError with .close_code when the server closes.
    """
    message = b""
    while True:
        head = _read_exact(sock, 2)
        fin = head[0] & 0x80
        opcode = head[0] & 0x0F
        masked = head[1] & 0x80
        length = head[1] & 0x7F
        if length == 126:
            length = struct.unpack(">H", _read_exact(sock, 2))[0]
        elif length == 127:
            length = struct.unpack(">Q", _read_exact(sock, 8))[0]
        mask_key = _read_exact(sock, 4) if masked else None
        payload = _read_exact(sock, length)
        if mask_key:
            payload = _mask_payload(mask_key, payload)
        if opcode == 0x9:  # ping -> pong with the same payload
            sock.sendall(encode_frame(payload, opcode=0xA))
            continue
        if opcode == 0x8:  # close
            code = struct.unpack(">H", payload[:2])[0] if len(payload) >= 2 else 1006
            err = ConnectionError(f"gateway closed ({code})")
            err.close_code = code
            raise err
        if opcode == 0x0:  # continuation
            message += payload
        else:
            message = payload
        if fin:
            return opcode, message


class Gateway:
    """One Discord Gateway connection."""

    def __init__(self, url, token):
        self.url = url
        self.token = token
        self.sock = None
        self.seq = None
        self.session_id = None
        self.heartbeat_interval = None
        self.last_heartbeat_ack = time.time()
        self._stop = threading.Event()
        self._send_lock = threading.Lock()

    def connect(self, resume=False):
        from urllib.parse import urlparse

        parts = urlparse(self.url)
        host, port = parts.hostname, parts.port or (443 if parts.scheme == "wss" else 80)
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        raw = socket.create_connection((host, port), timeout=15)
        if parts.scheme == "wss":
            ctx = ssl.create_default_context()
            self.sock = ctx.wrap_socket(raw, server_hostname=host)
        else:
            self.sock = raw
        self.sock.settimeout(1.0)
        key = base64.b64encode(os.urandom(16)).decode()
        handshake = (
            f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(handshake.encode())
        response = b""
        while b"\r\n\r\n" not in response:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("handshake failed: connection closed")
            response += chunk
        if b"101" not in response.split(b"\r\n", 1)[0]:
            raise ConnectionError(f"handshake failed: {response[:200]!r}")
        if resume and self.session_id is not None:
            self._send({"op": 6, "d": {
                "token": self.token,
                "session_id": self.session_id,
                "seq": self.seq,
            }})
            log.info("resuming gateway session %s", self.session_id)
        else:
            self._send({"op": 2, "d": {
                "token": self.token,
                "intents": INTENTS,
                "properties": {"os": "darwin", "browser": "muse-relay", "device": "muse-relay"},
            }})
            log.info("identified to gateway")

    def _send(self, payload):
        data = encode_frame(json.dumps(payload).encode())
        with self._send_lock:
            self.sock.sendall(data)

    def heartbeat(self):
        self._send({"op": 1, "d": self.seq})
        log.debug("heartbeat sent (seq=%s)", self.seq)

    def run(self, on_event):
        """Read loop. Returns 'reconnect' or 'resume' when it ends."""
        next_heartbeat = None
        while not self._stop.is_set():
            now = time.time()
            if next_heartbeat is not None and now >= next_heartbeat:
                if now - self.last_heartbeat_ack > (self.heartbeat_interval or 30) * 2 / 1000:
                    log.warning("heartbeat ACK missed, reconnecting")
                    return "reconnect"
                self.heartbeat()
                next_heartbeat = now + self.heartbeat_interval / 1000
            try:
                opcode, raw = decode_frames(self.sock)
            except socket.timeout:
                continue
            except ConnectionError as e:
                code = getattr(e, "close_code", None)
                if code in FATAL_CLOSE_CODES:
                    raise
                log.warning("gateway connection ended: %s", e)
                return "resume" if self.session_id else "reconnect"
            try:
                event = json.loads(raw.decode())
            except ValueError:
                continue
            op, data, seq, name = event.get("op"), event.get("d"), event.get("s"), event.get("t")
            if seq is not None:
                self.seq = seq
            if op == 10:  # Hello
                self.heartbeat_interval = data["heartbeat_interval"]
                next_heartbeat = time.time() + self.heartbeat_interval / 1000
                self.heartbeat()
                log.info("hello, heartbeat every %sms", self.heartbeat_interval)
            elif op == 11:  # Heartbeat ACK
                self.last_heartbeat_ack = time.time()
            elif op == 7:  # Reconnect
                return "reconnect"
            elif op == 9:  # Invalid session
                self.session_id = None
                return "reconnect" if not data else "resume"
            elif op == 0 and name == "READY":
                self.session_id = data["session_id"]
                log.info("ready, session %s, bot %s", self.session_id, data["user"]["username"])
                on_event(name, data)
            elif op == 0 and name == "RESUMED":
                log.info("resumed gateway session")
                on_event(name, data)
            elif op == 0:
                on_event(name, data)
        return "stop"

    def close(self):
        self._stop.set()
        try:
            self.sock.close()
        except Exception:
            pass


# --------------------------------------------------------------------------
# REST: post one message (urllib; on the Mac mini there is no proxy that
# breaks the Authorization header)
# --------------------------------------------------------------------------

def post_message(token, channel_id, content):
    import urllib.request

    if DRY_RUN:
        log.info("[dry-run] would post to %s: %s", channel_id, content)
        return {"id": "dry-run"}
    body = json.dumps({"content": content}).encode()
    req = urllib.request.Request(f"{API_BASE}/channels/{channel_id}/messages", data=body)
    req.add_header("Authorization", f"Bot {token}")
    req.add_header("Content-Type", "application/json")
    req.add_header("User-Agent", "DiscordBot (muse-relay, 1.0)")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode())
    except Exception as e:
        status = getattr(e, "code", None)
        if status == 429:
            retry_after = 1.0
            try:
                retry_after = float(json.loads(e.read().decode()).get("retry_after", 1.0))
            except Exception:
                pass
            time.sleep(retry_after)
            with urllib.request.urlopen(req, timeout=15) as resp:
                return json.loads(resp.read().decode())
        raise


def get_thread_parent(token, channel_id):
    """Return the parent channel id of a thread, or None. Cached by caller."""
    import urllib.request

    req = urllib.request.Request(f"{API_BASE}/channels/{channel_id}")
    req.add_header("Authorization", f"Bot {token}")
    req.add_header("User-Agent", "DiscordBot (muse-relay, 1.0)")
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode()).get("parent_id")


# --------------------------------------------------------------------------
# Listener: filter events, log, acknowledge
# --------------------------------------------------------------------------

class Listener:
    def __init__(self, token, state_path=STATE_PATH):
        self.token = token
        self.state_path = state_path
        self.thread_parents = {}   # thread id -> parent channel id
        self.seen = set()          # message ids already answered
        self.own_id = None
        self.replies_sent = []     # (channel_id, message_id) for tests
        self._load_state()

    def _load_state(self):
        try:
            with open(self.state_path, encoding="utf-8") as f:
                state = json.load(f)
            self.seen = set(state.get("seen", []))
            log.info("loaded state: %d seen messages", len(self.seen))
        except (FileNotFoundError, ValueError):
            pass

    def save_state(self, gateway=None):
        state = {
            "seen": sorted(self.seen)[-500:],
            "session_id": gateway.session_id if gateway else None,
            "seq": gateway.seq if gateway else None,
        }
        tmp = self.state_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f)
        os.replace(tmp, self.state_path)

    def in_scope(self, channel_id):
        """True when the message is in 3mi-dev or one of its threads."""
        if channel_id == CHANNEL_ID:
            return True
        parent = self.thread_parents.get(channel_id)
        if parent is None:
            try:
                parent = get_thread_parent(self.token, channel_id)
            except Exception as e:
                log.warning("cannot resolve parent of %s: %s", channel_id, e)
                return False
            self.thread_parents[channel_id] = parent
        return parent == CHANNEL_ID

    def should_reply(self, message):
        author = message.get("author", {})
        if author.get("bot"):
            return False
        if self.own_id and author.get("id") == self.own_id:
            return False
        if message.get("id") in self.seen:
            return False
        return self.in_scope(message.get("channel_id", ""))

    def on_event(self, name, data):
        if name == "READY":
            self.own_id = data["user"]["id"]
            return
        if name == "THREAD_CREATE":
            self.thread_parents[data["id"]] = data.get("parent_id")
            log.info("thread created: %s (%s) under %s",
                     data.get("name"), data["id"], data.get("parent_id"))
            return
        if name != "MESSAGE_CREATE":
            return
        author = data.get("author", {})
        preview = (data.get("content") or "")[:200].replace("\n", " ")
        log.info("msg %s in %s from %s: %s",
                 data.get("id"), data.get("channel_id"),
                 author.get("username"), preview)
        if not self.should_reply(data):
            return
        self.seen.add(data["id"])
        self.save_state()
        try:
            result = post_message(self.token, data["channel_id"], REPLY_TEXT)
            self.replies_sent.append((data["channel_id"], result.get("id")))
            log.info("replied in %s (msg %s)", data["channel_id"], result.get("id"))
        except Exception as e:
            log.error("failed to reply in %s: %s", data["channel_id"], e)


def main():
    token = os.environ.get("DISCORD_BOT_TOKEN", "")
    if not token:
        print("DISCORD_BOT_TOKEN is not set", file=sys.stderr)
        return 2
    if token.startswith("Bot "):
        token = token[4:].strip()
    setup_logging()
    listener = Listener(token)
    backoff = 5
    while True:
        gw = Gateway(GATEWAY_URL, token)
        # restore session for resume
        try:
            with open(STATE_PATH, encoding="utf-8") as f:
                saved = json.load(f)
            gw.session_id = saved.get("session_id")
            gw.seq = saved.get("seq")
        except (FileNotFoundError, ValueError):
            pass
        try:
            gw.connect(resume=bool(gw.session_id))
            result = gw.run(listener.on_event)
        except Exception as e:
            log.error("gateway failed: %s", e)
            result = "reconnect"
            if "401" in str(e) or "4004" in str(e):
                return 1
        finally:
            listener.save_state(gw)
            gw.close()
        if result == "stop":
            return 0
        log.info("reconnecting in %ss (%s)", backoff, result)
        time.sleep(backoff)
        backoff = min(backoff * 2, 120)


if __name__ == "__main__":
    raise SystemExit(main())
