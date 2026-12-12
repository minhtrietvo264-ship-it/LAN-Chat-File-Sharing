"""
Unit tests for src/protocol.py (owner: Viet).

Run from the repository root:
    python -m unittest tests.test_protocol -v
"""

import os
import socket
import sys
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import protocol  # noqa: E402


class ProtocolTest(unittest.TestCase):

    def setUp(self):
        self.a, self.b = socket.socketpair()
        self.b.settimeout(5)

    def tearDown(self):
        for s in (self.a, self.b):
            try:
                s.close()
            except OSError:
                pass

    def test_hi(self):
        protocol.send_hi(self.a, "Việt", "chat")
        self.assertEqual(protocol.read_frame(self.b), ("HI", "Việt", "chat"))

    def test_hi_file_kind(self):
        protocol.send_hi(self.a, "Triet", "file")
        self.assertEqual(protocol.read_frame(self.b), ("HI", "Triet", "file"))

    def test_msg_vietnamese(self):
        text = "Xin chào các bạn, tiếng Việt có dấu: ắ ặ ể ữ ỡ"
        protocol.send_msg(self.a, text)
        self.assertEqual(protocol.read_frame(self.b), ("MSG", text))

    def test_length_counts_bytes_not_characters(self):
        protocol.send_msg(self.a, "Xin chào")
        raw = self.b.recv(100)
        self.assertTrue(raw.startswith(b"MSG|9\n"), raw)

    def test_msg_100kb(self):
        # Larger than the socket buffer: the sender must run in its own thread
        # and the receiver must loop on recv() until every byte arrives.
        text = "ab" * 50_000
        sender = threading.Thread(target=protocol.send_msg, args=(self.a, text))
        sender.start()
        self.assertEqual(protocol.read_frame(self.b), ("MSG", text))
        sender.join()

    def test_empty_msg(self):
        protocol.send_msg(self.a, "")
        self.assertEqual(protocol.read_frame(self.b), ("MSG", ""))

    def test_three_frames_back_to_back(self):
        # All three frames arrive in one TCP segment; read_frame must split them.
        self.a.sendall(b"MSG|3\nabcMSG|2\nxyBYE|\n")
        self.assertEqual(protocol.read_frame(self.b), ("MSG", "abc"))
        self.assertEqual(protocol.read_frame(self.b), ("MSG", "xy"))
        self.assertEqual(protocol.read_frame(self.b), ("BYE",))

    def test_message_containing_separators(self):
        text = "a|b\nMSG|5\nnot a header"
        protocol.send_msg(self.a, text)
        self.assertEqual(protocol.read_frame(self.b), ("MSG", text))

    def test_bye(self):
        protocol.send_bye(self.a)
        self.assertEqual(protocol.read_frame(self.b), ("BYE",))

    def test_file_header_only(self):
        protocol.send_file_header(self.a, "/tmp/x/slides|v2.pdf", 2516582)
        self.assertEqual(
            protocol.read_frame(self.b), ("FILE", "slides_v2.pdf", 2516582)
        )

    def test_closed_cleanly_returns_none(self):
        self.a.close()
        self.assertIsNone(protocol.read_frame(self.b))

    def test_closed_in_middle_of_payload_returns_none(self):
        self.a.sendall(b"MSG|10\nabc")
        self.a.close()
        self.assertIsNone(protocol.read_frame(self.b))

    def test_closed_in_middle_of_header_returns_none(self):
        self.a.sendall(b"MSG|1")
        self.a.close()
        self.assertIsNone(protocol.read_frame(self.b))

    def test_recv_exact_raises_on_close(self):
        self.a.sendall(b"12345")
        self.a.close()
        with self.assertRaises(ConnectionError):
            protocol.recv_exact(self.b, 10)

    def test_unknown_frame_raises(self):
        self.a.sendall(b"HELLO|x\n")
        with self.assertRaises(protocol.ProtocolError):
            protocol.read_frame(self.b)

    def test_bad_length_raises(self):
        self.a.sendall(b"MSG|-5\n")
        with self.assertRaises(protocol.ProtocolError):
            protocol.read_frame(self.b)

    def test_header_too_long_raises(self):
        self.a.sendall(b"MSG|" + b"9" * 2000 + b"\n")
        with self.assertRaises(protocol.ProtocolError):
            protocol.read_frame(self.b)

    def test_invalid_name_rejected_before_sending(self):
        with self.assertRaises(ValueError):
            protocol.send_hi(self.a, "bad|name", "chat")
        with self.assertRaises(ValueError):
            protocol.send_hi(self.a, "ok", "video")

    def test_ok_and_err_answers(self):
        protocol.send_result(self.a, True, 12345)
        protocol.send_result(self.a, False, "disk|full\nnow")
        self.assertEqual(protocol.read_frame(self.b), ("OK", 12345))
        self.assertEqual(protocol.read_frame(self.b), ("ERR", "disk full now"))


if __name__ == "__main__":
    unittest.main()
