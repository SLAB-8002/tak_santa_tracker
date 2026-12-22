import argparse
import base64
import hashlib
import io
import struct
import ssl
import tempfile
import unittest
import uuid
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch
import xml.etree.ElementTree as ET
import zipfile

import requests
import santa_tracker as tracker


TAKEOFF = 1_800_000_000_000
MINUTE = 60_000


def stop(uid, arrival, departure, count, lat, lon):
    return {
        "id": uid, "city": uid.title(), "region": "Test",
        "arrival": TAKEOFF + arrival * MINUTE,
        "departure": TAKEOFF + departure * MINUTE,
        "presentsDelivered": count,
        "location": {"lat": lat, "lng": lon},
    }


ROUTE = [
    stop("takeoff", -1, 0, 0, 84.6, 168),
    stop("alpha", 2, 3, 100, 40, 10),
    stop("bravo", 4, 5, 450, 42, 20),
    stop("landing", 6, 7, 450, 84.6, 168),
]


def visits(minutes, route=ROUTE, takeoff=TAKEOFF):
    return list(tracker.visited_deliveries(route, takeoff + minutes * MINUTE, takeoff))


def response(xml=b"<events/>", status=200, json_data=None):
    r = Mock()
    r.content = xml
    r.status_code = status
    r.json.return_value = json_data
    if status >= 400:
        r.raise_for_status.side_effect = requests.HTTPError(str(status))
    return r


def read_package(payload):
    with zipfile.ZipFile(io.BytesIO(payload)) as z:
        return [ET.fromstring(z.read(name)) for name in z.namelist() if name.endswith(".cot")]


def decode_icon(path):
    assert path.startswith("base64://")
    payload = path[len("base64://"):]
    return base64.b64decode(payload + "=" * (-len(payload) % 4), altchars=b"-_", validate=True)


def legacy_arrival(visit, uid=None):
    """Simulate an arrival CoT left by an earlier tracker revision."""
    event = ET.fromstring(tracker.build_delivery_cot(visit))
    event.set("uid", uid or visit["uid"])
    event.set("time", event.get("start"))
    event.find("detail/remarks").text = "Status: Delivering Toys\nArrival (UTC): " + event.get("start")
    event.find("detail/color").set("argb", "-256")
    event.find("detail/usericon").set(
        "iconsetpath", "ad78aafb-83a6-4c07-b2b9-a897a8b6a38f/Markers/wht-circle.png")
    return event


class IconTests(unittest.TestCase):
    def test_iconset_archive_exactly_matches_embedded_artwork_and_paths(self):
        archive = tracker.build_iconset_archive()
        checked_in = Path(__file__).with_name("iconsets") / "santa-tracker-icons.zip"
        with zipfile.ZipFile(io.BytesIO(archive)) as package, zipfile.ZipFile(checked_in) as shipped:
            self.assertEqual(package.namelist(), shipped.namelist())
            self.assertEqual(len(package.namelist()), 7)
            manifest = ET.fromstring(package.read("iconset.xml"))
            self.assertEqual(manifest.get("uid"), tracker.ICONSET_UID)
            self.assertEqual(manifest.get("defaultGroup"), tracker.ICONSET_GROUP)
            self.assertEqual(manifest.get("skipResize"), "true")
            self.assertEqual({e.get("name") for e in manifest.findall("icon")}, set(tracker.icon_artwork()))
            for name in package.namelist():
                self.assertEqual(package.read(name), shipped.read(name))
            for filename in tracker.icon_artwork():
                path = tracker.custom_icon_path(filename, "iconset")
                uid, entry = path.split("/", 1)
                self.assertEqual(uid, tracker.ICONSET_UID)
                self.assertEqual(package.read(entry), decode_icon(tracker.custom_icon_path(filename, "base64")))

    def test_every_render_sprite_is_32x32_transparent_rgba(self):
        self.assertEqual(set(tracker.render_icon_artwork()), set(tracker.icon_artwork()))
        for filename in tracker.icon_artwork():
            with self.subTest(filename=filename):
                png = decode_icon(tracker.custom_icon_path(filename, "base64"))
                self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
                self.assertEqual(struct.unpack("!2I", png[16:24]), (32, 32))
                self.assertEqual(png[25], 6)
        self.assertEqual(tracker.render_icon_artwork()["present.png"], tracker.PRESENT_ICON)

    def test_render_sprite_alpha_bounds_are_centered(self):
        # Pillow is only needed for this artwork-specific regression check.
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Install Pillow to verify the PNG alpha bounds")
        for filename in tracker.icon_artwork():
            with self.subTest(filename=filename):
                png = decode_icon(tracker.custom_icon_path(filename, "base64"))
                alpha = Image.open(io.BytesIO(png)).getchannel("A")
                self.assertEqual(alpha.getextrema(), (0, 255))
                for mask in (alpha, alpha.point(lambda a: 255 if a >= 128 else 0)):
                    left, top, right, bottom = mask.getbbox()
                    self.assertLessEqual(abs((left + right) / 2 - 16), 1)
                    self.assertLessEqual(abs((top + bottom) / 2 - 16), 1)

    def test_live_iconset_all_directions_and_delivery(self):
        for bearing, direction in [(0, "north"), (90, "east"), (180, "south"), (270, "west"), (None, "south")]:
            event = ET.fromstring(tracker.build_santa_cot(0, 0, 0, "Test", tracker.SANTA_UUID,
                                                          bearing=bearing, icon_mode="iconset"))
            self.assertEqual(event.find("detail/usericon").get("iconsetpath"),
                             f"{tracker.ICONSET_UID}/Santa/santa-{direction}.png")
            self.assertIsNone(event.find("detail/color"))
        event = ET.fromstring(tracker.build_santa_cot(0, 0, 0, "Test", tracker.SANTA_UUID,
                                                      delivering=True, icon_mode="iconset"))
        self.assertEqual(event.find("detail/usericon").get("iconsetpath"),
                         f"{tracker.ICONSET_UID}/Santa/santa-delivering.png")

    def test_standard_santa_uses_native_cot_type_without_custom_icon(self):
        for delivering in (False, True):
            event = ET.fromstring(tracker.build_santa_cot(0, 0, 0, "Test", tracker.SANTA_UUID,
                                                          delivering=delivering, icon_mode="standard"))
            self.assertEqual(event.get("type"), "a-n-A-C")
            self.assertIsNone(event.find("detail/usericon"))


    def test_red_team_fallback_and_optional_opt_out_all_modes(self):
        for mode in tracker.ICON_MODES:
            for delivering in (False, True):
                for no_team in (False, True):
                    event = ET.fromstring(tracker.build_santa_cot(
                        0, 0, 0, "Test", tracker.SANTA_UUID, delivering=delivering,
                        icon_mode=mode, no_santa_team=no_team))
                    group = event.find("detail/__group")
                    if no_team:
                        self.assertIsNone(group)
                    else:
                        self.assertEqual(group.attrib, {"role": "Santa Claus", "name": "Red"})
                    self.assertIsNone(event.find("detail/color"))

    def test_approved_directional_santa_sprites_exact_png_bytes(self):
        expected = {
            "N": "77dea7a4a34011a484b467b7635aa8884483d3b5e81a4840b8ca75ac7dc6e29a",
            "S": "808839e0225009c5a7397fe207c452f7549bd14fa065032fb47f4e80adc5c169",
            "E": "bf18fce61e24121953d9e1d270b212a29cb5713d6a016acd7707f25bd7e40bf4",
            "W": "22a0aabfedbe5db460dcb2907d8ea14e6f6433d6ebf4726e88c684a8eb5f23f8",
        }
        for direction, digest in expected.items():
            png = decode_icon("base64://" + tracker.tak_icon_b64(getattr(tracker, "SANTA_ICON_" + direction)))
            self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
            self.assertEqual(struct.unpack("!2I", png[16:24]), (64, 64))
            self.assertEqual(png[25], 6)
            self.assertEqual(hashlib.sha256(png).hexdigest(), digest)

    def test_bearing_bins_and_default(self):
        for degrees, direction in [(None, "S"), (0, "N"), (44.9, "N"), (45, "E"), (134.9, "E"),
                                   (135, "S"), (224.9, "S"), (225, "W"), (314.9, "W"),
                                   (315, "N"), (360, "N"), (-90, "W")]:
            with self.subTest(degrees=degrees):
                filename = {"N": "north", "S": "south", "E": "east", "W": "west"}[direction]
                self.assertEqual(tracker.santa_icon_for_bearing(degrees),
                                 tracker.render_icon_artwork()[f"santa-{filename}.png"])
        self.assertEqual(tracker.tak_icon_b64(" +/8=\n"), "-_8")

    def test_present_icon_is_transparent_rgba_png(self):
        png = decode_icon("base64://" + tracker.tak_icon_b64(tracker.PRESENT_ICON))
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(struct.unpack("!2I", png[16:24]), (32, 32))
        self.assertEqual(png[25], 6)  # PNG RGBA color type

    def test_delivering_icon_matches_approved_48x48_rgba_png(self):
        png = decode_icon("base64://" + tracker.tak_icon_b64(tracker.DELIVERING_ICON))
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(struct.unpack("!2I", png[16:24]), (48, 48))
        self.assertEqual(png[25], 6)
        self.assertEqual(hashlib.sha256(png).hexdigest(),
                         "32f70052673764d58b5aaf208706af883c8287f6431622692d16dc31d5c593c5")


