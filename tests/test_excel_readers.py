import io
import unittest
from unittest.mock import patch

import pandas as pd

from core.dataloggers import read_logger_files
from core.excel import ExcelDependencyError, open_excel
from core.io import list_tabs, read_tab
from core.testo import TABLE_EXPORT_HELP, TestoExportError, load_testo_export
from test_testo_and_mixed import testo_export


class ExcelReaderTests(unittest.TestCase):
    def test_reader_is_selected_by_content_not_filename_or_pandas_options(self):
        file = testo_export(filename='Tabla.xls')  # XLSX content, deliberately renamed.
        with pd.option_context('io.excel.xlsx.reader', 'calamine'):
            with open_excel(file) as workbook:
                self.assertEqual(workbook.engine, 'openpyxl')
            self.assertEqual(list_tabs(file), ['Tabla 1'])
            self.assertFalse(read_tab(file, 'Tabla 1').empty)
            frame, _ = load_testo_export(file.getvalue(), 'Tabla')
        self.assertEqual(len(frame), 4)

    def test_binary_xls_uses_xlrd_explicitly(self):
        file = io.BytesIO(b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1' + b'example')
        file.name = 'Tabla.xlsx'  # Extension must not override the binary header.
        with patch('core.excel.pd.ExcelFile') as reader:
            open_excel(file)
        self.assertEqual(reader.call_args.kwargs, {'engine': 'xlrd'})
        self.assertEqual(reader.call_args.args[0].getvalue(), file.getvalue())

    def test_missing_dependency_has_same_actionable_error_in_import_and_preview(self):
        file = testo_export()
        problem = ImportError("Pandas requires version '3.1.5' or newer of 'openpyxl'")
        with patch('core.excel.pd.ExcelFile', side_effect=problem):
            for operation in (lambda: open_excel(file), lambda: list_tabs(file),
                              lambda: read_tab(file, 'Tabla 1'),
                              lambda: load_testo_export(file.getvalue(), 'Tabla')):
                with self.assertRaises(ExcelDependencyError) as caught:
                    operation()
                self.assertIn('python -m pip install --upgrade -r requirements.txt', str(caught.exception))
                self.assertIn(str(problem), str(caught.exception))
                self.assertNotIn(TABLE_EXPORT_HELP, str(caught.exception))
            record = read_logger_files([file])[0]
        self.assertIn('openpyxl>=3.1.5', record['error'])

    def test_unreadable_report_retains_technical_cause_without_export_advice(self):
        markers = '\n'.join(['Nombre del instrumento:', 'Canales de medición:', 'Vista med.:'])
        data = b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1' + markers.encode('utf-16le')
        with patch('core.excel.pd.ExcelFile', side_effect=ValueError('example reader failure')):
            with self.assertRaisesRegex(TestoExportError, 'ValueError: example reader failure') as caught:
                load_testo_export(data, 'Tabla')
        self.assertNotIn(TABLE_EXPORT_HELP, str(caught.exception))


if __name__ == '__main__':
    unittest.main()
