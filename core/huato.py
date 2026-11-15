"""Read HUATO temperature exports stored as tab-separated text."""
from __future__ import annotations

import csv
import io
import re

import pandas as pd

from core.importing import normalize_measurements


_CHANNEL = re.compile(r"(T[1-9]\d*)-(?:Temp\(oC\)|oC|°C)$", re.IGNORECASE)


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
    channel_matches = [_CHANNEL.fullmatch(column) for column in header[3:]]
    if not channel_matches or any(match is None for match in channel_matches):
        raise ValueError("Los canales HUATO deben incluir su identificador y la unidad °C.")
    channels = [match.group(1).upper() for match in channel_matches]
    if len(set(channels)) != len(channels):
        raise ValueError("La cabecera HUATO repite identificadores de canal.")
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
