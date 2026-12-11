"""
Milestone 1: TCP echo client/server (owner: Viet).

Terminal 1:  python tests/tcp_echo.py server --port 6000
Terminal 2:  python tests/tcp_echo.py client --host 127.0.0.1 --port 6000

The server sends back exactly what each client sends. It serves several
clients at once, one thread per connection. Type "quit" in the client to stop.
"""

import argparse
import socket
import threading


def handle_client(conn, addr):
    print(f"[server] {addr[0]}:{addr[1]} connected")
    with conn:
        while True:
            data = conn.recv(1024)
            if not data:
                break
            conn.sendall(data)
    print(f"[server] {addr[0]}:{addr[1]} disconnected")


def run_server(port):
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("", port))
    server.listen(5)
    print(f"[server] echo server listening on TCP port {port} (Ctrl+C to stop)")
    try:
        while True:
            conn, addr = server.accept()
            threading.Thread(
                target=handle_client, args=(conn, addr), daemon=True
            ).start()
    except KeyboardInterrupt:
        print("\n[server] stopping")
    finally:
        server.close()


def run_client(host, port):
    with socket.create_connection((host, port), timeout=5) as sock:
        sock.settimeout(None)
        print(f"[client] connected to {host}:{port}. Type text, 'quit' to exit.")
        while True:
            try:
                line = input("> ")
            except (EOFError, KeyboardInterrupt):
                break
            if line == "quit":
                break
            data = line.encode("utf-8")
            sock.sendall(data)
            # TCP is a stream: read until we have the same number of bytes back.
            received = b""
            while len(received) < len(data):
                chunk = sock.recv(1024)
                if not chunk:
                    print("[client] server closed the connection")
                    return
                received += chunk
            print("echo:", received.decode("utf-8"))


def main():
    parser = argparse.ArgumentParser(description="TCP echo demo")
    parser.add_argument("mode", choices=["server", "client"])
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=6000)
    args = parser.parse_args()
    if args.mode == "server":
        run_server(args.port)
    else:
        run_client(args.host, args.port)


if __name__ == "__main__":
    main()
