
import socket
import threading
import time

# 1. CONFIGURATION
# ==================================================

UDP_PORT = 9999
BROADCAST_INTERVAL = 3
PEER_TIMEOUT = 10
BUFFER_SIZE = 1024


# ==================================================
# 2. DISCOVERY SERVICE
# ==================================================

class DiscoveryService:

    def __init__(self, name, tcp_port, broadcast_ip, on_event=print):

        # Information of this user
        self.name = name
        self.tcp_port = tcp_port
        self.status = "online"
        self.broadcast_ip = broadcast_ip
        self.on_event = on_event

        # Store discovered peers
        self.peers = {}

        # Protect shared peer data
        self.peers_lock = threading.Lock()

        # Signal used to stop background threads
        self.stop_event = threading.Event()

        # Create UDP socket
        self.udp_socket = socket.socket(
            socket.AF_INET,
            socket.SOCK_DGRAM
        )

        # Allow multiple instances to use the same UDP port
        self.udp_socket.setsockopt(
            socket.SOL_SOCKET,
            socket.SO_REUSEADDR,
            1
        )

        # Enable UDP Broadcast
        self.udp_socket.setsockopt(
            socket.SOL_SOCKET,
            socket.SO_BROADCAST,
            1
        )

        # Listen on all local IPv4 interfaces
        self.udp_socket.bind(("", UDP_PORT))

        # Wake up the listener every second to check timeout
        self.udp_socket.settimeout(1.0)

        # Create two background threads
        self.sender_thread = threading.Thread(
            target=self._broadcast_loop,
            daemon=True
        )

        self.listener_thread = threading.Thread(
            target=self._listener_loop,
            daemon=True
        )

    # ==================================================
    # 3. START DISCOVERY
    # ==================================================

    def start(self):

        self.sender_thread.start()
        self.listener_thread.start()
        self.on_event("[System] UDP Discovery started.")

    # ==================================================
    # 4. BROADCAST PRESENCE MESSAGE
    # ==================================================

    def _broadcast_loop(self):

        while not self.stop_event.is_set():

            # Create HELLO message
            message = (
                f"HELLO|{self.name}|"
                f"{self.tcp_port}|{self.status}"
            )

            try:
                self.udp_socket.sendto(
                    message.encode("utf-8"),
                    (self.broadcast_ip, UDP_PORT)
                )

            except OSError as error:

                if not self.stop_event.is_set():
                    print(f"[UDP] Broadcast error: {error}")

            # Wait 3 seconds before sending again
            self.stop_event.wait(BROADCAST_INTERVAL)

    # ==================================================
    # 5. LISTEN FOR OTHER PEERS
    # ==================================================

    def _listener_loop(self):

        while not self.stop_event.is_set():

            try:
                data, addr = self.udp_socket.recvfrom(BUFFER_SIZE)

            except socket.timeout:

                # No packet received: check expired peers
                self._remove_expired_peers()
                continue

            except OSError:

                if not self.stop_event.is_set():
                    print("[UDP] Listener socket error.")

                break

            # Process received HELLO message
            self._process_message(data, addr)

            # Check whether any peer has expired
            self._remove_expired_peers()

    # ==================================================
    # 6. PROCESS HELLO MESSAGE
    # ==================================================

    def _process_message(self, data, addr):

        try:
            message = data.decode("utf-8")
            parts = message.split("|")

            # Check message structure
            if len(parts) != 4:
                return

            if parts[0] != "HELLO":
                return

            peer_name = parts[1].strip()
            peer_tcp_port = int(parts[2])
            peer_status = parts[3].strip()

            # Validate received information
            if not peer_name or "|" in peer_name:
                return

            if not 1 <= peer_tcp_port <= 65535:
                return

            if peer_status not in ("online", "away"):
                return

        except (UnicodeDecodeError, ValueError):
            return

        # Ignore our own broadcast
        if (
            peer_name == self.name
            and peer_tcp_port == self.tcp_port
        ):
            return

        # IP comes from recvfrom(), TCP port comes from HELLO
        peer_ip = addr[0]

        # Identify a peer by IP and TCP port
        peer_key = (peer_ip, peer_tcp_port)

        # Current time for timeout calculation
        now = time.monotonic()

        with self.peers_lock:

            old_peer = self.peers.get(peer_key)

            is_new_peer = old_peer is None

            status_changed = (
                old_peer is not None
                and old_peer["status"] != peer_status
            )

            # Add or update peer information
            self.peers[peer_key] = {
                "name": peer_name,
                "ip": peer_ip,
                "tcp_port": peer_tcp_port,
                "status": peer_status,
                "last_seen": now
            }

        # Show notification outside the lock
        if is_new_peer:

            print(
                f"\n[+] {peer_name} ONLINE "
                f"({peer_ip}:{peer_tcp_port})"
            )

        elif status_changed:

            print(
                f"\n[*] {peer_name} changed status "
                f"to {peer_status}"
            )

    # ==================================================
    # 7. REMOVE EXPIRED PEERS
    # ==================================================

    def _remove_expired_peers(self):

        now = time.monotonic()
        expired_peers = []

        with self.peers_lock:

            for peer_key, peer in list(self.peers.items()):

                elapsed = now - peer["last_seen"]

                if elapsed >= PEER_TIMEOUT:

                    expired_peers.append(peer)
                    del self.peers[peer_key]

        # Display offline notifications
        for peer in expired_peers:

            print(
                f"\n[-] {peer['name']} OFFLINE (timeout)"
            )

    # ==================================================
    # 8. GET ONLINE PEERS
    # ==================================================

    def get_peers(self):

        with self.peers_lock:

            return [
                peer.copy()
                for peer in self.peers.values()
            ]

    # ==================================================
    # 9. CHANGE USER STATUS
    # ==================================================

    def set_status(self, status):

        if status not in ("online", "away"):
            return False

        self.status = status

        return True

    # ==================================================
    # 10. STOP DISCOVERY
    # ==================================================

    def stop(self):

        self.stop_event.set()

        # Wait for background threads to finish
        self.sender_thread.join(timeout=2)
        self.listener_thread.join(timeout=2)

        self.udp_socket.close()

        print("[System] UDP Discovery stopped.")


