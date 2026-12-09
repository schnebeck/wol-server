# WOL-Server - tests/test_fritz.py
# Tests for the FRITZ!DECT driver against a simulated FRITZ!Box.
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

import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from wolserver import plugs
from wolserver.plugs import fritz
from wolserver.plugs.base import PlugAuthError, PlugUnreachable
from wolserver.plugs.fritz import FritzDect, login_key, login_response
from wolserver.plugs.http import HttpClient

SALT1, ROUNDS1, ROUNDS2 = "5a1711", 1000, 100
DEVICE = ('<device identifier="{ain}" id="{n}" functionbitmask="{mask}" fwversion="04.27" manufacturer="AVM" '
          'productname="{model}"><present>{present}</present><txbusy>0</txbusy><name>{name}</name>'
          '<switch><state>{state}</state><mode>manuell</mode><lock>0</lock><devicelock>0</devicelock></switch>'
          '<powermeter><voltage>230123</voltage><power>{power}</power><energy>707</energy></powermeter>'
          '<temperature><celsius>225</celsius><offset>0</offset></temperature></device>')


class FakeFritzbox(BaseHTTPRequestHandler):
    """Answers like a FRITZ!Box: PBKDF2 login, box info and the AHA-HTTP interface."""

    def log_message(self, *args):
        pass

    def _send(self, status, text, kind="text/xml"):
        body = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    @classmethod
    def reset(cls):
        cls.users = {"smarthome": ("geheim", "2"), "viewer": ("geheim", "1")}
        cls.devices = [
            {"ain": "08761 0000434", "mask": 35712, "model": "FRITZ!DECT 200", "name": "Desk", "present": 1,
             "state": 1, "power": 23450},
            {"ain": "08761 0000999", "mask": 35712, "model": "FRITZ!DECT 210", "name": "Garden", "present": 0,
             "state": 0, "power": 0},
            {"ain": "09995 0123456", "mask": 320, "model": "FRITZ!DECT 301", "name": "Radiator", "present": 1,
             "state": "", "power": 0},
        ]
        cls.sids, cls.challenges, cls.logins, cls.refused = set(), set(), 0, 0

    def _session_info(self, sid=fritz.NO_SID, challenge="", rights=""):
        return ("<SessionInfo><SID>%s</SID><Challenge>%s</Challenge><BlockTime>0</BlockTime><Rights>%s</Rights>"
                "</SessionInfo>" % (sid, challenge, rights))

    def do_GET(self):
        parts = urlsplit(self.path)
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        if parts.path == "/login_sid.lua":
            if "json" in self.headers.get("Accept", ""):  # like the real box: JSON for a client asking for it
                return self._send(200, '{"device": {"flags": {}}}', "application/json")
            challenge = "2$%d$%s$%d$%s" % (ROUNDS1, SALT1, ROUNDS2, os.urandom(4).hex())
            type(self).challenges.add(challenge)
            return self._send(200, self._session_info(challenge=challenge))
        if parts.path == "/jason_boxinfo.xml":
            return self._send(200, '<j:BoxInfo xmlns:j="http://jason.avm.de/updatecheck/"><j:Name>FRITZ!Box 7590'
                                   '</j:Name><j:Version>154.08.03</j:Version></j:BoxInfo>')
        if parts.path != "/webservices/homeautoswitch.lua":
            return self._send(404, "<html>Not found</html>", "text/html")
        if query.get("sid") not in self.sids:
            return self._send(403, "")
        command = query.get("switchcmd")
        if command == "getdevicelistinfos":
            items = "".join(DEVICE.format(n=i, **d) for i, d in enumerate(self.devices))
            return self._send(200, '<devicelist version="1">%s</devicelist>' % items)
        device = next((d for d in self.devices if d["ain"].replace(" ", "") == query.get("ain")), None)
        if device is None or command not in ("setswitchon", "setswitchoff"):
            return self._send(400, "")
        device["state"] = int(command == "setswitchon")
        return self._send(200, "%d\n" % device["state"], "text/plain")

    def do_POST(self):
        form = {k: v[0] for k, v in parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode()).items()}
        password, right = self.users.get(form.get("username"), (None, "0"))
        ok = password is not None and any(login_response(c, password) == form.get("response") for c in self.challenges)
        if not ok:
            type(self).refused += 1
            return self._send(200, self._session_info())
        type(self).logins += 1
        sid = os.urandom(8).hex()
        self.sids.add(sid)
        return self._send(200, self._session_info(sid, rights="<Name>Dial</Name><Access>2</Access><Name>HomeAuto"
                                                              "</Name><Access>%s</Access>" % right))


class FritzboxMixin:
    def setUp(self):
        FakeFritzbox.reset()
        fritz._sessions.clear()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeFritzbox)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.host = "127.0.0.1:%d" % self.server.server_address[1]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def driver(self, unit="08761 0000434", user="smarthome", password="geheim", key=None):
        return FritzDect(self.host, 0, password, HttpClient(timeout=2), key=key, user=user, unit=unit)


