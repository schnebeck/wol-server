# WOL-Server - wolserver/plugs/fritz.py
# Driver for AVM FRITZ!DECT plugs, switched and measured through a FRITZ!Box.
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

"""FRITZ!DECT plugs (FRITZ!DECT 200/210, FRITZ!Smart Energy 200/210/250) behind a FRITZ!Box.

The Fritzbox switches and measures them through its AHA-HTTP interface (/webservices/homeautoswitch.lua) after
a login with /login_sid.lua?version=2 (AVM technical notes "AHA-HTTP-Interface" and "Session ID", 2021). A plug
is addressed by the Fritzbox (host), a Fritzbox user with the Smart Home right and the AIN of the plug (unit).
All plugs of one Fritzbox and account share one session and one device list.
"""

import hashlib
import json
import threading
import time
import xml.etree.ElementTree as ET
from urllib.parse import urlencode

from .base import PlugAuthError, PlugDriver, PlugError, PlugInfo, PlugStatus, PlugUnreachable, register
from .http import HttpClient

NO_SID = "0000000000000000"
SWITCH, METER = 1 << 9, 1 << 7  # bits of functionbitmask: switchable outlet, energy meter
TIMEOUT = 10  # the Fritzbox answers a switch command only after the DECT round trip
LIST_SECONDS = 5  # one device list serves every plug of a poll round
REFUSED_SECONDS = 300  # a refused login is not repeated with the same credentials: the box blocks longer each time
MAX_SESSIONS = 32
_BOXINFO_NS = "{http://jason.avm.de/updatecheck/}"


def _xml(text):
    try:
        return ET.fromstring(text)
    except ET.ParseError:
        raise PlugError("Unexpected answer from the Fritzbox (no XML)") from None


def _number(node, path, scale):
    try:
        return round(float(node.findtext(path)) * scale, 3)
    except (AttributeError, TypeError, ValueError):
        return None  # element missing or empty: the plug has not measured yet


def _ain(text):
    return "".join(str(text or "").split())


def _pbkdf2(secret, salt, rounds):
    return hashlib.pbkdf2_hmac("sha256", secret, bytes.fromhex(salt), int(rounds))


def login_response(challenge, password):
    """Answer to a login challenge. password is the password or the key from login_key()."""
    try:
        if challenge.startswith("2$"):
            _, rounds1, salt1, rounds2, salt2 = challenge.split("$")
            if isinstance(password, dict):
                if (password.get("salt1"), password.get("rounds1")) != (salt1, int(rounds1)):
                    raise PlugAuthError("The stored key does not fit the Fritzbox - enter the password again")
                hash1 = bytes.fromhex(password["hash1"])
            else:
                hash1 = _pbkdf2(password.encode("utf-8"), salt1, rounds1)
            return "%s$%s" % (salt2, _pbkdf2(hash1, salt2, rounds2).hex())
    except ValueError:
        raise PlugError("The Fritzbox sent an unknown login challenge") from None
    if isinstance(password, dict):
        raise PlugAuthError("The Fritzbox asks for its older login - enter the password again")
    # MD5 login of older FRITZ!OS: UTF-16LE, characters beyond Latin-1 count as "."
    text = "%s-%s" % (challenge, "".join(c if ord(c) < 256 else "." for c in password))
    return "%s-%s" % (challenge, hashlib.md5(text.encode("utf-16-le")).hexdigest())


def login_key(challenge, password):
    """The key that stands in for the password: the first PBKDF2 hash, the same for every login while the
    Fritzbox keeps its salt. It logs in to this Fritzbox only and does not give the password away. None for
    the older MD5 login."""
    if not challenge or not challenge.startswith("2$"):
        return None
    _, rounds1, salt1, _, _ = challenge.split("$")
    return {"salt1": salt1, "rounds1": int(rounds1), "hash1": _pbkdf2(password.encode("utf-8"), salt1, rounds1).hex()}


class _Session:
    def __init__(self):
        self.lock = threading.Lock()
        self.sid = None
        self.challenge = None
        self.devices = None
        self.listed = 0.0
        self.refused = None


_sessions = {}  # (host, user, credential) -> _Session
_sessions_lock = threading.Lock()


def _session(host, user, secret):
    credential = hashlib.sha256(json.dumps(secret, sort_keys=True).encode("utf-8")).hexdigest()
    with _sessions_lock:
        key = (host, user, credential)
        if key not in _sessions and len(_sessions) >= MAX_SESSIONS:
            del _sessions[next(iter(_sessions))]
        return _sessions.setdefault(key, _Session())


