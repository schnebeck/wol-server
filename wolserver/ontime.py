# WOL-Server - wolserver/ontime.py
# Notify when a device has been on for longer than its limit, without a break.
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

"""A device that should sleep but stays on costs power without anyone noticing: a forgotten stay-awake switch, a
job that hangs. For a device with a limit (on_alert_hours) and a host, the watch pings every TICK seconds. The time
starts with the first answer and ends after OFF_AFTER checks in a row without one, so a lost ping does not reset it.
Once the time reaches the limit, the event log and a mail say so - once per time on.

The time counts on the monotonic clock: the Pi has no real-time clock, and its wall clock may jump after boot. It is
saved every SAVE_EVERY seconds and on every change; after a restart of the service a saved time counts again if it
is at most RESUME_SECONDS old, the gap included."""

import json
import logging
import os
import threading
import time

log = logging.getLogger("wolserver")

TICK = 60
OFF_AFTER = 3
SAVE_EVERY = 600
RESUME_SECONDS = 900
SOURCE = "on-time watch"


class OnTimeWatch:
    def __init__(self, path, devices, online, notify, on_event=None, clock=time.monotonic, wall=time.time):
        self.path = path
        self.devices = devices  # () -> [device, ...]
        self.online = online  # device -> True/False/None (ping)
        self.notify = notify  # (device, since (Unix time), hours, limit) -> True if a mail is on its way
        self.on_event = on_event or (lambda **event: None)
        self.clock, self.wall = clock, wall
        self._lock = threading.Lock()
        self._on = {}  # device id -> {start (monotonic), misses, alerted}
        self._saved_at = None
        self._stop = threading.Event()
        self._thread = None
        self._load()

    # -- state --

    def state(self, device_id):
        """None, or {seconds, since (Unix time), limit_hours, exceeded} while the device is on and watched."""
        with self._lock:
            e = self._on.get(device_id)
            if not e:
                return None
            seconds = self.clock() - e["start"]
            return {"seconds": round(seconds), "since": round(self.wall() - seconds), "limit_hours": e["limit"],
                    "exceeded": e["alerted"]}

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            gap = self.wall() - float(data["saved"])
            if not 0 <= gap <= RESUME_SECONDS:
                return
            now = self.clock()
            for device_id, e in data["devices"].items():
                self._on[device_id] = {"start": now - float(e["on_seconds"]) - gap, "misses": 0,
                                       "alerted": bool(e["alerted"]), "limit": int(e["limit"])}
        except FileNotFoundError:
            return
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            log.warning("On-time watch: saved state %s unreadable (%s) - starting anew", self.path, e)

    def _save(self):
        now = self.clock()
        with self._lock:
            data = {"saved": self.wall(), "devices": {
                device_id: {"on_seconds": now - e["start"], "alerted": e["alerted"], "limit": e["limit"]}
                for device_id, e in self._on.items()}}
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(tmp, self.path)
            self._saved_at = now
        except OSError as e:
            log.warning("On-time watch: cannot save %s: %s", self.path, e)

    # -- time --

    def tick(self):
        changed = False
        seen = set()
        for device in self.devices():
            limit = int(device.get("on_alert_hours") or 0)
            if limit <= 0 or not device.get("host"):
                continue
            seen.add(device["id"])
            try:
                changed |= self._check(device, limit)
            except Exception:  # noqa: BLE001 - one device must not stop the others
                log.exception("On-time watch %s: error in the check", device["name"])
        with self._lock:
            for device_id in [d for d in self._on if d not in seen]:
                del self._on[device_id]  # limit off, host removed or device deleted
                changed = True
        if changed or self._saved_at is None or self.clock() - self._saved_at >= SAVE_EVERY:
            self._save()

    def _check(self, device, limit):
        answers = self.online(device)
        if answers is None:
            return False  # no verdict from the ping: change nothing
        now = self.clock()
        with self._lock:
            e = self._on.get(device["id"])
            if not answers:
                if not e:
                    return False
                e["misses"] += 1
                if e["misses"] < OFF_AFTER:
                    return False
                del self._on[device["id"]]
                hours = (now - e["start"]) / 3600
                if e["alerted"]:
                    log.info("On-time watch %s: off again after %.1f h", device["name"], hours)
                return True
            if not e:
                self._on[device["id"]] = {"start": now, "misses": 0, "alerted": False, "limit": limit}
                return True
            e["misses"] = 0
            changed = e["limit"] != limit
            if changed:
                e.update(limit=limit, alerted=False)  # a new limit: it reports against that one
            seconds = now - e["start"]
            if e["alerted"] or seconds < limit * 3600:
                return changed
            e["alerted"] = True
        self._alert(device, seconds, limit)
        return True

    def _alert(self, device, seconds, limit):
        hours = int(seconds // 3600)
        since = self.wall() - seconds
        try:
            mailed = self.notify(device, since, hours, limit)
        except Exception:  # noqa: BLE001 - the event is logged anyway
            log.exception("On-time watch %s: notification failed", device["name"])
            mailed = False
        message = "On for %d h without a break (limit %d h)" % (hours, limit)
        message += " - mail on its way" if mailed else " - no mail: no mail server set up"
        log.warning("On-time watch %s: %s", device["name"], message)
        self.on_event(device_id=device["id"], device=device["name"], action="alert", source=SOURCE, ok=False,
                      message=message)

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="on-time-watch", daemon=True)
            self._thread.start()

    def _loop(self):
        while not self._stop.wait(TICK):
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - must never die
                log.exception("On-time watch: error in the timer")

    def stop(self):
        self._stop.set()
