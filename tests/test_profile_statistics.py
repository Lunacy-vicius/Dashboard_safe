import io
import math
import unittest

import pandas as pd

from core.huato import huato_measurements
from core.io import list_tabs, load_huato_export, read_tab
from core.profile_statistics import (
    align_temperatures,
    descriptive_statistics,
    reference_differences,
    thermal_fluctuation,
)


class HuatoTests(unittest.TestCase):
    def setUp(self):
        self.xls = io.BytesIO(
            b"Logger Name:\tTest logger\r\nSerial Number:\tSynthetic\r\nLogs Amount:\t2\r\n"
            b"SN\tDATE\tTIME\tT9-oC\tT10-oC\r\n"
            b"1\t2026-03-04\t10:01:24\t-68.2\t-60.0\r\n"
            b"2\t2026-03-04\t10:06:24\t-68.3\t-60.1\r\n"
        )
        self.xls.name = "huato.xls"

    def test_real_header_format_is_previewable_and_preserves_channels(self):
        self.assertEqual(list_tabs(self.xls), ["Datos HUATO"])
        self.assertEqual(len(read_tab(self.xls, "Datos HUATO", nrows=1)), 1)
        result, meta = huato_measurements(*load_huato_export(self.xls))
        self.assertEqual(len(result), 4)
        self.assertEqual(set(result["sensor"]), {"T9", "T10"})
        self.assertEqual(result["value"].to_numpy().dtype.kind, "f")
        channel = result.loc[result["sensor"].eq("T9")]
        self.assertEqual(channel["value"].tolist(), [-68.2, -68.3])
        self.assertEqual(channel["timestamp"].iloc[0], pd.Timestamp("2026-03-04 10:01:24"))
        self.assertEqual(meta["mediciones_excluidas"], 0)

    def test_truncated_export_cannot_be_imported_as_complete(self):
        self.xls.truncate(self.xls.getvalue().find(b"2\t2026-"))
        with self.assertRaisesRegex(ValueError, "declara 2 registros y contiene 1"):
            load_huato_export(self.xls)


class StatisticsTests(unittest.TestCase):
    def setUp(self):
        self.readings = pd.DataFrame({
            "timestamp": pd.to_datetime([
                "2026-01-01 10:00:20", "2026-01-01 10:05:20",
                "2026-01-01 10:00:23", "2026-01-01 10:05:24",
                "2026-01-01 10:10:24",
            ]),
            "sensor": ["T1", "T1", "T2", "T2", "T2"],
            "value": [10.0, 12.0, 14.0, 20.0, 24.0],
        })

    def test_global_uses_individual_readings_and_fluctuation_uses_one_sensor(self):
        result = descriptive_statistics(self.readings, 10, 20)
        global_summary = result.iloc[-1]
        self.assertEqual(global_summary["Promedio"], 16)
        self.assertAlmostEqual(global_summary["σ (N)"], math.sqrt(27.2))
        self.assertAlmostEqual(global_summary["S (N−1)"], math.sqrt(34))
        first = thermal_fluctuation(result.iloc[:-1]).iloc[0]
        self.assertEqual(first["Pico a pico (°C)"], 2)
        self.assertAlmostEqual(first["Semiamplitud 2S (°C)"], 2 * math.sqrt(2))

    def test_alignment_keeps_complete_instants_and_obeys_tolerance(self):
        self.assertTrue(align_temperatures(self.readings)[0].empty)
        only_one, _, _ = align_temperatures(self.readings, 3)
        self.assertEqual(len(only_one), 1)
        complete, skew, candidates = align_temperatures(self.readings, 5)
        self.assertEqual((len(complete), candidates), (2, 3))
        self.assertEqual(skew.tolist(), [3, 4])
        self.assertEqual(complete.mean()["T2"] - complete.mean()["T1"], 6)
        relative = reference_differences(complete, "T1").set_index("Sensor")
        self.assertEqual(relative.loc["T2", "Δ máximo frente a la referencia (°C)"], 8)

    def test_same_sensor_twice_in_one_minute_is_ambiguous(self):
        duplicate = self.readings.iloc[[0]].assign(timestamp=pd.Timestamp("2026-01-01 10:00:24"))
        with self.assertRaisesRegex(ValueError, "más de una lectura por sensor"):
            align_temperatures(pd.concat([self.readings, duplicate]), 5)
