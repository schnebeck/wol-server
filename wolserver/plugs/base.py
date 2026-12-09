# WOL-Server - wolserver/plugs/base.py
# Driver interface for wireless plugs: common data types, errors and the driver registry.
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

"""Driver interface for wireless plugs (hardware abstraction).

Drivers only talk to the hardware and convert its answers into one common form (watts, watt-hours,
degrees Celsius, normalized error codes). They know nothing about devices, safety rules or statistics:
that logic lives in the plug manager and therefore applies to every vendor alike.
"""

import logging
import threading
import time
from dataclasses import asdict, dataclass, field

# What a driver's hardware can do. The manager adapts to it (e.g. no safety check without metering).
CAPABILITIES = ("metering", "energy_counter", "temperature", "switch_count", "device_cycle", "power_on_state",
                "errors", "security")
POWER_ON_STATES = ("restore", "on", "off")
CYCLE_ATTEMPTS = 3  # switching on again after a power cycle the plug cannot run by itself
CYCLE_RETRY_SECONDS = 5
ERRORS = ("overtemp", "overpower", "overvoltage", "undervoltage")
# Ways into the plug besides its local API that the WOL-Server does not need: its own (often open) Wi-Fi
# access point, Bluetooth, Matter and the vendor cloud. secure() switches the chosen ones off.
EXPOSURES = ("access_point", "bluetooth", "matter", "cloud")


log = logging.getLogger("wolserver")


class PlugError(Exception):
    """Generic driver error; the message reaches the GUI."""


class PlugUnreachable(PlugError):
    pass


class PlugAuthError(PlugError):
    pass


class PlugUnsupported(PlugError):
    pass


@dataclass
class PlugInfo:
    """Result of a probe: what the device says about itself."""

    driver: str
    model: str = ""
    name: str = ""  # name or ID the device reports
    mac: str = ""  # aa:bb:cc:dd:ee:ff or ""
    firmware: str = ""
    auth: bool = False  # password protection switched on
    channels: int = 1

    def to_dict(self):
        return asdict(self)


@dataclass
class PlugStatus:
    """Live values; fields the hardware cannot supply are None."""

    on: bool
    power_w: float = None
    voltage_v: float = None
    current_a: float = None
    energy_wh: float = None  # counter of the plug, it only grows (except after a reset)
    temperature_c: float = None
    errors: list = field(default_factory=list)  # subset of ERRORS
    switch_count: int = None
    ts: float = field(default_factory=time.time)

    def to_dict(self):
        return asdict(self)


class PlugDriver:
    """Base class. A plug is addressed by driver + host + channel, behind a hub (account) by driver + host +
    user + unit."""

    name = ""  # registry key, stored with the plug
    label = ""  # shown in the GUI
    capabilities = frozenset()
    account = False  # host is a hub with user accounts; unit names the plug there, see units()

    def __init__(self, host, channel=0, password="", http=None, key=None, user="", unit=""):
        from .http import HttpClient  # noqa: PLC0415 - avoids a cycle for drivers without HTTP

        self.host = host
        self.channel = channel
        self.password = password
        self.key = key  # stored in place of the password, see make_key()
        self.user = user
        self.unit = unit
        self.http = http or HttpClient()

    def make_key(self):
        """The key derived from the password after a successful call, kept in place of the password: it works
        for this plug only (with digest authentication: HA1, as the plug keeps it). None if the driver cannot
        derive one; then the password itself is stored."""
        return None

    @classmethod
    def probe(cls, host, http=None):
        """PlugInfo if the device at host belongs to this driver, else None. Must not change anything."""
        raise NotImplementedError

    def status(self):
        raise NotImplementedError

    def switch(self, on):
        raise NotImplementedError

    def units(self):
        """The plugs of a hub (account drivers): [{"unit", "name", "model", "firmware", "present"}]."""
        raise PlugUnsupported("This plug type has no list of plugs")

    def cycle(self, seconds):
        """Off, then on again after seconds. With the capability device_cycle the plug does this itself; here
        the WOL-Server switches it on again from a thread of its own, so the call returns right away."""
        self.switch(False)
        threading.Thread(target=self._switch_on_later, args=(seconds,), name="plug-cycle", daemon=True).start()

    def _switch_on_later(self, seconds):
        time.sleep(seconds)
        for attempt in range(1, CYCLE_ATTEMPTS + 1):
            try:
                self.switch(True)
                return
            except PlugError as e:
                log.warning("Power cycle of %s: switching on failed (attempt %d of %d): %s", self.host, attempt,
                            CYCLE_ATTEMPTS, e)
            time.sleep(CYCLE_RETRY_SECONDS)
        log.error("Power cycle of %s: the plug stays off", self.host)

    def power_on_state(self):
        """State after a power outage: one of POWER_ON_STATES, or "other"."""
        raise PlugUnsupported("This plug has no setting for the state after a power outage")

    def set_power_on_state(self, state):
        raise PlugUnsupported("This plug has no setting for the state after a power outage")

    def security(self):
        """{"password": bool, "open": [exposure, ...], "restart_required": bool}: is a password set, which
        EXPOSURES are switched on, and is a change waiting for a restart of the plug (then "open" may still
        list what goes off with the restart)."""
        raise PlugUnsupported("This plug cannot report its security settings")

    def secure(self, password=None, disable=()):
        """Switches the given EXPOSURES off, then sets password (if given) and uses it from then on.
        Returns {"restart_required": bool}: some settings only take effect after the plug restarts."""
        raise PlugUnsupported("This plug cannot be secured by the WOL-Server")

    def restart(self):
        """Restarts the plug's firmware. The output follows the power-on state afterwards."""
        raise PlugUnsupported("This plug cannot be restarted by the WOL-Server")


DRIVERS = {}


def register(cls):
    DRIVERS[cls.name] = cls
    return cls


def get_driver(name):
    try:
        return DRIVERS[name]
    except KeyError:
        raise PlugError("Unknown plug type: %s" % name) from None


def probe_all(host, http=None, drivers=None):
    """Ask every driver whether it recognizes the device at host; first match or None."""
    unreachable = None
    for cls in (drivers or DRIVERS.values()):
        try:
            info = cls.probe(host, http)
        except PlugUnreachable as e:
            unreachable = e
            continue
        except PlugError:
            continue
        if info:
            return info
    if unreachable:
        raise unreachable
    return None


def describe_drivers():
    return [{"name": d.name, "label": d.label, "capabilities": sorted(d.capabilities), "account": d.account}
            for d in DRIVERS.values()]
