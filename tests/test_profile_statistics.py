import io
import math
import unittest
from datetime import date, time

import pandas as pd
from openpyxl import Workbook

from core.huato import huato_measurements
from core.io import list_tabs, load_huato_export, read_tab
from core.profile_statistics import (
    align_temperatures,
    descriptive_statistics,
    reference_differences,
    thermal_fluctuation,
    thermal_report,
    thermal_report_detail,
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

    def test_tabulated_huato_is_recognized_with_a_text_extension(self):
        self.xls.name = "huato.tsv"
        self.assertEqual(list_tabs(self.xls), ["Datos HUATO"])
        readings, _ = huato_measurements(*load_huato_export(self.xls))
        self.assertEqual(len(readings), 4)

    def test_workbook_conversion_preserves_temperature_channels_and_native_dates(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(["Logger Name:", "Test logger"])
        sheet.append(["Logs Amount:", 2])
        sheet.append(["SN", "DATE", "TIME", "T9-oC", "T10-oC"])
        sheet.append([1, date(2026, 3, 4), time(10, 1, 24), -68.2, -60.0])
        sheet.append([2, date(2026, 3, 4), time(10, 6, 24), -68.3, -60.1])
        converted = io.BytesIO()
        converted.name = "huato.xlsx"
        workbook.save(converted)
        original, _ = huato_measurements(*load_huato_export(self.xls))
        imported, metadata = huato_measurements(*load_huato_export(converted))
        pd.testing.assert_frame_equal(imported, original)
        self.assertEqual(metadata["mediciones_excluidas"], 0)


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

    def test_report_uses_full_period_for_temporal_statistics_and_aligned_readings_for_reference(self):
        positions = {"T2": 1, "T1": 2}
        summary = descriptive_statistics(self.readings, 10, 20, positions=positions)
        sensors = summary.iloc[:-1]
        fluctuation = thermal_fluctuation(sensors)
        complete, _, _ = align_temperatures(self.readings, 5)
        relative = reference_differences(complete, "T1")
        report, equipment = thermal_report(
            sensors, summary.iloc[-1], fluctuation, relative, positions, {"T2": "Logger 2"},
        )
        first = report.iloc[0]
        self.assertEqual(first["Termorregistrador"], "Logger 2")
        self.assertEqual(first["No. lecturas"], 3)
        self.assertEqual(first["Fuera de rango"], 1)
        self.assertAlmostEqual(first["Gradiente T (°C)"], 8 / math.sqrt(3))
        self.assertAlmostEqual(first["Fluctuación T (°C)"], (first["Media (°C)"] - 14) / math.sqrt(3))
        metrics = equipment.set_index("Indicador")
        self.assertEqual(metrics.loc["Punto caliente", "Sensor"], "T2")
        self.assertEqual(metrics.loc["Punto más estable (espacial)", "Sensor"], "T1")
        self.assertEqual(metrics.loc["Media global", "Resultado (°C)"], 16)
        self.assertAlmostEqual(metrics.loc["Gradiente del sistema", "Resultado (°C)"], first["Media (°C)"] - 11)

        detail = thermal_report_detail(self.readings, report, complete, "T1", 5)
        self.assertEqual(detail["Fecha/hora"].tolist(), sorted(self.readings["timestamp"]))
        self.assertEqual(detail["Diferencia con referencia (°C)"].iloc[3], 8)
        self.assertTrue(pd.isna(detail["Diferencia con referencia (°C)"].iloc[-1]))
        self.assertFalse(pd.isna(detail["Desv. respecto a media (°C)"].iloc[-1]))

        pending, pending_equipment = thermal_report(
            sensors, summary.iloc[-1], fluctuation, None, positions, {},
        )
        self.assertTrue(pending["Gradiente T (°C)"].isna().all())
        self.assertTrue(pending["Fluctuación T (°C)"].notna().all())
        self.assertTrue(pd.isna(pending_equipment.set_index("Indicador").loc["Gradiente T máximo", "Resultado (°C)"]))
