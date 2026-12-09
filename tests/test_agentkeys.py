# WOL-Server - tests/test_agentkeys.py
# Tests for agent keys: a short-lived API token for a signature with a registered SSH key.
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

import http.client
import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest

from wolserver import agentkeys, sshsig
from wolserver.config import DEFAULTS
from wolserver.server import App, Server

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HAS_SSH_KEYGEN = shutil.which("ssh-keygen") is not None


def make_key(directory, name):
    path = os.path.join(directory, name)
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", name, "-f", path], check=True, timeout=20)
    with open(path + ".pub", encoding="ascii") as f:
        return path, f.read().strip()


def sign(key_path, message, directory):
    path = os.path.join(directory, "message")
    with open(path, "wb") as f:
        f.write(message)
    subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", key_path, "-n", "wol-server", path], check=True,
                   timeout=20, capture_output=True)
    with open(path + ".sig", encoding="ascii") as f:
        sig = f.read()
    os.remove(path + ".sig")
    return sig


@unittest.skipUnless(HAS_SSH_KEYGEN, "ssh-keygen is not installed")
class AgentKeysTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.now = 1_800_000_000.0
        self.keys = agentkeys.AgentKeys(self.tmp, clock=lambda: self.now)
        self.key_path, pub = make_key(self.tmp, "agent")
        self.other_path, self.other_pub = make_key(self.tmp, "other")
        self.entry = self.keys.add("workstation", pub)

    def request(self, name="build-agent", ttl=3600, key=None, signed_name=None):
        nonce, _ = self.keys.nonce()
        message = (agentkeys.MESSAGE % (nonce, signed_name or name, ttl)).encode()
        sig = sign(key or self.key_path, message, self.tmp)
        return {"nonce": nonce, "name": name, "ttl": ttl, "signature": sig}

    def test_token_for_a_signature(self):
        res = self.keys.issue(self.request(), "192.168.7.20")
        self.assertEqual(res["name"], "workstation:build-agent")
        self.assertEqual(self.keys.verify(res["token"])["name"], "workstation:build-agent")
        self.now += 3600
        self.assertIsNone(self.keys.verify(res["token"]))  # expired

    def test_refused(self):
        cases = {
            "another key": self.request(key=self.other_path),
            "name changed on the way": self.request(signed_name="other-agent"),
        }
        reused = self.request()
        self.keys.issue(dict(reused), "192.168.7.20")
        cases["nonce used twice"] = reused
        late = self.request()
        self.now += agentkeys.NONCE_SECONDS + 1
        cases["nonce expired"] = late
        for what, body in cases.items():
            with self.assertRaises(agentkeys.AgentKeyError, msg=what) as cm:
                self.keys.issue(body, "192.168.7.20")
            self.assertEqual(cm.exception.status, 401, what)
        for bad in ({"name": "Build Agent"}, {"ttl": 60}, {"ttl": 90000}):
            with self.assertRaises(agentkeys.AgentKeyError) as cm:
                self.keys.issue(dict(self.request(), **bad), "192.168.7.20")
            self.assertEqual(cm.exception.status, 400)

    def test_same_name_replaces_and_limit_per_key(self):
        first = self.keys.issue(self.request(), "192.168.7.20")
        second = self.keys.issue(self.request(), "192.168.7.20")
        self.assertIsNone(self.keys.verify(first["token"]))
        self.assertIsNotNone(self.keys.verify(second["token"]))
        for i in range(agentkeys.MAX_PER_KEY - 1):
            self.keys._create(self.entry["id"], "job-%d" % i, 3600, "test")
        with self.assertRaises(agentkeys.AgentKeyError) as cm:
            self.keys._create(self.entry["id"], "one-more", 3600, "test")
        self.assertEqual(cm.exception.status, 429)

    def test_removing_the_key_ends_its_tokens(self):
        res = self.keys.issue(self.request(), "192.168.7.20")
        listed = self.keys.list()[0]
        self.assertEqual([t["name"] for t in listed["tokens"]], ["build-agent"])
        self.assertNotIn("hash", listed["tokens"][0])
        self.assertTrue(self.keys.revoke(listed["tokens"][0]["id"]))
        self.assertIsNone(self.keys.verify(res["token"]))
        res = self.keys.issue(self.request(), "192.168.7.20")
        self.assertTrue(self.keys.remove(self.entry["id"]))
        self.assertIsNone(self.keys.verify(res["token"]))

    def test_key_checks(self):
        with self.assertRaises(agentkeys.AgentKeyError):
            self.keys.add("second", self.keys.list()[0]["key"])  # the same key twice
        with self.assertRaises(agentkeys.AgentKeyError):
            self.keys.add("Workstation", self.other_pub)  # the same name
        for bad in ("ssh-ed25519", "ssh-dss AAAAB3NzaC1kc3M=", "ssh-ed25519 AAAAB3NzaC1yc2E=", "ssh-ed25519 ###"):
            with self.assertRaises(ValueError):
                sshsig.parse_key(bad)
        self.assertEqual(sshsig.parse_key(self.other_pub)[1], "other")


@unittest.skipUnless(HAS_SSH_KEYGEN and shutil.which("curl"), "ssh-keygen or curl is not installed")
class ClientTest(unittest.TestCase):
    """deploy/wol-token.sh against a running server: the token it prints works for the API."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.app = App(dict(DEFAULTS, listen="127.0.0.1", port=0, data_dir=self.tmp))
        self.server = Server("127.0.0.1", 0, self.app)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.app.stop)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.key_path, pub = make_key(self.tmp, "agent")
        self.app.agent_keys.add("workstation", pub)

    def client(self, name, key=None):
        env = dict(os.environ, WOL_URL="http://127.0.0.1:%d" % self.server.server_address[1],
                   WOL_KEY=key or self.key_path, WOL_TTL="600")
        return subprocess.run(["sh", os.path.join(ROOT, "deploy", "wol-token.sh"), name], env=env,
                              capture_output=True, text=True, timeout=60)

    def get(self, path, token):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=10)
        conn.request("GET", path, headers={"Authorization": "Bearer " + token})
        resp = conn.getresponse()
        status, body = resp.status, json.loads(resp.read())
        conn.close()
        return status, body

    def test_client_gets_a_working_token(self):
        res = self.client("build-agent")
        self.assertEqual(res.returncode, 0, res.stderr)
        token = res.stdout.strip()
        self.assertEqual(self.get("/api/status", token)[0], 200)
        self.assertEqual(self.get("/api/agent-keys", token)[0], 403)  # not for tokens
        events = self.app.store.list_events()
        self.assertEqual((events[0]["action"], events[0]["device"]), ("token", "workstation:build-agent"))

    def test_client_with_an_unknown_key(self):
        other, _ = make_key(self.tmp, "other")
        res = self.client("build-agent", key=other)
        self.assertEqual(res.returncode, 1)
        self.assertIn("does not match a registered agent key", res.stderr)
        self.assertEqual(res.stdout, "")


if __name__ == "__main__":
    unittest.main()
