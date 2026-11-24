"""Read ComSoft measurement tables and identify graphical report exports."""
from __future__ import annotations

import re

import pandas as pd

from core.excel import ExcelDependencyError, open_excel

from core.elitech import _temperature_unit
from core.importing import label, normalize_measurements


TABLE_EXPORT_HELP = (
    "En ComSoft abre la medición, cambia a vista Tabla y exporta las lecturas a Excel, "
    "con una fila por fecha/hora y las columnas de temperatura y humedad."
)


class TestoExportError(ValueError):
    """A recognized ComSoft export that cannot supply usable measurements."""


def is_testo_report(data: bytes) -> bool:
    """Identify ComSoft report headers, including reports with a measurement table."""
    markers = ("Nombre del instrumento:", "Canales de medición:", "Vista med.:")
    return all(any(marker.encode(encoding) in data for encoding in ("utf-16le", "utf-8", "cp1252"))
               for marker in markers)


def _metadata(preview: pd.DataFrame) -> dict[str, str]:
    metadata = {}
    for row in preview.itertuples(index=False, name=None):
        for index, value in enumerate(row):
            if pd.isna(value):
                continue
            text = str(value).strip()
            field, _, content = text.partition(":")
            key = label(field)
            if key in {"nombre del instrumento", "instrument name", "nombre del equipo"}:
                following = row[index + 1] if index + 1 < len(row) else None
                name = content.strip() or (str(following).strip() if pd.notna(following) else "")
                if name:
                    metadata["instrumento"] = name
            serial = re.fullmatch(r"(?:SN|S/N|Serial number)\s*:?\s*([A-Za-z0-9-]+)", text, flags=re.I)
            if serial:
                metadata["serie"] = serial.group(1)
            if key in {"vista med.", "measured values"} and re.fullmatch(r"\d+", content.strip()):
                metadata["lecturas_declaradas"] = content.strip()
    return metadata


def _columns(row: pd.Series) -> dict | None:
    times, dates, hours, temperatures, humidity = [], [], [], [], []
    for column, value in row.dropna().items():
        text = label(value)
        name = re.sub(r"[^a-z0-9%]", "", text)
        if name in {"fechahora", "fechayhora", "datetime", "timestamp", "tiempo", "dateandtime"}:
            times.append(column)
        elif name in {"fecha", "date"}:
            dates.append(column)
        elif name in {"hora", "time"}:
            hours.append(column)
        elif any(term in text for term in ("rocio", "dew", "bulbo", "wet bulb")):
            continue
        elif name.startswith(("temperatur", "temp")) or name in {"c", "f"}:
            temperatures.append((column, _temperature_unit(value)))
        elif name.startswith(("humedad", "humidity", "relativehumidity")) or name in {"%hr", "%rh", "hr%", "rh%"}:
            humidity.append(column)
    if not temperatures and not humidity:
        return None
    if len(temperatures) > 1 or len(humidity) > 1:
        raise TestoExportError("TESTO: hay varios canales sin identificación inequívoca. " + TABLE_EXPORT_HELP)
    if len(times) == 1 and not dates and not hours:
        time_col, hour_col = times[0], None
    elif len(dates) == len(hours) == 1 and not times:
        time_col, hour_col = dates[0], hours[0]
    elif len(dates) + len(hours) == 1 and not times:
        time_col, hour_col = (dates or hours)[0], None
    else:
        return None
    temperature, unit = temperatures[0] if temperatures else (None, "°C")
    if unit is None:
        raise TestoExportError("TESTO: la columna de temperatura debe indicar °C o °F.")
    return {"time_col": time_col, "hour_col": hour_col, "temp_col": temperature,
            "rh_col": humidity[0] if humidity else None, "temp_unit": unit}


def load_testo_export(data: bytes, default_sensor: str) -> tuple[pd.DataFrame, dict] | None:
    """Read identifiable ComSoft tables without turning summary values into samples."""
    if not data.startswith((b"PK\x03\x04", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")):
        return None
    report = is_testo_report(data)
    try:
        workbook = open_excel(data)
    except ExcelDependencyError:
        raise
    except Exception as exc:
        if report:
            raise TestoExportError(
                f"TESTO: no se pudo abrir el archivo Excel. Detalle: {type(exc).__name__}: {exc}"
            ) from exc
        raise
    candidates, metadata, recognized = [], {}, report
    with workbook:
        for sheet in workbook.sheet_names:
            preview = pd.read_excel(workbook, sheet_name=sheet, header=None, nrows=200)
            info = _metadata(preview)
            metadata.update(info)
            cells = [label(value) for value in preview.to_numpy().ravel() if pd.notna(value)]
            sheet_recognized = bool(info.get("instrumento")) and any(
                cell.startswith(("canales de medicion", "measurement channels", "vista med.", "measured values"))
                for cell in cells
            )
            sheet_recognized |= any("testo" in cell or "comsoft" in cell for cell in cells)
            recognized |= sheet_recognized
            if not sheet_recognized and not report:
                continue
            for index, row in preview.iterrows():
                mapping = _columns(row)
                if mapping is not None:
                    candidates.append((sheet, index, mapping))
                    break
        if not recognized:
            return None
        if not candidates:
            identity = metadata.get("instrumento", default_sensor)
            raise TestoExportError(
                f"TESTO · {identity}: el informe contiene resumen/gráfica, sin una tabla de lecturas con fecha/hora. "
                + TABLE_EXPORT_HELP
            )
        if len(candidates) != 1:
            raise TestoExportError("TESTO: se encontraron varias tablas de lecturas. Exporta una tabla por archivo.")
        sheet, index, mapping = candidates[0]
        readings = pd.read_excel(workbook, sheet_name=sheet, header=None, skiprows=index + 1)
    selected = [mapping[key] for key in ("time_col", "hour_col", "temp_col", "rh_col") if mapping[key] is not None]
    readings = readings.reindex(columns=selected).dropna(how="all")
    expected = metadata.get("lecturas_declaradas")
    if expected is not None and int(expected) != len(readings):
        raise TestoExportError(
            f"TESTO: el informe declara {expected} registros y la tabla contiene {len(readings)}. "
            "Exporta la tabla completa del periodo seleccionado.",
        )
    # Spanish ComSoft displays AM/PM with separated letters and punctuation.
    for key in ("time_col", "hour_col"):
        column = mapping[key]
        if column is not None:
            readings[column] = readings[column].map(
                lambda value: re.sub(
                    r"(?i)\b([ap])\s*\.\s*m\s*\.", lambda match: match.group(1).upper() + "M", value,
                ) if isinstance(value, str) else value,
            )
    sensor = metadata.get("instrumento") or (
        "Testo " + metadata["serie"] if metadata.get("serie") else default_sensor
    )
    frame, diagnostics = normalize_measurements(readings, sensor, decimal=",", **mapping)
    return frame, {**metadata, **diagnostics, "hoja": sheet, "fila_encabezados": index + 1,
                   "unidad_temperatura_origen": mapping["temp_unit"]}
