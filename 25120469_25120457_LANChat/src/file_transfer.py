"""File data travels on a separate TCP connection, never the chat socket."""
import os
import socket
import threading
from pathlib import Path

CHUNK_SIZE = 4096
CONNECT_TIMEOUT = 5
TRANSFER_TIMEOUT = 30


def _safe_name(filename):
    # Accept only a basename on both Windows and Unix.
    name = str(filename).replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join("_" if c in '<>:"|?*' or ord(c) < 32 else c for c in name).strip(" .")
    if not name:
        name = "file"
    if name.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}:
        name = "_" + name
    return name


def _progress(label, sent, size, last, show):
    """Print only a few lines per transfer: start, 50% and 100%.

    The console has no in-place update that works with the typing line, so
    printing every 10% would flood the chat history.
    """
    percent = sent * 100 // size if size else 100
    milestone = 100 if percent >= 100 else 50 if percent >= 50 else 0
    if milestone > last:
        if milestone == 100:
            return milestone          # the caller prints the final line
        show(f"[*] {label} ... {percent}%")
        return milestone
    return last


def _send_stream(sock, stream, size, label, show):
    sent, last = 0, -1
    last = _progress(label, sent, size, last, show)
    while sent < size:
        data = stream.read(min(CHUNK_SIZE, size - sent))
        if not data:
            raise OSError("Source file changed during transfer")
        sock.sendall(data)
        sent += len(data)
        last = _progress(label, sent, size, last, show)


def send_file_async(path, my_name, peer: dict, show) -> bool:
    try:
        source = Path(path).expanduser()
        if not source.is_file():
            raise OSError(f"File not found: {source}")
        address = (peer["ip"], int(peer["tcp_port"]))
        if not 1 <= address[1] <= 65535:
            raise ValueError("Invalid peer port")
    except (OSError, TypeError, KeyError, ValueError) as error:
        show(f"[!] {error}")
        return False

    def worker():
        try:
            # Import lazily so discovery and UI are testable before integration.
            try:
                from .protocol import send_hi, send_file_header
            except ImportError:
                from protocol import send_hi, send_file_header
            with source.open("rb") as stream:
                size = os.fstat(stream.fileno()).st_size
                filename = _safe_name(source.name)
                if max(len(f"HI|{my_name}|file\n".encode()), len(f"FILE|{filename}|{size}\n".encode())) > 1024:
                    raise ValueError("Header too long")
                with socket.create_connection(address, timeout=CONNECT_TIMEOUT) as sock:
                    sock.settimeout(TRANSFER_TIMEOUT)
                    send_hi(sock, my_name, "file")
                    send_file_header(sock, filename, size)
                    _send_stream(sock, stream, size, f"Sending {filename} ({size / 1048576:.2f} MB)", show)
                    sock.shutdown(socket.SHUT_WR)
                show(f"[*] Sending {filename} ({size / 1048576:.2f} MB) ... 100% Done.")
        except (OSError, ValueError, ImportError) as error:
            show(f"[!] File send failed: {error}")

    threading.Thread(target=worker, daemon=True).start()
    return True


def receive_file(sock, from_name, filename, size, show, download_dir="downloads"):
    path = None
    saved = False
    previous_timeout = None
    try:
        if not isinstance(size, int) or size < 0:
            raise ValueError("Invalid file size")
        folder = Path(download_dir)
        folder.mkdir(parents=True, exist_ok=True)
        name = _safe_name(filename)
        base = Path(name)
        # Exclusive creation avoids collisions between simultaneous receivers.
        index = 0
        while True:
            candidate = folder / (name if index == 0 else f"{base.stem}_{index}{base.suffix}")
            try:
                stream = candidate.open("xb")
                path = candidate
                break
            except FileExistsError:
                index += 1
        with stream:
            previous_timeout = sock.gettimeout()
            sock.settimeout(TRANSFER_TIMEOUT)
            received, last = 0, -1
            label = f"Receiving {name} from {from_name}"
            last = _progress(label, received, size, last, show)
            while received < size:
                data = sock.recv(min(CHUNK_SIZE, size - received))
                if not data:
                    raise ConnectionError(f"Connection closed after {received}/{size} bytes")
                stream.write(data)
                received += len(data)
                last = _progress(label, received, size, last, show)
        saved = True
        show(f"[*] {label} ... 100% Done. Saved {path}")
        return str(path)
    except (OSError, ValueError) as error:
        show(f"[!] File receive failed: {error}")
        return None
    finally:
        if not saved and path is not None:
            try:
                path.unlink()
            except OSError as error:
                show(f"[!] Could not remove partial file {path}: {error}")
        try:
            sock.settimeout(previous_timeout)
        except OSError:
            pass