@register
class FritzDect(PlugDriver):
    name = "fritz-dect"
    label = "FRITZ!DECT (FRITZ!Box)"
    capabilities = frozenset({"metering", "energy_counter", "temperature"})
    account = True

    @classmethod
    def probe(cls, host, http=None):
        http = http or HttpClient()
        status, text = http.fetch("GET", "http://%s/login_sid.lua?version=2" % host)
        try:
            if status != 200 or ET.fromstring(text).tag != "SessionInfo":
                return None
        except ET.ParseError:
            return None
        model, firmware = "FRITZ!Box", ""
        try:
            info = ET.fromstring(http.fetch("GET", "http://%s/jason_boxinfo.xml" % host)[1])
            model = info.findtext(_BOXINFO_NS + "Name") or model
            firmware = info.findtext(_BOXINFO_NS + "Version") or ""
        except (PlugError, ET.ParseError):
            pass  # the model is a nicety; the login page identifies the Fritzbox
        return PlugInfo(driver=cls.name, model=model, firmware=firmware, auth=True)

    def make_key(self):
        session = self._session()
        return login_key(session.challenge, self.password) if self.password else None

    def _session(self):
        return _session(self.host, self.user, self.password or self.key)

    def _url(self, path):
        return "http://%s%s" % (self.host, path)

    def _login(self, session):
        if session.refused and time.monotonic() - session.refused < REFUSED_SECONDS:
            raise PlugAuthError("The Fritzbox refused user %s a moment ago - check user and password" % self.user)
        info = _xml(self.http.fetch("GET", self._url("/login_sid.lua?version=2"), timeout=TIMEOUT)[1])
        if int(info.findtext("BlockTime") or 0):
            raise PlugAuthError("The Fritzbox blocks logins for %s s" % info.findtext("BlockTime"))
        challenge = info.findtext("Challenge") or ""
        form = {"username": self.user, "response": login_response(challenge, self.password or self.key)}
        answer = _xml(self.http.fetch("POST", self._url("/login_sid.lua?version=2"), form, TIMEOUT)[1])
        sid = answer.findtext("SID")
        if not sid or sid == NO_SID:
            session.refused = time.monotonic()
            raise PlugAuthError("Wrong user or password for the Fritzbox")
        rights = list(answer.find("Rights") if answer.find("Rights") is not None else [])
        access = {n.text: a.text for n, a in zip(rights[::2], rights[1::2])}  # <Name>...</Name><Access>...</Access>
        if access.get("HomeAuto") != "2":
            raise PlugAuthError("The Fritzbox user %s lacks the right \"Smart Home\"" % self.user)
        session.sid, session.challenge = sid, challenge

    def _call(self, session, command, **params):
        """One AHA command; the caller holds session.lock. A session the Fritzbox dropped is renewed once."""
        for _ in range(2):
            if not session.sid:
                self._login(session)
            query = urlencode(dict(params, switchcmd=command, sid=session.sid))
            status, text = self.http.fetch("GET", self._url("/webservices/homeautoswitch.lua?" + query),
                                           timeout=TIMEOUT)
            if status == 403:
                session.sid = None
                continue
            if status != 200:
                raise PlugError("The Fritzbox answered with error %d" % status)
            return text.strip()
        raise PlugAuthError("The Fritzbox does not accept the session")

    def _devices(self):
        session = self._session()
        with session.lock:
            if session.devices is None or time.monotonic() - session.listed > LIST_SECONDS:
                root = _xml(self._call(session, "getdevicelistinfos"))
                session.devices = {_ain(d.get("identifier")): d for d in root.iter("device")}
                session.listed = time.monotonic()
            return session.devices

    def units(self):
        return [{"unit": d.get("identifier", ""), "name": d.findtext("name") or "", "model": d.get("productname", ""),
                 "firmware": d.get("fwversion", ""), "present": d.findtext("present") == "1"}
                for d in self._devices().values() if int(d.get("functionbitmask") or 0) & (SWITCH | METER)
                == SWITCH | METER]

    def status(self):
        device = self._devices().get(_ain(self.unit))
        if device is None:
            raise PlugError("The Fritzbox does not know the plug %s" % self.unit)
        if device.findtext("present") != "1":
            raise PlugUnreachable("Plug %s is not connected to the Fritzbox" % (device.findtext("name") or self.unit))
        state = device.findtext("switch/state")
        if state not in ("0", "1"):
            raise PlugError("The plug reports no switch state")
        meter = device.find("powermeter")
        return PlugStatus(on=state == "1", power_w=_number(meter, "power", 0.001),
                          voltage_v=_number(meter, "voltage", 0.001), energy_wh=_number(meter, "energy", 1),
                          temperature_c=_number(device, "temperature/celsius", 0.1))

    def switch(self, on):
        session = self._session()
        with session.lock:
            session.devices = None
            answer = self._call(session, "setswitchon" if on else "setswitchoff", ain=_ain(self.unit))
        if answer != ("1" if on else "0"):
            raise PlugError("The Fritzbox could not switch the plug (%s)" % (answer[:40] or "no answer"))
