# Changelog

What changed in which version. The version is also shown in the GUI (*System → Info*) and by
`wol-server --version`.

## Unreleased

- **FRITZ!DECT plugs:** plugs with power metering behind a FRITZ!Box (FRITZ!DECT 200/210, FRITZ!Smart Energy) are
  switched and measured like a Shelly - power, voltage, energy counter, temperature - over the AHA-HTTP interface.
  The dialog detects the FRITZ!Box, loads its plugs for a user with the right *Smart Home* and adds the chosen one;
  further plugs of the same box use the stored login. The server keeps the first PBKDF2 hash of the login instead
  of the password. One session and one device list per box serve all of its plugs; a refused login waits 5 minutes.
  A power cycle is switched back on by the WOL-Server, since the plug cannot do it by itself.
- **Setup commands with the key:** under *System → SSH key* the commands for the target device contain the key
  itself and have a copy button.
- **Agents get their token by themselves:** an SSH key registered under *System → Agent keys* is enough. The
  client `deploy/wol-token.sh` (`wol-token NAME`) signs a nonce, its name and the validity with `ssh-keygen -Y sign`,
  also through ssh-agent, and prints a token named `<key>:<name>` that may do what an API token may do and expires
  after 12 hours (5 minutes to 24 hours). The WOL-Server checks with `ssh-keygen -Y verify`. The same name replaces
  its old token, at most 20 per key; the GUI lists them and revokes single tokens or a whole key.
- **Mail when a device stays on too long:** a limit per device (*Notify → Mail when on for longer than*, in hours)
  and the WOL-Server pings the device once a minute. Once it has answered for that long without a break - three
  missed checks in a row end the time - the card shows it, the log notes it and a mail goes out, once per time on.
  The mail names the open requests; without any, something on the device itself keeps it awake. The time is
  counted on the monotonic clock and survives a restart of the service of up to 15 minutes. Mail settings under
  *System → Mail for notifications* (SMTP with STARTTLS, SSL/TLS or unencrypted), password only in `mail.json`
  (0600), a test mail, two more attempts 5 minutes apart for a mail that does not go out.
- **Wake after the power cycle of a hanging device:** 30 s after the hang watch cycled the power, it wakes the
  device, unless it answers by then. A device whose firmware does not switch on when its power comes back stayed off
  until the next wake from somewhere else - in the case seen, five minutes, until the hold sent its next magic packet.
- **Web interfaces in the network lists:** under *Network → Reservations* and *Leases* the name of a host that
  answers on port 80 or 443 is a link to it, opened in a new tab - a Shelly plug, the printer, the router. The Pi
  checks only when a list opens: all connects at once with one deadline of 1 s, the result kept for 10 minutes
  (`POST /api/net/web`, private IPv4 addresses only). Port 80 comes first; a device that wants HTTPS redirects
  by itself.
- **Wi-Fi back after a router restart:** a router that restarted (here after a firmware update) broke off the key
  exchange; NetworkManager took that for a wrong password and gave the network up for good. Five minutes later the
  setup hotspot started, and its search every 5 minutes asked NetworkManager for "any connection" of the device -
  which picked the hotspot again each time. The Pi stayed in the hotspot for twelve hours, and with DHCP/DNS on the
  Pi the whole home network was without addresses. Now the Pi activates its saved networks itself by their UUID:
  every minute while it is offline, and every 5 minutes from the hotspot. A device connected to the hotspot or
  actions on the setup page postpone the search, never by more than 30 minutes; a page that only stays open and
  polls no longer counts as use. *System → Wi-Fi* counts down to the next search.
- **dnsmasq after a restart of the Wi-Fi service:** the first report of the Wi-Fi part now sets dnsmasq to match.
  A restart of wol-wifi while the hotspot had paused dnsmasq left DHCP and DNS off after the Wi-Fi was back.
