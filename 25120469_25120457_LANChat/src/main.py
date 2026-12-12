"""
LAN Chat & File Sharing: entry point (owner: Viet).

    python src/main.py --name Viet
    python src/main.py --name Viet --port 5001 --broadcast 127.255.255.255

Normal text is sent to the current chat partner. Text starting with / is a
command (see /help).

main.py only wires the parts together:
    DiscoveryService (discovery.py, Triet)    UDP presence and online list
    ChatService      (chat.py, Viet)          TCP chat connections
    ConsoleUI        (console_ui.py, Triet)   input line that survives incoming text
    send_file_async  (file_transfer.py, Triet)
If console_ui.py or file_transfer.py is not finished yet, main.py falls back to
a plain print/input console and reports /send as unavailable.
"""

import argparse
import os
import sys
import threading

import chat
import discovery

UDP_PORT = getattr(discovery, "UDP_PORT", 9999)

HELP = """Commands:
  /list                    show online users (number, name, IP, status)
  /chat <name|number>      open a chat with a user
  <any text>               send a message to the current chat partner
  /send <file>             send a file to the current chat partner
  /leave                   close the current chat
  /status <online|away>    change your status
  /help                    show this help
  /quit                    exit"""

SHORT_HELP = "Commands: /list /chat /send /leave /status /help /quit"


# ==================================================
# 1. CONSOLE
# ==================================================

class PlainConsole:
    """Temporary console used until console_ui.ConsoleUI exists (rule 4)."""

    def __init__(self):
        self._lock = threading.Lock()

    def show(self, text):
        with self._lock:
            print(text, flush=True)

    def read_line(self, prompt="> "):
        try:
            return input(prompt)
        except (EOFError, KeyboardInterrupt):
            return None


def make_console(plain):
    if not plain:
        try:
            from console_ui import ConsoleUI
            return ConsoleUI()
        except Exception:
            pass   # not written yet, prompt_toolkit missing, or no terminal
    return PlainConsole()


def make_discovery(name, port, broadcast, show):
    try:
        return discovery.DiscoveryService(name, port, broadcast, on_event=show)
    except TypeError:
        # Older DiscoveryService without the on_event parameter (before T15).
        return discovery.DiscoveryService(name, port, broadcast)


# ==================================================
# 2. COMMANDS
# ==================================================

class App:

    def __init__(self, args, ui):
        self.name = args.name
        self.ui = ui
        self.show = ui.show
        self.discovery = None
        self.chat = None
        self.args = args

    def start(self):
        self.chat = chat.ChatService(
            self.name, self.args.port, None, self.show,
            progress=getattr(self.ui, "set_progress", None),
        )
        try:
            self.chat.start()
        except OSError as error:
            self.show(f"[!] Cannot listen on TCP port {self.args.port}: {error}")
            self.show("[!] Choose another port with --port.")
            return False
        try:
            self.discovery = make_discovery(
                self.name, self.args.port, self.args.broadcast, self.show
            )
        except OSError as error:
            self.show(f"[!] Cannot open UDP port {UDP_PORT}: {error}")
            self.chat.stop()
            return False
        self.chat.discovery = self.discovery
        self.discovery.start()
        self.show(f"[*] Listening on TCP port {self.args.port}")
        self.show(
            f"[*] Broadcasting presence on UDP port {UDP_PORT} "
            f"(to {self.args.broadcast})"
        )
        self.show("[*] Type /help for commands.")
        return True

    def stop(self):
        if self.chat is not None:
            self.chat.stop()
        if self.discovery is not None:
            self.discovery.stop()

    def handle(self, line):
        """Run one input line. Return False when the user wants to quit."""
        line = line.strip()
        if not line:
            return True
        if not line.startswith("/"):
            if not self.chat.send_text(line):
                self.show("[!] No open chat. Use /list, then /chat <name|number>.")
            return True

        command, _, arg = line.partition(" ")
        arg = arg.strip()
        command = command.lower()

        if command == "/list":
            self.cmd_list()
        elif command == "/chat":
            self.chat.open_chat(arg)
        elif command == "/send":
            self.cmd_send(arg)
        elif command == "/leave":
            self.chat.leave()
        elif command == "/status":
            self.cmd_status(arg)
        elif command == "/help":
            self.show(HELP)
        elif command == "/quit":
            return False
        else:
            self.show(f"[!] Unknown command {command}. {SHORT_HELP}")
        return True

    def cmd_list(self):
        peers = self.chat.online_peers()
        if not peers:
            self.show("[*] No one else is online yet.")
            return
        partner = self.chat.current_partner()
        for number, peer in enumerate(peers, start=1):
            line = (
                f"{number}. {peer['name']} ({peer['ip']}:{peer['tcp_port']}) "
                f"{peer['status']}"
            )
            unread = self.chat.unread_count(peer["name"])
            if unread:
                line += f"  [{unread} unread]"
            if partner and partner["name"] == peer["name"]:
                line += "  <- chatting"
            self.show(line)

    def cmd_status(self, arg):
        status = arg.lower()
        if status not in ("online", "away"):
            self.show("[!] Usage: /status <online|away>")
            return
        if self.discovery.set_status(status):
            self.show(f"[*] Status changed to {status}")
        else:
            self.show("[!] Could not change status.")

    def cmd_send(self, arg):
        path = arg.strip().strip('"').strip("'")
        if not path:
            self.show("[!] Usage: /send <file>")
            return
        partner = self.chat.current_partner()
        if partner is None:
            self.show("[!] Open a chat first: /chat <name|number>, then /send <file>.")
            return
        path = os.path.expanduser(path)
        if not os.path.isfile(path):
            self.show(f"[!] File not found: {path}")
            return
        try:
            import file_transfer
            send_file_async = file_transfer.send_file_async
        except (ImportError, AttributeError):
            self.show("[!] /send is not available yet: file_transfer.send_file_async is missing.")
            return
        send_file_async(path, self.name, partner, self.show,
                        live=getattr(self.ui, "set_progress", None))


# ==================================================
# 3. MAIN
# ==================================================

def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="LAN Chat & File Sharing")
    parser.add_argument("--name", required=True, help="your name shown to others")
    parser.add_argument("--port", type=int, default=5000, help="TCP port (default 5000)")
    parser.add_argument(
        "--broadcast", default="255.255.255.255",
        help="UDP broadcast address (use 127.255.255.255 to test on one machine)",
    )
    parser.add_argument(
        "--plain", action="store_true",
        help="use the plain print/input console instead of console_ui",
    )
    args = parser.parse_args(argv)
    args.name = args.name.strip()
    if not args.name or any(c in args.name for c in "|\n\r"):
        parser.error("--name must not be empty or contain '|'")
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    return args


def main(argv=None):
    args = parse_args(argv)
    ui = make_console(args.plain)
    app = App(args, ui)
    if not app.start():
        return 1
    try:
        while True:
            line = ui.read_line("> ")
            if line is None:          # Ctrl+C or Ctrl+D
                break
            if not app.handle(line):
                break
    except KeyboardInterrupt:
        pass
    finally:
        app.stop()
        ui.show("[*] Bye.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
