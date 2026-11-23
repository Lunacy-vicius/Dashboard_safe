import io
import unittest

import pandas as pd
from openpyxl import Workbook

from core.dataloggers import read_logger_files
from core.profile_statistics import align_temperatures, descriptive_statistics
from core.stats import sensor_summary
from core.testo import TestoExportError, is_testo_report, load_testo_export
from test_elitech import export


def testo_export(*, instrument='VAH-TH-014', serial='TEST-SERIAL', headings=None, rows=None,
                 sheets=1, filename='Informe.xlsx'):
    workbook = Workbook()
    for index in range(sheets):
        sheet = workbook.active if index == 0 else workbook.create_sheet()
        sheet.title = f'Tabla {index + 1}'
        sheet.append([f'Nombre del instrumento: {instrument}'])
        sheet.append(['Canales de medición: 2'])
        sheet.append([f'SN {serial}'])
        sheet.append(headings or ['Fecha/hora', 'Temperatura [°C]', 'Humedad Relativa [%Hr]'])
        for row in (rows if rows is not None else [
            ['14/11/2026 11:14:31 a. m.', 22.25, 50.0],
            ['14/11/2026 11:19:31 a. m.', 23.25, 52.0],
        ]):
            sheet.append(row)
    file = io.BytesIO()
    file.name = filename
    workbook.save(file)
    return file


def huato_export(filename='huato.xls', serial='HUATO-SERIAL'):
    data = (
        f'Logger Name:\tHUATO\r\nSerial Number:\t{serial}\r\nLogs Amount:\t2\r\n'
        'SN\tDATE\tTIME\tT1-oC\tT2-oC\r\n'
        '1\t2026-11-14\t11:14:31\t20\t21\r\n'
        '2\t2026-11-14\t11:19:31\t21\t22\r\n'
    )
    file = io.BytesIO(data.encode())
    file.name = filename
    return file


