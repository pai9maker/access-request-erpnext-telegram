#!/usr/bin/env python3
"""Helper proxy for the local rehearsal VM (UTM "Shared Network", 192.168.64.0/24).

Why it exists
-------------
On this Mac most of the internet is reachable only through a route-based VPN
split tunnel. Traffic that UTM NATs for the VM does not use those routes, so
from the VM only a few hosts answer directly (github.com, archive.ubuntu.com),
while Docker Hub, PyPI, registry.npmjs.org and api.telegram.org time out.

This script is a small HTTP/HTTPS forward proxy. It accepts connections from
the VM only and makes the outbound connections from macOS, where the VPN
routes apply.

Usage
-----
    python3 vm-proxy.py                # 192.168.64.1:3128, waits for the UTM bridge

The VM is already configured to use it for:
  * apt          /etc/apt/apt.conf.d/99proxy
  * dockerd      /etc/systemd/system/docker.service.d/proxy.conf
  * Activepieces HTTP_PROXY / HTTPS_PROXY / NO_PROXY + NODE_USE_ENV_PROXY=1
"""
import errno
import ipaddress
import logging
import os
import signal
import socket
import sys
import threading
import time

HOST = os.environ.get("VM_PROXY_HOST", "192.168.64.1")
PORT = int(os.environ.get("VM_PROXY_PORT", "3128"))
ALLOWED = [
    ipaddress.ip_network(net.strip())
    for net in os.environ.get("VM_PROXY_ALLOW", "192.168.64.0/24").split(",")
    if net.strip()
]
CONNECT_TIMEOUT = 20
HEADER_LIMIT = 64 * 1024
HEADER_TIMEOUT = 60
PROXY_ONLY_HEADERS = ("proxy-connection", "proxy-authorization", "keep-alive")

log = logging.getLogger("vm-proxy")


def _close(sock):
    try:
        sock.close()
    except OSError:
        pass


def _shutdown_write(sock):
    try:
        sock.shutdown(socket.SHUT_WR)
    except OSError:
        pass


def _pump(source, target):
    """Copy source -> target until EOF, then tell the target nothing else follows."""
    try:
        while True:
            data = source.recv(65536)
            if not data:
                break
            target.sendall(data)
    except OSError:
        pass
    finally:
        _shutdown_write(target)


def _relay(a, b):
    """Copy in both directions until both sides are finished."""
    thread = threading.Thread(target=_pump, args=(a, b), daemon=True)
    thread.start()
    _pump(b, a)
    thread.join()


def _split_hostport(text, default_port):
    """'host:8080', 'host', '[::1]:8080' -> (host, port)."""
    text = text.strip()
    if text.startswith("["):
        host, _, rest = text[1:].partition("]")
        port = rest[1:] if rest.startswith(":") else ""
    else:
        host, separator, port = text.rpartition(":")
        if not separator:
            host, port = text, ""
    if not host:
        raise ValueError("empty host")
    return host, int(port) if port else default_port


def _send_error(conn, code, text):
    body = ("%d %s\n" % (code, text)).encode()
    try:
        conn.sendall(
            (
                "HTTP/1.1 %d %s\r\nConnection: close\r\nContent-Length: %d\r\n\r\n"
                % (code, text, len(body))
            ).encode()
            + body
        )
    except OSError:
        pass


def _read_head(conn):
    """Read the request head, return (head, bytes that already belong to the body)."""
    buffer = b""
    while b"\r\n\r\n" not in buffer:
        chunk = conn.recv(65536)
        if not chunk:
            return None, b""
        buffer += chunk
        if len(buffer) > HEADER_LIMIT:
            raise ValueError("request headers too large")
    head, _, extra = buffer.partition(b"\r\n\r\n")
    return head, extra


def _handle_connect(conn, target):
    host, port = _split_hostport(target, 443)
    upstream = socket.create_connection((host, port), CONNECT_TIMEOUT)
    conn.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
    with upstream:
        _relay(conn, upstream)


