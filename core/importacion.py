from collections import defaultdict
from pathlib import Path

import streamlit as st

from core.huato import huato_measurements
from core.importing import normalize_measurements, suggest_columns
from core.io import list_tabs, load_elitech_export, load_huato_export, read_tab


def _manual_import(f, key):
    sheets = list_tabs(f)
    if not sheets:
        raise ValueError('No se encontraron hojas de datos.')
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
    if time_col is None or (temp_col is None and rh_col is None):
        st.info('Selecciona la fecha y al menos una columna de temperatura o humedad.')
        return None
    data, meta = normalize_measurements(
        df, sensor, time_col=time_col, hour_col=hour_col, temp_col=temp_col,
        rh_col=rh_col, sensor_col=sensor_col, decimal=decimal, date_format=fmt or None,
        dayfirst=dayfirst, excel_dates=excel_dates, temp_unit=unit,
    )
    return data, {**meta, "hoja": sheet}


def _logger_id(metadata, filename):
    return metadata["serie"] or Path(filename).stem


def load_measurements(files):
    frames, diagnostics = [], []
    huato_files, huato_errors = {}, {}
    channel_owners = defaultdict(set)
    for i, f in enumerate(files):
        try:
            detected = load_huato_export(f)
        except Exception as exc:
            huato_errors[i] = exc
            continue
        if detected is not None:
            huato_files[i] = detected
            _, metadata = detected
            identity = _logger_id(metadata, f.name)
            for channel in metadata["canales"]:
                channel_owners[channel].add(identity)

    for i, f in enumerate(files):
        key = f'import::{i}::{f.name}'
        try:
            if i in huato_errors:
                raise huato_errors[i]
            if i in huato_files:
                table, metadata = huato_files[i]
                shared = any(len(channel_owners[ch]) > 1 for ch in metadata["canales"])
                prefix = _logger_id(metadata, f.name) if shared else ""
                result, meta = huato_measurements(table, metadata, prefix)
                meta["hoja"] = "Datos HUATO"
                kind = "HUATO"
            else:
                try:
                    elitech = load_elitech_export(f)
                except ValueError as exc:
                    st.warning(f"{f.name}: {exc}")
                    elitech = None
                if elitech is not None:
                    result, meta = elitech
                    kind = "Elitech · formato reconocido"
                else:
                    with st.expander(f"Formato sin reconocer · {f.name}"):
                        if not st.checkbox("Configurar columnas manualmente", key=key+"manual"):
                            continue
                        manual = _manual_import(f, key)
                        if manual is None:
                            continue
                        result, meta = manual
                        kind = "Importación manual"

            if meta["claves_duplicadas"] or meta["fuera_rango_fisico"]:
                st.error(f"{f.name}: hay marcas repetidas o lecturas fuera del rango físico.")
                continue
            if meta["mediciones_excluidas"]:
                st.warning(f"{f.name}: {meta['mediciones_excluidas']:,} lecturas requieren revisión.")
                if not st.checkbox("Continuar sin las lecturas inválidas", key=key+"accept"+str(meta)):
                    continue
            if result.empty:
                st.error(f"{f.name}: no hay lecturas válidas.")
                continue
            channels = result["sensor"].nunique()
            st.success(f"{kind} · {f.name} · {channels} canales · {len(result):,} lecturas")
            frames.append(result)
            diagnostics.append({"archivo": f.name, "formato": kind, **meta})
        except Exception as exc:
            st.error(f"{f.name}: {exc}")
    return frames, diagnostics
