import io
import unittest
import pandas as pd
from core.importing import normalize_measurements, suggest_columns
from core.io import read_tab, list_tabs

class ImportTests(unittest.TestCase):
    def norm(self, df, **kw):
        return normalize_measurements(df, 'S11', time_col='Fecha', temp_col='Temperatura', **kw)

    def test_wrong_c_column_not_temperature(self):
        df = pd.DataFrame(columns=['Fecha', 'Lectura', 'Temperatura °C', 'Humedad %RH'])
        self.assertEqual(suggest_columns(df)['temp_col'], 'Temperatura °C')

    def test_ambiguous_channels_require_selection(self):
        self.assertIsNone(suggest_columns(pd.DataFrame(columns=['Temp 1', 'Temp 2']))['temp_col'])

    def test_comma_and_split_dates(self):
        df = pd.DataFrame({'Fecha':['15/11/2026'], 'Hora':['13:14:15'], 'Temperatura':['23,4 °C']})
        x, meta = self.norm(df, hour_col='Hora', decimal=',')
        self.assertAlmostEqual(x.value.iloc[0], 23.4)
        self.assertEqual(x.timestamp.iloc[0], pd.Timestamp('2026-11-15 13:14:15'))
        self.assertEqual(x.sensor.iloc[0], 'S11')

    def test_iso_does_not_swap_month(self):
        x, _ = self.norm(pd.DataFrame({'Fecha':['2026-03-04 11:00'], 'Temperatura':[20]}))
        self.assertEqual(x.timestamp.iloc[0].month, 3)

    def test_invalid_reported(self):
        x, m = self.norm(pd.DataFrame({'Fecha':['bad','15/11/2026','16/11/2026'], 'Temperatura':[20,'OVER',22]}))
        self.assertEqual(len(x), 1)
        self.assertEqual(m['mediciones_excluidas'], 2)

    def test_duplicate_retained_and_reported(self):
        x, m = self.norm(pd.DataFrame({'Fecha':['15/11/2026']*2, 'Temperatura':[20,21]}))
        self.assertEqual(len(x), 2)
        self.assertEqual(m['claves_duplicadas'], 2)

    def test_excel_dates_explicit(self):
        df = pd.DataFrame({'Fecha':[46000.5], 'Temperatura':[68]})
        with self.assertRaises(ValueError): self.norm(df)
        x, _ = self.norm(df, excel_dates=True, temp_unit='°F')
        self.assertEqual(x.timestamp.iloc[0].hour, 12)
        self.assertAlmostEqual(x.value.iloc[0], 20)

    def test_sensor_ids_preserved(self):
        x, _ = self.norm(pd.DataFrame({'Fecha':['15/11/2026']*2, 'Temperatura':[20,21], 'Sensor':['S11','S20']}), sensor_col='Sensor')
        self.assertEqual(set(x.sensor), {'S11','S20'})

    def test_csv_semicolon_metadata(self):
        f = io.BytesIO('Modelo TESTO\nFecha;Temperatura\n15/11/2026;23,4\n'.encode()); f.name='test.csv'
        self.assertEqual(list_tabs(f), ['Datos'])
        df = read_tab(f, 'Datos', skiprows=1, sep=';')
        x, _ = self.norm(df, decimal=',')
        self.assertAlmostEqual(x.value.iloc[0],23.4)

    def test_xlsx_arbitrary_sheet(self):
        f = io.BytesIO(); f.name='huato.xlsx'
        with pd.ExcelWriter(f, engine='openpyxl') as writer:
            pd.DataFrame({'Fecha':[pd.Timestamp('2026-11-15')], 'Temperatura':[20]}).to_excel(writer, sheet_name='Registro', index=False, startrow=3)
        self.assertEqual(list_tabs(f), ['Registro'])
        x, _ = self.norm(read_tab(f, 'Registro', skiprows=3))
        self.assertEqual(len(x),1)

    def test_humidity_only(self):
        x, m = normalize_measurements(pd.DataFrame({'Fecha':['15/11/2026'], 'HR':[101]}), time_col='Fecha', rh_col='HR')
        self.assertEqual(x.variable.iloc[0],'rh_pct')
        self.assertEqual(m['fuera_rango_fisico'],1)

    def test_same_column_rejected(self):
        with self.assertRaises(ValueError):
            self.norm(pd.DataFrame({'Fecha':['15/11/2026'], 'Temperatura':[20]}), rh_col='Temperatura')

if __name__ == '__main__': unittest.main()
