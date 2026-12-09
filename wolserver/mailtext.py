# l10n: de
# WOL-Server - wolserver/mailtext.py
# Texts of the notification mails, in the language chosen with the mail settings.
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

"""A mail leaves the GUI, so the server writes it in one language: the one stored with the mail settings."""

import time

TEXTS = {
    "en": {
        "test_subject": "WOL-Server: test mail",
        "test_body": "This mail comes from the WOL-Server {host}. Notifications by mail work.",
        "on_subject": "WOL-Server: {device} has been on for {hours} h",
        "on_body": ("{device} ({address}) has answered without a break since {since}, for {hours} h now.\n"
                    "The limit set for it is {limit} h.\n\n{requests}\n\n"
                    "No further mail until the device has been off and is on again for that long.\n"
                    "Limit: WOL-Server, Devices, Edit, Notify."),
        "requests": "Open requests: {0}",
        "no_requests": "No open requests on the WOL-Server: something else keeps it awake.",
    },
    "de": {
        "test_subject": "WOL-Server: Testmail",
        "test_body": "Diese Mail kommt vom WOL-Server {host}. Benachrichtigungen per Mail funktionieren.",
        "on_subject": "WOL-Server: {device} ist seit {hours} h an",
        "on_body": ("{device} ({address}) antwortet seit {since} ohne Unterbrechung, also seit {hours} h.\n"
                    "Die eingestellte Grenze ist {limit} h.\n\n{requests}\n\n"
                    "Keine weitere Mail, bis das Gerät aus war und wieder so lange an ist.\n"
                    "Grenze: WOL-Server, Geräte, Bearbeiten, Benachrichtigen."),
        "requests": "Offene Anforderungen: {0}",
        "no_requests": "Keine offenen Anforderungen beim WOL-Server: Etwas anderes hält es wach.",
    },
}


def _texts(lang):
    return TEXTS.get(lang) or TEXTS["en"]


def test_mail(lang, host):
    t = _texts(lang)
    return t["test_subject"], t["test_body"].format(host=host)


def on_too_long(lang, device, since, hours, limit, clients):
    """(subject, body) for a device that has been on for hours (>= limit) since the Unix time since."""
    t = _texts(lang)
    requests = t["requests"].format(", ".join(clients)) if clients else t["no_requests"]
    address = device.get("host") or device.get("mac", "")
    subject = t["on_subject"].format(device=device["name"], hours=hours)
    body = t["on_body"].format(device=device["name"], address=address, hours=hours, limit=limit, requests=requests,
                               since=time.strftime("%Y-%m-%d %H:%M", time.localtime(since)))
    return subject, body
