import base64
import datetime as dt
import hashlib
import io
import json
import zipfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from openpyxl import load_workbook
from PIL import Image as PILImage

from core.reporting import (
    PROJECT_SHEET, SessionReport, build_excel_report, extract_project_from_excel,
)


def source_project():
    source = (
        "Logger Name:\tSynthetic\r\nSerial Number:\tTest\r\nLogs Amount:\t3\r\n"
        "SN\tDATE\tTIME\tT1-oC\tT2-oC\tT3-oC\r\n"
        "1\t2026-03-04\t10:00:00\t20\t19\t22\r\n"
        "2\t2026-03-04\t10:01:00\t20\t20\t24\r\n"
        "3\t2026-03-04\t10:02:00\t20\t21\t26\r\n"
    ).encode()
    return {
        "format": "perfiles-termicos", "version": 1,
        "files": [{"name": "huato.xls", "data": base64.b64encode(source).decode(),
                   "sha256": hashlib.sha256(source).hexdigest()}],
        "settings": {
            "t_low": 17.0, "t_high": 30.0, "display_decimals": 2,
            "stats_sensors_sel": ["T1", "T2"], "stats_reference_sensor": "T1",
            "dash_sensors_sel": ["T2", "T3"],
            "sensor_positions": {"T1": 1, "T2": 2, "T3": 3},
        },
    }


class WorkbookExportTests(unittest.TestCase):
    def test_values_dates_excel_rounding_and_raw_precision(self):
        capture = SessionReport()
        frame = pd.DataFrame({"Sensor": ["T1", "T2", "T3"],
                              "Fecha": pd.to_datetime(["2026-01-01"]*3),
                              "Resultado": [2.675, -1.475, float("nan")],
                              "N": [1, 2, 3]})
        capture.add_table("summary", "Estadísticos", "Estadísticos", frame)
        capture.add_table("raw", "Datos sin filtro", "Dataloggers", frame, raw=True)
        wb = load_workbook(io.BytesIO(build_excel_report(capture, decimals=2)))
        self.assertEqual(wb["Estadísticos"]["D8"].value, 2.68)
        self.assertEqual(wb["Estadísticos"]["D9"].value, -1.48)
        self.assertIsNone(wb["Estadísticos"]["D10"].value)
        self.assertEqual(wb["Datos sin filtro"]["D8"].value, 2.675)
        self.assertIsInstance(wb["Estadísticos"]["C8"].value, dt.datetime)
        self.assertEqual(wb["Estadísticos"]["E8"].number_format, "0")
        self.assertEqual(wb["Estadísticos"]["D8"].number_format, "0.00")
        self.assertFalse(wb["Estadísticos"].sheet_view.showGridLines)
        self.assertEqual(wb["Estadísticos"].freeze_panes, "C8")
        self.assertEqual(wb["Estadísticos"]["B8"].font.name, "Arial")

    def test_png_bytes_and_embedded_project_survive_export_exactly(self):
        image = io.BytesIO()
        PILImage.new("RGB", (20, 10), "navy").save(image, "PNG")
        png = image.getvalue()
        capture = SessionReport()
        capture.add_image("graph", "Perfil térmico", "Dashboard", png)
        project = json.dumps(source_project(), ensure_ascii=False).encode()
        data = build_excel_report(capture, project_bytes=project)
        self.assertEqual(extract_project_from_excel(data), project)
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            images = [name for name in archive.namelist() if name.startswith("xl/media/")]
            self.assertEqual(len(images), 1)
            self.assertEqual(archive.read(images[0]), png)
        wb = load_workbook(io.BytesIO(data))
        self.assertEqual(wb[PROJECT_SHEET].sheet_state, "veryHidden")
        self.assertEqual(wb.active.title, "Informe")

    def test_large_tables_split_instead_of_truncating(self):
        capture = SessionReport()
        capture.add_table("values", "Datos", "Dataloggers", pd.DataFrame({"Lectura": range(7)}))
        with patch("core.reporting.MAX_DATA_ROWS", 3):
            data = build_excel_report(capture)
        wb = load_workbook(io.BytesIO(data))
        tables = [ws for ws in wb if ws.title.startswith("Datos")]
        self.assertEqual([ws.max_row-7 for ws in tables], [3, 3, 1])
        self.assertEqual([row[0] for ws in tables for row in ws.iter_rows(
            min_row=8, min_col=2, max_col=2, values_only=True)], list(range(7)))

    def test_text_identifiers_are_not_executed_as_excel_formulas(self):
        capture = SessionReport()
        capture.add_table("a", "Sensores", "Dataloggers",
                          pd.DataFrame({"Sensor": ['=HYPERLINK("https://example.org")', "0012"]}))
        wb = load_workbook(io.BytesIO(build_excel_report(capture)))
        self.assertEqual(wb["Sensores"]["B8"].data_type, "s")
        self.assertEqual(wb["Sensores"]["B9"].value, "0012")

    def test_report_without_backup_is_readable_but_not_importable_as_project(self):
        capture = SessionReport()
        capture.add_table("empty", "Datos", "Sesión", pd.DataFrame(columns=["Sensor", "Valor"]))
        data = build_excel_report(capture)
        with self.assertRaisesRegex(ValueError, "no contiene"):
            extract_project_from_excel(data)

    def test_changes_in_selection_figures_and_values_change_fingerprint(self):
        capture = SessionReport()
        frame = pd.DataFrame({"Sensor": ["T1"], "Resultado": [2.0]})
        capture.add_table("a", "Resultados", "Estadísticos", frame)
        original = capture.fingerprint(b"project", decimals=2)
        self.assertEqual(capture.fingerprint(b"project", decimals=2), original)
        self.assertNotEqual(capture.fingerprint(b"project", decimals=1), original)
        frame.loc[0, "Resultado"] = 3.
        # A later mutation of the source frame cannot alter an already captured table.
        self.assertEqual(capture.fingerprint(b"project", decimals=2), original)
        capture.add_table("a", "Resultados", "Estadísticos", frame)
        self.assertNotEqual(capture.fingerprint(b"project", decimals=2), original)

    def test_long_and_colliding_sheet_names_are_unique_and_valid(self):
        capture = SessionReport()
        for i in range(2):
            capture.add_table(str(i), "Datos / con nombre: extenso y duplicado " * 2,
                              "Dataloggers", pd.DataFrame({"Valor": [i]}))
        wb = load_workbook(io.BytesIO(build_excel_report(capture)))
        self.assertEqual(len(set(wb.sheetnames)), 3)
        self.assertTrue(all(len(name) <= 31 for name in wb.sheetnames))

    def test_tampered_restore_payload_is_rejected(self):
        data = build_excel_report(SessionReport(), project_bytes=b'{"test":"ok"}')
        wb = load_workbook(io.BytesIO(data))
        wb[PROJECT_SHEET]["B2"] = '{"test":"changed"}'
        output = io.BytesIO()
        wb.save(output)
        with self.assertRaisesRegex(ValueError, "dañado"):
            extract_project_from_excel(output.getvalue())


