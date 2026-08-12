#!/usr/bin/env python3
"""Self-check for the TP3x byte layout and the advertisement merge.

  docker run --rm thermopro-ble python test_decode.py

Worth having because the offsets are counter-intuitive and cannot be checked
against a live sensor on demand. `mfr` is the raw AD type 0xFF payload, and the
2-byte "company ID" at the front is NOT skipped: temperature is read from
mfr[1:3], straddling the company ID's high byte, because ThermoPro packs real
payload into that field. Anyone "fixing" that will break every reading.
"""
import struct
import unittest

import app


def tp_payload(temp_c: float, humidity: int, battery_value: int, pad: int = 0xAB) -> bytes:
    """Build a manufacturer-data payload the way a TP3x emits one."""
    return (
        bytes([pad])
        + struct.pack("<h", round(temp_c * 10))
        + bytes([humidity, battery_value, 0x00])
    )


class TestDecode(unittest.TestCase):
    def test_typical_room(self):
        got = app.decode_thermopro("TP358 (ABCD)", tp_payload(21.5, 48, 2))
        self.assertEqual(got, {"battery_pct": 100, "temperature_c": 21.5, "humidity_pct": 48})

    def test_negative_temperature(self):
        got = app.decode_thermopro("TP358 (ABCD)", tp_payload(-5.3, 71, 1))
        self.assertEqual(got["temperature_c"], -5.3)
        self.assertEqual(got["humidity_pct"], 71)
        self.assertEqual(got["battery_pct"], 50)

    def test_battery_levels(self):
        self.assertEqual(app.decode_thermopro("TP358", tp_payload(20, 50, 0))["battery_pct"], 1)
        self.assertEqual(app.decode_thermopro("TP358", tp_payload(20, 50, 1))["battery_pct"], 50)
        self.assertEqual(app.decode_thermopro("TP358", tp_payload(20, 50, 2))["battery_pct"], 100)

    def test_battery_value_three_reports_nothing(self):
        # Upstream's BATTERY_VALUE_TO_LEVEL has no entry for 3, so neither do we.
        self.assertNotIn("battery_pct", app.decode_thermopro("TP358", tp_payload(20, 50, 3)))

    def test_all_ff_temperature_still_reports_battery(self):
        got = app.decode_thermopro("TP358", b"\xab\xff\xff\xff\x02\x00")
        self.assertEqual(got, {"battery_pct": 100})
        self.assertNotIn("temperature_c", got)

    def test_short_payload_rejected(self):
        self.assertIsNone(app.decode_thermopro("TP358", b"\xab\xd7\x00\x30"))

    def test_company_id_is_not_skipped(self):
        # Guard the exact trap: skipping 2 bytes reads humidity as temperature.
        payload = tp_payload(21.5, 48, 2)
        self.assertEqual(struct.unpack("<h", payload[1:3])[0], 215)
        self.assertNotEqual(struct.unpack("<h", payload[2:4])[0], 215)


class TestRealCapture(unittest.TestCase):
    """Captured off the air on an Unraid host, sensor sitting on the case.

    C4:7E:0D:A6:8C:F9 at -100 dBm, advertising a SHORT name (AD type 0x08):
      0201060e085450333538532028384346392908ffc2250127221b01
    Note the model is TP358S, not TP358 - it still matches the TP35 prefix, and
    the reading is warm/dry because the sensor was on a server's exhaust.
    """

    PAYLOAD = bytes.fromhex("c2250127221b01")
    NAME = "TP358S (8CF9)"

    def test_decodes_real_advertisement(self):
        got = app.decode_thermopro(self.NAME, self.PAYLOAD)
        self.assertEqual(got, {"battery_pct": 100, "temperature_c": 29.3, "humidity_pct": 39})

    def test_short_name_variant_matches_prefix(self):
        self.assertTrue(self.NAME.startswith(app.NAME_PREFIXES))
        self.assertTrue(self.NAME.startswith("TP3"))

    def test_full_advertisement_parses_to_the_same_reading(self):
        raw = bytes.fromhex("0201060e085450333538532028384346392908ffc2250127221b01")
        ad = app.parse_ad(raw)
        self.assertEqual(ad[0x08][0].decode(), self.NAME)
        self.assertEqual(ad[0xFF][0], self.PAYLOAD)
        store = app.Store()
        store.observe("C4:7E:0D:A6:8C:F9", ad[0x08][0].decode(), ad[0xFF][0], -100)
        reading = store.snapshot_sensors()[0]
        self.assertEqual(reading["temperature_c"], 29.3)
        self.assertEqual(reading["humidity_pct"], 39)
        self.assertEqual(reading["model"], "TP358S")


class TestStoreMerge(unittest.TestCase):
    def setUp(self):
        self.store = app.Store()

    def test_decodes_when_name_and_data_arrive_together(self):
        self.store.observe("AA:BB:CC:DD:EE:FF", "TP358 (1234)", tp_payload(19.8, 55, 2), -61)
        sensors = self.store.snapshot_sensors()
        self.assertEqual(len(sensors), 1)
        self.assertEqual(sensors[0]["temperature_c"], 19.8)
        self.assertEqual(sensors[0]["humidity_pct"], 55)
        self.assertEqual(sensors[0]["model"], "TP358")

    def test_decodes_when_name_arrives_in_a_later_report(self):
        # Real capture order: ADV_IND carries manufacturer data with no name,
        # the SCAN_RSP that follows carries the name with no manufacturer data.
        mac = "AA:BB:CC:DD:EE:FF"
        self.store.observe(mac, "", tp_payload(19.8, 55, 2), -61)
        self.assertEqual(self.store.snapshot_sensors(), [])
        self.store.observe(mac, "TP358 (1234)", b"", -61)
        sensors = self.store.snapshot_sensors()
        self.assertEqual(len(sensors), 1)
        self.assertEqual(sensors[0]["temperature_c"], 19.8)

    def test_non_thermopro_is_listed_but_not_decoded(self):
        self.store.observe("11:22:33:44:55:66", "X5J-UK-RJA0826A", b"", -98)
        self.assertEqual(self.store.snapshot_sensors(), [])
        self.assertEqual(len(self.store.snapshot_devices()), 1)
        self.assertFalse(self.store.snapshot_devices()[0]["looks_thermopro"])

    def test_metrics_render_with_a_reading(self):
        self.store.observe("AA:BB:CC:DD:EE:FF", "TP358 (1234)", tp_payload(21.5, 48, 2), -61)
        original, app.STORE = app.STORE, self.store
        try:
            text = app.render_metrics()
        finally:
            app.STORE = original
        self.assertIn('thermopro_temperature_celsius{mac="AA:BB:CC:DD:EE:FF"', text)
        self.assertIn("21.5", text)
        self.assertIn("thermopro_humidity_percent", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
