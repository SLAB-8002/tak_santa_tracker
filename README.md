# TAK Santa Tracker (CoT Broadcaster)

![Screenshot_20251223_231428_ATAK](https://github.com/user-attachments/assets/badae6ef-8af0-4ffd-b0a5-5e8a2e9406f2)

Broadcast Santa’s position (and next destination) into TAK Server or Multicast to TAK Clients as Cursor-on-Target (CoT).

This script pulls Santa’s live track + route metadata from a public Santa Tracker API, then emits CoT over:

- **UDP Multicast** (for local TAK clients)
- **TCP** (unencrypted CoT stream)
- **TLS** (CoT over TLS; supports client certs for mTLS)

---

## Live stream vs. mission delivery history

All emitted CoT event timestamps (`time`, `start`, `stale`) use whole UTC seconds,
with no fractional seconds. Completed delivery markers use neutral ground
CoT type `a-n-G`; existing confirmed mission history is not rewritten.

The live CoT stream (UDP multicast, TCP, or TLS) contains only:

| Object | CoT type | UID |
| --- | --- | --- |
| Santa's current position | `a-n-A-C` | `SANTA` |
| Next destination or current delivery stop | `a-u-G` | `SANTA-NEXT` |
| Range & Bearing to the next destination | `u-rb-a` | `SANTA-RB` |

The destination pin and R&B use fixed UIDs, so a destination change
moves the existing objects rather than leaving a trail of markers. The
destination pin is red during flight. At arrival it turns yellow and
stays at the current location until departure; the zero-length R&B
is removed. On departure the red pin moves to the next destination
and the R&B is restored. Their stale times are short and refreshed
by each update. Before takeoff, at
the final destination, and on Ctrl+C, the next marker and arrow are
force-deleted. Santa's live remarks show the next destination or flight
status but no present counts.

While flying, Santa uses four coordinated embedded 64x64 transparent PNG
pixel-art sleigh sprites designed to match the chimney sprite. The icon
faces north, east, south or west according
to the bearing from Santa to the next destination; the south-facing
sprite is used when no bearing is available, including before takeoff.
During a delivery, the live `SANTA` icon becomes the embedded 48x48
transparent Santa-and-chimney PNG and its remarks say Delivering toys.
At departure the same live UID switches back to the directional sleigh.
By default icons are transmitted in the CoT `usericon` detail using a
URL-safe `base64://` path. No image files or installed icon set are
needed in this mode.
Santa's live CoT declares `<__group role="Santa Claus" name="Red"/>`
so clients without custom icon support can use the Red team marker.
No explicit `color` tint is sent. Some clients may nevertheless use
the team color or symbol instead of the custom sprite; append
`--no-santa-team` to omit the team detail and restore the previous
untinted behavior. The destination pin and mission deliveries do not
carry Santa's team metadata.

### Icon compatibility modes

Choose `--icon-mode` for both the live Santa marker and completed mission
delivery markers. The red/yellow destination pin, R&B, UIDs, and delivery
timing are identical in every mode.

| Mode | Live Santa | Completed deliveries | Client setup |
| --- | --- | --- | --- |
| `base64` (default) | Embedded directional and chimney PNGs | Embedded present PNG | None |
| `iconset` | References the installed Santa Tracker iconset | References the installed present PNG | Import the ZIP into each client |
| `standard` | Native CoT symbol (no custom icon) | Stock green marker | None |

Clients without embedded Base64 support (observed in WinTAK and CloudTAK)
can try the installed iconset or standard mode. The same CoT is sent to
all clients; the tracker cannot automatically detect their rendering
capabilities. An iconset reference may also fail to display on a client
that has not imported the iconset.

Download [santa-tracker-icons.zip](iconsets/santa-tracker-icons.zip) and
import the ZIP without extracting or repacking it. It contains a root
`iconset.xml` manifest and six PNGs under the `Santa/` group. The iconset
uses the stable UUID `fda050be-1a73-5029-85f3-6369641e3765`.

When running with `--mission`, the tracker also makes this ZIP available
as a downloadable mission file, even before takeoff. The separate outer
mission package stores the intact iconset ZIP as one file; it does not
publish the individual PNGs or automatically install them on clients.
Mission subscribers can download the ZIP from the mission's Files
section and import it using their client's iconset workflow. This is
enabled in all icon modes by default; use `--no-mission-iconset`
to skip publishing the attachment.

- The tracker checks the mission metadata for the ZIP's SHA-256 hash
  before uploading and confirms membership by the same hash on readback.
  Restarts and ambiguous responses do not normally add a duplicate file.
- The file upload uses the existing mission-owner token and permissions.
  If the upload fails, completed delivery markers continue syncing and
  the iconset is retried after 30 seconds. Existing files are never deleted.
- Prefer the bundled ZIP when available; the standalone script can
  generate it from the embedded artwork if needed.

- WinTAK: import the ZIP in the Iconset Manager.
- ATAK: import the ZIP using Import Manager.
- CloudTAK: use Iconsets → ZIP upload.
- TAKX: try its iconset import workflow if available.

Then append `--icon-mode iconset` to your usual tracker command.
If a client retains an older icon for the live Santa UID, remove the
stale map item locally or let it expire before retesting. Use a fresh
mission name when switching modes during tests: existing confirmed
delivery markers are not rewritten just to change their appearance.
Actual rendering of the installed iconset needs client validation.

To generate a fresh copy of the iconset from the embedded artwork:

```bash
python3 santa_tracker.py --export-iconset santa-tracker-icons.zip
```

Exporting does not start the live broadcaster or contact TAK Server.

### Optional mission history

Set `--mission` to the desired TAK Server mission name. The tracker
checks for the mission at startup, even before takeoff. If the mission
is missing (HTTP 404 or 410), it creates it using
`PUT /Marti/api/missions/{name}` and verifies it by reading the mission
CoT feed. An existing mission is reused without sending a creation
request. A permission error or other failed lookup is not treated as
proof that a mission is missing. Use one tracker instance to initialize
a given mission; TAK Server versions may treat a concurrent creation
request as a metadata update.

New missions are created in the `Santa` group by default, with
read-only subscribers; the creator has the owner subscription. Specify
`--mission-group GROUP` to select another group (repeat the flag for
multiple groups). This group option is used only at creation, and the
client certificate must be authorized for the requested group(s) and
mission creation. The tracker uses the owner token returned by the
server and recovers an existing subscription token using the same
client certificate and `SANTA` UID after restart.

Completed delivery stops are published exclusively to that mission, even
when the live stream uses multicast or unencrypted TCP. Arrival and
in-progress delivery markers stay exclusively on the live CoT stream;
the mission receives nothing for the current stop until departure.
At departure the tracker publishes a red-and-gold present icon
(an embedded 32x32 transparent PNG) with
`Status: Delivery Complete` and:

- City/region and position from the route;
- Presents delivered at that stop (this stop's cumulative total minus the
  previous stop's total);
- Cumulative number of presents delivered;
- Arrival and departure times in UTC.

A delivery is complete at the scheduled departure time, not at arrival.
The route's original ground time is preserved, and historical route
schedules are shifted to the current takeoff just as for the live
position. Launch and landing are not delivery stops. The same effective
API clock, including `--time_offset`, drives both paths.

The tracker reads existing mission CoTs using
`GET /Marti/api/missions/{name}/cot`, then uploads a ZIP of only missing
or not-yet-completed delivery CoTs using
`PUT /Marti/api/missions/{name}/contents/missionpackage?creatorUid=SANTA`.
TAK Server routes the package's CoTs into the mission. Visit UIDs are
deterministic for the mission's server-assigned GUID, flight, and stop,
and distinct from the live UIDs. TAK Server enables strict mission UID
membership by default, so reusing the same delivery UID across separate
missions can cause the server to reject the item even after accepting
the ZIP. The tracker reads the mission GUID during initialization to
prevent this collision. Restarting midway through the flight backfills
missing completed stops without creating duplicate markers. Legacy
global UIDs already present in the selected mission are
kept; missing stops use the new mission-scoped UIDs.
The tracker checks the marker's delivery status as well as its UID on
readback, so an existing arrival marker never suppresses the departure
update. Arrival markers left by an earlier tracker revision are
completed using their existing UID when Santa departs; use a fresh
mission for a clean completed-only history. No existing markers are
deleted by the tracker. The console reports how many expected delivery markers and
completed stops have been read back, rather than treating an HTTP success
as confirmation. Unconfirmed writes are retried after 30 seconds, independently
for each stage. Previously completed markers are recognized and retained,
including if playback is moved backwards. Existing green pins from a
previous revision are not rewritten just to change their appearance.

If the mission API fails, the tracker logs a warning and retries without
broadcasting historical markers over the live connection. Omitting
`--mission` runs live-only; delivery history is not sent anywhere. The
tracker creates a missing mission at initialization, but never deletes or clears a mission. If a mission is removed while the tracker is running, restart with the desired mission name.

See the [TAK Server API](https://docs.tak.gov/api/takserver) for the
mission endpoints.

---

## Requirements

- Python **3.10+** recommended (annotations are deferred for compatibility with older Python versions)
  - Packages:
    - `requests` >= 2.31.0
    - `cryptography` (when using PKCS#12 credentials)

Install:

```bash
python3 -m pip install requests cryptography
```

## Quick start

### UDP Multicast (typical ATAK LAN)
```bash
python3 santa_tracker.py --mode udp-mcast --mcast 239.2.3.1 --port 6969 --interval 10
```

### TCP (unencrypted CoT stream to TAK Server)
```bash
python3 santa_tracker.py --mode tcp --host {takserver ip or hostname} --port 8087 --interval 10
```

### TLS (mTLS) using a PKCS#12 client cert (.p12/.pfx)

If the server certificate is trusted by the default trust store, no CA file is needed.
```bash
python3 santa_tracker.py --mode tls --host {takserver ip or hostname} --port 8089 \
  --p12file /path/to/client.p12 --p12pass 'cert_password' \
  --interval 10
```

### TAK Server with mission delivery history

Choose a unique mission name (e.g. `Santa Tracker 2026`). The tracker will
create it on the first successful mission API check if it is absent.
Give the tracker identity permission to create missions in the `Santa`
group (or the group specified by `--mission-group`). For an existing
mission, the identity must have read and write permission. Use a new
mission for each flight or test so old history remains separate.

The CoT and HTTPS connections have independent ports:

```bash
python3 santa_tracker.py --mode tls --host tak.example.com --port 8089 \
  --cafile /path/to/ca.pem \
  --p12file /path/to/client.p12 --p12pass 'cert_password' \
  --mission 'Santa Tracker 2026' --mission-group Santa \
  --mission-url https://tak.example.com:8443 --interval 10
```

For an existing unencrypted TCP feed, retain its configured stream port
and use the same mission options and client certificate for the HTTPS
API:

```bash
python3 santa_tracker.py --mode tcp --host tak.example.com --port 8087 \
  --cafile /path/to/ca.pem \
  --certfile /path/to/client.pem --keyfile /path/to/client.key \
  --mission 'Santa Tracker 2026' --mission-group Santa --mission-url https://tak.example.com:8443
```

Use a mission API hostname matching the server's HTTPS certificate.
`--mission-url` defaults to `https://HOST:8443` for TCP/TLS and is
required for UDP multicast. It is an HTTPS origin, without the
`/Marti/api` suffix. The API verifies the server using the supplied
CA PEM, PKCS#12 trust bundle, or default trust when no file is provided.
Do not use `--insecure` outside isolated testing.

Before upgrading a running older version, stop it. Existing raw city-ID
markers from that version may still be on clients; remove them manually
or let them expire. The new version does not issue broad deletes for old
city IDs, which might belong to unrelated objects.

## Usage

The script can be run either **interactively** (guided prompts) or fully via **command-line arguments**.  
It broadcasts Cursor-on-Target (CoT) messages continuously at a configurable interval.

---

### Interactive mode (guided setup)

If no `--mode` is specified, the script will prompt you for output settings:

```bash
python3 santa_tracker.py
```

You will be asked to choose:
- Output mode:
  - UDP Multicast
  - TCP (unencrypted)
  - TLS (encrypted)
- Update interval (seconds)
- Network details (host, port, bind IP, etc.)
- Playback time offset
- Icon mode (Base64, installed iconset, or standard TAK symbols)
- Assign Santa to the Red team (enabled by default)
- Optional mission name, downloadable iconset attachment, group for creation, HTTPS API origin and client certificate

This is useful for quick testing or one-off runs.

### Command-line mode (recommended)

**Command-line usage is preferred for repeatable setups, scripts, or services.**

#### Full usage
```bash
usage: santa_tracker.py [-h] [--interval INTERVAL] [--once] [--quiet] [--icon-mode {base64,iconset,standard}] [--no-santa-team] [--export-iconset ZIP] [--mode {udp-mcast,tcp,tls}] [--bind BIND] [--mcast MCAST] [--iface IFACE] [--port PORT] [--host HOST] [--cafile CAFILE] [--capass CAPASS] [--certfile CERTFILE] [--keyfile KEYFILE]
                        [--insecure] [--p12file P12FILE] [--p12pass P12PASS] [--time_offset TIME_OFFSET] [--mission MISSION] [--mission-url MISSION_URL] [--mission-group MISSION_GROUP] [--no-mission-iconset]

Google Santa Tracker -> CoT broadcaster (UDP/TCP/TLS)

options:
  -h, --help            show this help message and exit
  --interval INTERVAL   Update interval in seconds (default: 10)
  --once                Run one iteration and exit
  --quiet               Less console output
  --icon-mode {base64,iconset,standard}
                        Icon rendering: embedded Base64 (default), installed
                        iconset, or stock TAK symbols
  --no-santa-team       Omit Santa's Red team metadata if it overrides or
                        tints custom sprites
  --export-iconset ZIP  Export the Santa Tracker iconset ZIP and exit without
                        broadcasting
  --mode {udp-mcast,tcp,tls}
                        Output mode
  --bind BIND           Local bind IP (optional)
  --mcast MCAST         Multicast IP (default: 239.2.3.1)
  --iface IFACE         Multicast interface IP (default: 0.0.0.0)
  --port PORT           Port (default: 6969)
  --host HOST           Host for TCP/TLS
  --cafile CAFILE       CA trust bundle (PEM or PKCS#12 .p12/.pfx); omit for default trust
  --capass CAPASS, -capass CAPASS
                        Password for a PKCS#12 CA bundle (optional)
  --certfile CERTFILE   Client certificate file for mTLS
  --keyfile KEYFILE     Client private key file for mTLS
  --insecure            Disable TLS verification (testing only)
  --p12file P12FILE     Client certificate bundle (PKCS#12 .p12/.pfx) for mTLS
  --p12pass P12PASS     Password for --p12file (optional)
  --time_offset TIME_OFFSET 
                        Time offset in seconds applied to current time (negative delays Santa)
  --mission MISSION     TAK mission name for delivery history (created if absent)
  --mission-url MISSION_URL
                        TAK HTTPS API origin (defaults to https://HOST:8443)
  --mission-group MISSION_GROUP
                        Group for a new mission (repeatable; default: Santa)
  --no-mission-iconset  Do not attach the downloadable Santa iconset ZIP to
                        the mission
```

#### UDP Multicast (typical ATAK LAN setup)
```bash
python3 santa_tracker.py \
  --mode udp-mcast \
  --mcast 239.2.3.1 \
  --port 6969 \
  --interval 10
```

#### Optional interface and bind control:
```bash
python3 santa_tracker.py \
  --mode udp-mcast \
  --iface 192.168.1.10 \
  --bind 192.168.1.10 \
  --interval 10
```

#### TCP (unencrypted CoT stream)
```bash
python3 santa_tracker.py \
  --mode tcp \
  --host {takserver ip or hostname} \
  --port 8087 \
  --interval 10
```

#### Mutual TLS (client certificate authentication):
##### TLS with PKCS#12 (.p12 / .pfx) client certificate
```bash
python3 santa_tracker.py \
  --mode tls \
  --host {takserver ip or hostname} \
  --port 8089 \
  --cafile /path/to/ca.pem \
  --p12file /path/to/client.p12 \
  --p12pass your_password \
  --interval 10
```

##### TLS with PEM certificates
```bash
python3 santa_tracker.py \
  --mode tls \
  --host {takserver ip or hostname} \
  --port 8089 \
  --cafile /path/to/ca.pem \
  --certfile /path/to/client.pem \
  --keyfile /path/to/client.key \
  --interval 10
```

##### CA trust options (TLS stream and HTTPS mission API)

- PEM trust bundle: `--cafile /path/to/ca.pem`.
- PKCS#12 trust bundle: `--cafile /path/to/truststore.p12 --capass 'ca_password'`
  (also accepts `-capass`, and `.pfx` bundles).
- No CA file: omit `--cafile` and `--capass` to use the default trust store.
- Explicitly disable verification for isolated testing only: `--insecure`.
  This applies to both encrypted CoT and mission HTTPS connections.

A CA trust bundle is separate from the client identity (`--p12file` and
`--p12pass`, or PEM certificate/key). PKCS#12 trust bundles may contain
only certificates; the tracker extracts certificates into a temporary PEM
without exporting any private keys. Temporary files are removed automatically.

For example:

```bash
python3 santa_tracker.py --mode tls --host tak.example.com --port 8089 \
  --cafile /path/to/truststore.p12 --capass 'ca_password' \
  --p12file /path/to/client.p12 --p12pass 'client_password' \
  --mission 'Santa Tracker 2026' --mission-group Santa \
  --mission-url https://tak.example.com:8443 --icon-mode iconset
```

The TLS stream retains the existing private-CA behavior of validating
the certificate chain without enforcing hostname matching when an explicit
CA is provided. With no CA file, TLS verifies the hostname and certificate
using the default trust store. Mission HTTPS verifies the hostname and
certificate with either trust configuration. Use matching hostnames where possible.

## Time offset

In testing I was seeing a consistent difference of about 40 seconds between Google's reported location and what the script was showing. The `time_offset` argument gives the user a way to tweak this if needed. A `time_offset` of about `-40` seems to work well for me.
## Verbosity

Default output is verbose. To reduce console output:
```bash
python3 santa_tracker.py --mode udp-mcast --quiet
```
## Graceful shutdown

Press Ctrl+C to stop the script.

On Ctrl+C, the tracker force-deletes the next destination marker and R&B arrow. The historical mission markers remain untouched. With `--once`, live markers are left to expire normally, and a submitted mission write is confirmed on a later run. A single-run API error returns a nonzero exit code.

## Testing

```bash
python3 -m unittest -v test_santa_tracker
```

The tests use synthetic route data and mocked TAK Server responses to exercise arrival/departure timing, per-stop counts, mission creation, owner-token recovery, mission ZIP payloads, mission-scoped UIDs, partial readback, restart backfill, retries, embedded icon encoding/direction and live CoT isolation. To validate on a real server, subscribe one TAK client to a test mission and leave a second client unsubscribed. Both should see the same live Santa, destination pin and R&B. At an unvisited stop, verify that Santa becomes the chimney sprite, the destination pin remains yellow at the stop, and the R&B disappears. Neither client should receive a mission item for this stop until departure. At departure verify the original live Santa UID restores a directional sleigh, the red pin moves to the next destination, the R&B returns, and only mission subscribers receive the completed present marker with final counts. Restart during a stop and verify that no incomplete delivery marker is uploaded, followed by exactly one completed marker on departure. Repeat the same mid-flight test in another mission; verify all expected completed markers are confirmed by readback. Confirm custom icon rendering in your TAK clients before relying on it.