class DeliveryTests(unittest.TestCase):
    def test_present_icon_modes_preserve_uid_counts_and_location(self):
        visit = visits(3)[0]
        events = [ET.fromstring(tracker.build_delivery_cot(visit, mode)) for mode in tracker.ICON_MODES]
        for event in events:
            self.assertEqual(event.get("uid"), visit["uid"])
            self.assertEqual(event.findtext("detail/remarks"), events[0].findtext("detail/remarks"))
            self.assertEqual(event.find("point").attrib, events[0].find("point").attrib)
        self.assertEqual(events[1].find("detail/usericon").get("iconsetpath"),
                         f"{tracker.ICONSET_UID}/Santa/present.png")
        self.assertEqual(events[1].find("detail/color").get("argb"), "-1")
        self.assertEqual(events[2].find("detail/usericon").get("iconsetpath"), tracker.STOCK_ICON_PATH)
        self.assertEqual(events[2].find("detail/color").get("argb"), "-16711936")


    def test_only_completed_stops_and_completed_cumulative_deltas(self):
        self.assertEqual(visits(1.99), [])
        self.assertEqual(visits(2), [])
        self.assertEqual(visits(2.9), [])
        self.assertTrue(visits(3)[0]["complete"])
        self.assertEqual([v["delivered"] for v in visits(3)], [100])
        self.assertEqual(visits(4), visits(3))
        self.assertEqual([v["delivered"] for v in visits(5)], [100, 350])
        self.assertEqual([v["cumulative"] for v in visits(8)], [100, 450])
        self.assertEqual(visits(-0.1), [])
        self.assertEqual(visits(5, list(reversed(ROUTE))), visits(5))

    def test_historic_time_shift_matches_live_position(self):
        now_takeoff = TAKEOFF + 365 * 24 * 60 * MINUTE
        now = now_takeoff + 3 * MINUTE
        result = visits(3, takeoff=now_takeoff)
        self.assertEqual(result[0]["departure"], now)
        self.assertEqual(tracker.santa_pos_from_route({"destinations": ROUTE}, now, now_takeoff)[3], 1)
        self.assertNotEqual(result[0]["uid"], visits(3)[0]["uid"])
        self.assertEqual(result, visits(3, takeoff=now_takeoff))

    def test_invalid_cumulative_not_guessed(self):
        broken = [dict(x) for x in ROUTE]
        broken[2]["presentsDelivered"] = 90
        self.assertEqual(visits(4, broken), visits(3))
        with self.assertRaises(ValueError):
            visits(5, broken)

    def test_completed_marker_has_present_and_final_counts(self):
        complete = visits(3)[0]
        departure = ET.fromstring(tracker.build_delivery_cot(complete))
        self.assertEqual(departure.get("uid"), complete["uid"])
        self.assertLess(departure.get("start"), departure.get("time"))
        self.assertEqual(departure.find("detail/color").get("argb"), "-1")
        self.assertEqual(departure.find("detail/usericon").get("iconsetpath"),
                         tracker.custom_icon_path("present.png", "base64"))
        self.assertIn("Status: Delivery Complete", departure.findtext("detail/remarks"))
        self.assertIn("Presents delivered here: 100", departure.findtext("detail/remarks"))
        with self.assertRaises(ValueError):
            tracker.build_delivery_cot({**complete, "complete": False})
        with self.assertRaises(ValueError):
            tracker.build_delivery_package([{**complete, "complete": False}])

    def test_zero_dwell_stop_is_immediately_complete(self):
        route = [dict(x) for x in ROUTE]
        route[1]["departure"] = route[1]["arrival"]
        self.assertTrue(visits(2, route)[0]["complete"])

    def test_marker_package_xml(self):
        completed = visits(5)
        payload = tracker.build_delivery_package(completed)
        with zipfile.ZipFile(io.BytesIO(payload)) as z:
            manifest = ET.fromstring(z.read("MANIFEST/manifest.xml"))
            self.assertEqual(len(manifest.findall("Contents/Content")), 2)
        events = read_package(payload)
        self.assertEqual([e.get("uid") for e in events], [v["uid"] for v in completed])
        self.assertIn("Presents delivered here: 350", events[1].findtext("detail/remarks"))
        self.assertIn("Total presents delivered: 450", events[1].findtext("detail/remarks"))
        self.assertEqual(events[1].get("time"), tracker.iso_z(
            tracker.datetime.fromtimestamp(completed[1]["departure"] / 1000, tracker.timezone.utc)))


