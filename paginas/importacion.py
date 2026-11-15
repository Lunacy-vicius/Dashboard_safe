from pathlib import Path
import streamlit as st
from core.io import list_tabs, load_huato_export, read_tab
from core.huato import huato_measurements
from core.importing import normalize_measurements, suggest_columns


def load_measurements(files):
    frames, diagnostics = [], []
    for i, f in enumerate(files):
        key = f'import::{i}::{f.name}'
        with st.expander(f'Configurar datos: {f.name}', expanded=True):
            try:
                huato = load_huato_export(f)
                if huato is not None:
                    df, metadata = huato
                    sheet = 'Datos HUATO'
                    st.caption(f"HUATO · {metadata['instrumento']} · {', '.join(metadata['canales'])}")
                    st.dataframe(df.head(20), use_container_width=True)
                    prefix = st.text_input(
                        'Prefijo opcional para distinguir canales con el mismo nombre',
                        key=key+'huato_prefix',
                    )
                    result, meta = huato_measurements(df, metadata, prefix)
                else:
                    sheets = list_tabs(f)
                    sheet = st.selectbox('Hoja de datos', sheets,
                                         index=sheets.index('Lista') if 'Lista' in sheets else 0, key=key+'sheet')
                    row = st.number_input('Fila de encabezados (1 = primera fila)', min_value=1,
                                          value=35 if sheet == 'Lista' else 1, step=1, key=key+'row')
                    opts = {}
                    if Path(f.name).suffix.lower() in ('.csv', '.txt', '.tsv'):
                        sep = st.selectbox('Separador', ['Automático', ';', ',', 'Tabulación'], key=key+'sep')
                        opts['sep'] = {'Automático': None, 'Tabulación': '\t'}.get(sep, sep)
                        opts['encoding'] = st.selectbox('Codificación', ['utf-8-sig', 'cp1252', 'utf-16'], key=key+'enc')
                    df = read_tab(f, sheet, skiprows=int(row)-1, **opts)
                    st.dataframe(df.head(20), use_container_width=True)
                    suggested = suggest_columns(df)
                    cols = [None] + list(df.columns)
                    def choose(caption, name):
                        guess = suggested.get(name)
                        return st.selectbox(caption, cols, index=cols.index(guess) if guess in cols else 0,
                                            format_func=lambda x: 'Sin asignar' if x is None else str(x),
                                            key=key+name+str(row)+sheet)
                    time_col = choose('Fecha y hora (o fecha si están separadas)', 'time_col')
                    hour_col = choose('Hora separada (opcional)', 'hour_col')
                    temp_col = choose('Temperatura (selecciona el canal)', 'temp_col')
                    rh_col = choose('Humedad relativa (opcional)', 'rh_col')
                    sensor_col = choose('Identificador de sensor por fila (opcional)', 'sensor_col')
                    sensor = st.text_input('Nombre del sensor si no hay columna de identificadores', Path(f.name).stem, key=key+'sensor')
                    decimal = st.selectbox('Separador decimal', ['.', ','], key=key+'decimal')
                    unit = st.selectbox('Unidad de temperatura de origen', ['°C', '°F', 'K'], key=key+'unit')
                    dayfirst = st.checkbox('Día antes del mes (DD/MM/AAAA)', value=True, key=key+'dayfirst')
                    fmt = st.text_input('Formato de fecha explícito (opcional; ej. %d/%m/%Y %H:%M:%S)', key=key+'fmt')
                    excel_dates = st.checkbox('Fecha/hora numérica serial de Excel (sistema 1900)', key=key+'excel')
                    st.caption('Una columna de temperatura y una de HR por importación. Para varios canales, exporta un archivo por canal o una tabla con identificador de sensor por fila. No se promedian duplicados.')
                    if time_col is None or (temp_col is None and rh_col is None):
                        st.info('Asigna las columnas para analizar este archivo.')
                        continue
                    result, meta = normalize_measurements(df, sensor, time_col=time_col, hour_col=hour_col,
                        temp_col=temp_col, rh_col=rh_col, sensor_col=sensor_col, decimal=decimal,
                        date_format=fmt or None, dayfirst=dayfirst, excel_dates=excel_dates, temp_unit=unit)
                st.write('Diagnóstico de importación', meta)
                st.dataframe(result.head(10), use_container_width=True)
                if meta['claves_duplicadas'] or meta['fuera_rango_fisico']:
                    st.error('Revisa los identificadores, las fechas y las unidades: hay claves duplicadas o valores físicamente imposibles. Archivo excluido del análisis.')
                    continue
                if meta['mediciones_excluidas']:
                    st.warning('Hay fechas, valores o identificadores inválidos. Revisa el archivo original antes de aceptar su exclusión.')
                    if not st.checkbox('Aceptar exclusión de mediciones inválidas', key=key+'accept'+str(meta)):
                        continue
                if not result.empty:
                    frames.append(result)
                    diagnostics.append({'archivo': f.name, 'hoja': sheet, **meta})
            except Exception as e:
                st.error(f'{f.name}: {e}')
    return frames, diagnostics
