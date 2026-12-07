#!/usr/bin/env python3
"""Tests for listener.py. No real Discord connection is used.

Run:  python3 test_listener.py

1. Frame round-trip: encode a masked client frame, decode it back.
2. Filter logic: bot messages, duplicates and other channels are skipped;
   human messages in 3mi-dev and its threads are queued.
3. Record format: one JSON line per message with the fields in DESIGN.md.
4. Write failure: the record stays pending, the thread is told once,
   and the backlog is written in order when the inbox works again.
5. Integration: a mock Gateway server (plain ws:// on localhost) sends
   Hello, READY, THREAD_CREATE and MESSAGE_CREATE events; the inbox must
   get exactly one line and nothing is posted to Discord.
"""
import json
import os
import shutil
import socket
import struct
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="muse-relay-test-")
os.environ["LISTENER_DRY_RUN"] = "1"
os.environ["LISTENER_LOG"] = os.path.join(TMP, "test.log")
os.environ["LISTENER_STATE"] = os.path.join(TMP, "state.json")
os.environ["LISTENER_INBOX"] = os.path.join(TMP, "inbox.jsonl")

import listener as L  # noqa: E402

CHANNEL = L.CHANNEL_ID
THREAD = "1579363635199737970"  # OTT-406 thread
THREAD_NAME = "OTT-406 AdMob 接入 admin.3mi.ai"
BOT_ID = "1579359698484994131"
SAMMY = L.OWNER_ID


def fresh(name):
    """A new Listener with its own state and inbox files."""
    d = tempfile.mkdtemp(dir=TMP, prefix=name + "-")
    lis = L.Listener("TEST", state_path=os.path.join(d, "state.json"),
                     inbox_path=os.path.join(d, "inbox", "inbox.jsonl"))
    lis.channels = {THREAD: {"parent_id": CHANNEL, "name": THREAD_NAME}}
    return lis


def read_inbox(lis):
    try:
        with open(lis.inbox_path, encoding="utf-8") as f:
            return [json.loads(line) for line in f]
    except FileNotFoundError:
        return []


def msg(mid, channel, content, author_id=SAMMY, username="sammylintw9", bot=False):
    return {"id": mid, "channel_id": channel, "guild_id": L.GUILD_ID,
            "timestamp": "2026-12-07T05:44:12.996000+00:00",
            "author": {"id": author_id, "username": username,
                       "global_name": "Sammy" if not bot else None, "bot": bot},
            "content": content}


def test_frames():
    payload = json.dumps({"op": 1, "d": None}).encode()
    frame = L.encode_frame(payload)
    # decode a masked client frame the way a server would
    assert frame[0] == 0x81
    length = frame[1] & 0x7F
    mask = frame[2:6]
    body = bytes(b ^ mask[i % 4] for i, b in enumerate(frame[6:6 + length]))
    assert body == payload, "frame round-trip failed"
    print("ok: frame round-trip")


def test_filter():
    lis = fresh("filter")
    human = msg("m1", CHANNEL, "對 沒錯")
    bot = msg("m2", CHANNEL, "收到", author_id=BOT_ID, username="Muse", bot=True)
    thread_msg = msg("m3", THREAD, "這個做法可以")
    other = msg("m4", "999", "別的頻道")
    assert lis.should_queue(human) is True
    assert lis.should_queue(bot) is False
    assert lis.should_queue(thread_msg) is True
    # unknown channel: REST lookup fails in test env -> out of scope
    assert lis.should_queue(other) is False
    lis.seen.add("m1")
    assert lis.should_queue(human) is False, "duplicate must be skipped"
    print("ok: filter logic (human/bot/thread/other/duplicate)")


def test_record_format():
    assert L.parse_card(THREAD_NAME) == "OTT-406"
    assert L.parse_card("ott-12 小寫") == "OTT-12"
    assert L.parse_card("AdMob 討論") is None
    assert L.parse_card(None) is None
    lis = fresh("record")
    m = msg("m5", THREAD, "開工\n第二行")
    m["attachments"] = [{"url": "https://cdn.example/a.png", "filename": "a.png"}]
    m["message_reference"] = {"message_id": "m4"}
    lis.on_event("MESSAGE_CREATE", m)
    lis.on_event("MESSAGE_CREATE", msg("m6", CHANNEL, "頻道本身", author_id="42", username="friend"))
    rows = read_inbox(lis)
    assert [r["id"] for r in rows] == ["m5", "m6"], rows
    r = rows[0]
    expected_keys = {"v", "id", "ts", "received_at", "guild_id", "channel_id",
                     "is_thread", "thread_name", "card", "author_id", "author_name",
                     "author_display", "is_sammy", "content", "attachments", "reply_to"}
    assert set(r) == expected_keys, set(r) ^ expected_keys
    assert r["v"] == 1 and r["is_thread"] is True and r["card"] == "OTT-406"
    assert r["thread_name"] == THREAD_NAME and r["is_sammy"] is True
    assert r["content"] == "開工\n第二行" and r["reply_to"] == "m4"
    assert r["attachments"] == [{"url": "https://cdn.example/a.png", "filename": "a.png"}]
    top = rows[1]
    assert top["is_thread"] is False and top["card"] is None and top["thread_name"] is None
    assert top["is_sammy"] is False
    with open(lis.inbox_path, "rb") as f:
        raw = f.read()
    assert raw.count(b"\n") == 2 and raw.endswith(b"\n"), "one line per message"
    assert oct(os.stat(lis.inbox_path).st_mode & 0o777) == "0o600"
    # a restart must not queue the same message again
    again = L.Listener("TEST", state_path=lis.state_path, inbox_path=lis.inbox_path)
    again.channels = lis.channels
    again.on_event("MESSAGE_CREATE", m)
    assert len(read_inbox(lis)) == 2, "duplicate after restart"
    print("ok: record format (fields, card, is_sammy, one line each, no dup after restart)")


