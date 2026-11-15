import io
import unittest
from datetime import date, datetime, time

from openpyxl import Workbook

from core.io import load_elitech_export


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

    def test_unknown_sheet_and_unspecified_unit_are_not_guessed(self):
        rows = [[datetime(2026, 11, 13, 9), 77]]
        self.assertIsNone(load_elitech_export(export("General", ["Time", "Temperature °F"], rows)))
        with self.assertRaisesRegex(ValueError, "no indica"):
            load_elitech_export(export("List", ["Time", "Temperature"], rows))