class FritzTest(FritzboxMixin, unittest.TestCase):
    def test_login_answers_match_the_avm_examples(self):
        self.assertEqual(login_response("2$10000$5A1711$2000$5A1722", "1example!"),
                         "5A1722$1798a1672bca7c6463d6b245f82b53703b0f50813401b03e4045a5861e689adb")
        self.assertEqual(login_response("1234567z", "\u00e4bc"), "1234567z-9e224a41eeefa284df7bb0f26c2913e2")

    def test_probe_finds_the_fritzbox(self):
        info = plugs.probe_all(self.host, HttpClient(timeout=2))
        self.assertEqual((info.driver, info.model, info.firmware), ("fritz-dect", "FRITZ!Box 7590", "154.08.03"))

    def test_units_status_and_switch(self):
        d = self.driver()
        self.assertEqual([(u["unit"], u["name"], u["present"]) for u in d.units()],
                         [("08761 0000434", "Desk", True), ("08761 0000999", "Garden", False)])
        s = d.status()
        self.assertEqual((s.on, s.power_w, s.voltage_v, s.energy_wh, s.temperature_c),
                         (True, 23.45, 230.123, 707.0, 22.5))
        d.switch(False)
        self.assertFalse(d.status().on)
        self.assertEqual(FakeFritzbox.logins, 1)  # one session for every call
        with self.assertRaisesRegex(PlugUnreachable, "Garden is not connected"):
            self.driver("087610000999").status()

    def test_a_dropped_session_is_renewed(self):
        self.driver().status()
        FakeFritzbox.sids.clear()
        for session in fritz._sessions.values():
            session.devices = None  # read the list again instead of waiting LIST_SECONDS
        self.assertTrue(self.driver().status().on)
        self.assertEqual(FakeFritzbox.logins, 2)

    def test_wrong_password_is_not_tried_again(self):
        for _ in range(2):
            with self.assertRaisesRegex(PlugAuthError, "Wrong user or password|a moment ago"):
                self.driver(password="falsch").status()
        self.assertEqual(FakeFritzbox.refused, 1)
        with self.assertRaisesRegex(PlugAuthError, "Smart Home"):
            self.driver(user="viewer").status()

    def test_key_in_place_of_the_password(self):
        d = self.driver()
        d.status()
        key = d.make_key()
        self.assertEqual((key["salt1"], key["rounds1"]), (SALT1, ROUNDS1))
        self.assertNotIn("geheim", json.dumps(key))
        self.assertTrue(self.driver(password="", key=key).status().on)
        with self.assertRaisesRegex(PlugAuthError, "enter the password again"):
            self.driver(password="", key=dict(key, salt1="ffff")).status()
        self.assertIsNone(login_key("1234567z", "geheim"))


class FritzManagerTest(FritzboxMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.mkdtemp()
        # the simulated Fritzbox listens on a port of its own, which a plug host never names
        patcher = mock.patch.object(plugs.manager.models, "valid_host", lambda host: bool(host))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.mgr = plugs.PlugManager(self.tmp, http=HttpClient(timeout=2))

    def tearDown(self):
        self.mgr.shutdown()
        shutil.rmtree(self.tmp)
        super().tearDown()

    def test_add_two_plugs_with_one_login(self):
        base = {"host": self.host, "driver": "fritz-dect", "user": "smarthome"}
        with self.assertRaisesRegex(plugs.PlugError, "Enter the password"):
            self.mgr.units(base)
        units = self.mgr.units(dict(base, password="geheim"))
        self.assertEqual([u["taken"] for u in units], [None, None])
        desk = self.mgr.add(dict(base, password="geheim", unit="08761 0000434", name="Desk"))
        self.assertEqual((desk["model"], desk["has_password"]), ("FRITZ!Box 7590", True))
        stored = self.mgr.get(desk["id"])
        self.assertEqual((stored["password"], stored["key"]["salt1"]), ("", SALT1))  # only the key is kept
        self.assertEqual(self.mgr.units(base)[0]["taken"], "Desk")  # empty password: the login of Desk
        with self.assertRaisesRegex(plugs.PlugError, "already set up"):
            self.mgr.add(dict(base, unit="087610000434", name="Again"))
        FakeFritzbox.devices[1]["present"] = 1
        for session in fritz._sessions.values():
            session.devices = None
        garden = self.mgr.add(dict(base, unit="08761 0000999", name="Garden"))
        self.assertEqual(self.mgr.get(garden["id"])["key"], stored["key"])
        self.assertEqual(self.mgr.live(desk["id"], max_age=0)["status"]["power_w"], 23.45)

    def test_power_cycle_switches_on_again(self):
        d = self.driver()
        d.cycle(0.2)
        self.assertEqual(FakeFritzbox.devices[0]["state"], 0)
        deadline = time.monotonic() + 5
        while FakeFritzbox.devices[0]["state"] != 1 and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(FakeFritzbox.devices[0]["state"], 1)


if __name__ == "__main__":
    unittest.main()