class TestoTests(unittest.TestCase):
    def test_comsoft_table_after_summary_preserves_serial_dates_and_column_order(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = 'Sheet1'
        for row in [
            ['Nombre del instrumento: LOGGER-3'],
            ['Hora de inicio: 21/11/2026 11:55:00 a. m.', None, 'Mínimo', 'Máximo', 'Promedio'],
            ['Hora de fin: 21/11/2026 12:00:00 p. m.', 'Humedad Relativa [%Hr]', 60, 70, 65],
            ['Canales de medición: 2', 'Temperatura [°C]', 4, 7, 5.5],
            ['Vista med.: 2'],
            ['SN EXAMPLE-3\n'],
        ]:
            sheet.append(row)
        sheet.append(['id', 'Fecha-Hora', 'Humedad Relativa[%Hr]', 'Temperatura[°C]'])
        sheet.append([1, '21/11/2026 11:55:00 a. m.', '60,0', '4,0'])
        sheet.append([2, '21/11/2026 12:00:00 p. m.', '70,0', '7,0'])
        file = io.BytesIO()
        workbook.save(file)
        frame, meta = load_testo_export(file.getvalue(), 'S3')
        self.assertEqual(meta['instrumento'], 'LOGGER-3')
        self.assertEqual(meta['serie'], 'EXAMPLE-3')
        self.assertEqual(meta['fila_encabezados'], 7)
        self.assertEqual(meta['filas_origen'], 2)
        self.assertEqual(meta['mediciones_excluidas'], 0)
        self.assertEqual(frame.timestamp.max(), pd.Timestamp('2026-11-21 12:00:00'))
        self.assertEqual(frame.loc[frame.variable.eq('temp_C'), 'value'].tolist(), [4, 7])
        self.assertEqual(frame.loc[frame.variable.eq('rh_pct'), 'value'].tolist(), [60, 70])
        markers = '\n'.join(['Nombre del instrumento:', 'Canales de medición:', 'Vista med.:']).encode('utf-16le')
        self.assertTrue(is_testo_report(markers))

    def test_table_uses_instrument_identity_both_variables_and_original_seconds(self):
        file = testo_export(filename='Informe.xls')
        frame, meta = load_testo_export(file.getvalue(), 'Informe')
        self.assertEqual(set(frame.sensor), {'VAH-TH-014'})
        self.assertEqual(set(frame.variable), {'temp_C', 'rh_pct'})
        self.assertEqual(frame.timestamp.min(), pd.Timestamp('2026-11-14 11:14:31'))
        self.assertEqual(meta['serie'], 'TEST-SERIAL')
        self.assertEqual(meta['mediciones_excluidas'], 0)
        self.assertEqual(meta['filas_origen'], 2)
        self.assertEqual(frame.loc[frame.variable.eq('temp_C'), 'value'].tolist(), [22.25, 23.25])

    def test_split_dates_and_decimal_comma_keep_temperature_separate_from_dew_point(self):
        file = testo_export(
            headings=['Fecha', 'Hora', 'Temperatura [°F]', 'Punto de rocío [°C]', 'Humedad relativa [%Hr]'],
            rows=[['14/11/2026', '04:14:31 p. m.', '77,0', 10, '55,5']],
        )
        frame, meta = load_testo_export(file.getvalue(), 'Informe')
        self.assertEqual(frame.timestamp.min(), pd.Timestamp('2026-11-14 16:14:31'))
        self.assertEqual(frame.set_index('variable').value.to_dict(), {'temp_C': 25.0, 'rh_pct': 55.5})
        self.assertEqual(meta['unidad_temperatura_origen'], '°F')

    def test_summary_is_recognized_without_using_statistics_as_measurements(self):
        file = testo_export(
            headings=['', 'Mínimo', 'Máximo', 'Promedio'],
            rows=[['Humedad Relativa [%Hr]', 22.3, 99.9, 69.732], ['Temperatura [°C]', 5.5, 38.3, 31.642]],
        )
        with self.assertRaisesRegex(TestoExportError, 'resumen/gráfica'):
            load_testo_export(file.getvalue(), 'Informe')

    def test_ambiguous_tables_and_missing_units_are_reported(self):
        with self.assertRaisesRegex(TestoExportError, 'varias tablas'):
            load_testo_export(testo_export(sheets=2).getvalue(), 'Informe')
        file = testo_export(headings=['Fecha/hora', 'Temperatura', 'Humedad Relativa [%Hr]'])
        with self.assertRaisesRegex(TestoExportError, 'indicar °C o °F'):
            load_testo_export(file.getvalue(), 'Informe')

    def test_invalid_sample_requires_review_and_duplicate_rows_remain_detectable(self):
        file = testo_export(rows=[['14/11/2026 11:14:31', 22, 50], ['14/11/2026 11:14:31', 'OVER', 51]])
        frame, meta = load_testo_export(file.getvalue(), 'Informe')
        self.assertEqual(meta['mediciones_excluidas'], 1)
        self.assertEqual(meta['claves_duplicadas'], 2)
        self.assertEqual(len(frame), 3)

    def test_declared_count_blocks_a_truncated_export(self):
        file = testo_export(headings=['Vista med.: 3'],
                            rows=[['Fecha/hora', 'Temperatura [°C]'], ['14/11/2026 11:14:31', 22]])
        with self.assertRaisesRegex(TestoExportError, 'declara 3 registros y la tabla contiene 1'):
            load_testo_export(file.getvalue(), 'Informe')


class MixedLoggerTests(unittest.TestCase):
    def files(self):
        elitech = export('Lista', ['Tiempo', 'Temperatura°C', 'Humedad%RH'], [
            ['14/11/2026 11:14:31', 24.0, 49.0], ['14/11/2026 11:19:31', 25.0, 50.0],
        ])
        elitech.name = 'T1.xlsx'
        return [testo_export(instrument='T1'), huato_export(), elitech]

    def test_three_brands_form_one_profile_with_stable_distinct_sensor_names(self):
        files = self.files()
        records = read_logger_files(files)
        self.assertTrue(all('error' not in record for record in records), records)
        data = pd.concat([record['datos'] for record in records], ignore_index=True)
        self.assertEqual(set(data.marca), {'Testo', 'HUATO', 'Elitech'})
        self.assertEqual(len(data), 12)
        self.assertEqual(data.sensor.nunique(), 4)
        self.assertFalse(data.duplicated(['timestamp', 'sensor', 'variable']).any())
        self.assertEqual(set(data.loc[data.sensor_origen.eq('T1'), 'marca']), {'Testo', 'HUATO', 'Elitech'})
        self.assertEqual(set(data.archivo_origen), {file.name for file in files})
        temperatures = data[data.variable.eq('temp_C')]
        self.assertEqual(len(align_temperatures(temperatures)[0]), 2)
        summary = descriptive_statistics(temperatures, 18, 30)
        self.assertEqual(summary.iloc[-1]['N'], 8)
        self.assertEqual(len(sensor_summary(data, 'temp_C', 18, 30)), 4)
        reverse = read_logger_files(list(reversed(files)))
        self.assertEqual(
            {r['formato']: sorted(r['datos'].sensor.unique()) for r in records},
            {r['formato']: sorted(r['datos'].sensor.unique()) for r in reverse},
        )

    def test_file_failures_are_isolated_and_reimported_overlaps_stay_visible(self):
        summary = testo_export(headings=['Summary'], rows=[['Mínimo', 20]])
        records = read_logger_files([summary, huato_export()])
        self.assertIn('resumen/gráfica', records[0]['error'])
        self.assertNotIn('error', records[1])
        repeated = read_logger_files([huato_export(), huato_export(filename='another.xls')])
        data = pd.concat([record['datos'] for record in repeated])
        self.assertEqual(data.sensor.nunique(), 2)
        self.assertTrue(data.duplicated(['timestamp', 'sensor', 'variable']).any())
