# WOL-Server - tests/test_webprobe.py
# Tests for the search for web interfaces of the hosts in the home network.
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

import shutil
import socket
import tempfile
import time
import unittest
from types import SimpleNamespace

from wolserver import webprobe
from wolserver.config import DEFAULTS
from wolserver.server import App


class OpenPortsTest(unittest.TestCase):
    def test_open_closed_and_silent_ports(self):
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        self.addCleanup(listener.close)
        open_port = listener.getsockname()[1]
        closed = socket.socket()
        closed.bind(("127.0.0.1", 0))
        closed_port = closed.getsockname()[1]
        closed.close()  # nobody listens: refused
        start = time.monotonic()
        found = webprobe.open_ports([("127.0.0.1", open_port), ("127.0.0.1", closed_port), ("192.0.2.1", 80)],
                                    timeout=0.3)
        self.assertEqual(found, {("127.0.0.1", open_port)})
        self.assertLess(time.monotonic() - start, 2)  # one deadline for all, the silent address included


class WebProbeTest(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        self.asked = []
        self.answer = {("192.168.7.31", 80), ("192.168.7.1", 443), ("192.168.7.1", 80), ("192.168.7.10", 443)}
        self.probe = webprobe.WebProbe(clock=lambda: self.now, probe=self.fake)

    def fake(self, targets):
        self.asked.append(targets)
        return {t for t in targets if t in self.answer}

    def test_http_first_then_https_and_cached(self):
        ips = ["192.168.7.31", "192.168.7.1", "192.168.7.10", "192.168.7.50"]
        self.assertEqual(self.probe.schemes(ips), {"192.168.7.31": "http", "192.168.7.1": "http",
                                                   "192.168.7.10": "https", "192.168.7.50": None})
        self.assertEqual(len(self.asked[0]), 8)  # both ports of every host in one go
        self.probe.schemes(ips)
        self.assertEqual(len(self.asked), 1)  # from the cache
        self.now += webprobe.CACHE_SECONDS
        self.answer.add(("192.168.7.50", 80))
        self.assertEqual(self.probe.schemes(["192.168.7.50"]), {"192.168.7.50": "http"})

    def test_only_private_ipv4_addresses(self):
        self.assertEqual(webprobe.valid_ips(["192.168.7.31", "8.8.8.8", "127.0.0.1", "nonsense", "fe80::1",
                                             "10.9.9.3", "192.168.7.31", 7]), ["192.168.7.31", "10.9.9.3"])
        self.assertEqual(webprobe.valid_ips("192.168.7.31"), [])
        self.assertEqual(len(webprobe.valid_ips(["10.0.%d.%d" % (i // 250, i % 250) for i in range(300)])),
                         webprobe.MAX_HOSTS)


class ApiTest(unittest.TestCase):
    def test_api_checks_only_valid_addresses(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        app = App(dict(DEFAULTS, listen="127.0.0.1", port=0, data_dir=tmp))
        self.addCleanup(app.stop)
        asked = []
        app.web.probe = lambda targets: asked.extend(targets) or {("192.168.7.31", 80)}
        status, res = app.api_net_web(SimpleNamespace(body={"ips": ["192.168.7.31", "1.1.1.1"]}))
        self.assertEqual((status, res), (200, {"web": {"192.168.7.31": "http"}}))
        self.assertEqual({ip for ip, _ in asked}, {"192.168.7.31"})


if __name__ == "__main__":
    unittest.main()
