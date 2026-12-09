# WOL-Server - tests/test_mailer.py
# Tests for the mail settings, the test mail and the outbox.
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
import smtplib
import stat
import tempfile
import unittest
from types import SimpleNamespace

from wolserver import mailer, mailtext
from wolserver.config import DEFAULTS
from wolserver.server import ApiError, App

SETTINGS = {"host": "mail.example.org", "security": "starttls", "user": "wol@example.org", "password": "secret",
            "recipient": "admin@example.org", "lang": "de"}


class FakeSmtp:
    sent = []
    fail = None

    def __init__(self, host, port, timeout=None, context=None):
        self.calls = [("connect", host, port, timeout)]
        if FakeSmtp.fail:
            raise FakeSmtp.fail

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self, context=None):
        self.calls.append(("starttls",))

    def login(self, user, password):
        self.calls.append(("login", user, password))

    def send_message(self, msg):
        FakeSmtp.sent.append((self.calls, msg))


class MailerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        FakeSmtp.sent, FakeSmtp.fail = [], None
        self.now = 0.0
        self.events = []
        self.m = mailer.Mailer(self.tmp, on_event=lambda **e: self.events.append(e), smtp=FakeSmtp,
                               smtp_ssl=FakeSmtp, clock=lambda: self.now)

    def test_settings_keep_the_password_private(self):
        self.m.configure(SETTINGS)
        path = os.path.join(self.tmp, "mail.json")
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        pub = self.m.public()
        self.assertNotIn("password", pub)
        self.assertTrue(pub["has_password"])
        self.assertEqual(pub["port"], 587)  # default of STARTTLS
        self.m.configure(dict(SETTINGS, password=""))  # empty: keep the saved one
        with open(path, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["password"], "secret")
        self.m.remove()
        self.assertFalse(os.path.exists(path))
        self.assertFalse(self.m.public()["configured"])

    def test_invalid_settings(self):
        for bad in ({"recipient": "a@b"}, {"recipient": "a@example.org, b@example.org"}, {"host": "-x"},
                    {"security": "tls13"}, {"port": 70000}, {"sender": "nobody"}):
            with self.assertRaises(mailer.MailError, msg=bad):
                mailer.validate(dict(SETTINGS, **bad), None)

    def test_send_with_starttls_and_login(self):
        self.m.configure(SETTINGS)
        self.m.send("Subject", "Body")
        calls, msg = FakeSmtp.sent[0]
        self.assertEqual(calls, [("connect", "mail.example.org", 587, mailer.TIMEOUT), ("starttls",),
                                 ("login", "wol@example.org", "secret")])
        self.assertEqual((msg["To"], msg["From"], msg["Subject"]), ("admin@example.org",) * 2 + ("Subject",))

    def test_outbox_tries_again_then_gives_up(self):
        self.m.configure(SETTINGS)
        FakeSmtp.fail = smtplib.SMTPAuthenticationError(535, b"bad credentials")
        self.assertTrue(self.m.notify("S", "B"))
        for attempt in range(mailer.ATTEMPTS):
            self.m.flush()
            self.m.flush()  # not due yet: no second try at once
            self.now += mailer.RETRY_SECONDS
        self.assertEqual(len(self.events), 1)  # only the last failure goes into the event log
        self.assertFalse(self.events[0]["ok"])
        self.assertIn("attempt 3 of 3", self.events[0]["message"])
        self.assertEqual(self.m._queue, [])

    def test_outbox_sends(self):
        self.assertFalse(self.m.notify("S", "B"))  # no settings: nothing queued
        self.m.configure(SETTINGS)
        self.m.notify("S", "B")
        self.m.flush()
        self.assertEqual(len(FakeSmtp.sent), 1)
        self.assertTrue(self.events[0]["ok"])

    def test_texts_follow_the_language(self):
        subject, body = mailtext.on_too_long("de", {"name": "desktop", "host": "192.168.7.31"}, 0, 13, 12, [])
        self.assertEqual(subject, "WOL-Server: desktop ist seit 13 h an")
        self.assertIn("Keine offenen Anforderungen", body)
        subject, body = mailtext.on_too_long("en", {"name": "desktop", "host": "192.168.7.31"}, 0, 13, 12, ["job"])
        self.assertIn("Open requests: job", body)


class ApiTest(unittest.TestCase):
    def test_mail_api(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        app = App(dict(DEFAULTS, listen="127.0.0.1", port=0, data_dir=tmp))
        self.addCleanup(app.stop)
        FakeSmtp.sent, FakeSmtp.fail = [], None
        app.mailer.smtp = FakeSmtp
        req = SimpleNamespace(body=SETTINGS, client="test")
        status, res = app.api_mail_save(req)
        self.assertEqual(status, 200)
        self.assertNotIn("password", res)
        status, res = app.api_mail_test(SimpleNamespace(body={}, client="test"))
        self.assertEqual(res["message"], "Test mail sent to admin@example.org")
        self.assertEqual(FakeSmtp.sent[0][1]["Subject"], "WOL-Server: Testmail")
        FakeSmtp.fail = OSError("Connection refused")
        with self.assertRaises(ApiError) as cm:
            app.api_mail_test(SimpleNamespace(body={}, client="test"))
        self.assertEqual(cm.exception.status, 502)


if __name__ == "__main__":
    unittest.main()