class MissionPublisherTests(unittest.TestCase):
    def setUp(self):
        self.session = Mock()
        self.guid = uuid.UUID("17fb54f7-8d3d-4298-a335-15a873dac89a")
        self.metadata = response(json_data={"data": [{"name": "Santa 2026", "guid": str(self.guid)}]})
        self.session.get.return_value = response()
        self.session.get.side_effect = lambda url, **kw: (
            response(status=404) if url.endswith("/subscription") else
            self.session.get.return_value if url.endswith("/cot") else self.metadata)
        self.session.put.return_value = response()
        # Isolate the original delivery/backfill tests from the independent
        # iconset resource upload; the new tests exercise the default below.
        self.publisher = tracker.MissionPublisher("https://tak.example.com:8443", "Santa 2026", self.session,
                                                 False, publish_iconset=False)
        self.completed = visits(5)

    def scoped_uid(self, visit):
        return "SANTA-VISIT-" + str(uuid.uuid5(self.guid, visit["uid"]))

    def test_mission_updates_use_selected_icon_mode(self):
        for mode in ("iconset", "standard"):
            publisher = tracker.MissionPublisher("https://tak.example.com:8443", "Santa 2026",
                                                 self.session, False, icon_mode=mode, publish_iconset=False)
            publisher.sync(self.completed)
            events = read_package(self.session.put.call_args.kwargs["data"])
            expected = f"{tracker.ICONSET_UID}/Santa/present.png" if mode == "iconset" else tracker.STOCK_ICON_PATH
            self.assertEqual(len(events), 2)
            for event in events:
                self.assertEqual(event.find("detail/usericon").get("iconsetpath"), expected)


    def iconset_metadata(self, contents):
        return response(json_data={"data": [{"name": "Santa 2026", "guid": str(self.guid),
                                              "contents": contents}]})

    def new_iconset_publisher(self):
        return tracker.MissionPublisher("https://tak.example.com:8443", "Santa 2026", self.session, False)

    def test_iconset_uploaded_on_preflight_and_confirmed_without_duplicates(self):
        self.metadata = self.iconset_metadata([])
        publisher = self.new_iconset_publisher()
        with patch.object(tracker.time, "monotonic", return_value=100):
            publisher.sync([])
        self.session.put.assert_called_once()
        call = self.session.put.call_args
        self.assertTrue(call.args[0].endswith("/contents/missionpackage"))
        self.assertEqual(call.kwargs["params"], {"creatorUid": "SANTA"})
        with zipfile.ZipFile(io.BytesIO(call.kwargs["data"])) as outer:
            self.assertEqual(set(outer.namelist()), {tracker.ICONSET_FILENAME, "MANIFEST/manifest.xml"})
            iconset = outer.read(tracker.ICONSET_FILENAME)
            self.assertEqual(iconset, publisher.iconset_zip)
            self.assertEqual(iconset, (Path(__file__).with_name("iconsets") / tracker.ICONSET_FILENAME).read_bytes())
            manifest = ET.fromstring(outer.read("MANIFEST/manifest.xml"))
            self.assertEqual(manifest.find("Contents/Content").get("zipEntry"), tracker.ICONSET_FILENAME)
        self.assertFalse(publisher.iconset_confirmed)
        self.metadata = self.iconset_metadata([{"data": {"name": tracker.ICONSET_FILENAME,
                                                         "hash": hashlib.sha256(iconset).hexdigest()}}])
        with patch.object(tracker.time, "monotonic", return_value=110):
            publisher.sync([])
        self.assertTrue(publisher.iconset_confirmed)
        publisher.sync([])
        self.session.put.assert_called_once()
        restarted = self.new_iconset_publisher()
        restarted.sync([])
        self.assertTrue(restarted.iconset_confirmed)
        self.session.put.assert_called_once()

    def test_iconset_uploaded_after_creating_new_empty_mission_with_owner_token(self):
        self.metadata = self.iconset_metadata([])
        self.session.get.side_effect = [response(status=404), response(status=404), response(), self.metadata]
        self.session.put.side_effect = [
            response(json_data={"data": [{"name": "Santa 2026", "token": "owner"}]}), response(),
        ]
        publisher = self.new_iconset_publisher()
        publisher.sync([])
        self.assertEqual(self.session.put.call_count, 2)
        create, upload = self.session.put.call_args_list
        self.assertEqual(create.args[0], publisher.url)
        self.assertTrue(upload.args[0].endswith("/contents/missionpackage"))
        self.assertEqual(upload.kwargs["headers"]["MissionAuthorization"], "Bearer owner")

    def test_iconset_retry_after_ambiguous_result_and_old_hash(self):
        self.metadata = self.iconset_metadata([{"data": {"name": tracker.ICONSET_FILENAME, "hash": "old"}}])
        publisher = self.new_iconset_publisher()
        self.session.put.side_effect = requests.Timeout()
        with patch.object(tracker.time, "monotonic", return_value=100):
            publisher.sync([])
        self.session.put.side_effect = None
        with patch.object(tracker.time, "monotonic", return_value=110):
            publisher.sync([])
        self.session.put.assert_called_once()
        with patch.object(tracker.time, "monotonic", return_value=131):
            publisher.sync([])
        self.assertEqual(self.session.put.call_count, 2)
        # Readback (flat Resource variant) prevents any further retry.
        self.metadata = self.iconset_metadata([{"hash": publisher.iconset_hash}])
        publisher.sync([])
        self.assertTrue(publisher.iconset_confirmed)
        self.session.put.assert_called()
        self.assertEqual(self.session.put.call_count, 2)

    def test_iconset_error_does_not_block_completed_deliveries(self):
        self.metadata = self.iconset_metadata([])
        self.session.put.side_effect = [requests.Timeout(), response()]
        publisher = self.new_iconset_publisher()
        publisher.sync(self.completed)
        self.assertEqual(self.session.put.call_count, 2)
        deliveries = read_package(self.session.put.call_args.kwargs["data"])
        self.assertEqual(len(deliveries), 2)
        self.assertTrue(all("Status: Delivery Complete" in e.findtext("detail/remarks") for e in deliveries))

    def test_unknown_contents_does_not_blindly_upload_iconset(self):
        publisher = self.new_iconset_publisher()
        publisher.sync([])
        self.session.put.assert_not_called()
        self.assertFalse(publisher.iconset_confirmed)

    def test_iconset_opt_out_even_when_missing(self):
        self.metadata = self.iconset_metadata([])
        self.publisher.sync([])
        self.session.put.assert_not_called()

    def test_rest_upload_and_restart_backfill(self):
        existing = tracker.build_delivery_cot(self.completed[0])
        root = ET.Element("events")
        root.append(ET.fromstring(existing))
        self.session.get.return_value = response(ET.tostring(root))
        self.publisher.sync(self.completed)
        self.assertEqual(self.session.get.call_args.args[0], self.publisher.url)
        call = self.session.put.call_args
        self.assertTrue(call.args[0].endswith("/contents/missionpackage"))
        self.assertEqual(call.kwargs["params"], {"creatorUid": "SANTA"})
        self.assertFalse(call.kwargs["allow_redirects"])
        self.assertEqual([e.get("uid") for e in read_package(call.kwargs["data"])],
                         [self.scoped_uid(self.completed[1])])
        self.publisher.sync(self.completed)
        self.session.put.assert_called_once()
        root.append(read_package(call.kwargs["data"])[0])
        self.session.get.return_value = response(ET.tostring(root))
        self.publisher.sync(self.completed)
        self.assertEqual(len(self.publisher.confirmed), 2)
        self.publisher.sync(self.completed)
        self.session.put.assert_called_once()

    def test_arrival_does_not_upload_and_departure_uploads_once(self):
        finished = visits(3)
        with patch.object(tracker.time, "monotonic", return_value=100):
            self.publisher.sync(visits(2))
        with patch.object(tracker.time, "monotonic", return_value=105):
            self.publisher.sync(visits(2.9))
        self.session.put.assert_not_called()
        with patch.object(tracker.time, "monotonic", return_value=110):
            self.publisher.sync(finished)
        event = read_package(self.session.put.call_args.kwargs["data"])[0]
        self.assertEqual(event.get("uid"), self.scoped_uid(finished[0]))
        self.assertIn("Status: Delivery Complete", event.findtext("detail/remarks"))
        self.assertEqual(event.find("detail/usericon").get("iconsetpath"),
                         tracker.custom_icon_path("present.png", "base64"))
        self.session.put.assert_called_once()
        root = ET.Element("events")
        root.append(event)
        self.session.get.return_value = response(ET.tostring(root))
        self.publisher.sync(finished)
        self.publisher.sync(finished)
        self.assertEqual(self.publisher.confirmed[self.scoped_uid(finished[0])], 2)
        self.session.put.assert_called_once()

    def test_restart_with_arrival_marker_still_updates_completion(self):
        root = ET.Element("events")
        root.append(legacy_arrival(visits(3)[0]))
        self.session.get.return_value = response(ET.tostring(root))
        self.publisher.sync(visits(3))
        self.session.put.assert_called_once()
        updated = read_package(self.session.put.call_args.kwargs["data"])[0]
        self.assertEqual(updated.get("uid"), visits(3)[0]["uid"])
        self.assertIn("Status: Delivery Complete", updated.findtext("detail/remarks"))

    def test_legacy_completed_marker_not_reuploaded_or_downgraded(self):
        root = ET.Element("events")
        event = ET.fromstring(tracker.build_delivery_cot(visits(3)[0]))
        remarks = event.find("detail/remarks")
        remarks.text = remarks.text.replace("Status: Delivery Complete\n", "")
        root.append(event)
        self.session.get.return_value = response(ET.tostring(root))
        self.publisher.sync(visits(2))
        self.publisher.sync(visits(3))
        self.session.put.assert_not_called()

    def test_publisher_filters_incomplete_visits_even_if_passed_by_caller(self):
        finished = visits(3)
        with patch.object(tracker.time, "monotonic", return_value=100):
            self.publisher.sync([{**finished[0], "complete": False}])
        self.session.put.assert_not_called()
        with patch.object(tracker.time, "monotonic", return_value=105):
            self.publisher.sync(finished)
        self.session.put.assert_called_once()
        self.assertIn("Status: Delivery Complete",
                      read_package(self.session.put.call_args.kwargs["data"])[0].findtext("detail/remarks"))

    def test_departure_retries_if_readback_still_shows_arrival(self):
        root = ET.Element("events")
        root.append(legacy_arrival(visits(3)[0]))
        self.session.get.return_value = response(ET.tostring(root))
        finished = visits(3)
        with patch.object(tracker.time, "monotonic", return_value=100):
            self.publisher.sync(finished)
        with patch.object(tracker.time, "monotonic", return_value=105):
            self.publisher.sync(finished)
        self.session.put.assert_called_once()
        with patch.object(tracker.time, "monotonic", return_value=131):
            self.publisher.sync(finished)
        self.assertEqual(self.session.put.call_count, 2)
        self.assertEqual(self.publisher.confirmed[finished[0]["uid"]], 1)
        self.assertIn("Status: Delivery Complete",
                      read_package(self.session.put.call_args.kwargs["data"])[0].findtext("detail/remarks"))

    def test_ambiguous_write_retried_with_same_uids_after_delay(self):
        self.session.put.side_effect = requests.Timeout()
        with patch.object(tracker.time, "monotonic", return_value=100):
            with self.assertRaises(requests.Timeout):
                self.publisher.sync(self.completed)
        first = read_package(self.session.put.call_args.kwargs["data"])
        self.session.put.side_effect = None
        with patch.object(tracker.time, "monotonic", return_value=105):
            self.publisher.sync(self.completed)
        self.session.put.assert_called_once()
        with patch.object(tracker.time, "monotonic", return_value=131):
            self.publisher.sync(self.completed)
        self.assertEqual(self.session.put.call_count, 2)
        self.assertEqual([e.get("uid") for e in first],
                         [e.get("uid") for e in read_package(self.session.put.call_args.kwargs["data"])])

    def test_bad_readback_never_uploads(self):
        for r in (response(b"<html/>"), response(status=401), response(status=403), response(status=302)):
            self.session.get.return_value = r
            with self.assertRaises((ValueError, RuntimeError, requests.HTTPError)):
                self.publisher.sync(self.completed)
        self.session.put.assert_not_called()

    def test_create_preflight_and_upload_with_owner_token(self):
        self.session.get.side_effect = [
            response(status=404), response(status=404), response(),
            self.metadata, response(),
        ]
        self.session.put.side_effect = [
            response(json_data={"data": [{"name": "Santa 2026", "token": "owner-token"}]}),
            response(),
        ]
        self.publisher.sync([])
        self.assertTrue(self.publisher.initialized)
        create = self.session.put.call_args
        self.assertEqual(create.args[0], self.publisher.url)
        self.assertEqual(create.kwargs["params"], {
            "creatorUid": "SANTA", "group": ["Santa"],
            "description": "Santa Tracker delivery history",
            "defaultRole": "MISSION_READONLY_SUBSCRIBER",
        })
        self.assertEqual(self.session.get.call_args.kwargs["headers"],
                         {"MissionAuthorization": "Bearer owner-token"})
        self.publisher.sync([])
        self.session.put.assert_called_once()
        self.publisher.sync(self.completed)
        self.assertEqual(self.session.put.call_count, 2)
        upload = self.session.put.call_args
        self.assertTrue(upload.args[0].endswith("/contents/missionpackage"))
        self.assertEqual(upload.kwargs["headers"]["MissionAuthorization"], "Bearer owner-token")

    def test_existing_mission_recovers_token_without_create(self):
        self.session.get.side_effect = [
            response(json_data={"data": {"token": "recovered-token"}}),
            response(), self.metadata,
        ]
        self.publisher.sync(self.completed)
        self.session.put.assert_called_once()
        call = self.session.put.call_args
        self.assertTrue(call.args[0].endswith("/contents/missionpackage"))
        self.assertEqual(call.kwargs["headers"]["MissionAuthorization"], "Bearer recovered-token")

    def test_create_conflict_checks_existing_without_second_create(self):
        self.session.get.side_effect = [
            response(status=404), response(status=404),
            response(json_data={"data": {"token": "recovered-token"}}), response(), self.metadata,
        ]
        self.session.put.return_value = response(status=409)
        self.publisher.sync([])
        self.session.put.assert_called_once()
        self.assertTrue(self.publisher.initialized)
        self.assertEqual(self.publisher.token, "recovered-token")

    def test_gone_mission_uses_configured_group(self):
        self.publisher.groups = ["Christmas", "Family"]
        self.session.get.side_effect = [response(status=410), response(status=410), response(), self.metadata]
        self.session.put.return_value = response(json_data={"data": [
            {"name": "Santa 2026", "token": "owner-token"}
        ]})
        self.publisher.sync([])
        self.assertEqual(self.session.put.call_args.kwargs["params"]["group"], ["Christmas", "Family"])

    def test_creation_timeout_recovers_without_creating_twice(self):
        self.session.get.side_effect = [
            response(status=404), response(status=404),
            response(json_data={"data": {"token": "recovered-token"}}), response(), self.metadata,
        ]
        self.session.put.side_effect = requests.Timeout()
        with self.assertRaises(requests.Timeout):
            self.publisher.sync([])
        self.assertFalse(self.publisher.initialized)
        self.publisher.sync([])
        self.assertTrue(self.publisher.initialized)
        self.session.put.assert_called_once()

    def test_auth_error_never_creates_mission(self):
        self.session.get.side_effect = [response(status=403)]
        with self.assertRaises(requests.HTTPError):
            self.publisher.sync([])
        self.session.put.assert_not_called()

    def test_existing_subscription_but_missing_cot_does_not_create(self):
        self.session.get.side_effect = [
            response(json_data={"data": {"token": "existing-token"}}),
            response(status=404),
        ]
        with self.assertRaises(requests.HTTPError):
            self.publisher.sync([])
        self.session.put.assert_not_called()

    def test_creation_failure_does_not_upload_delivery_package(self):
        self.session.get.side_effect = [response(status=404), response(status=404)]
        self.session.put.return_value = response(status=403)
        with self.assertRaises(requests.HTTPError):
            self.publisher.sync(self.completed)
        self.session.put.assert_called_once()
        self.assertEqual(self.session.put.call_args.args[0], self.publisher.url)
        self.assertFalse(self.publisher.initialized)

    def test_invalid_creation_response_does_not_upload(self):
        self.session.get.side_effect = [response(status=404), response(status=404)]
        self.session.put.return_value = response(json_data={"data": []})
        with self.assertRaises(ValueError):
            self.publisher.sync(self.completed)
        self.session.put.assert_called_once()
        self.assertFalse(self.publisher.initialized)

    def test_distinct_mission_guids_do_not_reuse_delivery_uids(self):
        # Strict UID membership: emulate a server that accepts an item only
        # in the first mission to claim its UID. An HTTP 200 does not prove
        # that all submitted CoTs made it into the feed.
        claimed = {v["uid"] for v in self.completed}
        for guid in (self.guid, uuid.UUID("25241137-fb87-4cb4-a95f-848ae7e7bd2a")):
            self.metadata = response(json_data={"data": [{"name": "Santa 2026", "guid": str(guid)}]})
            self.session.get.return_value = response()
            publisher = tracker.MissionPublisher("https://tak.example.com:8443", "Santa 2026", self.session,
                                                 False, publish_iconset=False)
            publisher.sync(self.completed)
            events = read_package(self.session.put.call_args.kwargs["data"])
            root = ET.Element("events")
            for e in events:
                if e.get("uid") not in claimed:
                    root.append(e)
                    claimed.add(e.get("uid"))
            self.session.get.return_value = response(ET.tostring(root))
            publisher.sync(self.completed)
            self.assertEqual(publisher.last_progress, (2, 2, 2, 2))
            self.assertTrue(all(e.find("detail/usericon").get("iconsetpath").startswith("base64://")
                                for e in root))
            # Restart with the same mission GUID, even with a changed name
            # supplied by the server for a different test above.
            restarted = tracker.MissionPublisher("https://tak.example.com:8443", "Santa 2026", self.session,
                                                False, publish_iconset=False)
            self.session.put.reset_mock()
            restarted.sync(self.completed)
            self.assertEqual(restarted.last_progress, (2, 2, 2, 2))
            self.session.put.assert_not_called()

    def test_partial_readback_counts_and_retries_only_missing_scoped_uid(self):
        with patch.object(tracker.time, "monotonic", return_value=100):
            self.publisher.sync(self.completed)
        events = read_package(self.session.put.call_args.kwargs["data"])
        root = ET.Element("events")
        root.append(events[0])
        self.session.get.return_value = response(ET.tostring(root))
        with patch.object(tracker.time, "monotonic", return_value=110):
            self.publisher.sync(self.completed)
        self.assertEqual(self.publisher.last_progress, (1, 2, 1, 2))
        self.session.put.assert_called_once()
        with patch.object(tracker.time, "monotonic", return_value=131):
            self.publisher.sync(self.completed)
        self.assertEqual([e.get("uid") for e in read_package(self.session.put.call_args.kwargs["data"])],
                         [events[1].get("uid")])

    def test_invalid_mission_guid_never_uploads(self):
        self.metadata = response(json_data={"data": [{"name": "Santa 2026", "guid": "invalid"}]})
        with self.assertRaises(ValueError):
            self.publisher.sync(self.completed)
        self.session.put.assert_not_called()
        self.assertFalse(self.publisher.initialized)


