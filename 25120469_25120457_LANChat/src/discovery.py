"""UDP presence: HELLO every 3 seconds, OFFLINE and expiry after 10 seconds."""
import ipaddress
import socket
import threading
import time

UDP_PORT = 9999
BROADCAST_INTERVAL = 3
PEER_TIMEOUT = 10
BUFFER_SIZE = 1024


class DiscoveryService:
    def __init__(self, name, tcp_port, broadcast_ip, on_event=print):
        if not name or any(c in name for c in "|\r\n"):
            raise ValueError("Invalid name")
        if not 1 <= tcp_port <= 65535:
            raise ValueError("Invalid TCP port")
        try:
            broadcast_ip = str(ipaddress.IPv4Address(broadcast_ip))
        except ValueError:
            raise OSError("Invalid IPv4 broadcast address") from None
        self.name, self.tcp_port = name, tcp_port
        self.broadcast_ip, self.on_event = broadcast_ip, on_event
        self.status = "online"
        if len(f"HELLO|{name}|{tcp_port}|online".encode("utf-8")) > BUFFER_SIZE:
            raise ValueError("Name too long")
        self.peers = {}
        self.peers_lock = threading.Lock()
        self.send_lock = threading.Lock()
        self.stop_event = threading.Event()
        self.udp_socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self.udp_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if hasattr(socket, "SO_REUSEPORT"):
                try:
                    self.udp_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
                except OSError:
                    pass
            self.udp_socket.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            self.udp_socket.bind(("", UDP_PORT))
            self.udp_socket.settimeout(0.25)
        except OSError:
            self.udp_socket.close()
            raise
        self.sender_thread = threading.Thread(target=self._broadcast_loop, daemon=True)
        self.listener_thread = threading.Thread(target=self._listener_loop, daemon=True)

    def start(self):
        self.listener_thread.start()
        self.sender_thread.start()
        self.on_event("[*] UDP Discovery started.")

    def _send(self, message):
        try:
            self.udp_socket.sendto(message.encode("utf-8"), (self.broadcast_ip, UDP_PORT))
        except OSError as error:
            return str(error)
        return None

    def _send_hello(self):
        with self.send_lock:
            if self.stop_event.is_set():
                return
            error = self._send(f"HELLO|{self.name}|{self.tcp_port}|{self.status}")
        if error:
            self.on_event(f"[!] UDP broadcast: {error}")

    def _broadcast_loop(self):
        while not self.stop_event.is_set():
            self._send_hello()
            self.stop_event.wait(BROADCAST_INTERVAL)

    def _listener_loop(self):
        while not self.stop_event.is_set():
            try:
                data, addr = self.udp_socket.recvfrom(BUFFER_SIZE + 1)
            except socket.timeout:
                self._remove_expired_peers()
                continue
            except OSError as error:
                if not self.stop_event.is_set():
                    self.on_event(f"[!] UDP listener: {error}")
                break
            self._process_message(data, addr)
            self._remove_expired_peers()

    def _process_message(self, data, addr):
        if len(data) > BUFFER_SIZE:
            return
        try:
            parts = data.decode("utf-8").split("|")
            if not ((len(parts) == 4 and parts[0] == "HELLO")
                    or (len(parts) == 3 and parts[0] == "OFFLINE")):
                return
            kind, name, port_text = parts[:3]
            port = int(port_text)
            if not name.strip() or any(c in name for c in "\r\n") or not 1 <= port <= 65535:
                return
        except (UnicodeDecodeError, ValueError):
            return
        if name == self.name and port == self.tcp_port:
            return
        ip = addr[0]
        key = (ip, port)
        if kind == "OFFLINE":
            with self.peers_lock:
                old = self.peers.get(key)
                removed = old is not None and old["name"] == name
                if removed:
                    del self.peers[key]
            if removed:
                self.on_event(f"[-] {name} OFFLINE")
            return
        status = parts[3]
        if status not in ("online", "away"):
            return
        with self.peers_lock:
            old = self.peers.get(key)
            self.peers[key] = dict(name=name, ip=ip, tcp_port=port,
                                   status=status, last_seen=time.monotonic())
        if old is None or old["name"] != name:
            self.on_event(f"[+] {name} ONLINE ({ip}:{port})")
        elif old["status"] != status:
            self.on_event(f"[*] {name} changed status to {status}")

    def _remove_expired_peers(self):
        now = time.monotonic()
        with self.peers_lock:
            expired = [p for p in self.peers.values() if now - p["last_seen"] >= PEER_TIMEOUT]
            for peer in expired:
                del self.peers[(peer["ip"], peer["tcp_port"])]
        for peer in expired:
            self.on_event(f"[-] {peer['name']} OFFLINE (timeout)")

    def get_peers(self):
        with self.peers_lock:
            return sorted((p.copy() for p in self.peers.values()),
                          key=lambda p: (p["name"].casefold(), p["name"], p["ip"], p["tcp_port"]))

    def find_peer(self, target: str):
        peers = self.get_peers()
        target = target.strip()
        if target.isdecimal():
            index = int(target) - 1
            return peers[index] if 0 <= index < len(peers) else None
        return next((p for p in peers if p["name"].casefold() == target.casefold()), None)

    def set_status(self, status: str) -> bool:
        if status not in ("online", "away"):
            return False
        with self.send_lock:
            if self.stop_event.is_set():
                return False
            self.status = status
            error = self._send(f"HELLO|{self.name}|{self.tcp_port}|{status}")
        if error:
            self.on_event(f"[!] UDP broadcast: {error}")
        return True

    def stop(self):
        with self.send_lock:
            if self.stop_event.is_set():
                return
            self.stop_event.set()
            error = self._send(f"OFFLINE|{self.name}|{self.tcp_port}")
        if error:
            self.on_event(f"[!] UDP OFFLINE: {error}")
        for thread in (self.sender_thread, self.listener_thread):
            if thread.is_alive() and thread is not threading.current_thread():
                thread.join(timeout=2)
        self.udp_socket.close()
        self.on_event("[*] UDP Discovery stopped.")


def main():
    try:
        name = input("Your name: ").strip()
        port = int(input("Your TCP port: "))
        broadcast = input("Broadcast IP [255.255.255.255]: ").strip() or "255.255.255.255"
        service = DiscoveryService(name, port, broadcast)
    except (ValueError, OSError) as error:
        print(f"[!] Cannot start Discovery: {error}")
        return
    service.start()
    try:
        while True:
            command = input("Command (/list, /status, /quit): ").strip()
            if command == "/quit":
                break
            if command == "/list":
                peers = service.get_peers()
                if not peers:
                    print("[*] No online peers.")
                for index, peer in enumerate(peers, 1):
                    print(f"{index}. {peer['name']} ({peer['ip']}:{peer['tcp_port']}) {peer['status']}")
            elif command.startswith("/status "):
                status = command.split(maxsplit=1)[1]
                print(f"[*] Status changed to [{status}]" if service.set_status(status)
                      else "[!] Status must be online or away.")
            else:
                print("Commands: /list, /status online, /status away, /quit")
    except (KeyboardInterrupt, EOFError):
        pass
    finally:
        service.stop()


if __name__ == "__main__":
    main()