# ==================================================
# 11. TEST DISCOVERY INDEPENDENTLY
# ==================================================

def main():

    name = input("Your name: ").strip()

    if not name or "|" in name:
        print("Invalid name.")
        return

    try:
        tcp_port = int(input("Your TCP port: "))

    except ValueError:
        print("TCP port must be a number.")
        return

    if not 1 <= tcp_port <= 65535:
        print("Invalid TCP port.")
        return

    broadcast_ip = input(
        "Broadcast IP [255.255.255.255]: "
    ).strip()

    if not broadcast_ip:
        broadcast_ip = "255.255.255.255"

    try:
        discovery = DiscoveryService(
            name,
            tcp_port,
            broadcast_ip
        )

    except OSError as error:
        print(f"Cannot start Discovery: {error}")
        return

    discovery.start()

    try:

        while True:

            command = input(
                "\nCommand (/list, /status, /quit): "
            ).strip()

            if command == "/list":

                peers = discovery.get_peers()

                if not peers:
                    print("[System] No online peers.")

                else:
                    print("\n=== ONLINE USERS ===")

                    for peer in peers:

                        print(
                            f"{peer['name']} "
                            f"[{peer['status'].upper()}] "
                            f"({peer['ip']}:{peer['tcp_port']})"
                        )

            elif command.startswith("/status "):

                parts = command.split(maxsplit=1)

                if len(parts) == 2:

                    status = parts[1]

                    if discovery.set_status(status):
                        print(
                            f"[System] Status changed to [{status}]"
                        )

                    else:
                        print(
                            "[System] Status must be online or away."
                        )

            elif command == "/quit":
                break

            else:
                print(
                    "Commands: /list, "
                    "/status online, /status away, /quit"
                )

    except KeyboardInterrupt:
        print("\n[System] Stopping...")

    finally:
        discovery.stop()


if __name__ == "__main__":
    main()
