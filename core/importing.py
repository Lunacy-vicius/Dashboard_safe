"""Explicit, vendor-neutral mapping of exported measurements."""
from __future__ import annotations
import re
import unicodedata
import numpy as np
import pandas as pd


def label(value):
    return unicodedata.normalize('NFKD', str(value)).encode('ascii', 'ignore').decode().lower().strip()


def suggest_columns(df):
    """Only suggest unambiguous columns; the user confirms the mapping."""
    patterns = {
        'time_col': r'^(timestamp|datetime|date time|fecha y hora|fecha/hora|tiempo|time|fecha|date)$',
        'temp_col': r'(temperatur|\btemp\b|°\s*c|\[c\]|\(c\))',
        'rh_col': r'(humedad|humidity|\brh\b|\bhr\b|%rh|%hr)',
        'sensor_col': r'^(sensor|sensor_id|equipo|instrumento)$',
    }
    result = {}
    for key, pattern in patterns.items():
        matches = [c for c in df.columns if re.search(pattern, str(c).lower().strip())]
        result[key] = matches[0] if len(matches) == 1 else None
    return result


def normalize_measurements(df, default_sensor='sensor', *, time_col, temp_col=None,
                           rh_col=None, hour_col=None, sensor_col=None, decimal='.',
                           date_format=None, dayfirst=True, excel_dates=False,
                           temp_unit='°C'):
    if time_col is None or (temp_col is None and rh_col is None):
        raise ValueError('Selecciona fecha/hora y al menos una variable.')
    selected = [c for c in [time_col, hour_col, temp_col, rh_col, sensor_col] if c is not None]
    if len(set(selected)) != len(selected):
        raise ValueError('Cada columna debe tener una sola función.')
    raw_time = df[time_col]
    if hour_col is not None:
        if pd.api.types.is_datetime64_any_dtype(raw_time):
            raw_time = raw_time.dt.strftime('%Y-%m-%d')
        raw_time = raw_time.astype('string').str.strip() + ' ' + df[hour_col].astype('string').str.strip()
    if excel_dates:
        if hour_col is not None:
            raise ValueError('Para fechas seriales Excel usa una sola columna con fecha y hora.')
        ts = pd.to_datetime(pd.to_numeric(raw_time, errors='coerce'), unit='D', origin='1899-12-30', errors='coerce')
    elif pd.api.types.is_numeric_dtype(raw_time):
        raise ValueError('La fecha es numérica: confirma si representa una fecha serial de Excel.')
    elif pd.api.types.is_datetime64_any_dtype(raw_time):
        ts = pd.to_datetime(raw_time, errors='coerce')
    else:
        # ISO dates must not swap month and day under dayfirst=True.
        values = raw_time.astype('string').str.strip()
        iso = values.str.match(r'^\d{4}-\d{2}-\d{2}', na=False)
        ts = pd.to_datetime(values, format=date_format or 'mixed', dayfirst=dayfirst, errors='coerce')
        if not date_format and iso.any():
            ts.loc[iso] = pd.to_datetime(values.loc[iso], format='ISO8601', errors='coerce')
    if not pd.api.types.is_datetime64_any_dtype(ts) or isinstance(ts.dtype, pd.DatetimeTZDtype):
        raise ValueError('Usa fechas en una misma hora local, sin zonas horarias mezcladas.')
    sensors = (df[sensor_col].astype('string').str.strip() if sensor_col is not None
               else pd.Series(str(default_sensor).strip(), index=df.index, dtype='string'))
    sensors = sensors.replace('', pd.NA)
    frames, invalid_values = [], {}
    for col, variable in [(temp_col, 'temp_C'), (rh_col, 'rh_pct')]:
        if col is None:
            continue
        if pd.api.types.is_numeric_dtype(df[col]):
            val = pd.to_numeric(df[col], errors='coerce')
        else:
            text = df[col].astype('string').str.strip()
            text = text.str.replace(r'\s*(°[CFK]|%\s*(RH|HR)?|%|[CFK])\s*$', '', regex=True, case=False)
            if decimal == ',':
                text = text.str.replace(',', '.', regex=False)
            val = pd.to_numeric(text, errors='coerce')
        val = val.replace([np.inf, -np.inf], np.nan).astype(float)
        if variable == 'temp_C':
            if temp_unit == '°F':
                val = (val - 32) * 5 / 9
            elif temp_unit == 'K':
                val = val - 273.15
        invalid_values[variable] = int(val.isna().sum())
        frames.append(pd.DataFrame({'timestamp': ts, 'sensor': sensors, 'variable': variable, 'value': val}))
    result = pd.concat(frames, ignore_index=True)
    invalid = result[['timestamp', 'sensor', 'value']].isna().any(axis=1)
    meta = {'filas_origen': len(df), 'fechas_invalidas': int(ts.isna().sum()),
            'valores_invalidos': invalid_values, 'mediciones_excluidas': int(invalid.sum())}
    result = result.loc[~invalid].sort_values(['timestamp', 'sensor', 'variable']).reset_index(drop=True)
    meta['claves_duplicadas'] = int(result.duplicated(['timestamp', 'sensor', 'variable'], keep=False).sum())
    meta['fuera_rango_fisico'] = int(((result.variable.eq('rh_pct') & ~result.value.between(0, 100)) |
                                     (result.variable.eq('temp_C') & result.value.lt(-273.15))).sum())
    return result, meta
