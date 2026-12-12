"""
TCP chat between peers (owner: Viet).

Every peer is both a server (it accepts connections on its TCP port) and a
client (it connects to the peer chosen with /chat). Each TCP connection
starts with a HI frame that names the sender and says whether it is a chat
connection or a file connection.

Threads created here:
    TCP acceptor             waits for new connections, starts one receiver each
    TCP receiver (per conn)  chat: shows messages; file: hands the socket to
                             file_transfer.receive_file

Shared state (connections, unread messages, current partner) is protected by
one lock. Screen output always goes through the show() function given by
main.py, never print().
"""

import os
import socket
import threading

import protocol

CONNECT_TIMEOUT = 5       # seconds for connect() and for the first HI frame
# Default: <repo root>/downloads, independent of the current working directory.
DOWNLOAD_DIR = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "downloads"))


class ChatService:

    def __init__(self, my_name, tcp_port, discovery, show, download_dir=None,
                 progress=None):
        self.my_name = my_name
        self.progress = progress   # live progress callback (bottom bar) or None
        self.download_dir = download_dir or DOWNLOAD_DIR
        self.tcp_port = tcp_port
        self.discovery = discovery
        self.show = show

        self.lock = threading.RLock()
        # name -> list of open chat sockets to that peer. The first one is used
        # for sending; all of them are read. Usually there is exactly one, but
        # if two peers /chat each other at the same moment there are two, and
        # keeping both avoids closing a socket the other side is still using.
        self.sockets = {}
        self.addresses = {}      # name -> (ip, tcp_port) last known
        self.pending = {}        # name -> unread "[name] text" lines
        self.partner = None      # name of the current chat partner
        self.closing = set()     # sockets we are closing ourselves (no notice)

        self.stop_event = threading.Event()
        self.server = None
        self.acceptor_thread = None

    # ==================================================
    # 1. START / STOP
    # ==================================================

    def start(self):
        """Bind the TCP port and start the acceptor thread. Raises OSError."""
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            server.bind(("", self.tcp_port))
            server.listen(5)
        except OSError:
            server.close()
            raise
        server.settimeout(1.0)   # wake up regularly to notice stop()
        self.server = server
        self.acceptor_thread = threading.Thread(
            target=self._accept_loop, name="tcp-acceptor", daemon=True
        )
        self.acceptor_thread.start()

    def stop(self):
        """Send BYE on every chat connection and close everything."""
        self.stop_event.set()
        with self.lock:
            all_socks = [s for socks in self.sockets.values() for s in socks]
            self.sockets.clear()
            self.partner = None
            self.closing.update(all_socks)
        for sock in all_socks:
            protocol.send_bye(sock)
            _close(sock)
        if self.server is not None:
            _close(self.server)
        if self.acceptor_thread is not None:
            self.acceptor_thread.join(timeout=2)

    # ==================================================
    # 2. ACCEPTING CONNECTIONS
    # ==================================================

    def _accept_loop(self):
        while not self.stop_event.is_set():
            try:
                conn, addr = self.server.accept()
            except socket.timeout:
                continue
            except OSError:
                break    # server socket closed by stop()
            threading.Thread(
                target=self._handle_incoming,
                args=(conn, addr),
                name=f"tcp-receiver-{addr[0]}:{addr[1]}",
                daemon=True,
            ).start()

    def _handle_incoming(self, conn, addr):
        # The first frame must be HI. Do not wait forever for it.
        conn.settimeout(CONNECT_TIMEOUT)
        try:
            frame = protocol.read_frame(conn)
        except protocol.ProtocolError:
            frame = None
        if not frame or frame[0] != "HI":
            _close(conn)
            return
        conn.settimeout(None)
        _, name, kind = frame

        if kind == "file":
            self._receive_file(conn, name)
            return

        with self.lock:
            self.sockets.setdefault(name, []).append(conn)
            peer = self._lookup_peer(name, ip=addr[0])
            if peer is not None:
                self.addresses[name] = (peer["ip"], peer["tcp_port"])
        self._reader_loop(conn, name)

    def _receive_file(self, conn, name):
        """A file connection carries exactly one FILE frame, then closes."""
        try:
            try:
                frame = protocol.read_frame(conn)
            except protocol.ProtocolError as error:
                self.show(f"[!] Bad file data from {name}: {error}")
                return
            if not frame or frame[0] != "FILE":
                self.show(f"[!] {name} opened a file connection but sent no file")
                return
            _, filename, size = frame
            try:
                import file_transfer
                receive_file = file_transfer.receive_file
            except (ImportError, AttributeError):
                self.show(
                    f"[!] {name} is sending {filename}, but "
                    "file_transfer.receive_file is not available yet"
                )
                return
            receive_file(conn, name, filename, size, self.show, self.download_dir,
                         live=self.progress)
        finally:
            _close(conn)

    # ==================================================
    # 3. READING MESSAGES
    # ==================================================

    def _reader_loop(self, sock, name):
        said_bye = False
        bad_data = None
        while True:
            try:
                frame = protocol.read_frame(sock)
            except protocol.ProtocolError as error:
                bad_data = error
                break
            if frame is None:
                break
            if frame[0] == "MSG":
                self._deliver(name, frame[1])
            elif frame[0] == "BYE":
                said_bye = True
                break
            # HI or FILE on a chat connection: ignore.
        self._connection_ended(sock, name, said_bye, bad_data)

    def _deliver(self, name, text):
        line = f"[{name}] {text}"
        with self.lock:
            if self.partner == name:
                notice = line
            else:
                queue = self.pending.setdefault(name, [])
                queue.append(line)
                notice = f"[*] New message from {name} ({len(queue)} unread)"
        self.show(notice)

    def _connection_ended(self, sock, name, said_bye, bad_data):
        with self.lock:
            we_closed = sock in self.closing
            self.closing.discard(sock)
            socks = self.sockets.get(name, [])
            if sock in socks:
                socks.remove(sock)
            still_connected = bool(socks)
            if not socks:
                self.sockets.pop(name, None)
            was_partner = self.partner == name and not still_connected
            if was_partner:
                self.partner = None
        _close(sock)

        if we_closed or still_connected or self.stop_event.is_set():
            return
        if bad_data is not None:
            self.show(f"[!] Bad data from {name} ({bad_data}); connection closed")
        elif said_bye:
            self.show(f"[*] {name} left the chat")
        else:
            self.show(f"[!] Lost connection to {name}")
        if was_partner:
            self.show("[*] Back to the main prompt. Use /list and /chat to continue.")

    # ==================================================
    # 4. PEER LOOKUP
    # ==================================================

    def online_peers(self):
        """Online users sorted by name. /list numbers start at 1 in this order."""
        try:
            peers = self.discovery.get_peers()
        except Exception:
            return []
        return sorted(peers, key=lambda p: (p["name"].lower(), p["ip"], p["tcp_port"]))

    def _find_peer(self, target):
        """Name or /list number -> peer dict, or None."""
        finder = getattr(self.discovery, "find_peer", None)
        if callable(finder):
            return finder(target)
        peers = self.online_peers()
        if target.isdigit():
            index = int(target)
            return peers[index - 1] if 1 <= index <= len(peers) else None
        for peer in peers:
            if peer["name"] == target:
                return peer
        for peer in peers:
            if peer["name"].lower() == target.lower():
                return peer
        return None

    def _lookup_peer(self, name, ip=None):
        """Find a discovered peer by exact name, preferring the given IP."""
        matches = [p for p in self.online_peers() if p["name"] == name]
        for peer in matches:
            if ip is None or peer["ip"] == ip:
                return peer
        return matches[0] if matches else None

    # ==================================================
    # 5. COMMANDS USED BY main.py
    # ==================================================

    def open_chat(self, target):
        target = target.strip()
        if not target:
            self.show("[!] Usage: /chat <name|number>")
            return False

        peer = self._find_peer(target)
        if peer is not None:
            name = peer["name"]
        else:
            # Not in the online list yet, but it may have connected to us.
            with self.lock:
                name = target if target in self.sockets else None
            if name is None:
                self.show(f"[!] No online user '{target}'. Type /list to see who is online.")
                return False

        if name == self.my_name and peer is not None and peer["tcp_port"] == self.tcp_port:
            self.show("[!] You cannot chat with yourself.")
            return False

        with self.lock:
            connected = bool(self.sockets.get(name))

        if not connected:
            ip, port = peer["ip"], peer["tcp_port"]
            try:
                sock = socket.create_connection((ip, port), timeout=CONNECT_TIMEOUT)
                sock.settimeout(None)
                protocol.send_hi(sock, self.my_name, "chat")
            except OSError as error:
                self.show(f"[!] Cannot connect to {name} ({ip}:{port}): {error}")
                return False
            with self.lock:
                self.sockets.setdefault(name, []).append(sock)
                self.addresses[name] = (ip, port)
            threading.Thread(
                target=self._reader_loop,
                args=(sock, name),
                name=f"tcp-receiver-{name}",
                daemon=True,
            ).start()
            self.show(f"[*] Connected to {name} ({ip}:{port})")
        elif peer is not None:
            with self.lock:
                self.addresses[name] = (peer["ip"], peer["tcp_port"])

        with self.lock:
            self.partner = name
            unread = self.pending.pop(name, [])
        if connected:   # we already had a connection: just switch partner
            suffix = f" - {len(unread)} unread:" if unread else ""
            self.show(f"[*] Switched to {name}{suffix}")
        elif unread:    # connection was just opened
            self.show(f"[*] {len(unread)} unread from {name}:")
        for line in unread:
            self.show(line)
        return True

    def send_text(self, text):
        """Send one chat line to the current partner. False if there is none."""
        with self.lock:
            name = self.partner
            socks = self.sockets.get(name) if name else None
            sock = socks[0] if socks else None
        if sock is None:
            return False
        try:
            protocol.send_msg(sock, text)
        except OSError as error:
            # Closing the socket wakes up its receiver thread, which removes
            # the connection and prints "Lost connection to <name>".
            self.show(f"[!] Could not send to {name}: {error}")
            _close(sock)
            return True
        self.show(f"[{self.my_name}] {text}")
        return True

    def current_partner(self):
        """{name, ip, tcp_port} of the current partner, or None."""
        with self.lock:
            name = self.partner
            if name is None:
                return None
            address = self.addresses.get(name)
        peer = self._lookup_peer(name, ip=address[0] if address else None)
        if peer is not None:
            return {"name": name, "ip": peer["ip"], "tcp_port": peer["tcp_port"]}
        if address is not None:
            return {"name": name, "ip": address[0], "tcp_port": address[1]}
        return None

    def unread_count(self, name):
        with self.lock:
            return len(self.pending.get(name, []))

    def leave(self):
        with self.lock:
            name = self.partner
            if name is None:
                socks = []
            else:
                socks = self.sockets.pop(name, [])
                self.closing.update(socks)
                self.partner = None
        if name is None:
            self.show("[!] You are not in a chat.")
            return
        for sock in socks:
            protocol.send_bye(sock)
            _close(sock)
        self.show(f"[*] Left the chat with {name}")


def _close(sock):
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    try:
        sock.close()
    except OSError:
        pass
