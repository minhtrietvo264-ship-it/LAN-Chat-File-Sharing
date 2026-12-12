"""
TCP framing for LAN Chat (owner: Viet).

TCP is a byte stream: one recv() may return half a message or three
messages glued together. Every frame therefore starts with a one-line
UTF-8 header ending in "\\n" that says what follows and how many bytes:

    HI|<name>|<kind>\\n          first frame on every connection (kind = chat | file)
    MSG|<length>\\n<payload>     payload = exactly <length> bytes of UTF-8 text
    FILE|<filename>|<size>\\n    followed by exactly <size> raw bytes (read by file_transfer)
    BYE|\\n                      the sender is closing this chat
    OK|<size>\\n                 file connection only: receiver saved <size> bytes
    ERR|<reason>\\n              file connection only: receiver could not save the file

The receiver reads the header up to "\\n", then calls recv_exact() for the
payload, looping on recv() until every byte has arrived.
"""

import os

ENCODING = "utf-8"
MAX_HEADER = 1024                 # bytes, including the trailing "\n"
MAX_MSG_BYTES = 1024 * 1024       # refuse absurd text messages (1 MB)
KINDS = ("chat", "file")


class ProtocolError(Exception):
    """The peer sent something that does not follow the protocol."""


# ==================================================
# 1. HELPERS
# ==================================================

def _check_field(value, what):
    """Names and kinds go inside a header, so they must not break it."""
    if not isinstance(value, str) or not value:
        raise ValueError(f"{what} must be a non-empty string")
    if "|" in value or "\n" in value or "\r" in value:
        raise ValueError(f"{what} must not contain '|' or a newline")


def safe_filename(filename):
    """Keep only the base name and replace characters that break the header."""
    name = os.path.basename(str(filename)).strip()
    for bad in ("|", "\n", "\r"):
        name = name.replace(bad, "_")
    return name or "file"


def recv_exact(sock, n):
    """Read exactly n bytes. Raise ConnectionError if the peer closes first."""
    chunks = []
    remaining = n
    while remaining > 0:
        chunk = sock.recv(min(remaining, 65536))
        if not chunk:
            raise ConnectionError(
                f"connection closed after {n - remaining} of {n} bytes"
            )
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _read_header(sock):
    """
    Read one header line (without the "\\n").
    Return None if the connection closed cleanly before the first byte.
    """
    buf = bytearray()
    while True:
        byte = sock.recv(1)
        if not byte:
            if not buf:
                return None
            raise ConnectionError("connection closed in the middle of a header")
        if byte == b"\n":
            break
        buf += byte
        if len(buf) >= MAX_HEADER:
            raise ProtocolError("header longer than 1024 bytes")
    try:
        return buf.decode(ENCODING)
    except UnicodeDecodeError:
        raise ProtocolError("header is not valid UTF-8") from None


def _parse_size(text, what):
    if not text.isdigit():
        raise ProtocolError(f"{what} is not a non-negative integer: {text!r}")
    return int(text)


# ==================================================
# 2. SENDING
# ==================================================

def send_hi(sock, name, kind):
    _check_field(name, "name")
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {KINDS}")
    sock.sendall(f"HI|{name}|{kind}\n".encode(ENCODING))


def send_msg(sock, text):
    data = text.encode(ENCODING)
    # Header and payload in one sendall so they leave together.
    sock.sendall(f"MSG|{len(data)}\n".encode(ENCODING) + data)


def send_file_header(sock, filename, size):
    if not isinstance(size, int) or size < 0:
        raise ValueError("size must be a non-negative integer")
    sock.sendall(f"FILE|{safe_filename(filename)}|{size}\n".encode(ENCODING))


def send_result(sock, ok, detail):
    """
    Answer on a file connection, sent by the receiver after the transfer:
    OK|<size> when the file is saved, ERR|<reason> when it is not.
    Best effort: the sender may already have gone away.
    """
    text = str(detail)
    for bad in ("|", "\n", "\r"):
        text = text.replace(bad, " ")
    header = f"OK|{int(detail)}\n" if ok else f"ERR|{text[:200]}\n"
    try:
        sock.sendall(header.encode(ENCODING))
    except OSError:
        pass


def send_bye(sock):
    """Best effort: the socket may already be dead."""
    try:
        sock.sendall(b"BYE|\n")
    except OSError:
        pass


# ==================================================
# 3. RECEIVING
# ==================================================

def read_frame(sock):
    """
    Return one of:
        ("HI", name, kind)
        ("MSG", text)
        ("FILE", filename, size)   -- only the header; the caller reads the bytes
        ("BYE",)
        ("OK", size)  /  ("ERR", reason)   -- answer at the end of a file connection
    Return None when the connection is closed (cleanly or in the middle of
    a frame). Raise ProtocolError when the data does not follow the protocol.
    """
    try:
        header = _read_header(sock)
        if header is None:
            return None

        parts = header.split("|")
        kind = parts[0]

        if kind == "HI":
            if len(parts) != 3 or not parts[1] or parts[2] not in KINDS:
                raise ProtocolError(f"bad HI header: {header!r}")
            return ("HI", parts[1], parts[2])

        if kind == "MSG":
            if len(parts) != 2:
                raise ProtocolError(f"bad MSG header: {header!r}")
            length = _parse_size(parts[1], "MSG length")
            if length > MAX_MSG_BYTES:
                raise ProtocolError(f"MSG too large: {length} bytes")
            payload = recv_exact(sock, length)
            try:
                return ("MSG", payload.decode(ENCODING))
            except UnicodeDecodeError:
                raise ProtocolError("MSG payload is not valid UTF-8") from None

        if kind == "FILE":
            if len(parts) != 3 or not parts[1]:
                raise ProtocolError(f"bad FILE header: {header!r}")
            size = _parse_size(parts[2], "FILE size")
            return ("FILE", safe_filename(parts[1]), size)

        if kind == "BYE":
            if len(parts) != 2 or parts[1] != "":
                raise ProtocolError(f"bad BYE header: {header!r}")
            return ("BYE",)

        if kind == "OK":
            if len(parts) != 2:
                raise ProtocolError(f"bad OK header: {header!r}")
            return ("OK", _parse_size(parts[1], "OK size"))

        if kind == "ERR":
            if len(parts) != 2:
                raise ProtocolError(f"bad ERR header: {header!r}")
            return ("ERR", parts[1])

        raise ProtocolError(f"unknown frame type: {kind!r}")

    except (ConnectionError, OSError):
        return None
