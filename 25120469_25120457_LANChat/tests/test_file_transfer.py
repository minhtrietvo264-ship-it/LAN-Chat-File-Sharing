import hashlib
import io
import os
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from src.file_transfer import receive_file, send_file_async, _send_stream
from src import protocol


class FileTransferTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.events = []

    def transfer(self, data, filename="test.bin", declared=None):
        a, b = socket.socketpair()
        def sender():
            with a:
                _send_stream(a, io.BytesIO(data), len(data), "Sending", self.events.append)
        thread = threading.Thread(target=sender)
        thread.start()
        with b:
            result = receive_file(b, "A", filename, len(data) if declared is None else declared,
                                  self.events.append, self.folder)
        thread.join(5)
        self.assertFalse(thread.is_alive())
        return result

    def test_5mb_sha256(self):
        data = os.urandom(5 * 1024 * 1024)
        out = self.transfer(data)
        self.assertEqual(hashlib.sha256(data).digest(), hashlib.sha256(Path(out).read_bytes()).digest())
        self.assertTrue(any("100%" in x for x in self.events))

    def test_interrupted(self):
        self.assertIsNone(self.transfer(b"partial", declared=100))
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_empty_collision_and_path(self):
        a = self.transfer(b"", "../test.bin")
        b = self.transfer(b"new", r"..\test.bin")
        self.assertEqual(Path(a).name, "test.bin")
        self.assertEqual(Path(b).name, "test_1.bin")
        self.assertEqual(Path(a).read_bytes(), b"")
        self.assertEqual(Path(b).read_bytes(), b"new")

    def test_missing(self):
        self.assertFalse(send_file_async(self.folder / "none", "A", {}, self.events.append))
        self.assertTrue(self.events[-1].startswith("[!]"))

    def test_async_tcp_headers(self):
        data = os.urandom(20000)
        source = self.folder / "source.bin"
        source.write_bytes(data)
        with socket.socket() as server:
            server.bind(("127.0.0.1", 0))
            server.listen()
            server.settimeout(5)
            self.assertTrue(send_file_async(source, "A", {"ip": "127.0.0.1", "tcp_port": server.getsockname()[1]}, self.events.append))
            conn, _ = server.accept()
            with conn:
                self.assertEqual(protocol.read_frame(conn), ("HI", "A", "file"))
                frame = protocol.read_frame(conn)
                self.assertEqual(frame, ("FILE", "source.bin", len(data)))
                out = receive_file(conn, "A", frame[1], frame[2], self.events.append, self.folder / "received")
                self.assertEqual(Path(out).read_bytes(), data)


if __name__ == "__main__":
    unittest.main()