class ConfigurationTests(unittest.TestCase):
    def test_icon_mode_cli_default_and_explicit_modes(self):
        base = ["santa_tracker.py", "--mode", "tcp", "--host", "tak.example.com"]
        with patch("sys.argv", base):
            self.assertEqual(tracker.parse_args().icon_mode, "base64")
            self.assertFalse(tracker.parse_args().no_mission_iconset)
        with patch("sys.argv", base + ["--no-mission-iconset"]):
            self.assertTrue(tracker.parse_args().no_mission_iconset)
        for mode in tracker.ICON_MODES:
            with patch("sys.argv", base + ["--icon-mode", mode]):
                self.assertEqual(tracker.parse_args().icon_mode, mode)
        with patch("sys.argv", base + ["--icon-mode", "invalid"]), self.assertRaises(SystemExit):
            tracker.parse_args()
        with patch("sys.argv", base + ["--icon-mode", "hybrid"]), self.assertRaises(SystemExit):
            tracker.parse_args()
        with patch("sys.argv", base + ["--hybrid-order", "iconset-first"]), self.assertRaises(SystemExit):
            tracker.parse_args()

    def test_ca_cli_and_interactive_options(self):
        base = ["santa_tracker.py", "--mode", "tls", "--host", "tak.example.com"]
        for flag in ("--capass", "-capass"):
            with patch("sys.argv", base + ["--cafile", "ca.p12", flag, "password"]):
                args = tracker.parse_args()
                self.assertEqual(args.capass, "password")
                self.assertEqual(tracker.build_sender_from_args(args).capass, "password")
        for extra in (["--capass", "pw"], ["--cafile", "ca.pem", "--capass", "pw"]):
            with patch("sys.argv", base + extra), self.assertRaises(SystemExit):
                tracker.parse_args()
        with patch("sys.argv", base):
            args = tracker.parse_args()
            self.assertIsNone(args.cafile)
            self.assertFalse(args.insecure)
        with patch("builtins.input", return_value="ca.PFX"), patch.object(tracker, "getpass", return_value="pw"):
            self.assertEqual(tracker.prompt_ca_bundle(), ("ca.PFX", "pw"))
        with patch("builtins.input", return_value=""), patch.object(tracker, "getpass") as password:
            self.assertEqual(tracker.prompt_ca_bundle(), (None, None))
            password.assert_not_called()


    def test_santa_team_cli_and_interactive_opt_out(self):
        base = ["santa_tracker.py", "--mode", "tcp", "--host", "tak.example.com"]
        with patch("sys.argv", base):
            self.assertFalse(tracker.parse_args().no_santa_team)
        with patch("sys.argv", base + ["--no-santa-team"]):
            self.assertTrue(tracker.parse_args().no_santa_team)
        with patch("builtins.input", side_effect=["1", "", "iconset", "n", "", "", "", "", "", ""]):
            self.assertTrue(tracker.prompt_runtime_config().no_santa_team)

    def test_export_iconset_exits_without_connecting(self):
        with patch("sys.argv", ["santa_tracker.py", "--export-iconset", "test.zip"]), \
                patch.object(Path, "write_bytes") as write, \
                patch.object(tracker, "build_sender_from_args") as sender:
            tracker.main()
        write.assert_called_once_with(tracker.build_iconset_archive())
        sender.assert_not_called()

    def test_separate_stream_and_api_ports(self):
        with patch("sys.argv", ["santa_tracker.py", "--mode", "tcp", "--host", "tak.example.com",
                                "--port", "8095", "--mission", "Santa 2026", "--p12file", "client.p12"]):
            args = tracker.parse_args()
        self.assertEqual(args.port, 8095)
        self.assertEqual(args.mission_url, "https://tak.example.com:8443")

    def test_mission_requires_cert_and_https_origin(self):
        base = ["santa_tracker.py", "--mode", "tcp", "--host", "tak.example.com", "--mission", "Santa"]
        for tail in ([], ["--certfile", "client.pem", "--mission-url", "http://tak.example.com"]):
            with patch("sys.argv", base + tail), self.assertRaises(SystemExit):
                tracker.parse_args()

    def test_explicit_mission_groups_and_missing_mission_validation(self):
        base = ["santa_tracker.py", "--mode", "tcp", "--host", "tak.example.com", "--certfile", "client.pem"]
        groups = ["--mission-group", "Santa", "--mission-group", "Family"]
        with patch("sys.argv", base + ["--mission", "Santa 2026"] + groups):
            self.assertEqual(tracker.parse_args().mission_group, ["Santa", "Family"])
        with patch("sys.argv", base + groups), self.assertRaises(SystemExit):
            tracker.parse_args()

    def test_preflight_does_not_need_route(self):
        result = Mock()
        result.json.return_value = {"now": TAKEOFF - MINUTE, "takeoff": TAKEOFF, "duration": MINUTE}
        with patch.object(tracker.requests, "get", return_value=result) as get:
            lat, lon, alt, _, _, route, _ = tracker.get_santa_location_and_route()
        get.assert_called_once()
        self.assertEqual((lat, lon, alt), (tracker.NORTH_POLE_LAT, tracker.NORTH_POLE_LON, 0))
        self.assertEqual(route, [])


