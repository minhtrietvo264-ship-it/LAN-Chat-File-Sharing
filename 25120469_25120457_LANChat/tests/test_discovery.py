import time
import unittest
from src.discovery import DiscoveryService


def wait_for(check, seconds=4):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.05)
    return False


class DiscoveryTests(unittest.TestCase):
    def test_packets_and_sort(self):
        events = []
        s = DiscoveryService("A", 5001, "127.255.255.255", events.append)
        self.addCleanup(s.stop)
        s._process_message(b"HELLO|Z|5002|online", ("127.0.0.1", 9999))
        s._process_message(b"HELLO|B|5003|away", ("127.0.0.1", 9999))
        s._process_message(b"HELLO|A|5001|online", ("127.0.0.1", 9999))
        s._process_message(b"bad", ("127.0.0.1", 9999))
        self.assertEqual([p["name"] for p in s.get_peers()], ["B", "Z"])
        self.assertEqual(s.find_peer("1")["name"], "B")
        self.assertEqual(s.find_peer("z")["name"], "Z")
        self.assertIsNone(s.find_peer("0"))
        self.assertFalse(s.set_status("bad"))
        s._process_message(b"OFFLINE|Z|5002", ("127.0.0.1", 9999))
        self.assertIsNone(s.find_peer("Z"))
        with s.peers_lock:
            s.peers[("127.0.0.1", 5003)]["last_seen"] -= 11
        s._remove_expired_peers()
        self.assertEqual(s.get_peers(), [])

    def test_three_instances_status_offline(self):
        services = [DiscoveryService(n, 5100+i, "127.255.255.255", lambda _: None)
                    for i, n in enumerate(("A", "B", "C"))]
        for s in services:
            self.addCleanup(s.stop)
        for s in services:
            s.start()
        self.assertTrue(wait_for(lambda: all(len(s.get_peers()) == 2 for s in services)))
        a, b, c = services
        self.assertTrue(a.set_status("away"))
        self.assertTrue(wait_for(lambda: all(s.find_peer("A")["status"] == "away" for s in (b,c)), 2))
        a.stop()
        self.assertTrue(wait_for(lambda: all(s.find_peer("A") is None for s in (b,c)), 2))

    def test_invalid_ip(self):
        with self.assertRaises(OSError):
            DiscoveryService("A", 5001, "198.278.189.1")


if __name__ == "__main__":
    unittest.main()
