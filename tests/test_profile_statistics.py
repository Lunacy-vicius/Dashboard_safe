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
        self.assertEqual(metrics.loc["Punto más estable (espacial)", "Sensor"], "T2")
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


class ReferenceExclusionTests(unittest.TestCase):
    def test_reference_is_only_a_comparator_for_stability(self):
        readings = pd.DataFrame([
            {"timestamp": pd.Timestamp("2026-01-01") + pd.Timedelta(minutes=i),
             "sensor": sensor, "value": value}
            for sensor, values in {"R": [20., 20., 20.], "T1": [19., 20., 21.],
                                   "T2": [22., 24., 26.]}.items()
            for i, value in enumerate(values)
        ])
        summary = descriptive_statistics(readings, 0, 100)
        complete, _, _ = align_temperatures(readings)
        report, equipment = thermal_report(
            summary.iloc[:-1], summary.iloc[-1], thermal_fluctuation(summary.iloc[:-1]),
            reference_differences(complete, "R"), {"R": 1, "T1": 2, "T2": 3}, {}, reference="R",
        )
        report = report.set_index("Sensor")
        equipment = equipment.set_index("Indicador")
        self.assertEqual(report.loc["R", "Gradiente T (°C)"], 0)
        for kind in ["temporal", "espacial"]:
            self.assertEqual(equipment.loc[f"Punto más estable ({kind})", "Sensor"], "T1")
            self.assertEqual(equipment.loc[f"Punto menos estable ({kind})", "Sensor"], "T2")
        self.assertAlmostEqual(report.loc["T1", "Fluctuación T (°C)"], 1 / math.sqrt(3))
        self.assertAlmostEqual(report.loc["T2", "Gradiente T (°C)"], 6 / math.sqrt(3))

    def test_identical_nonreference_point_remains_eligible(self):
        readings = pd.DataFrame({"sensor": ["R", "R", "T1", "T1"],
                                 "timestamp": pd.to_datetime(["2026-01-01", "2026-01-02"] * 2),
                                 "value": [20., 21., 20., 21.]})
        summary = descriptive_statistics(readings, 0, 100)
        complete, _, _ = align_temperatures(readings)
        _, equipment = thermal_report(
            summary.iloc[:-1], summary.iloc[-1], thermal_fluctuation(summary.iloc[:-1]),
            reference_differences(complete, "R"), {"R": 1, "T1": 2}, {}, reference="R",
        )
        point = equipment.set_index("Indicador").loc["Punto más estable (espacial)"]
        self.assertEqual(point["Sensor"], "T1")
        self.assertEqual(point["Resultado (°C)"], 0)


class SelectionInterfaceTests(unittest.TestCase):
    def test_subset_controls_statistics_and_keeps_dashboard_independent(self):
        from streamlit.testing.v1 import AppTest
        script = '''
import streamlit as st
import pandas as pd
from paginas.estadisticos import render
readings = pd.DataFrame([
    {"timestamp": pd.Timestamp("2026-01-01") + pd.Timedelta(minutes=i),
     "sensor": f"T{sensor}", "variable": "temp_C", "value": 20.+sensor+i*sensor}
    for sensor in range(1, 9) for i in range(3)
])
st.session_state["dash_sensors_sel"] = ["T7", "T8"]
render(readings, 0., 100., 0., 100.)
'''
        app = AppTest.from_string(script).run()
        self.assertFalse(app.exception)
        self.assertEqual(app.dataframe[0].value.iloc[-1]["N"], 24)
        app.multiselect[0].set_value(["T1", "T2", "T3"]).run()
        self.assertFalse(app.exception)
        self.assertEqual(app.dataframe[0].value["Sensor"].iloc[:-1].tolist(), ["T1", "T2", "T3"])
        self.assertEqual(app.dataframe[0].value.iloc[-1]["N"], 9)
        app.selectbox(key="stats_reference_sensor").set_value("T1").run()
        table = app.dataframe[2].value.set_index("Indicador")
        self.assertEqual(table.loc["Punto más estable (temporal)", "Sensor"], "T2")
        self.assertEqual(table.loc["Punto más estable (espacial)", "Sensor"], "T2")
        app.multiselect[0].set_value(["T2", "T3"]).run()
        self.assertFalse(app.exception)
        self.assertIsNone(app.selectbox(key="stats_reference_sensor").value)
        self.assertEqual(app.session_state["dash_sensors_sel"], ["T7", "T8"])
        app.multiselect[0].set_value([]).run()
        self.assertFalse(app.exception)
        self.assertEqual(len(app.dataframe), 0)


class ProjectBackupTests(unittest.TestCase):
    def helpers(self):
        import ast
        import base64
        import datetime as dt
        import hashlib
        import json
        import numpy as np
        from pathlib import Path
        from types import SimpleNamespace
        path = Path(__file__).resolve().parents[1] / 'app.py'
        tree = ast.parse(path.read_text(encoding='utf-8'))
        nodes = [node for node in tree.body if (
            isinstance(node, ast.FunctionDef) and node.name.startswith('_project_') and
            node.name not in {'_project_sidebar', '_project_component', '_project_open', '_project_clear'}
        ) or (isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id in {'_PROJECT_KEYS', '_PROJECT_MAX_BYTES'}
            for target in node.targets))]
        namespace = dict(pd=pd, np=np, dt=dt, base64=base64, hashlib=hashlib, json=json,
                         Path=Path, io=io, st=SimpleNamespace(session_state={}))
        exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), 'exec'), namespace)
        return namespace

    def test_backup_roundtrip_preserves_originals_filters_and_selections(self):
        import base64
        import hashlib
        ns = self.helpers()
        state = ns['st'].session_state
        raw = b'SN\tDATE\tTIME\tT1-oC\n'
        state.update({
            '_project_sources': [{'name': 'huato.xls', 'data': base64.b64encode(raw).decode(),
                                  'sha256': hashlib.sha256(raw).hexdigest()}],
            'perfil_fechas': (pd.Timestamp('2026-01-01 10:00'), pd.Timestamp('2026-01-01 11:00')),
            'stats_sensors_sel': ['T1', 'T2'], 'stats_reference_sensor': 'T1',
            'sensor_positions': {'T1': 1, 'T2': 2}, 'rep_var_pair': ('temp_C', 'Temperatura'),
            't_low': 17.0, 'chart_font_size': 11,
        })
        content = ns['_project_snapshot']()
        state.clear()
        ns['_project_restore'](content)
        self.assertEqual(ns['_project_files']()[0].getvalue(), raw)
        self.assertEqual(state['stats_sensors_sel'], ['T1', 'T2'])
        self.assertEqual(state['stats_reference_sensor'], 'T1')
        self.assertEqual(state['perfil_fechas'][0], pd.Timestamp('2026-01-01 10:00'))
        self.assertEqual(state['rep_var_pair'], ('temp_C', 'Temperatura'))
        self.assertEqual(state['profile_upload_set'], ((hashlib.sha256(raw).hexdigest(), 'huato.xls'),))

    def test_damaged_project_does_not_replace_active_profile(self):
        import base64
        import json
        ns = self.helpers()
        state = ns['st'].session_state
        state['t_low'] = 17.0
        content = json.dumps({'format': 'perfiles-termicos', 'version': 1,
                              'files': [{'name': 'huato.xls', 'data': base64.b64encode(b'bad').decode(),
                                         'sha256': 'wrong'}], 'settings': {'t_low': 0.0}}).encode()
        with self.assertRaisesRegex(ValueError, 'dañado'):
            ns['_project_restore'](content)
        self.assertEqual(state['t_low'], 17.0)
        self.assertNotIn('_project_sources', state)
