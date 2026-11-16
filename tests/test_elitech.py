import io
import sys
import unittest
from datetime import date, datetime, time
from unittest.mock import patch

from openpyxl import Workbook

from core.io import list_tabs, load_elitech_export, read_tab


def export(sheet_name, headings, rows, marker=None, preamble_rows=0):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = sheet_name
    if marker:
        sheet.append([marker])
    for index in range(preamble_rows):
        sheet.append([f"Resumen {index}"])
    sheet.append(headings)
    for row in rows:
        sheet.append(row)
    file = io.BytesIO()
    file.name = "S11.xlsx"
    workbook.save(file)
    return file


class ElitechTests(unittest.TestCase):
    def test_lista_header_after_preamble_and_comma_decimal(self):
        file = export(
            "Lista", ["No.", "Tiempo", "Temperatura°C", "Humedad%RH"],
            [[1, "13/11/2026 09:00:23", "23,5", "46,2"]],
            preamble_rows=38,
        )
        data, meta = load_elitech_export(file)
        self.assertEqual(meta["fila_encabezados"], 39)
        self.assertEqual(data["sensor"].unique().tolist(), ["S11"])
        self.assertEqual(data["timestamp"].iloc[0], datetime(2026, 11, 13, 9, 0, 23))
        self.assertEqual(data.set_index("variable")["value"].to_dict(), {"temp_C": 23.5, "rh_pct": 46.2})

    def test_excel_split_dates_fahrenheit_and_temperature_only(self):
        file = export(
            "Records", ["No.", "Date", "Time", "Temperature (℉)"],
            [[1, date(2026, 11, 13), time(9, 0, 23), 77]],
            marker="ElitechLog",
        )
        data, meta = load_elitech_export(file)
        self.assertEqual(data["timestamp"].iloc[0], datetime(2026, 11, 13, 9, 0, 23))
        self.assertEqual(meta["unidad_temperatura_origen"], "°F")
        self.assertEqual(data["value"].tolist(), [25.0])

    def test_preview_uses_workbook_content_when_xlsx_is_named_xls(self):
        original_time = "13/11/2026 09:00:23"
        file = export(
            "Lista", ["No.", "Tiempo", "Temperatura°C"],
            [[1, original_time, 23.257], [2, "13/11/2026 09:01:23", 23.156]],
        )
        file.name = "S12.xls"
        with patch.dict(sys.modules, {"xlrd": None}):
            self.assertEqual(list_tabs(file), ["Lista"])
            preview = read_tab(file, "Lista", nrows=1)
            data, _ = load_elitech_export(file)

        self.assertEqual(preview.columns.tolist(), ["No.", "Tiempo", "Temperatura°C"])
        self.assertEqual(preview.iloc[0].tolist(), [1, original_time, 23.257])
        self.assertEqual(data["sensor"].unique().tolist(), ["S12"])
        self.assertEqual(data["value"].tolist(), [23.257, 23.156])

    def test_unknown_sheet_and_unspecified_unit_are_not_guessed(self):
        rows = [[datetime(2026, 11, 13, 9), 77]]
        self.assertIsNone(load_elitech_export(export("General", ["Time", "Temperature °F"], rows)))
        with self.assertRaisesRegex(ValueError, "no indica"):
            load_elitech_export(export("List", ["Time", "Temperature"], rows))
