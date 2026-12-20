# TAK Santa Tracker (CoT Broadcaster)

![Santa Tracker in ATAK](https://github.com/user-attachments/assets/badae6ef-8af0-4ffd-b0a5-5e8a2e9406f2)

Track Santa's flight and deliveries in TAK using Cursor-on-Target (CoT). The tracker reads the public Google Santa Tracker API and sends live updates over UDP multicast, TCP, or TLS (including mutual TLS). Optionally, save completed deliveries and their present counts in a TAK Server Data Sync mission.

## Contents

- [Installation](#installation)
- [Quick start](#quick-start)
- [What the tracker sends](#what-the-tracker-sends)
- [Custom icons and client compatibility](#custom-icons-and-client-compatibility)
- [Mission delivery history](#mission-delivery-history)
- [Certificates and TLS](#certificates-and-tls)
- [Command-line reference](#command-line-reference)
- [Testing and time offset](#testing-and-time-offset)
- [Upgrading and troubleshooting](#upgrading-and-troubleshooting)

## Installation

Python 3.10 or newer is recommended. The tracker requires `requests` (2.31 or newer) and, when using PKCS#12 client certificates or CA bundles, `cryptography`.

```bash
git clone https://github.com/SLAB-8002/tak_santa_tracker.git
cd tak_santa_tracker
python3 -m venv .venv
source .venv/bin/activate
python -m pip install "requests>=2.31" cryptography
```

On Windows PowerShell, activate the virtual environment with `.\.venv\Scripts\Activate.ps1`.

Internet access to the Santa Tracker API is required, even when using a time offset for testing. The route and present counts come from that API; availability and data are dependent on the upstream service.

## Quick start

### Interactive setup

Run without a mode to configure the output, interval, icons, playback offset, certificates, and optional mission through prompts:

```bash
python santa_tracker.py
```

Passwords entered through the interactive certificate prompts are not echoed.

### UDP multicast (local TAK clients)

```bash
python santa_tracker.py --mode udp-mcast --mcast 239.2.3.1 --port 6969 --interval 10
```

Use `--iface` and/or `--bind` to select a local IPv4 interface or bind address if necessary.

### TCP (unencrypted CoT stream)

```bash
python santa_tracker.py --mode tcp --host tak.example.com --port 8087 --interval 10
```

Replace the example host and port with the configured TAK Server CoT input. TCP alone does not encrypt or authenticate the live stream.

### TLS (encrypted CoT stream with a client certificate)

```bash
python santa_tracker.py --mode tls --host tak.example.com --port 8089 \
  --cafile certs/ca.pem \
  --p12file certs/tracker.p12 --p12pass 'CLIENT_PASSWORD' \
  --interval 10
```

The CA can be a PEM or PKCS#12 trust bundle; if the server certificate is trusted by the default trust store, omit the CA options. See [Certificates and TLS](#certificates-and-tls) for the PEM client identity and PKCS#12 CA examples.

### TAK Server with mission delivery history

For a mix of ATAK, WinTAK and CloudTAK clients, try the installed iconset:

```bash
python santa_tracker.py --mode tcp --host tak.example.com --port 8087 \
  --mission "Santa Tracker 2026" --mission-group Santa \
  --mission-url https://tak.example.com:8443 \
  --cafile certs/ca.pem \
  --p12file certs/tracker.p12 --p12pass 'CLIENT_PASSWORD' \
  --icon-mode iconset --interval 10
```

This sends only live CoT to the TCP input and writes completed deliveries through the separate HTTPS Missions API. The iconset ZIP is made available as a mission attachment for subscribers to import. You can also use UDP multicast or TLS for the live stream with the same mission options.

For live-only tracking, omit all mission arguments. With no mission, no historical delivery markers are transmitted.

## What the tracker sends

### Live CoT stream

| Object | CoT type | UID |
| --- | --- | --- |
| Santa's current position | `a-n-A-C` | `SANTA` |
| Next destination or current delivery stop | `a-u-G` | `SANTA-NEXT` |
| Range & Bearing (R&B) to the next destination | `u-rb-a` | `SANTA-RB` |

The tracker reuses these three live UIDs rather than leaving a trail of live markers.

- **Before takeoff:** Santa is at the starting location with a countdown; no next-destination pin or R&B line.
- **In flight:** Santa's directional sleigh sprite faces the next stop; a red destination pin and R&B line show the route to it.
- **Arriving and delivering:** The same live Santa UID changes to the chimney-delivery sprite. The destination pin turns yellow and remains at the current stop. The zero-length R&B line is removed.
- **Departing:** The directional sleigh returns, the destination pin moves to the next stop and turns red, and R&B resumes. Only then is the completed delivery published to the mission, if enabled.
- **After the flight:** Santa remains at the final location; the next-destination pin and R&B are removed.

Live Santa remarks show the next destination or flight status, not the historical present counts. On Ctrl+C the tracker attempts to force-delete the live next-destination pin and R&B; the live Santa marker expires normally. Mission history is left intact.

All emitted CoT `time`, `start` and `stale` attributes use whole UTC seconds (e.g. `2026-12-24T10:00:00Z`). Internal route calculations retain millisecond precision.

### Completed delivery markers (mission only)

Completed stops use neutral ground CoT type `a-n-G` and deterministic, mission-scoped `SANTA-VISIT-...` UIDs. Each marker has the city/region and location from the route, with remarks including:

- **Status:** Delivery Complete
- Presents delivered at that stop (difference between consecutive cumulative counts)
- Total presents delivered
- Arrival and departure in UTC

Arrival and departure times come from the route schedule, including the ground dwell time. Takeoff/launch and landing endpoints do not produce delivery markers. A stop is completed at its scheduled departure, not arrival.

## Custom icons and client compatibility

The original embedded artwork includes four 64×64 transparent directional sleigh PNGs, a 48×48 Santa-and-chimney PNG, and a 32×32 present PNG. The originals remain unchanged in the script. Both custom icon modes use centered 32×32 render copies to accommodate clients that anchor user icons at the center of a 32×32 canvas. The original present already fits that canvas and remains unchanged.

| `--icon-mode` | Live Santa | Completed deliveries | Setup |
| --- | --- | --- | --- |
| `base64` (default) | PNG embedded in CoT | Embedded present | None |
| `iconset` | Reference to installed sleigh/chimney icon | Reference to installed present | Import iconset ZIP |
| `standard` | Native CoT symbol | Stock green marker | None |

All modes preserve the destination pins, R&B, timing, UIDs, and mission behavior. The same CoT is sent to every client; the tracker cannot automatically choose a mode for each client.

During development, embedded Base64 icons rendered in ATAK and TAKX, but not as custom images in WinTAK or CloudTAK. Installed iconsets worked in ATAK, WinTAK and CloudTAK; TAKX did not display the custom iconset in those tests. Client version, installation state and rendering precedence may affect the result. Verify with your own clients. Use `standard` if custom artwork is not important or cannot be rendered reliably.

The old experimental hybrid (two `usericon` entries in one CoT event) has been removed; CloudTAK rejected those events. Select one of the three supported modes.

Santa belongs to the Red team by default via `<__group role="Santa Claus" name="Red"/>`. This gives clients that cannot use the custom art a team symbol to display, if supported. No explicit color tint is applied to Santa, but some clients may still prioritize the team symbol or tint the artwork. Use `--no-santa-team` to omit that detail. Destination and delivered-present markers are not assigned to Santa's team.

### Install the iconset

1. Download [santa-tracker-icons.zip](iconsets/santa-tracker-icons.zip) from this repository or from the mission Files section.
2. Import the ZIP **without extracting or repacking it**, using the client's iconset workflow (e.g. ATAK Import Manager, WinTAK Iconset Manager, CloudTAK Iconsets).
3. Run the tracker with `--icon-mode iconset`.

If you installed an earlier iconset containing the larger sprites, remove it and re-import the updated ZIP before testing. The iconset UUID and paths are unchanged, so a cached installation may still show the old offset.

The ZIP includes `iconset.xml` at its root and six PNGs in the `Santa/` group, with stable UUID `fda050be-1a73-5029-85f3-6369641e3765`.

To export the same iconset from the standalone script:

```bash
python santa_tracker.py --export-iconset santa-tracker-icons.zip
```

Export mode does not start broadcasting or contact TAK Server.

## Mission delivery history

### Creation and access

- `--mission NAME` enables history and identifies the destination mission. At initialization, including before takeoff, the tracker checks the mission and creates it if missing. An existing mission is reused; a permission or authentication failure does not trigger creation.
- `--mission-group GROUP` specifies a group to use when creating a mission (default: `Santa`; repeat the option for multiple groups). Existing mission groups are not modified. The tracker's certificate must have the required group membership and mission creation/write permissions.
- New missions are created with read-only subscriber access. The creator uses the owner subscription token; the tracker attempts to recover its subscription using the same client certificate and `SANTA` UID on restart.
- `--mission-url` is the TAK HTTPS API origin, normally port 8443. It defaults to `https://HOST:8443` for TCP/TLS and must be supplied for UDP multicast. Do not include the `/Marti/api` suffix. Use a hostname matching the server's HTTPS certificate.
- A client certificate (`--p12file` or `--certfile` / `--keyfile`) is required for mission access, even with an unencrypted TCP or multicast live stream.

Use **one tracker instance per mission** and a fresh mission for each year's flight or independent test. Subscribe to the mission in the TAK client's Data Sync interface to view the delivery history.

### Backfill and persistence

On startup the tracker reads the mission's GUID and existing CoT items, then backfills missing completed stops based on the same effective clock used by the live position. Stable UIDs are scoped to the actual mission GUID, flight and stop so the same route can be used in separate test missions without cross-mission UID collisions.

Completed markers go directly to the mission, not to the general live CoT sender. The tracker reads back the CoTs to confirm both membership and delivery completion. An accepted upload alone is not proof of delivery; the console reports confirmed and pending items and retries unconfirmed writes after 30 seconds. Mission errors are logged without broadcasting the history on the live stream as a fallback.

Existing completed markers are retained, even if playback is moved backwards or the selected icon mode/type changes. A legacy in-progress marker, if already in the selected mission, is completed using its existing UID when Santa departs. No mission or historical markers are automatically deleted.

### Iconset attachment

With mission history enabled, the tracker also publishes the intact iconset ZIP as one downloadable mission file, including before takeoff. This is available in all icon modes; use `--no-mission-iconset` to skip the attachment. The bundled ZIP is preferred for a stable hash across hosts; the standalone script can generate it from its embedded artwork.

The file is wrapped in an outer mission package. Clients download and import the inner ZIP; publishing it to the mission **does not install it automatically**. The tracker checks the mission resource SHA-256 hash before uploading and confirms it on readback. If the upload fails, the tracker retries independently of delivery marker synchronization. Existing mission files are not deleted.

### TAK Server endpoints

For maintainers and debugging, the tracker uses the [TAK Server Missions API](https://docs.tak.gov/api/takserver), including:

- `PUT /Marti/api/missions/{name}` to create a missing mission.
- `GET /Marti/api/missions/{name}` for metadata and the mission GUID.
- `GET /Marti/api/missions/{name}/cot` for CoT readback.
- `PUT /Marti/api/missions/{name}/contents/missionpackage?creatorUid=SANTA` for completed marker packages and the iconset attachment.

## Certificates and TLS

The optional CA trust bundle validates the **server** certificate. The client identity authenticates the **tracker** to the server. They are independent and may have different passwords.

### CA (server trust)

| CA format | Options |
| --- | --- |
| PEM trust bundle | `--cafile certs/ca.pem` |
| PKCS#12 (.p12/.pfx) | `--cafile certs/truststore.p12 --capass 'CA_PASSWORD'` |
| Default trust store | Omit `--cafile` and `--capass` |
| Explicitly disable verification (isolated testing only) | `--insecure` |

`-capass` is also accepted. A PKCS#12 CA trust bundle can contain certificates only; no private key is needed or exported. The tracker converts certificates to a temporary PEM bundle and cleans up on exit.

With no CA file, the TLS sender uses its default certificate trust and hostname verification; the HTTPS session uses Requests' default trust configuration. For backward compatibility, the live TLS stream with an **explicit private CA** verifies the chain but does not enforce hostname matching. The HTTPS mission connection verifies both chain and hostname unless `--insecure` is selected. Avoid disabling verification on real deployments.

### Client identity

Use one of these methods when the server requires client authentication:

| Identity format | Options |
| --- | --- |
| PKCS#12 (.p12/.pfx) | `--p12file certs/tracker.p12 --p12pass 'CLIENT_PASSWORD'` |
| PEM | `--certfile certs/tracker.pem --keyfile certs/tracker.key` |

A CA password is not a client certificate password. TLS and HTTPS mission connections share the configured CA and client identity. The tracker extracts the PKCS#12 client certificate and key to temporary private PEM files for the libraries to use, then removes them when finished. Avoid putting real credentials in the repository or documentation. Command-line passwords may be exposed to shell history and local process inspection; interactive setup is an alternative.

Example with a PKCS#12 CA and a separate PKCS#12 client certificate:

```bash
python santa_tracker.py --mode tls --host tak.example.com --port 8089 \
  --cafile certs/truststore.p12 --capass 'CA_PASSWORD' \
  --p12file certs/tracker.p12 --p12pass 'CLIENT_PASSWORD' \
  --mission "Santa Tracker 2026" --mission-group Santa \
  --mission-url https://tak.example.com:8443 --icon-mode iconset --interval 10
```

For a PEM identity, replace the two client PKCS#12 arguments with `--certfile certs/tracker.pem --keyfile certs/tracker.key`.

## Command-line reference

Use `python santa_tracker.py --help` to see the current usage.

| Option | Purpose / default |
| --- | --- |
| `--mode {udp-mcast,tcp,tls}` | Select the live stream; omit for interactive setup. |
| `--host HOST` | TAK input hostname/IP; required for TCP/TLS. |
| `--port PORT` | Live input port (default 6969); specify your server's actual input port. |
| `--mcast ADDRESS` | Multicast address (default 239.2.3.1). |
| `--iface IP` | Multicast interface (default 0.0.0.0). |
| `--bind IP` | Optional local bind address. |
| `--interval SECONDS` | Update interval (default 10). |
| `--once` | Run one iteration and exit; does not wait for a later mission write confirmation. |
| `--quiet` | Reduce console output. |
| `--icon-mode {base64,iconset,standard}` | Icon mode (default Base64). |
| `--no-santa-team` | Omit Red team metadata on Santa. |
| `--export-iconset ZIP` | Export iconset archive and exit; standalone operation. |
| `--cafile FILE` | PEM or PKCS#12 CA trust bundle; omit for default trust. |
| `--capass PASSWORD`, `-capass PASSWORD` | Optional PKCS#12 CA password. |
| `--certfile FILE` | PEM client certificate. |
| `--keyfile FILE` | PEM client private key (requires `--certfile`). |
| `--p12file FILE` | PKCS#12 client identity. |
| `--p12pass PASSWORD` | Optional PKCS#12 client password. |
| `--insecure` | Disable server verification for isolated testing only. |
| `--mission NAME` | Enable mission delivery history; create if missing. |
| `--mission-url URL` | HTTPS API origin (default https://HOST:8443 for TCP/TLS). |
| `--mission-group GROUP` | Group(s) for mission creation (default Santa; repeatable). |
| `--no-mission-iconset` | Do not attach the downloadable iconset to the mission. |
| `--time_offset SECONDS` | Offset the API clock (default 0; positive advances, negative delays). |

## Testing and time offset

For live Christmas tracking, leave `--time_offset` at 0 unless you need to compensate for a small observed difference relative to Google's display. For testing, use a positive offset to advance the API clock into the flight. The required offset depends on the current API time and scheduled takeoff, and testing still depends on the API returning a usable route.

Always use a **different test mission** and avoid two tracker instances with the shared live UIDs on the same TAK network. A test run may backfill many completed delivery markers; restarting with a different offset does not remove previously published markers.

Suggested verification on your TAK server:

1. Start a new test mission before takeoff; confirm the mission and downloadable iconset appear.
2. Subscribe one client to the mission and leave another unsubscribed; both should see Santa and the live destination/R&B during flight.
3. At a stop, verify the chimney sprite, yellow pin, and removal of R&B. No delivered-present marker for the current stop should be published yet.
4. On departure, verify the sleigh, red next-destination pin, R&B, and a completed `a-n-G` marker in the mission with its final present counts.
5. Check the feed on an additional or freshly subscribed client; all prior mission delivery markers should be available for download.
6. Restart during a stop or in flight; missing completed deliveries should be backfilled without duplicates. Confirm the console's readback counts.
7. Try the desired icon mode and certificate configuration on your actual clients and server.

Automated tests (no live TAK Server required):

```bash
python -m unittest -v test_santa_tracker
```

The tests cover synthetic route timing, arrival/departure behavior, counts, mission creation/owner-token recovery, GUID-scoped UIDs, restart backfill and retries, iconset packaging and mission attachment, icon encoding and selection, live CoT isolation, second-resolution timestamps, neutral delivery types, CA bundle conversion, TLS trust options and temporary-file cleanup. Client rendering and live server compatibility require separate integration testing.

## Upgrading and troubleshooting

- **Updating an existing checkout:** Stop the old tracker first, switch to the main branch, and update using `git pull --ff-only`. Run the updated script with the appropriate icon mode and certificate options. Remove any obsolete `--icon-mode hybrid` or `--hybrid-order` arguments.
- **Testing a different icon mode:** Use a fresh mission, and let stale live markers expire or remove them locally if the client caches the old artwork. Previously completed mission markers are not rewritten.
- **No custom icons:** Verify the client supports the selected mode. Download/import the iconset when using iconset mode. Try `--no-santa-team` if the team symbol or tint overrides the artwork, or `--icon-mode standard` to use native/stock symbols.
- **No historical deliveries:** Verify the mission name, certificate permissions, group membership and API URL. Subscribe to the mission and download/sync the feed in the client. Inspect the console's readback progress rather than relying on an upload success message.
- **TLS verification error:** Verify certificate validity, trust bundle and passwords. When using default trust, the server must be trusted and have a matching name. Omission of a CA no longer disables verification on the live TLS stream.
- **Mission removed while running:** Restart the tracker with the desired mission name. It never clears or deletes a mission automatically.
- **Old markers remain after upgrading:** Older releases broadcast historical stops as live CoT. Remove those old markers locally or let them expire; this version does not issue broad deletes for old city IDs.
