"""Read HUATO temperature exports stored as tab-separated text."""
from __future__ import annotations

import csv
import io
import re
from datetime import datetime

import pandas as pd

from core.excel import open_excel

from core.importing import normalize_measurements


_CHANNEL = re.compile(r"(T[1-9]\d*)-(?:Temp\(oC\)|oC|°C)$", re.IGNORECASE)


def _channel_names(headers) -> list[str]:
    matches = [_CHANNEL.fullmatch(str(column).strip()) for column in headers]
    if not matches or any(match is None for match in matches):
        return []
    channels = [match.group(1).upper() for match in matches if match is not None]
    if len(set(channels)) != len(channels):
        raise ValueError("La cabecera HUATO repite identificadores de canal.")
    return channels


def huato_header(data: bytes) -> list[str] | None:
    """Recognize the export by its content without guessing from its extension."""
    try:
        lines = data.split(b"\n", 4)[:4]
        rows = [line.rstrip(b"\r").decode("utf-8-sig").split("\t") for line in lines]
    except UnicodeDecodeError:
        return None
    if len(rows) != 4 or [row[0] for row in rows[:3]] != [
        "Logger Name:", "Serial Number:", "Logs Amount:",
    ]:
        return None
    return rows[3] if rows[3][:3] == ["SN", "DATE", "TIME"] else None


def read_huato(data: bytes) -> tuple[pd.DataFrame, dict]:
    header = huato_header(data)
    if header is None:
        raise ValueError("La cabecera no corresponde a una exportación HUATO reconocida.")
    rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig")), delimiter="\t"))
    channels = _channel_names(header[3:])
    if not channels:
        raise ValueError("Los canales HUATO deben incluir su identificador y la unidad °C.")
    if any(len(row) != 2 for row in rows[:3]):
        raise ValueError("Los metadatos del archivo HUATO están incompletos.")
    source = [row for row in rows[4:] if row]
    if any(len(row) != len(header) for row in source):
        raise ValueError("Hay filas HUATO con un número de columnas distinto a la cabecera.")
    expected = int(rows[2][1])
    if expected < 1 or len(source) != expected:
        raise ValueError(f"El HUATO declara {expected} registros y contiene {len(source)}.")
    frame = pd.DataFrame(source, columns=header[:3] + channels)
    return frame, {"instrumento": rows[0][1], "serie": rows[1][1], "canales": channels}


def read_huato_workbook(file: io.BytesIO, filename: str) -> tuple[pd.DataFrame, dict] | None:
    """Recognize a copy saved as a real Excel workbook by its HUATO table."""
    candidates = []
    with open_excel(file) as workbook:
        for sheet in workbook.sheet_names:
            preview = workbook.parse(sheet, header=None, nrows=25)
            for row_index, row in preview.iterrows():
                cells = row.dropna().tolist()
                if [str(value).strip().upper() for value in cells[:3]] != ["SN", "DATE", "TIME"]:
                    continue
                channels = _channel_names(cells[3:])
                if channels:
                    candidates.append((sheet, row_index, row.dropna().index.tolist(), channels, preview))
        if not candidates:
            return None
        if len(candidates) > 1:
            raise ValueError("El libro contiene varias tablas HUATO. Guarda cada tabla en un archivo aparte.")
        sheet, row_index, columns, channels, preview = candidates[0]
        frame = workbook.parse(sheet, header=None, skiprows=row_index + 1)
    frame = frame.reindex(columns=columns)
    frame = frame.dropna(how="all")
    frame.columns = ["SN", "DATE", "TIME", *channels]
    frame["DATE"] = frame["DATE"].map(
        lambda value: value.date().isoformat() if isinstance(value, datetime) else value
    )
    metadata = {}
    for row in preview.iloc[:row_index].itertuples(index=False, name=None):
        if len(row) >= 2 and pd.notna(row[1]):
            metadata[str(row[0]).strip().lower()] = row[1]
    count = metadata.get("logs amount:")
    if count is not None and float(count) != len(frame):
        raise ValueError(f"El HUATO declara {count} registros y contiene {len(frame)}.")
    if frame.empty:
        raise ValueError("La tabla HUATO no contiene registros.")
    return frame, {
        "instrumento": str(metadata.get("logger name:", filename)),
        "serie": str(metadata.get("serial number:", "")),
        "canales": channels,
    }


def huato_measurements(frame: pd.DataFrame, metadata: dict, prefix: str = ""):
    channels = metadata["canales"]
    readings = frame.melt(id_vars=["DATE", "TIME"], value_vars=channels,
                          var_name="canal", value_name="temperatura")
    if prefix.strip():
        readings["canal"] = prefix.strip() + " " + readings["canal"]
    result, diagnostics = normalize_measurements(
        readings, time_col="DATE", hour_col="TIME", sensor_col="canal",
        temp_col="temperatura", date_format="%Y-%m-%d %H:%M:%S",
    )
    diagnostics["lecturas_por_canal"] = len(frame)
    return result, {**metadata, **diagnostics}