class CaBundleTests(unittest.TestCase):
    def setUp(self):
        try:
            from cryptography import x509
            from cryptography.hazmat.primitives import hashes, serialization
            from cryptography.hazmat.primitives.asymmetric import rsa
            from cryptography.hazmat.primitives.serialization import pkcs12
        except ImportError:
            self.skipTest("cryptography required for PKCS#12 integration tests")
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.p12 = Path(self.temp.name) / "trust.p12"
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "Santa test CA")])
        now = datetime.now(timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                .public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=1))
                .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
                .sign(key, hashes.SHA256()))
        self.cert_pem = cert.public_bytes(serialization.Encoding.PEM)
        self.p12.write_bytes(pkcs12.serialize_key_and_certificates(
            None, None, None, [cert], serialization.BestAvailableEncryption(b"capassword")))
        self.pem = Path(self.temp.name) / "ca.pem"
        self.pem.write_bytes(self.cert_pem)

    def test_certificate_only_pkcs12_extracts_and_cleans_up(self):
        with ExitStack() as stack:
            path = Path(tracker.resolve_ca_bundle(str(self.p12), "capassword", stack))
            self.assertEqual(path.read_bytes(), self.cert_pem)
            self.assertEqual(tracker.resolve_ca_bundle(str(self.pem), None, stack), str(self.pem))
        self.assertFalse(path.exists())
        with self.assertRaises(ValueError):
            tracker.materialize_ca_p12_to_pem(self.p12, "wrong")

    def test_tls_context_accepts_pem_and_pkcs12_and_default_trust(self):
        for path, password, insecure in ((str(self.pem), None, False),
                                         (str(self.p12), "capassword", False),
                                         (None, None, False), (None, None, True)):
            sender = tracker.TlsSender("localhost", 8089, None, path, None, None, insecure, capass=password)
            sender._build_context()
            self.assertEqual(sender.ctx.verify_mode, ssl.CERT_NONE if insecure else ssl.CERT_REQUIRED)
            if path:
                self.assertIn(ssl.PEM_cert_to_DER_cert(self.cert_pem.decode()), sender.ctx.get_ca_certs(binary_form=True))
            elif not insecure:
                self.assertTrue(sender.ctx.check_hostname)
            sender.close()

    def test_mission_session_uses_ca_bundle_until_exit(self):
        base = ["santa_tracker.py", "--mode", "tcp", "--host", "tak.example.com",
                "--mission", "Santa TEST", "--certfile", "client.pem", "--no-mission-iconset"]
        for flags, expected in (([], True), (["--insecure"], False), (["--cafile", str(self.pem)], str(self.pem))):
            with patch("sys.argv", base + flags), ExitStack() as stack:
                publisher = tracker.open_mission_publisher(tracker.parse_args(), stack)
                self.assertEqual(publisher.session.verify, expected)
        with patch("sys.argv", base + ["--cafile", str(self.p12), "--capass", "capassword"]), ExitStack() as stack:
            publisher = tracker.open_mission_publisher(tracker.parse_args(), stack)
            path = Path(publisher.session.verify)
            self.assertEqual(path.read_bytes(), self.cert_pem)
        self.assertFalse(path.exists())