class ExcelReportInterfaceTests(unittest.TestCase):
    def app(self, project=None):
        from streamlit.testing.v1 import AppTest
        app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=45)
        project = source_project() if project is None else project
        app.session_state["_project_browser_bridge"] = {
            "event": {"token": "load", "operation": "load", "ok": True,
                      "content": json.dumps(project)},
        }
        return app.run()

    def test_full_report_matches_separate_dashboard_and_statistics_selections(self):
        app = self.app()
        self.assertFalse(app.exception)
        self.assertIn("5) Informe Excel", [tab.label for tab in app.tabs])
        self.assertFalse(any("Reporte PDF" in tab.label for tab in app.tabs))
        app.button(key="_excel_generate").click().run()
        self.assertFalse(app.exception)
        data = app.session_state["_excel_export"]["data"]
        wb = load_workbook(io.BytesIO(data))
        self.assertEqual(wb["Estadísticos temperatura"]["B8"].value, "T1")
        self.assertEqual(wb["Estadísticos temperatura"]["B9"].value, "T2")
        self.assertEqual(wb["Estadísticos temperatura"]["C10"].value, 6)
        self.assertEqual(wb["Resumen Dashboard temperatura"]["B8"].value, "T2")
        self.assertEqual(wb["Resumen Dashboard temperatura"]["B9"].value, "T3")
        equipment = {row[0]: row[3] for row in wb["Caracterización del equipo"].iter_rows(
            min_row=8, min_col=2, max_col=6, values_only=True)}
        self.assertEqual(equipment["Punto más estable (temporal)"], "T2")
        self.assertEqual(equipment["Punto más estable (espacial)"], "T2")
        self.assertEqual(extract_project_from_excel(data), json.dumps(
            json.loads(extract_project_from_excel(data)), ensure_ascii=False, sort_keys=True,
            allow_nan=False).encode())
        app.run()
        self.assertFalse(app.exception)
        self.assertIn("_excel_export", app.session_state)
        app.multiselect(key="stats_sensors_sel").set_value(["T2", "T3"]).run()
        self.assertFalse(app.exception)
        self.assertNotIn("_excel_export", app.session_state)

    def test_filter_preserves_unfiltered_data_and_project_restores_the_analysis(self):
        app = self.app()
        # Two of three instants remain. Native form values are tested through the saved filter.
        app.session_state["perfil_fechas"] = (
            pd.Timestamp("2026-03-04 10:01"), pd.Timestamp("2026-03-04 10:02"))
        app.run()
        app.button(key="_excel_generate").click().run()
        self.assertFalse(app.exception)
        data = app.session_state["_excel_export"]["data"]
        wb = load_workbook(io.BytesIO(data))
        self.assertEqual(wb["Datos sin filtro"].max_row-7, 9)
        self.assertEqual(wb["Datos analizados"].max_row-7, 6)
        restored = json.loads(extract_project_from_excel(data))
        self.assertEqual(restored["settings"]["stats_sensors_sel"], ["T1", "T2"])
        self.assertEqual(restored["settings"]["stats_reference_sensor"], "T1")
        app.sidebar.button(key="_project_clear_button").click().run()
        self.assertFalse(app.exception)
        app.session_state["_project_browser_ready"] = False
        app.session_state["_project_browser_bridge"] = {
            "event": {"token": "restore_excel", "operation": "load", "ok": True,
                      "content": extract_project_from_excel(data).decode()}}
        app.run()
        self.assertFalse(app.exception)
        self.assertEqual(len(app.session_state["df_long"]), 6)
        self.assertEqual(app.session_state["stats_reference_sensor"], "T1")


    def test_mixed_humidity_and_conagua_are_exported_without_preview_truncation(self):
        from test_testo_and_mixed import testo_export
        project = source_project()
        source = testo_export(instrument="TEST-TH", rows=[
            ["04/03/2026 10:00:00", 21.0, 48.0],
            ["04/03/2026 10:01:00", 21.2, 49.0],
            ["04/03/2026 10:02:00", 21.4, 51.0],
        ]).getvalue()
        project["files"].append({"name": "Testo.xlsx", "data": base64.b64encode(source).decode(),
                                 "sha256": hashlib.sha256(source).hexdigest()})
        project["settings"].update({"stats_sensors_sel": ["T1", "TEST-TH"],
                                    "dash_sensors_sel": ["T2", "T3", "TEST-TH"]})
        monthly = pd.DataFrame([
            {"entidad": "CIUDAD DE MEXICO", "year": year, "month": month,
             "periodo": pd.Timestamp(year, month, 1), "t_min_c": 10.+month/10,
             "t_mean_c": 20.+month/10, "t_max_c": 30.+month/10, "precip_mm": 30.+month}
            for year in [1991, 1992, 2026] for month in range(1, 13)
        ])
        project["smn_monthly"] = monthly.to_json(orient="table", date_format="iso", index=False)
        app = self.app(project)
        self.assertFalse(app.exception)
        app.button(key="_excel_generate").click().run()
        self.assertFalse(app.exception)
        data = app.session_state["_excel_export"]["data"]
        wb = load_workbook(io.BytesIO(data))
        self.assertEqual(wb["Estadísticos humedad"]["B8"].value, "TEST-TH")
        self.assertEqual(wb["CONAGUA datos mensuales"].max_row-7, 36)
        self.assertEqual(wb["Climatología y temporadas"].max_row-7, 12)
        restored = json.loads(extract_project_from_excel(data))
        self.assertEqual(len(restored["files"]), 2)
        self.assertIn("smn_monthly", restored)
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            self.assertEqual(len([n for n in archive.namelist() if n.startswith("xl/media/")]), 7)
