# WOL-Server - tests/test_ontime.py
# Tests for the notification when a device is on for longer than its limit.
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

import os
import shutil
import tempfile
import unittest

from wolserver import models, ontime

HOUR = 3600


class OnTimeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.path = os.path.join(self.tmp, "ontime.json")
        self.mono, self.wall = 1000.0, 1_800_000_000.0
        self.answers = True
        self.device = {"id": "d1", "name": "desktop", "host": "192.168.7.31", "on_alert_hours": 12}
        self.mails, self.events = [], []
        self.watch = self.make()

    def make(self):
        return ontime.OnTimeWatch(self.path, devices=lambda: [self.device], online=lambda d: self.answers,
                                  notify=lambda *a: self.mails.append(a) or True,
                                  on_event=lambda **e: self.events.append(e),
                                  clock=lambda: self.mono, wall=lambda: self.wall)

    def advance(self, seconds):
        self.mono += seconds
        self.wall += seconds

    def run_for(self, seconds, step=ontime.TICK):
        for _ in range(int(seconds // step)):
            self.advance(step)
            self.watch.tick()

    def test_one_mail_once_the_limit_is_reached(self):
        self.watch.tick()
        self.run_for(12 * HOUR - 2 * ontime.TICK)
        self.assertEqual(self.mails, [])
        self.run_for(2 * ontime.TICK)
        self.assertEqual(len(self.mails), 1)
        device, since, hours, limit = self.mails[0]
        self.assertEqual((device["name"], hours, limit), ("desktop", 12, 12))
        self.assertIn("mail on its way", self.events[0]["message"])
        self.assertTrue(self.watch.state("d1")["exceeded"])
        self.run_for(13 * HOUR, step=600)
        self.assertEqual(len(self.mails), 1)  # once per time on

    def test_a_lost_ping_does_not_reset_the_time(self):
        self.watch.tick()
        self.run_for(11 * HOUR)
        self.answers = False
        self.run_for((ontime.OFF_AFTER - 1) * ontime.TICK)
        self.answers = True
        self.run_for(HOUR)
        self.assertEqual(len(self.mails), 1)

    def test_off_starts_anew(self):
        self.watch.tick()
        self.run_for(12 * HOUR)
        self.answers = False
        self.run_for(ontime.OFF_AFTER * ontime.TICK)
        self.assertIsNone(self.watch.state("d1"))
        self.answers = True
        self.run_for(11 * HOUR)
        self.assertEqual(len(self.mails), 1)
        self.run_for(HOUR + ontime.TICK)
        self.assertEqual(len(self.mails), 2)

    def test_unknown_ping_changes_nothing(self):
        self.watch.tick()
        self.answers = None
        self.run_for(12 * HOUR, step=600)
        self.assertEqual(self.mails, [])
        self.assertEqual(self.watch.state("d1")["seconds"], 12 * HOUR)

    def test_survives_a_restart_of_the_service(self):
        self.watch.tick()
        self.run_for(10 * HOUR)
        self.watch._save()
        self.advance(ontime.RESUME_SECONDS - 60)  # the service was down for this long
        self.watch = self.make()
        self.assertGreaterEqual(self.watch.state("d1")["seconds"], 10 * HOUR + ontime.RESUME_SECONDS - 60)
        self.watch._save()
        self.advance(ontime.RESUME_SECONDS + 1)  # too long: the device may have slept in between
        self.watch = self.make()
        self.assertIsNone(self.watch.state("d1"))

    def test_without_mail_settings_the_event_says_so(self):
        self.watch.notify = lambda *a: False
        self.watch.tick()
        self.run_for(12 * HOUR + ontime.TICK, step=600)
        self.assertIn("no mail", self.events[0]["message"])

    def test_limit_off_or_without_host_stops_watching(self):
        self.watch.tick()
        self.device = dict(self.device, on_alert_hours=0)
        self.watch.tick()
        self.assertIsNone(self.watch.state("d1"))

    def test_model_needs_a_host(self):
        base = {"name": "desktop", "mac": "aa:bb:cc:dd:ee:ff", "on_alert_hours": 12}
        with self.assertRaises(models.ValidationError):
            models.validate_device(base)
        self.assertEqual(models.validate_device(dict(base, host="desktop.home.arpa"))["on_alert_hours"], 12)
        self.assertEqual(models.validate_device(dict(base, on_alert_hours=""))["on_alert_hours"], 0)


if __name__ == "__main__":
    unittest.main()
