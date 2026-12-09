# WOL-Server - wolserver/agentkeys.py
# Agent keys: an agent proves itself with an SSH key and gets a short-lived API token under its own name.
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

"""The GUI registers public SSH keys under a name. An agent asks for a nonce, signs MESSAGE (nonce, its own name,
the validity) with `ssh-keygen -Y sign -n wol-server` and gets a token named "<key name>:<agent name>": it may do
what an API token may do and expires after ttl seconds. The name is part of the signature, so it cannot be changed
on the way; it is chosen by the agent, so it tells processes apart but proves nothing beyond the key. A new token
for the same key and name replaces the old one; a key has at most MAX_PER_KEY valid tokens.

Keys and token hashes live in agent_keys.json (mode 0600); the plain token is only in the answer."""

import hashlib
import hmac
import json
import os
import re
import threading
import time

from . import sshsig
from .auth import _b64

NAMESPACE = "wol-server"
MESSAGE = "wol-server-token\n%s\n%s\n%d\n"  # nonce, agent name, ttl
PREFIX = "wola_"
TTL_DEFAULT, TTL_MIN, TTL_MAX = 12 * 3600, 300, 24 * 3600
NONCE_SECONDS = 60
MAX_NONCES = 32
MAX_KEYS = 20
MAX_PER_KEY = 20
TOUCH_SECONDS = 60  # write "last used" at most once a minute (spares the SD card)
_KEY_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$")
_AGENT_NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,39}$")