class LiveTests(unittest.TestCase):
    def run_tick(self, minutes, mission=None, offset=0, state=None, icon_mode="base64",
                 no_santa_team=False):
        args = argparse.Namespace(time_offset=offset, verbose=False, interval=10, icon_mode=icon_mode,
                                  no_santa_team=no_santa_team)
        now = TAKEOFF + minutes * MINUTE
        info = {"now": now - offset * 1000, "takeoff": TAKEOFF, "duration": 7 * MINUTE}
        position = tracker.santa_pos_from_route({"destinations": ROUTE}, now, TAKEOFF)
        sender = Mock()
        with patch.object(tracker, "get_santa_location_and_route", return_value=(*position, ROUTE, info)):
            tracker.run_once(sender, args, mission, state)
        return [ET.fromstring(c.args[0]) for c in sender.send.call_args_list]

    def test_whole_second_timestamps_and_neutral_delivery_markers(self):
        stamp = datetime(2026, 12, 24, 10, 0, 1, 987654, tzinfo=timezone.utc)
        self.assertEqual(tracker.iso_z(stamp), "2026-12-24T10:00:01Z")
        for minutes in (-1, 2.5, 3.5, 7):
            for event in self.run_tick(minutes):
                for attr in ("time", "start", "stale"):
                    self.assertRegex(event.get(attr), r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
                if event.get("uid") == tracker.NEXT_UUID:
                    self.assertEqual(event.get("type"), "a-u-G")
        for mode in tracker.ICON_MODES:
            visit = visits(3)[0]
            visit = {**visit, "arrival": visit["arrival"] + 987, "departure": visit["departure"] + 999}
            event = read_package(tracker.build_delivery_package([visit], mode))[0]
            self.assertEqual(event.get("type"), "a-n-G")
            self.assertEqual(len(event.findall("detail/usericon")), 1)
            for attr in ("time", "start", "stale"):
                self.assertRegex(event.get(attr), r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

    def test_live_ticks_use_icon_mode_without_changing_destination_pin(self):
        for mode in ("iconset", "standard"):
            mission = Mock()
            state = {}
            arrived = self.run_tick(2.5, mission, state=state, icon_mode=mode)
            departed = self.run_tick(3, mission, state=state, icon_mode=mode)
            for events, filename in ((arrived, "santa-delivering.png"), (departed, "santa-east.png")):
                custom = events[0].find("detail/usericon")
                if mode == "iconset":
                    self.assertEqual(custom.get("iconsetpath"), f"{tracker.ICONSET_UID}/Santa/{filename}")
                else:
                    self.assertIsNone(custom)
                self.assertEqual(events[1].find("detail/usericon").get("iconsetpath"), tracker.STOCK_ICON_PATH)
            self.assertEqual(arrived[1].find("detail/color").get("argb"), "-256")
            self.assertEqual(departed[1].find("detail/color").get("argb"), "-65536")
            self.assertEqual(mission.sync.call_args_list[0].args[0], [])
            self.assertEqual(mission.sync.call_args_list[1].args[0], visits(3))


    def test_live_only_three_fixed_uids_and_no_counts(self):
        mission = Mock()
        first = self.run_tick(3.5, mission)
        second = self.run_tick(5.5, mission)
        for events in (first, second):
            self.assertEqual([e.get("uid") for e in events],
                             [tracker.SANTA_UUID, tracker.NEXT_UUID, tracker.RB_UUID])
            self.assertEqual(events[2].find("detail/rangeUID").get("value"), tracker.NEXT_UUID)
            self.assertNotIn("presents", ET.tostring(events[0]).decode().lower())
        self.assertNotEqual(first[1].find("point").get("lat"), second[1].find("point").get("lat"))
        self.assertEqual(len(mission.sync.call_args_list[0].args[0]), 1)
        self.assertEqual(len(mission.sync.call_args_list[1].args[0]), 2)

    def test_end_and_preflight_clear_next_and_arrow(self):
        for minute in (-1, 7):
            mission = Mock()
            events = self.run_tick(minute, mission)
            self.assertEqual(events[0].get("uid"), tracker.SANTA_UUID)
            self.assertEqual(events[0].find("detail/usericon").get("iconsetpath"),
                             tracker.custom_icon_path("santa-south.png", "base64"))
            self.assertEqual([e.find("detail/link").get("uid") for e in events[1:]],
                             [tracker.RB_UUID, tracker.NEXT_UUID])
            if minute < 0:
                mission.sync.assert_called_once_with([])
            else:
                self.assertEqual(len(mission.sync.call_args.args[0]), 2)

    def test_live_santa_icon_follows_bearing_without_changing_other_markers(self):
        # Synthetic Alpha -> Bravo leg is eastward, including exact departure.
        for minutes in (3, 3.5):
            events = self.run_tick(minutes)
            self.assertEqual(events[0].find("detail/usericon").get("iconsetpath"),
                             tracker.custom_icon_path("santa-east.png", "base64"))
            self.assertIsNone(events[0].find("detail/color"))
            self.assertEqual(events[0].find("detail/__group").attrib, {"role": "Santa Claus", "name": "Red"})
            self.assertFalse(events[1].find("detail/usericon").get("iconsetpath").startswith("base64://"))
            self.assertIsNone(events[2].find("detail/usericon"))

    def test_live_team_is_only_on_santa_and_opt_out_preserves_icons(self):
        for minutes in (-1, 2.5, 3.5, 7):
            for no_team in (False, True):
                mission = Mock()
                events = self.run_tick(minutes, mission, icon_mode="iconset", no_santa_team=no_team)
                self.assertEqual(events[0].find("detail/__group") is None, no_team)
                self.assertIsNotNone(events[0].find("detail/usericon"))
                for event in events[1:]:
                    self.assertIsNone(event.find("detail/__group"))
                for visit in mission.sync.call_args.args[0]:
                    self.assertIsNone(ET.fromstring(tracker.build_delivery_cot(visit, "iconset")).find("detail/__group"))

    def test_live_delivery_holds_yellow_pin_and_only_publishes_present_on_departure(self):
        mission = Mock()
        state = {}
        approaching = self.run_tick(1.9, mission, state=state)
        arrived = self.run_tick(2, mission, state=state)
        during = self.run_tick(2.9, mission, state=state)
        self.assertEqual(len(arrived), 3)
        self.assertEqual(arrived[1].get("uid"), approaching[1].get("uid"))
        self.assertEqual(arrived[1].find("point").attrib, approaching[1].find("point").attrib)
        self.assertEqual(approaching[1].find("detail/color").get("argb"), "-65536")
        for events in (arrived, during):
            self.assertEqual(events[0].get("uid"), tracker.SANTA_UUID)
            self.assertEqual(events[0].find("detail/usericon").get("iconsetpath"),
                             tracker.custom_icon_path("santa-delivering.png", "base64"))
            self.assertIsNone(events[0].find("detail/color"))
            self.assertEqual(events[1].find("detail/color").get("argb"), "-256")
            self.assertEqual(events[1].find("point").attrib, approaching[1].find("point").attrib)
        self.assertEqual(arrived[2].get("type"), "t-x-d-d")
        self.assertEqual(arrived[2].find("detail/link").get("uid"), tracker.RB_UUID)
        self.assertEqual(len(during), 2)
        self.assertTrue(all(call.args[0] == [] for call in mission.sync.call_args_list))
        departed = self.run_tick(3, mission, state=state)
        self.assertEqual([e.get("uid") for e in departed], [tracker.SANTA_UUID, tracker.NEXT_UUID, tracker.RB_UUID])
        self.assertEqual(departed[0].find("detail/usericon").get("iconsetpath"),
                         tracker.custom_icon_path("santa-east.png", "base64"))
        self.assertEqual(departed[1].find("detail/color").get("argb"), "-65536")
        self.assertNotEqual(departed[1].find("point").get("lat"), arrived[1].find("point").get("lat"))
        finished = mission.sync.call_args.args[0][0]
        self.assertEqual(finished, visits(3)[0])
        self.assertTrue(finished["complete"])
        self.assertNotIn(finished["uid"], [event.get("uid") for event in departed])

    def test_restart_during_delivery_with_history_does_not_publish_active_stop(self):
        mission = Mock()
        events = self.run_tick(4.5, mission)
        self.assertEqual(events[0].find("detail/usericon").get("iconsetpath"),
                         tracker.custom_icon_path("santa-delivering.png", "base64"))
        self.assertEqual(events[1].find("point").get("lat"), "42.000000")
        self.assertEqual(events[1].find("detail/color").get("argb"), "-256")
        self.assertEqual(events[2].find("detail/link").get("uid"), tracker.RB_UUID)
        mission.sync.assert_called_once_with(visits(3))

    def test_live_delivery_sprite_works_without_mission(self):
        events = self.run_tick(2.5)
        self.assertEqual(events[0].find("detail/usericon").get("iconsetpath"),
                         tracker.custom_icon_path("santa-delivering.png", "base64"))
        self.assertEqual(events[1].find("detail/color").get("argb"), "-256")

    def test_error_does_not_leak_history_and_offset_matches(self):
        mission = Mock()
        mission.sync.side_effect = requests.Timeout()
        events = self.run_tick(3.1, mission, offset=-40)
        self.assertEqual(len(events), 3)
        self.assertEqual(len(mission.sync.call_args.args[0]), 1)

    def test_no_mission_never_uploads_history(self):
        self.assertEqual(len(self.run_tick(5.5)), 3)


if __name__ == "__main__":
    unittest.main()