def _handle_plain(conn, method, target, header_lines, extra):
    # An explicit proxy gets the absolute URL; the origin server wants the path only.
    if "://" in target:
        _scheme, _, target = target.partition("://")
    path_at = target.find("/")
    authority, path = (target, "/") if path_at < 0 else (target[:path_at], target[path_at:])
    if "@" in authority:
        authority = authority.rsplit("@", 1)[1]
    host_header = next(
        (line.split(":", 1)[1].strip() for line in header_lines if line.lower().startswith("host:")),
        "",
    )
    authority = authority or host_header
    if not authority:
        raise ValueError("no host in request")
    host, port = _split_hostport(authority, 80)

    headers = [
        line
        for line in header_lines
        if line and line.split(":", 1)[0].strip().lower() not in PROXY_ONLY_HEADERS
    ]
    request = "%s %s HTTP/1.1\r\n" % (method, path)
    request += "".join(line + "\r\n" for line in headers)
    request += "Connection: close\r\n\r\n"
    upstream = socket.create_connection((host, port), CONNECT_TIMEOUT)
    upstream.sendall(request.encode("latin-1") + extra)
    with upstream:
        _relay(conn, upstream)


def _loggable_target(method, target):
    """Host (and port) only: URL paths may carry tokens and must not reach the log."""
    if method == "CONNECT":
        return target
    authority = target.partition("://")[2].partition("/")[0]
    return authority.partition("@")[2] or target


def _handle(conn, peer):
    method, target = "?", "?"
    try:
        conn.settimeout(HEADER_TIMEOUT)
        head, extra = _read_head(conn)
        if head is None:
            return
        conn.settimeout(None)
        lines = head.decode("latin-1").split("\r\n")
        parts = lines[0].split()
        if len(parts) < 3:
            raise ValueError("malformed request line")
        method, target = parts[0].upper(), parts[1]
        if method == "CONNECT":
            _handle_connect(conn, target)
        else:
            _handle_plain(conn, method, target, lines[1:], extra)
    except ValueError as exc:
        _send_error(conn, 400, "Bad Request")
        log.debug("400 for %s: %s", peer[0], exc)
    except OSError as exc:
        _send_error(conn, 502, "Bad Gateway")
        log.info("502 for %s %s %s: %s", peer[0], method, _loggable_target(method, target), exc)
    finally:
        _close(conn)


def _own_addresses():
    """Addresses of this Mac itself; connections from them are not the VM."""
    try:
        return {info[4][0] for info in socket.getaddrinfo(HOST, None, socket.AF_INET)}
    except OSError:
        return set()


OWN_ADDRESSES = _own_addresses()


def _allowed(peer):
    try:
        address = ipaddress.ip_address(peer[0])
    except ValueError:
        return False
    if str(address) in OWN_ADDRESSES:
        return False
    return any(address in net for net in ALLOWED)


def _listen():
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    while True:
        try:
            listener.bind((HOST, PORT))
            return listener
        except OSError as exc:
            # 192.168.64.1 exists only while UTM runs a VM with a shared network.
            if exc.errno == errno.EADDRINUSE:
                raise SystemExit("port %d is already in use: is another copy running?" % PORT)
            if exc.errno != errno.EADDRNOTAVAIL:
                raise
            log.info("waiting for %s (UTM bridge not up yet)", HOST)
            time.sleep(2)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    listener = _listen()
    listener.listen(256)
    log.info(
        "listening on %s:%d, clients from %s",
        HOST,
        PORT,
        ", ".join(str(net) for net in ALLOWED),
    )
    while True:
        conn, peer = listener.accept()
        if not _allowed(peer):
            log.warning("refused connection from %s", peer[0])
            _close(conn)
            continue
        threading.Thread(target=_handle, args=(conn, peer), daemon=True).start()


if __name__ == "__main__":
    main()