- **A second wake while the device starts:** each wake started from scratch. With the wake method "Power" or "Power
  on, then WOL", a second request that came while the device was still starting at standby power cycled the plug -
  and cut off the start the first request had begun. Now the WOL-Server remembers a wake until the device answers,
  for at most 5 minutes. A wake in that time sends the magic packet again and leaves the plug alone ("Already being
  woken"). The request itself counts as always and waits for the device.
- **Restart when it hangs:** a new option at the link of a device and its plug (*Edit device → Plug*). If the device
  does not answer ping while its plug measures more than the running threshold, without a break for the time set
  (default 900 s, from 60 s), the plug cycles the power, at most twice in a row; an answer starts over. Until now a device
  that hung in the firmware or while booting after a wake stayed on and deaf to every further magic packet until
  someone switched it off by hand. The device card counts down to the power cycle and names a given-up restart;
  each power cycle goes into the log with the source "hang watch".
- **Plug passwords:** `plugs.json` no longer keeps the password of a Shelly. After the first successful login the
  server stores only the digest key derived from it (HA1, which the plug keeps itself). The key works for that one
  plug only, so the file does not give away a password that may be in use elsewhere. Plugs saved with their password
  are switched over at the next reading. A plug that has been reset or replaced asks for the password again.
- **Consumption charts:** the power curves get a time grid. Faint bands alternate every hour (every 5 minutes
  in the last hour), and every time on the axis has a gridline and a tick. The month chart shades the weekends,
  and its last day label no longer crowds the one before it.
- **Plug card:** "On" meant only the relay. For a plug with a device behind it the card now also names the
  device's state, as on the device card ("On · Standby", in gray while the device sleeps). Below about 1 W a Shelly
  reads 0 W although current flows; the card shows "< 1 W" then instead of a 0 that looks like no power.
- **Wake from the plug card:** a plug with a device behind it offers *Wake* instead of *On*, active while the device
  is not online - asleep behind a plug that is on, or without power. It wakes the device as its own card does.
- **Waking through a switched-off plug:** with the wake method "Wake-on-LAN" (the default) a wake sent only the magic
  packet, which reaches nothing without power. If the plug is off, the WOL-Server now switches it on first and sends
  the packet once the network card has power, as "Power on, then WOL" always did.
- **Clear words for the plug:** its state reads "Power on" / "Power off" instead of "On" / "Off" (next to
  "Plugged in" it was not clear what was on), on the plug card, its buttons and the power badge of the device card.
  The plug card's restart button is "Power cycle", as in the device's power menu.
- **"Consumer" instead of "Plugged in":** the field names what hangs on the plug - a device, a coffee machine, the
  WOL-Server - so it is called that, on the plug card, in the consumption tables and in the plug dialog.
- **"Rechner" in the German GUI:** what the WOL-Server wakes and puts to sleep is called "Rechner" now (tab, dialog,
  schedules, requests, API tokens, messages); "Gerät" stays for anything in the network (DHCP, reservations,
  unknown devices) and for what hangs on a plug. README.de follows. The English GUI and the API keep "devices".
- **Keep awake while requested:** a request binds the WOL-Server, not the device, whose own power management may
  still put it to sleep. With the new switch (sleep method SSH) the WOL-Server holds an inhibitor on the device
  over SSH while it is requested and lets go before every sleep; a forced command needs a `hold` case first.
  See docs/proposal-device-hold.md.
- **Contradictions:** the WOL-Server checks the state it shows - a requested device that is asleep, one that
  answers although its plug is off, one that answers at standby power - and says so on the device card and in its
  log (journal, RAM), once when it appears and once when it is gone. With the hold on, a requested device that
  fell asleep is woken again, up to three times.
- **deploy/wol-sleep.sh:** a ready forced command for the WOL-Server's key on a target: sleep (suspend or poweroff),
  refuse on inhibitors, a busy service or an unlocked session, and `hold`. It replaces the README's short example,
  which checked `pgrep -f 'rsync --server'` - text on command lines, which also matches a shell that mentions it.
- **Sleep for a device that is off already:** it answers neither ping nor the TCP probes, so the WOL-Server sends no
  sleep command and logs "Already off or asleep - nothing to do" as done. Before, it tried SSH anyway and logged an
  error ("No route to host"), and after a request it even retried the sleep of a device that was off.
- **Device card wording:** one look for every state of the hold - "In use: "laptop-backup" · running on "backup"",
  "… · waiting for "backup"", "… · keeping "backup" awake failed", "… · "backup" is being woken", "… · "backup" fell
  asleep" (German "Aktive Nutzung: „laptop-backup“ · läuft auf Rechner „backup“" and so on). Being woken and fallen
  asleep are two states now: the second means the WOL-Server gave up waking it.

## 1.2.1 – 2026-10-29

- **Requests:** the answer to `POST /api/devices/<device>/requests` says in `woken` whether this
  request woke the device. A client can then ask for sleep only for a device it woke itself, and a
  device that someone switched on stays on. [snapshot-backup](https://github.com/schnebeck/snapshot-backup)
  19.0 and later do that by default.
- **Docs:** the README names snapshot-backup as a ready client for requests.
- **Version:** the version shown in the GUI, the log and `--version` was still 1.0.0 in 1.1.0 and
  1.2.0; it follows the release now. This changelog is new.

## 1.2.0 – 2026-10-29

- **Requests:** several clients share one device, for example backup clients and a backup server.
  - A client requests the device (`POST …/requests`), which wakes it, keeps the request alive with
    heartbeats (`PUT`) and ends it (`DELETE`, with `?then=sleep` to ask for sleep).
  - The device sleeps after the last open request and a grace period of 2 minutes; a request
    without heartbeats expires after its `ttl`.
  - `POST …/sleep?when=idle` asks for sleep without holding a request; `DELETE …/sleep` takes it
    back.
  - Only the API is needed (`curl`), in the LAN and over the VPN, with API tokens. A token can only
    renew and end its own requests.
- While requests are open, sleep schedules wait for the last one, *Sleep* and a plain
  `POST …/sleep` ask first (`force` overrides), and the device's plug is not switched off by a
  schedule.
- The device card shows who uses a device ("In use: …"); the details list every request and can
  end it.
- Requests survive a restart of the WOL-Server (`requests.json`).
- `then=sleep` for a device without a sleep method ends the request instead of refusing and leaving
  it open.
- The API docs were checked against the code: the example script keeps the request ID on 502 and
  504, the answers of every call are described.

## 1.1.0 – 2026-10-29

- **Wireless plugs** (Shelly Gen2+): switch and measure, with safety checks before power is cut.
- **Consumption** per hour (live, 5-second steps), day, month and year, with costs and standby
  share; CSV export.
- **Plugs linked to devices:** wake by power, cut after sleep, status from power (standby, no power,
  starting, not responding).
- **Alerts:** overtemperature, welded relay, relay wear, unreachable plug.
- The WOL-Server's own plug and plugs of network equipment are never switched off.
- **Securing plugs** from the GUI: access point, Bluetooth, Matter, cloud off, password set; settings
  that wait for a restart are shown and the plug can be restarted.
- Schedules for plugs.
- **Network:** rejected DHCP requests are shown again (dnsmasq's journal format with the doubled
  tag), suggested addresses are checked on the network before they are offered.
- **Devices:** *Wake* only for a device that is not online, *Sleep* only for one that is not off.

## 1.0.0 – 2026-10-27

The first release.

- **Wake-on-LAN** and **sleep** (SSH command) for the devices in the network, with schedules and a
  status per device; a web GUI in English with a German translation.
- **Raspberry Pi Zero W:** a ready SD card image with setup on first start, a setup hotspot for the
  Wi-Fi, Wi-Fi-only operation, a status LED, `lowmem.sh` and `lowpower.sh`.
- **OpenVPN client**, set up in the GUI (upload a `.ovpn`, on/off, remove).
- **DHCP and DNS** with dnsmasq ("Network" tab): reservations, records, leases, unknown devices,
  import, export, history and tests.
- **HTTPS** with a Let's Encrypt certificate obtained by a web server.
- **Script API:** API tokens, devices by ID or name, `?wait=` until the device answers or is gone.
- **Access:** `allowed_networks: "auto"` follows the WOL-Server's own interfaces.
- GPL-3.0-or-later with SPDX headers (REUSE).
