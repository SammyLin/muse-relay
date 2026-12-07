#!/usr/bin/env python3
"""Tests for listener.py. No real Discord connection is used.

Run:  python3 test_listener.py

1. Frame round-trip: encode a masked client frame, decode it back.
2. Filter logic: bot messages and duplicates are skipped, human messages
   in 3mi-dev and its threads are answered.
3. Integration: a mock Gateway server (plain ws:// on localhost) sends
   Hello, READY, THREAD_CREATE and MESSAGE_CREATE events; the listener
   must log them and record exactly one dry-run reply.
"""
import json
import os
import socket
import struct
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ["LISTENER_DRY_RUN"] = "1"
os.environ["LISTENER_LOG"] = "/tmp/muse-relay-test.log"
os.environ["LISTENER_STATE"] = "/tmp/muse-relay-test-state.json"

import listener as L  # noqa: E402

CHANNEL = L.CHANNEL_ID
THREAD = "1579363635199737970"  # OTT-406 thread
BOT_ID = "1579359698484994131"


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
    lis = L.Listener("TEST", state_path="/tmp/muse-relay-test-state.json")
    lis.thread_parents = {THREAD: CHANNEL}
    human = {"id": "m1", "channel_id": CHANNEL,
             "author": {"id": "1", "username": "Sammy", "bot": False},
             "content": "對 沒錯"}
    bot = {"id": "m2", "channel_id": CHANNEL,
           "author": {"id": BOT_ID, "username": "Muse", "bot": True},
           "content": "收到"}
    thread_msg = {"id": "m3", "channel_id": THREAD,
                  "author": {"id": "1", "username": "Sammy", "bot": False},
                  "content": "這個做法可以"}
    other = {"id": "m4", "channel_id": "999",
             "author": {"id": "1", "username": "Sammy", "bot": False},
             "content": "別的頻道"}
    assert lis.should_reply(human) is True
    assert lis.should_reply(bot) is False
    assert lis.should_reply(thread_msg) is True
    # unknown channel: REST lookup fails in test env -> out of scope
    assert lis.should_reply(other) is False
    lis.seen.add("m1")
    assert lis.should_reply(human) is False, "duplicate must be skipped"
    print("ok: filter logic (human/bot/thread/other/duplicate)")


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
        "id": THREAD, "parent_id": CHANNEL, "name": "OTT-406 AdMob"}})
    _send_event(conn, {"op": 0, "s": 3, "t": "MESSAGE_CREATE", "d": {
        "id": "m10", "channel_id": THREAD,
        "author": {"id": "1", "username": "Sammy", "bot": False},
        "content": "對 沒錯"}})
    _send_event(conn, {"op": 0, "s": 4, "t": "MESSAGE_CREATE", "d": {
        "id": "m11", "channel_id": THREAD,
        "author": {"id": BOT_ID, "username": "Muse", "bot": True},
        "content": "收到，我看一下。"}})
    _send_event(conn, {"op": 0, "s": 5, "t": "MESSAGE_CREATE", "d": {
        "id": "m10", "channel_id": THREAD,
        "author": {"id": "1", "username": "Sammy", "bot": False},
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
    for p in ("/tmp/muse-relay-test-state.json",):
        try:
            os.remove(p)
        except FileNotFoundError:
            pass
    L.setup_logging()
    lis = L.Listener("TEST", state_path="/tmp/muse-relay-test-state.json")
    gw = L.Gateway(f"ws://127.0.0.1:{port}", "TEST")
    gw.connect()
    result = gw.run(lis.on_event)
    assert result in ("resume", "reconnect"), f"unexpected run result {result}"
    assert lis.replies_sent == [(THREAD, "dry-run")], \
        f"expected exactly one reply in the thread, got {lis.replies_sent}"
    print("ok: integration (mock gateway -> 1 reply, bot + duplicate skipped)")


if __name__ == "__main__":
    test_frames()
    test_filter()
    test_integration()
    print("ALL TESTS PASSED")
