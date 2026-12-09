#!/bin/sh
# WOL-Server - deploy/wol-token.sh
# Client for agents: a short-lived API token for a signature with a registered SSH key.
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
#
# Install on the machine the agents run on:
#   install -m 755 wol-token.sh ~/.local/bin/wol-token
# Register the public key once in the GUI (System -> Agent keys). Then:
#   TOKEN=$(WOL_URL=https://wol.home.arpa wol-token build-agent)
#   curl -H "Authorization: Bearer $TOKEN" "$WOL_URL/api/status"
#
# Settings (environment):
#   WOL_URL        address of the WOL-Server (required)
#   WOL_KEY        SSH key to sign with (default ~/.ssh/id_ed25519); a .pub file signs through ssh-agent
#   WOL_TTL        validity in seconds, 300 to 86400 (default 43200 = 12 h)
#   WOL_CURL_OPTS  more curl options, e.g. "--resolve wol.home.arpa:443:10.9.9.8" over the VPN
# The token goes to stdout, nothing else; errors go to stderr with exit code 1.

set -u
NAME=${1:-}
URL=${WOL_URL:-}
KEY=${WOL_KEY:-$HOME/.ssh/id_ed25519}
TTL=${WOL_TTL:-43200}

fail() { printf 'wol-token: %s\n' "$*" >&2; exit 1; }

[ -n "$URL" ] || fail "set WOL_URL to the address of the WOL-Server"
printf '%s' "$NAME" | grep -Eq '^[a-z0-9][a-z0-9._-]{0,39}$' \
    || fail "usage: wol-token NAME  (a-z, 0-9, '.', '_', '-', at most 40 characters)"
[ -r "$KEY" ] || fail "SSH key $KEY not readable (WOL_KEY)"
case $TTL in ''|*[!0-9]*) fail "WOL_TTL: number of seconds expected" ;; esac
URL=${URL%/}

TMP=$(mktemp -d) || fail "no temporary directory"
trap 'rm -rf "$TMP"' EXIT

# api PATH JSON: POST, the body of the answer in $TMP/body, the HTTP status on stdout
api() {
    # shellcheck disable=SC2086  # WOL_CURL_OPTS holds several options on purpose
    curl -sS --max-time 20 ${WOL_CURL_OPTS:-} -o "$TMP/body" -w '%{http_code}' -X POST \
         -H 'Content-Type: application/json' -H 'X-Requested-With: wol-server' --data-binary "$2" "$URL$1" \
        || fail "WOL-Server $URL not reachable"
}
field() { sed -n "s/.*\"$1\": *\"\\([^\"]*\\)\".*/\\1/p" "$TMP/body"; }

[ "$(api /api/agent/nonce '{}')" = 200 ] || fail "no nonce: $(cat "$TMP/body")"
NONCE=$(field nonce)
[ -n "$NONCE" ] || fail "no nonce in the answer"

printf 'wol-server-token\n%s\n%s\n%d\n' "$NONCE" "$NAME" "$TTL" > "$TMP/message"
ssh-keygen -q -Y sign -f "$KEY" -n wol-server "$TMP/message" </dev/null 2>"$TMP/err" \
    || fail "signing with $KEY failed: $(cat "$TMP/err")"
SIG=$(awk '{ printf "%s\\n", $0 }' "$TMP/message.sig")

BODY=$(printf '{"nonce": "%s", "name": "%s", "ttl": %d, "signature": "%s"}' "$NONCE" "$NAME" "$TTL" "$SIG")
[ "$(api /api/agent/token "$BODY")" = 200 ] || fail "no token: $(cat "$TMP/body")"
TOKEN=$(field token)
[ -n "$TOKEN" ] || fail "no token in the answer"
printf '%s\n' "$TOKEN"
