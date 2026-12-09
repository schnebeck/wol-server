# WOL-Server - wolserver/mailer.py
# Mail for notifications: SMTP settings, a test mail and an outbox that tries again.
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

"""The settings live in mail.json (mode 0600) in the data directory; the password never leaves it - the GUI only
learns whether one is set. notify() puts a mail into the outbox and returns at once; a thread sends it, with up to
ATTEMPTS tries RETRY_SECONDS apart, and logs the result in the event log. Every SMTP call has a timeout."""

import email.message
import email.utils
import json
import logging
import os
import re
import smtplib
import ssl
import threading
import time

log = logging.getLogger("wolserver")

SECURITY = ("starttls", "ssl", "none")
DEFAULT_PORTS = {"starttls": 587, "ssl": 465, "none": 25}
TIMEOUT = 20  # s per SMTP connection
ATTEMPTS = 3
RETRY_SECONDS = 300
MAX_QUEUE = 20
LANGS = ("en", "de")
_ADDRESS = re.compile(r"^[^@\s<>,;]+@[^@\s<>,;]+\.[^@\s<>,;]+$")
_HOST = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")
SOURCE = "mail"


class MailError(Exception):
    pass


def _text(data, key, limit):
    value = data.get(key) or ""
    if not isinstance(value, str) or len(value) > limit:
        raise MailError("%s is invalid or too long" % key)
    return value.strip()


def validate(data, old):
    """Settings from the GUI. An empty password keeps the saved one."""
    if not isinstance(data, dict):
        raise MailError("JSON object expected")
    host = _text(data, "host", 253)
    if not _HOST.match(host):
        raise MailError("SMTP server: enter a host name or an IP address")
    security = data.get("security") or "starttls"
    if security not in SECURITY:
        raise MailError("Unknown connection security")
    try:
        port = int(data.get("port") or DEFAULT_PORTS[security])
    except (TypeError, ValueError):
        raise MailError("Port: number expected") from None
    if not 1 <= port <= 65535:
        raise MailError("Port must be between 1 and 65535")
    recipient, sender = _text(data, "recipient", 254), _text(data, "sender", 254)
    if not _ADDRESS.match(recipient):
        raise MailError("Recipient: enter one mail address")
    if sender and not _ADDRESS.match(sender):
        raise MailError("Sender: enter one mail address")
    password = data.get("password")
    if password is not None and (not isinstance(password, str) or len(password) > 256):
        raise MailError("Password is invalid or too long")
    lang = data.get("lang") if data.get("lang") in LANGS else (old or {}).get("lang", "en")
    return {"host": host, "port": port, "security": security, "user": _text(data, "user", 254),
            "password": password or (old or {}).get("password", ""), "sender": sender, "recipient": recipient,
            "lang": lang}


class Mailer:
    def __init__(self, data_dir, on_event=None, smtp=smtplib.SMTP, smtp_ssl=smtplib.SMTP_SSL, clock=time.monotonic):
        self.path = os.path.join(data_dir, "mail.json")
        self.on_event = on_event or (lambda **event: None)
        self.smtp, self.smtp_ssl, self.clock = smtp, smtp_ssl, clock
        self._lock = threading.Lock()
        self._queue = []  # [{subject, body, tries, due}]
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread = None
        self.settings = self._load()

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) and data.get("host") else None
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as e:
            log.error("Mail settings %s unreadable: %s", self.path, e)
            return None

    def _save(self):
        if self.settings is None:
            try:
                os.remove(self.path)
            except FileNotFoundError:
                pass
            return
        tmp = self.path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(self.settings, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    # -- settings --

    def public(self):
        s = self.settings
        if not s:
            return {"configured": False, "default_ports": DEFAULT_PORTS}
        out = {k: v for k, v in s.items() if k != "password"}
        return dict(out, configured=True, has_password=bool(s.get("password")), default_ports=DEFAULT_PORTS)

    def configure(self, data):
        with self._lock:
            self.settings = validate(data, self.settings)
            self._save()

    def remove(self):
        with self._lock:
            self.settings = None
            self._queue.clear()
            self._save()

    @property
    def lang(self):
        return (self.settings or {}).get("lang", "en")

    # -- sending --

    def send(self, subject, body):
        """Sends one mail now; raises MailError with the reason."""
        s = self.settings
        if not s:
            raise MailError("No mail server configured")
        msg = email.message.EmailMessage()
        msg["From"] = s["sender"] or s["recipient"]
        msg["To"] = s["recipient"]
        msg["Subject"] = subject
        msg["Date"] = email.utils.formatdate(localtime=True)
        msg["Message-ID"] = email.utils.make_msgid(domain="wol-server")
        msg.set_content(body)
        context = ssl.create_default_context()
        try:
            if s["security"] == "ssl":
                conn = self.smtp_ssl(s["host"], s["port"], timeout=TIMEOUT, context=context)
            else:
                conn = self.smtp(s["host"], s["port"], timeout=TIMEOUT)
            with conn:
                if s["security"] == "starttls":
                    conn.starttls(context=context)
                if s["user"]:
                    conn.login(s["user"], s["password"])
                conn.send_message(msg)
        except smtplib.SMTPResponseException as e:
            error = e.smtp_error.decode(errors="replace") if isinstance(e.smtp_error, bytes) else e.smtp_error
            raise MailError("%d %s" % (e.smtp_code, error)) from None
        except (OSError, smtplib.SMTPException, ssl.SSLError) as e:
            raise MailError(str(e) or type(e).__name__) from None

    def notify(self, subject, body):
        """Queues a mail; False without mail settings (nothing to send)."""
        if not self.settings:
            return False
        with self._lock:
            if len(self._queue) >= MAX_QUEUE:
                log.warning("Mail outbox full - dropping: %s", subject)
                return False
            self._queue.append({"subject": subject, "body": body, "tries": 0, "due": self.clock()})
        self._wake.set()
        return True

    def flush(self):
        """Sends what is due; called by the thread (and by tests)."""
        now = self.clock()
        with self._lock:
            due = [m for m in self._queue if m["due"] <= now]
        for m in due:
            recipient = (self.settings or {}).get("recipient", "")
            try:
                self.send(m["subject"], m["body"])
                ok, message = True, "Mail sent to %s: %s" % (recipient, m["subject"])
                done = True
            except MailError as e:
                m["tries"] += 1
                done = m["tries"] >= ATTEMPTS
                m["due"] = now + RETRY_SECONDS
                ok = False
                message = "Mail not sent (%s), attempt %d of %d: %s" % (e, m["tries"], ATTEMPTS, m["subject"])
            (log.info if ok else log.warning)(message)
            if ok or done:
                self.on_event(device=recipient, action="mail", source=SOURCE, ok=ok, message=message)
            if done:
                with self._lock:
                    if m in self._queue:
                        self._queue.remove(m)

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="mailer", daemon=True)
            self._thread.start()

    def _loop(self):
        while not self._stop.is_set():
            self._wake.wait(60)
            self._wake.clear()
            try:
                self.flush()
            except Exception:  # noqa: BLE001 - must never die
                log.exception("Mail: error in the outbox")

    def stop(self):
        self._stop.set()
        self._wake.set()
