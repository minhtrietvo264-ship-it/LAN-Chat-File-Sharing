"""
Tests for src/chat.py (owner: Viet), using real TCP sockets on 127.0.0.1
and a fake discovery list, so they do not depend on discovery.py.

Run from the repository root:
    python -m unittest tests.test_chat -v
"""

import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import chat  # noqa: E402
import protocol  # noqa: E402


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FakeDiscovery:
    def __init__(self):
        self.peers = []

    def get_peers(self):
        return [dict(p) for p in self.peers]


class Screen:
    """Collects everything a ChatService shows."""

    def __init__(self):
        self.lines = []
        self.lock = threading.Lock()

    def show(self, text):
        with self.lock:
            self.lines.append(text)

    def wait_for(self, text, timeout=3):
        deadline = time.time() + timeout
        while time.time() < deadline:
            with self.lock:
                if any(text in line for line in self.lines):
                    return True
            time.sleep(0.02)
        return False


class Peer:
    def __init__(self, name):
        self.name = name
        self.port = free_port()
        self.discovery = FakeDiscovery()
        self.screen = Screen()
        self.download_dir = tempfile.mkdtemp(prefix="lanchat_test_")
        self.chat = chat.ChatService(name, self.port, self.discovery, self.screen.show,
                                     download_dir=self.download_dir)
        self.chat.start()

    def info(self):
        return {"name": self.name, "ip": "127.0.0.1", "tcp_port": self.port,
                "status": "online", "last_seen": 0}


class ChatServiceTest(unittest.TestCase):

    def setUp(self):
        self.a, self.b, self.c = Peer("An"), Peer("Binh"), Peer("Chi")
        everyone = [self.a, self.b, self.c]
        for p in everyone:
            p.discovery.peers = [q.info() for q in everyone if q is not p]

    def tearDown(self):
        for p in (self.a, self.b, self.c):
            p.chat.stop()
            shutil.rmtree(p.download_dir, ignore_errors=True)

    def test_two_way_chat_in_order(self):
        self.assertTrue(self.a.chat.open_chat("Binh"))
        for i in range(20):
            self.a.chat.send_text(f"line {i}")
        self.assertTrue(self.b.screen.wait_for("(20 unread)"))
        self.assertTrue(self.b.chat.open_chat("An"))
        self.assertTrue(self.b.screen.wait_for("Switched to An - 20 unread"))
        received = [l for l in self.b.screen.lines if l.startswith("[An] line")]
        self.assertEqual(received, [f"[An] line {i}" for i in range(20)])
        self.b.chat.send_text("Xin chào An")
        self.assertTrue(self.a.screen.wait_for("[Binh] Xin chào An"))

    def test_open_chat_by_number(self):
        # Sorted by name: 1 = Binh, 2 = Chi (An does not see itself).
        self.assertTrue(self.a.chat.open_chat("2"))
        self.assertEqual(self.a.chat.current_partner()["name"], "Chi")

    def test_unread_from_someone_else(self):
        self.a.chat.open_chat("Binh")
        self.c.chat.open_chat("An")
        self.c.chat.send_text("tin 1")
        self.c.chat.send_text("tin 2")
        self.assertTrue(self.a.screen.wait_for("New message from Chi (1 unread)"))
        self.assertTrue(self.a.screen.wait_for("New message from Chi (2 unread)"))
        self.assertEqual(self.a.chat.unread_count("Chi"), 2)
        self.a.chat.open_chat("Chi")
        self.assertTrue(self.a.screen.wait_for("Switched to Chi - 2 unread"))
        self.assertIn("[Chi] tin 2", self.a.screen.lines)
        self.assertEqual(self.a.chat.unread_count("Chi"), 0)

    def test_long_vietnamese_line(self):
        text = "Tiếng Việt có dấu " * 120
        self.a.chat.open_chat("Binh")
        self.b.chat.open_chat("An")
        self.a.chat.send_text(text)
        self.assertTrue(self.b.screen.wait_for(f"[An] {text}"))

    def test_leave_sends_bye(self):
        self.a.chat.open_chat("Binh")
        self.a.chat.send_text("hi")
        self.assertTrue(self.b.screen.wait_for("New message from An"))
        self.a.chat.leave()
        self.assertTrue(self.b.screen.wait_for("[*] An left the chat"))
        self.assertIsNone(self.a.chat.current_partner())
        self.assertFalse(self.a.chat.send_text("after leave"))

    def test_chat_with_user_who_went_offline(self):
        self.b.chat.stop()     # Binh's port is closed, but the list still shows him
        self.assertFalse(self.a.chat.open_chat("Binh"))
        self.assertTrue(self.a.screen.wait_for("[!] Cannot connect to Binh"))

    def test_unknown_user(self):
        self.assertFalse(self.a.chat.open_chat("Nobody"))
        self.assertTrue(self.a.screen.wait_for("No online user 'Nobody'"))

    def test_peer_crash_returns_to_prompt(self):
        self.a.chat.open_chat("Binh")
        self.a.chat.send_text("hi")
        self.assertTrue(self.b.screen.wait_for("New message from An"))
        # Simulate a crash: Binh's sockets disappear without a BYE.
        with self.b.chat.lock:
            socks = [s for lst in self.b.chat.sockets.values() for s in lst]
        for s in socks:
            s.shutdown(socket.SHUT_RDWR)   # FIN without BYE, like a killed process
            s.close()
        self.assertTrue(self.a.screen.wait_for("[!] Lost connection to Binh"))
        self.assertIsNone(self.a.chat.current_partner())

    def test_both_open_chat_at_same_time(self):
        t = threading.Thread(target=self.b.chat.open_chat, args=("An",))
        t.start()
        self.a.chat.open_chat("Binh")
        t.join()
        self.a.chat.send_text("from An")
        self.b.chat.send_text("from Binh")
        self.assertTrue(self.b.screen.wait_for("[An] from An"))
        self.assertTrue(self.a.screen.wait_for("[Binh] from Binh"))

    def test_garbage_connection_is_closed(self):
        with socket.create_connection(("127.0.0.1", self.a.port)) as s:
            s.sendall(b"GET / HTTP/1.1\r\n\r\n")
            s.settimeout(3)
            self.assertEqual(s.recv(10), b"")   # closed by An
        self.a.chat.open_chat("Binh")
        self.a.chat.send_text("still works")
        self.assertTrue(self.b.screen.wait_for("New message from An"))

    def test_file_connection_is_saved_in_download_dir(self):
        # A "file" connection must be handled by file_transfer and the data
        # must end up in the receiver's download directory (not in the repo).
        with socket.create_connection(("127.0.0.1", self.a.port)) as s:
            protocol.send_hi(s, "Binh", "file")
            protocol.send_file_header(s, "x.txt", 3)
            s.sendall(b"abc")
        self.assertTrue(self.a.screen.wait_for("Saved"))
        with open(os.path.join(self.a.download_dir, "x.txt"), "rb") as f:
            self.assertEqual(f.read(), b"abc")


if __name__ == "__main__":
    unittest.main()