def test_write_failure():
    lis = fresh("fail")
    blocker = os.path.dirname(lis.inbox_path)
    with open(blocker, "w") as f:   # a file where the inbox directory should be
        f.write("x")
    lis.on_event("MESSAGE_CREATE", msg("m7", THREAD, "第一則"))
    lis.on_event("MESSAGE_CREATE", msg("m8", THREAD, "第二則"))
    assert [r["id"] for r in lis.pending] == ["m7", "m8"], lis.pending
    assert lis.notices_sent == [THREAD], f"notice once per outage, got {lis.notices_sent}"
    with open(lis.state_path, encoding="utf-8") as f:
        assert [r["id"] for r in json.load(f)["pending"]] == ["m7", "m8"], "pending persisted"
    os.remove(blocker)              # inbox works again
    assert lis.flush_pending() is True
    assert [r["id"] for r in read_inbox(lis)] == ["m7", "m8"], "backlog in order"
    assert lis.pending == []
    lis.on_event("MESSAGE_CREATE", msg("m8", THREAD, "第二則"))
    assert len(read_inbox(lis)) == 2, "no duplicate after recovery"
    print("ok: write failure (pending kept + persisted, one notice, flushed in order)")


# --- mock gateway -----------------------------------------------------------

def _server_frame(payload):
    header = bytearray([0x81])
    if len(payload) < 126:
        header.append(len(payload))
    elif len(payload) < 65536:
        header.append(126)
        header += struct.pack(">H", len(payload))
    else:
        header.append(127)
        header += struct.pack(">Q", len(payload))
    return bytes(header) + payload


def _send_event(conn, payload_dict):
    conn.sendall(_server_frame(json.dumps(payload_dict).encode()))


def mock_gateway(port, ready):
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", port))
    srv.listen(1)
    ready.set()
    conn, _ = srv.accept()
    conn.settimeout(10)
    buf = b""
    while b"\r\n\r\n" not in buf:
        buf += conn.recv(4096)
    conn.sendall(b"HTTP/1.1 101 Switching Protocols\r\n"
                 b"Upgrade: websocket\r\nConnection: Upgrade\r\n"
                 b"Sec-WebSocket-Accept: x\r\n\r\n")
    # read Identify (one frame, may arrive in pieces)
    L.decode_frames(conn)
    _send_event(conn, {"op": 10, "d": {"heartbeat_interval": 1000}})
    time.sleep(0.2)
    _send_event(conn, {"op": 0, "s": 1, "t": "READY", "d": {
        "session_id": "sess-test", "user": {"id": BOT_ID, "username": "Muse"}}})
    _send_event(conn, {"op": 0, "s": 2, "t": "THREAD_CREATE", "d": {
        "id": THREAD, "parent_id": CHANNEL, "name": THREAD_NAME}})
    _send_event(conn, {"op": 0, "s": 3, "t": "MESSAGE_CREATE", "d": {
        "id": "m10", "channel_id": THREAD,
        "author": {"id": SAMMY, "username": "sammylintw9", "bot": False},
        "content": "對 沒錯"}})
    _send_event(conn, {"op": 0, "s": 4, "t": "MESSAGE_CREATE", "d": {
        "id": "m11", "channel_id": THREAD,
        "author": {"id": BOT_ID, "username": "Muse", "bot": True},
        "content": "好，我看一下。"}})
    _send_event(conn, {"op": 0, "s": 5, "t": "MESSAGE_CREATE", "d": {
        "id": "m10", "channel_id": THREAD,
        "author": {"id": SAMMY, "username": "sammylintw9", "bot": False},
        "content": "對 沒錯"}})
    time.sleep(1.0)
    conn.close()
    srv.close()


def test_integration():
    port = 18765
    ready = threading.Event()
    t = threading.Thread(target=mock_gateway, args=(port, ready), daemon=True)
    t.start()
    ready.wait(timeout=5)
    L.setup_logging()
    lis = fresh("integration")
    lis.channels = {}
    gw = L.Gateway(f"ws://127.0.0.1:{port}", "TEST")
    lis.gateway = gw
    gw.connect()
    result = gw.run(lis.on_event)
    assert result in ("resume", "reconnect"), f"unexpected run result {result}"
    rows = read_inbox(lis)
    assert [(r["id"], r["card"], r["content"]) for r in rows] == [("m10", "OTT-406", "對 沒錯")], \
        f"expected exactly one queued message, got {rows}"
    assert lis.notices_sent == [], "nothing may be posted to Discord"
    print("ok: integration (mock gateway -> 1 inbox line, bot + duplicate skipped, no reply)")


if __name__ == "__main__":
    try:
        test_frames()
        test_filter()
        test_record_format()
        test_write_failure()
        test_integration()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    print("ALL TESTS PASSED")
