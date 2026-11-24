"""Recognition of timestamped ElitechLog records in Excel workbooks."""
from __future__ import annotations

import re

import pandas as pd

from core.excel import open_excel

from core.importing import label, normalize_measurements


def _compact(value) -> str:
    return re.sub(r"[^a-z0-9%]", "", label(value))


def _temperature_unit(value) -> str | None:
    # Preserve the original degree sign and handle Celsius/Fahrenheit symbols.
    header = str(value).strip().casefold().replace("℃", "°c").replace("℉", "°f")
    if header == "c" or "celsius" in header or re.search(r"°\s*c\b|c\s*°|[(\[]\s*c\s*[)\]]", header):
        return "°C"
    if header == "f" or "fahrenheit" in header or re.search(r"°\s*f\b|f\s*°|[(\[]\s*f\s*[)\]]", header):
        return "°F"
    return None


def _record_columns(row: pd.Series) -> dict | None:
    times, days, hours, temperature, humidity = [], [], [], [], []
    for column, value in row.dropna().items():
        name = _compact(value)
        if name in {"tiempo", "timestamp", "datetime", "fechahora", "fechayhora", "recordtime"}:
            times.append(column)
        elif name in {"fecha", "date"}:
            days.append(column)
        elif name in {"hora", "time"}:
            hours.append(column)
        elif name.startswith(("temp", "temperatura", "temperature")) or name in {"c", "f"}:
            temperature.append((column, _temperature_unit(value)))
        elif name.startswith(("humedad", "humidity")) or name in {"rh", "hr", "%rh", "%hr", "rh%", "hr%"}:
            humidity.append(column)
    if not temperature and not humidity:
        return None
    if len(temperature) > 1 or len(humidity) > 1:
        return None

    if len(days) == len(hours) == 1 and not times:
        time_col, hour_col = days[0], hours[0]
    elif len(times) == 1 and not days and not hours:
        time_col, hour_col = times[0], None
    elif len(hours) == 1 and not days and not times:
        time_col, hour_col = hours[0], None
    else:
        return None

    temp_col, unit = temperature[0] if temperature else (None, "°C")
    return {
        "time_col": time_col,
        "hour_col": hour_col,
        "temp_col": temp_col,
        "rh_col": humidity[0] if humidity else None,
        "temp_unit": unit,
    }


def load_elitech_export(file, sensor_name: str) -> tuple[pd.DataFrame, dict] | None:
    """Read the record table, finding its header rather than assuming a row."""
    with open_excel(file) as workbook:
        candidates = []
        for sheet in workbook.sheet_names:
            preview = workbook.parse(sheet, header=None, nrows=100)
            is_elitech_sheet = _compact(sheet) in {"lista", "list"}
            if not is_elitech_sheet and not any(
                "elitech" in label(value) for value in preview.to_numpy().ravel()
            ):
                continue
            for index, row in preview.iterrows():
                mapping = _record_columns(row)
                if mapping is not None:
                    candidates.append((sheet, index, mapping))
                    break

        if not candidates:
            return None
        if len(candidates) != 1:
            raise ValueError("Encontré varias tablas compatibles con Elitech. Exporta solo una tabla de lecturas por archivo.")
        sheet, index, mapping = candidates[0]
        if mapping["temp_unit"] is None:
            raise ValueError("Elitech: la columna de temperatura no indica °C o °F. Vuelve a exportar el archivo con la unidad visible.")

        readings = workbook.parse(sheet, header=None, skiprows=index + 1)
    columns = [mapping[key] for key in ("time_col", "hour_col", "temp_col", "rh_col")
               if mapping[key] is not None]
    readings = readings.reindex(columns=columns).dropna(how="all")
    parsed, details = normalize_measurements(readings, sensor_name, decimal=",", **mapping)
    return parsed, {**details, "hoja": sheet, "fila_encabezados": index + 1,
                    "unidad_temperatura_origen": mapping["temp_unit"]}
