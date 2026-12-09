# Proposal: captive portal of the setup hotspot - field test

As of: 2026-11-09 · Status: **open**

## 1. Goal

A phone or laptop that joins the setup hotspot should open the setup page by itself, the way hotel Wi-Fi networks
do: Android shows "Sign in to Wi-Fi network" and opens its login dialog, iOS and macOS their "Log in" sheet,
Windows the browser. Nobody has to know the address 10.42.0.1.

## 2. What is there

- **DNS:** while the hotspot runs (NetworkManager "shared" mode), every name resolves to the Pi:
  `/etc/NetworkManager/dnsmasq-shared.d/60-wol-server-captive.conf` with `address=/#/10.42.0.1`, installed by
  `deploy/hotspot-setup.sh`. The DHCP/DNS of the home network (`wol-dns`) is separate.
- **HTTP:** a request that comes in over the hotspot for a foreign host name gets `302` to `http://10.42.0.1/`
  with `Cache-Control: no-store` (`captive_redirect` in `wolserver/server.py`). Hotspot clients are exempt from
  the redirect to HTTPS.
- **Tested:** the redirect in `tests/test_wifi.py` (`test_captive_redirect`), hotspot and status LED on real
  hardware. **Not tested:** that the login dialog actually appears on the devices.

## 3. Task: field test

The Pi leaves the home network while its hotspot runs. With DHCP/DNS on the Pi the home network has no DNS for
those minutes (leases stay valid). Choose a quiet moment.

1. On the Pi: `nmcli connection up wol-hotspot`.
2. Join "WOL-Setup-…" with each device and note what happens:

   | Device | Expected | Result |
   |---|---|---|
   | Android (current) | notification "Sign in to Wi-Fi network", login dialog with the setup page | |
   | Android with Private DNS "automatic" | as above | |
   | Android with Private DNS set to a provider (strict) | unclear - may report "no internet" instead | |
   | iOS / iPadOS | "Log in" sheet with the setup page | |
   | Windows 11 | browser opens with the setup page | |
   | Linux with NetworkManager (KDE/GNOME) | notification "Log in to network" | |
   | Firefox (any system) | banner "You must log in to this network" | |

3. In the dialog: the page loads and works, including the Wi-Fi list, "Connect" and the hotspot password.
4. End: `nmcli connection down wol-hotspot`. The Wi-Fi service connects the home network again by itself
   within a minute.

## 4. Conventions the test relies on

| System | Check (HTTP) | Expects |
|---|---|---|
| Android, ChromeOS | `connectivitycheck.gstatic.com/generate_204` | empty `204` |
| iOS, macOS | `captive.apple.com/hotspot-detect.html` | page with "Success" |
| Windows | `www.msftconnecttest.com/connecttest.txt`, DNS `dns.msftncsi.com` | fixed text, fixed address |
| Firefox | `detectportal.firefox.com/canonical.html` | fixed text |
| Linux (NetworkManager) | e.g. `nmcheck.gnome.org`, `connectivity-check.ubuntu.com` | fixed text |

Anything else than the expected answer means a portal; a redirect gives the page to open. Since the hotspot
sends every name to the Pi and redirects every foreign name, it covers all of these, and future check addresses
too. Redirects with 302/303/307 are recognised everywhere; `511 Network Authentication Required` (RFC 6585) is
meant for portals but not needed.

## 5. Not planned, and why

- **DHCP option 114 / RA option 37 with the Captive Portal API (RFC 8910, RFC 8908):** announces the portal
  already while connecting. The API must be served over HTTPS with a valid certificate; there is none for
  10.42.0.1, so devices would ignore it.
- **IPv6 in the hotspot:** the hotspot gives IPv4 only (10.42.0.x); clients have link-local IPv6 and no route,
  so every check runs over IPv4. `address=/#/` answers A queries only; for AAAA a client gets no address and
  falls back to IPv4. IPv6 in the hotspot would add a second path to redirect and nothing for setup.
- **Redirecting HTTPS:** impossible without certificate errors; the checks use HTTP for that reason.

## 6. If a device does not show the dialog

- Read the request the device sent: the WOL-Server log shows it with source 10.42.0.x.
- Android with strict Private DNS: check whether the system check resolves at all; if not, document "open
  http://10.42.0.1/ by hand" for that case rather than working around the device's DNS setting.
- A device that wants a `200` page instead of a redirect: answer the known check paths with a small HTML page
  that links to `http://10.42.0.1/`, and keep the redirect for everything else.