class AgentKeyError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class AgentKeys:
    def __init__(self, data_dir, clock=time.time, signer=sshsig.signer):
        self.path = os.path.join(data_dir, "agent_keys.json")
        self.clock = clock
        self.signer = signer  # (keys {id: key}, message, signature, namespace) -> id or None
        self._lock = threading.Lock()
        self._nonces = {}  # nonce -> expiry
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            data = {}
        self._keys = data.get("keys", [])
        self._tokens = data.get("tokens", [])

    def _save(self):
        tmp = self.path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"keys": self._keys, "tokens": self._tokens}, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)

    def _prune(self):
        """Drops expired tokens; True if any was dropped (the caller saves)."""
        now = self.clock()
        before = len(self._tokens)
        self._tokens = [t for t in self._tokens if t["expires"] > now]
        return len(self._tokens) != before

    # -- keys (GUI) --

    def list(self):
        with self._lock:
            if self._prune():
                self._save()
            pub = ("id", "name", "issued", "expires", "last_used", "client")
            return [dict(k, tokens=[{f: t.get(f) for f in pub} for t in self._tokens if t["key_id"] == k["id"]])
                    for k in self._keys]

    def add(self, name, public_key):
        name = str(name or "").strip()
        if not _KEY_NAME.match(name):
            raise AgentKeyError(400, "Key name: letters, digits, '.', '_' and '-', at most 40 characters")
        try:
            key, comment, fingerprint = sshsig.parse_key(public_key)
        except ValueError as e:
            raise AgentKeyError(400, str(e)) from None
        with self._lock:
            if len(self._keys) >= MAX_KEYS:
                raise AgentKeyError(400, "At most %d agent keys" % MAX_KEYS)
            if any(k["name"].casefold() == name.casefold() for k in self._keys):
                raise AgentKeyError(409, "A key named \"%s\" exists already" % name)
            if any(k["fingerprint"] == fingerprint for k in self._keys):
                raise AgentKeyError(409, "This key is registered already")
            entry = {"id": _b64(os.urandom(6)), "name": name, "key": key, "comment": comment,
                     "fingerprint": fingerprint, "created": int(self.clock())}
            self._keys.append(entry)
            self._save()
            return entry

    def remove(self, key_id):
        with self._lock:
            keys = [k for k in self._keys if k["id"] != key_id]
            if len(keys) == len(self._keys):
                return False
            self._keys = keys
            self._tokens = [t for t in self._tokens if t["key_id"] != key_id]
            self._save()
            return True

    def revoke(self, token_id):
        with self._lock:
            tokens = [t for t in self._tokens if t["id"] != token_id]
            if len(tokens) == len(self._tokens):
                return False
            self._tokens = tokens
            self._save()
            return True

    # -- tokens (agents) --

    def nonce(self):
        now = self.clock()
        with self._lock:
            self._nonces = {n: e for n, e in self._nonces.items() if e > now}
            if len(self._nonces) >= MAX_NONCES:
                raise AgentKeyError(429, "Too many open token requests - try again in a minute")
            nonce = _b64(os.urandom(24))
            self._nonces[nonce] = now + NONCE_SECONDS
            return nonce, NONCE_SECONDS

    def issue(self, body, client):
        """{nonce, name, ttl, signature} -> {token, name, expires}; AgentKeyError if anything does not fit."""
        name = str(body.get("name") or "")
        if not _AGENT_NAME.match(name):
            raise AgentKeyError(400, "Agent name: a-z, 0-9, '.', '_' and '-', at most 40 characters")
        try:
            ttl = int(body.get("ttl") or TTL_DEFAULT)
        except (TypeError, ValueError):
            raise AgentKeyError(400, "ttl: number of seconds expected") from None
        if not TTL_MIN <= ttl <= TTL_MAX:
            raise AgentKeyError(400, "ttl must be between %d and %d seconds" % (TTL_MIN, TTL_MAX))
        nonce = str(body.get("nonce") or "")
        with self._lock:
            expiry = self._nonces.pop(nonce, None)  # used once, also when the signature fails
            keys = {k["id"]: k["key"] for k in self._keys}
        if expiry is None or expiry <= self.clock():
            raise AgentKeyError(401, "Unknown or expired nonce - ask for a new one")
        message = (MESSAGE % (nonce, name, ttl)).encode()
        try:
            key_id = self.signer(keys, message, body.get("signature"), NAMESPACE)
        except sshsig.SignatureError as e:
            raise AgentKeyError(503, "Signature not checked: %s" % e) from None
        if key_id is None:
            raise AgentKeyError(401, "Signature does not match a registered agent key")
        return self._create(key_id, name, ttl, client)

    def _create(self, key_id, name, ttl, client):
        now = int(self.clock())
        token = PREFIX + _b64(os.urandom(32))
        with self._lock:
            key = next((k for k in self._keys if k["id"] == key_id), None)
            if key is None:
                raise AgentKeyError(401, "The key was removed meanwhile")
            self._prune()
            self._tokens = [t for t in self._tokens if not (t["key_id"] == key_id and t["name"] == name)]
            if sum(t["key_id"] == key_id for t in self._tokens) >= MAX_PER_KEY:
                raise AgentKeyError(429, "At most %d valid tokens per key - revoke some or wait" % MAX_PER_KEY)
            self._tokens.append({"id": _b64(os.urandom(6)), "key_id": key_id, "name": name,
                                 "hash": hashlib.sha256(token.encode()).hexdigest(), "issued": now,
                                 "expires": now + ttl, "last_used": None, "client": client})
            self._save()
            return {"token": token, "name": "%s:%s" % (key["name"], name), "expires": now + ttl}

    def verify(self, token):
        """API token entry {id, name} for a valid agent token, or None."""
        if not token or not token.startswith(PREFIX):
            return None
        digest = hashlib.sha256(token.encode()).hexdigest()
        now = int(self.clock())
        with self._lock:
            entry = next((t for t in self._tokens if hmac.compare_digest(t["hash"], digest)), None)
            if entry is None or entry["expires"] <= now:
                return None
            key = next((k for k in self._keys if k["id"] == entry["key_id"]), None)
            if key is None:
                return None
            if not entry["last_used"] or now - entry["last_used"] >= TOUCH_SECONDS:
                entry["last_used"] = now
                self._save()
            return {"id": entry["id"], "name": "%s:%s" % (key["name"], entry["name"])}
