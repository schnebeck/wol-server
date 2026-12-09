# WOL-Server - wolserver/sshsig.py
# SSH public keys and SSH signatures (ssh-keygen -Y): parse a key, check a signature.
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

"""The client signs with `ssh-keygen -Y sign -n <namespace>`, which also works with a key held by ssh-agent. The
server checks with ssh-keygen as well: find-principals names the registered key that made the signature, verify
checks the signature over the message for exactly that key and namespace. Both run with a timeout, one at a time
(the Zero has one core), in a temporary directory that is removed afterwards."""

import base64
import hashlib
import os
import struct
import subprocess
import tempfile
import threading

KEY_TYPES = ("ssh-ed25519", "ecdsa-sha2-nistp256", "ecdsa-sha2-nistp384", "ecdsa-sha2-nistp521", "ssh-rsa",
             "sk-ssh-ed25519@openssh.com", "sk-ecdsa-sha2-nistp256@openssh.com")
TIMEOUT = 10  # s per ssh-keygen call
MAX_SIGNATURE = 4096  # bytes of the armored signature
_run_lock = threading.Lock()


class SignatureError(Exception):
    pass


def parse_key(text):
    """'type base64 [comment]' -> (key 'type base64', comment, fingerprint 'SHA256:...'); ValueError if invalid."""
    parts = str(text or "").strip().split(None, 2)
    if len(parts) < 2 or parts[0] not in KEY_TYPES:
        raise ValueError("Public key: expected one line like \"ssh-ed25519 AAAA... comment\"")
    try:
        blob = base64.b64decode(parts[1], validate=True)
        (length,) = struct.unpack(">I", blob[:4])
        inner = blob[4:4 + length].decode("ascii")
    except (ValueError, struct.error, UnicodeDecodeError):
        raise ValueError("Public key: the key data is damaged") from None
    if inner != parts[0]:
        raise ValueError("Public key: type and key data do not match")
    digest = base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("=")
    comment = parts[2].strip()[:100] if len(parts) > 2 else ""
    return "%s %s" % (parts[0], parts[1]), comment, "SHA256:" + digest


def _run(args, stdin=b"", ssh_keygen="ssh-keygen"):
    try:
        return subprocess.run([ssh_keygen] + args, input=stdin, capture_output=True, timeout=TIMEOUT, check=False)
    except FileNotFoundError:
        raise SignatureError("ssh-keygen is not available") from None
    except subprocess.TimeoutExpired:
        raise SignatureError("ssh-keygen did not answer in time") from None


def signer(keys, message, signature, namespace, ssh_keygen="ssh-keygen"):
    """keys: {principal: 'type base64'}. Returns the principal whose key signed message in namespace, or None."""
    if not keys or not isinstance(signature, str) or not 0 < len(signature) <= MAX_SIGNATURE:
        return None
    if not signature.isascii() or "-----BEGIN SSH SIGNATURE-----" not in signature:
        return None
    with _run_lock, tempfile.TemporaryDirectory(prefix="wol-sshsig-") as tmp:
        allowed = os.path.join(tmp, "allowed_signers")
        sig = os.path.join(tmp, "message.sig")
        with open(allowed, "w", encoding="ascii") as f:
            for principal, key in keys.items():
                f.write('%s namespaces="%s" %s\n' % (principal, namespace, key))
        with open(sig, "w", encoding="ascii") as f:
            f.write(signature.strip() + "\n")
        found = _run(["-Y", "find-principals", "-s", sig, "-f", allowed], ssh_keygen=ssh_keygen)
        principals = found.stdout.decode(errors="replace").split() if found.returncode == 0 else []
        for principal in principals:
            if principal not in keys:
                continue
            check = _run(["-Y", "verify", "-f", allowed, "-I", principal, "-n", namespace, "-s", sig],
                         stdin=message, ssh_keygen=ssh_keygen)
            if check.returncode == 0:
                return principal
    return None
