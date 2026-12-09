# WOL-Server - wolserver/webprobe.py
# Which hosts of the home network offer a web interface: one TCP connect to port 80 and 443 each.
#
#   Copyright (C) 2026 Thorsten Schnebeck <thorsten.schnebeck@gmx.net>
#   Produced by Thorsten Schnebeck - the idea, the decisions, the testing.
#   Written by Anthropic Claude Opus 5.5 - AI generated content.
#
#   Free software under the GNU General Public License, version 3 or later.
#   There is no warranty, to the extent permitted by law. The full text is in
#   LICENSES/GPL-3.0-or-later.txt.
#
# SPDX-FileCopyrightText: (C) 2026 Thorsten Schnebeck <thorsten.schnebeck@gmx.net>
# SPDX-FileContributor: Anthropic Claude Opus 5.5 (AI generated content)
# SPDX-License-Identifier: GPL-3.0-or-later

"""Only on demand, when the GUI shows a list of hosts: all connects start at once without blocking and share one
deadline, so a list of any length costs at most TIMEOUT. A port counts as open when the connect succeeds; a refusal
or no answer means no web interface. Results are kept for CACHE_SECONDS."""

import errno
import ipaddress
import select
import socket
import threading
import time

PORTS = ((80, "http"), (443, "https"))  # http first: a device that wants https redirects by itself
TIMEOUT = 1.0
CACHE_SECONDS = 600
MAX_HOSTS = 256


def open_ports(targets, timeout=TIMEOUT, clock=time.monotonic):
    """targets: [(ipv4, port)] -> set of the (ipv4, port) that accept a connection within timeout."""
    pending, found = {}, set()
    try:
        for target in targets:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.setblocking(False)
            err = s.connect_ex(target)
            if err == 0:
                found.add(target)
                s.close()
            elif err in (errno.EINPROGRESS, errno.EWOULDBLOCK, errno.EAGAIN):
                pending[s] = target
            else:
                s.close()
        deadline = clock() + timeout
        while pending:
            remaining = deadline - clock()
            if remaining <= 0:
                break
            _, writable, _ = select.select([], list(pending), [], remaining)
            for s in writable:
                if s.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR) == 0:
                    found.add(pending[s])
                pending.pop(s)
                s.close()
    finally:
        for s in pending:
            s.close()
    return found


def valid_ips(values):
    """The private IPv4 addresses among values, at most MAX_HOSTS; anything else is left out."""
    out = []
    for value in values if isinstance(values, list) else []:
        try:
            ip = ipaddress.IPv4Address(str(value))
        except ValueError:
            continue
        if ip.is_private and not ip.is_loopback and str(ip) not in out:
            out.append(str(ip))
    return out[:MAX_HOSTS]


class WebProbe:
    def __init__(self, clock=time.monotonic, probe=open_ports):
        self.clock = clock
        self.probe = probe
        self._cache = {}  # ip -> (time, "http" | "https" | None)
        self._lock = threading.Lock()

    def schemes(self, ips):
        """{ip: "http" | "https" | None} for the given addresses."""
        now = self.clock()
        with self._lock:
            self._cache = {ip: c for ip, c in self._cache.items() if now - c[0] < CACHE_SECONDS}
            known = {ip: c[1] for ip, c in self._cache.items() if ip in ips}
        todo = [ip for ip in ips if ip not in known]
        if todo:
            found = self.probe([(ip, port) for ip in todo for port, _ in PORTS])
            with self._lock:
                for ip in todo:
                    scheme = next((name for port, name in PORTS if (ip, port) in found), None)
                    self._cache[ip] = (now, scheme)
                    known[ip] = scheme
        return {ip: known[ip] for ip in ips}
