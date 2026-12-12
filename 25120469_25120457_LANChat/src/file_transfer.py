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


PROGRESS_STEP = 25      # one history line every 25%: 0, 25, 50, 75, 100


def _protocol():
    # Works both as "src.file_transfer" (tests) and as "file_transfer" (main.py).
    try:
        from . import protocol
    except ImportError:
        import protocol
    return protocol


class _Progress:
    """
    Progress indicator for one transfer.

    - A history line at 0%, 25%, 50% and 75% (100% is printed by the caller
      together with "Done"), so the chat is not flooded by a big file.
    - If a live callback is given (ConsoleUI.set_progress), the exact
      percentage is also shown in the bottom bar and updated continuously.
    """

    def __init__(self, label, size, show, live=None):
        self.label, self.size, self.show, self.live = label, size, show, live
        self.last_line = -1
        self.last_live = -1

    def update(self, done):
        percent = done * 100 // self.size if self.size else 100
        if self.live is not None and percent != self.last_live:
            self.last_live = percent
            try:
                self.live(self.label, f"{self.label} ... {percent}%")
            except Exception:
                pass
        milestone = percent - percent % PROGRESS_STEP
        if milestone > self.last_line and milestone < 100:
            self.last_line = milestone
            self.show(f"[*] {self.label} ... {milestone}%")

    def finish(self):
        if self.live is not None:
            try:
                self.live(self.label, None)
            except Exception:
                pass


def _send_stream(sock, stream, size, label, show, live=None):
    progress = _Progress(label, size, show, live)
    sent = 0
    progress.update(sent)
    try:
        while sent < size:
            data = stream.read(min(CHUNK_SIZE, size - sent))
            if not data:
                raise OSError("Source file changed during transfer")
            sock.sendall(data)
            sent += len(data)
            progress.update(sent)
    finally:
        progress.finish()


def send_file_async(path, my_name, peer: dict, show, live=None) -> bool:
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
            protocol = _protocol()
            with source.open("rb") as stream:
                size = os.fstat(stream.fileno()).st_size
                filename = _safe_name(source.name)
                if max(len(f"HI|{my_name}|file\n".encode()), len(f"FILE|{filename}|{size}\n".encode())) > 1024:
                    raise ValueError("Header too long")
                label = f"Sending {filename} ({size / 1048576:.2f} MB)"
                with socket.create_connection(address, timeout=CONNECT_TIMEOUT) as sock:
                    sock.settimeout(TRANSFER_TIMEOUT)
                    protocol.send_hi(sock, my_name, "file")
                    protocol.send_file_header(sock, filename, size)
                    _send_stream(sock, stream, size, label, show, live)
                    sock.shutdown(socket.SHUT_WR)
                    # Wait for the receiver's answer: "100% Done" only after
                    # the file is really saved on the other side.
                    try:
                        answer = protocol.read_frame(sock)
                    except protocol.ProtocolError:
                        answer = None
                if answer and answer[0] == "OK" and answer[1] == size:
                    show(f"[*] {label} ... 100% Done.")
                elif answer and answer[0] == "ERR":
                    show(f"[!] File send failed: receiver could not save {filename}: {answer[1]}")
                else:
                    show(f"[!] File send failed: no confirmation from receiver for {filename}")
        except (OSError, ValueError, ImportError) as error:
            show(f"[!] File send failed: {error}")

    threading.Thread(target=worker, daemon=True).start()
    return True


def receive_file(sock, from_name, filename, size, show, download_dir="downloads", live=None):
    path = None
    saved = False
    previous_timeout = None
    error_text = None
    progress = None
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
            received = 0
            label = f"Receiving {name} from {from_name}"
            progress = _Progress(label, size, show, live)
            progress.update(received)
            while received < size:
                data = sock.recv(min(CHUNK_SIZE, size - received))
                if not data:
                    raise ConnectionError(f"Connection closed after {received}/{size} bytes")
                stream.write(data)
                received += len(data)
                progress.update(received)
        saved = True
        _protocol().send_result(sock, True, size)
        show(f"[*] {label} ... 100% Done. Saved {path}")
        return str(path)
    except (OSError, ValueError) as error:
        error_text = str(error)
        show(f"[!] File receive failed: {error}")
        return None
    finally:
        if progress is not None:
            progress.finish()
        if not saved:
            try:
                _protocol().send_result(sock, False, error_text or "receive failed")
            except Exception:
                pass
        if not saved and path is not None:
            try:
                path.unlink()
            except OSError as error:
                show(f"[!] Could not remove partial file {path}: {error}")
        try:
            sock.settimeout(previous_timeout)
        except OSError:
            pass
