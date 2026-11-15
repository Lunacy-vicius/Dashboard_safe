from __future__ import annotations

import io
import re
from pathlib import Path
from typing import Any

import pandas as pd

from core.elitech import load_elitech_export as read_elitech_export
from core.huato import huato_header, read_huato, read_huato_workbook


# ---------------------------
# Utilidades de archivo
# ---------------------------

def _ext(uploaded_file) -> str:
    name = getattr(uploaded_file, "name", str(uploaded_file))
    name = (name or "").lower().strip()
    for suffix in (".csv", ".txt", ".tsv"):
        if name.endswith(suffix):
            return suffix
    if name.endswith(".xlsx"):
        return ".xlsx"
    if name.endswith(".xls"):
        return ".xls"
    return ""


def _bytes_io(uploaded_file) -> io.BytesIO:
    """
    Convierte Streamlit UploadedFile (o ruta/bytes) a BytesIO.
    Importante: evita problemas de puntero al reutilizar el archivo.
    """
    if isinstance(uploaded_file, (bytes, bytearray)):
        return io.BytesIO(bytes(uploaded_file))
    if hasattr(uploaded_file, "getvalue"):
        return io.BytesIO(uploaded_file.getvalue())
    # fallback: asume path-like
    with open(uploaded_file, "rb") as f:
        return io.BytesIO(f.read())


def load_huato_export(uploaded_file):
    """Return a parsed HUATO export, or None for a different format."""
    buf = _bytes_io(uploaded_file)
    if huato_header(buf.getvalue()) is not None:
        return read_huato(buf.getvalue())
    if _ext(uploaded_file) in (".xls", ".xlsx"):
        filename = Path(getattr(uploaded_file, "name", str(uploaded_file))).stem
        return read_huato_workbook(buf, filename)
    return None


def load_elitech_export(uploaded_file):
    if _ext(uploaded_file) not in (".xls", ".xlsx"):
        return None
    name = getattr(uploaded_file, "name", str(uploaded_file))
    return read_elitech_export(_bytes_io(uploaded_file), Path(name).stem)



def list_tabs(uploaded_file) -> list[str]:
    """
    Devuelve nombres de hojas.
    """
    ext = _ext(uploaded_file)
    buf = _bytes_io(uploaded_file)

    if huato_header(buf.getvalue()) is not None:
        return ["Datos HUATO"]

    if ext in (".csv", ".txt", ".tsv"):
        return ["Datos"]

    if ext == ".xlsx":
        try:
            import openpyxl  # type: ignore
        except Exception as e:
            raise ImportError("Falta openpyxl para listar hojas en .xlsx") from e
        wb = openpyxl.load_workbook(buf, read_only=True, data_only=True)
        return wb.sheetnames

    if ext == ".xls":
        try:
            import xlrd  # type: ignore
        except Exception as e:
            raise ImportError("Falta xlrd para listar hojas en .xls") from e
        book = xlrd.open_workbook(file_contents=buf.getvalue())
        return book.sheet_names()

    # Si no sé la extensión, intento con pandas (puede fallar)
    try:
        xls = pd.ExcelFile(buf)
        return xls.sheet_names
    except Exception:
        return []


def read_tab(
    uploaded_file,
    sheet_name: str,
    nrows: int | None = None,
    skiprows: int | list[int] | None = None,
    header: int | None = 0,
    sep: str | None = None,
    encoding: str = "utf-8-sig",
) -> pd.DataFrame:
    """
    Lee una hoja de Excel (.xls/.xlsx) de forma robusta.
    """
    ext = _ext(uploaded_file)
    buf = _bytes_io(uploaded_file)

    if huato_header(buf.getvalue()) is not None:
        frame, _ = read_huato(buf.getvalue())
        return frame.head(nrows) if nrows is not None else frame

    if ext in (".csv", ".txt", ".tsv"):
        return pd.read_csv(buf, sep=sep, engine="python", encoding=encoding,
                           header=header, skiprows=skiprows, nrows=nrows)

    if ext == ".xlsx":
        return pd.read_excel(
            buf,
            sheet_name=sheet_name,
            engine="openpyxl",
            nrows=nrows,
            skiprows=skiprows,
            header=header,
        )

    if ext == ".xls":
        return pd.read_excel(
            buf,
            sheet_name=sheet_name,
            engine="xlrd",
            nrows=nrows,
            skiprows=skiprows,
            header=header,
        )

    # fallback: deja que pandas intente elegir engine
    return pd.read_excel(
        buf,
        sheet_name=sheet_name,
        nrows=nrows,
        skiprows=skiprows,
        header=header,
    )


def read_lista_raw(
    uploaded_file,
    start_row_excel: int = 35,
    nrows: int | None = None,
) -> pd.DataFrame:
    """
    Lee la hoja 'Lista' ignorando el resumen superior.
    Asume que los datos crudos comienzan en la fila start_row_excel (1-indexed Excel).

    - Para que pandas tome la fila start_row_excel como encabezado:
      skiprows = start_row_excel - 1
    """
    skip = max(start_row_excel - 1, 0)

    # Intento 1 (lo que tú describes: datos desde fila 35)
    df = read_tab(uploaded_file, "Lista", nrows=nrows, skiprows=skip, header=0)

    # Validación mínima: si no hay columnas útiles, hago fallback
    if df is None or df.empty or len(df.columns) < 2:
        df2 = read_tab(uploaded_file, "Lista", nrows=nrows, skiprows=None, header=0)
        return df2

    # Si no detecto ninguna columna de tiempo típica, también hago fallback
    cols = [str(c).strip().lower() for c in df.columns]
    has_time = any(
        k in " ".join(cols)
        for k in ["tiempo", "time", "timestamp", "fecha", "date"]
    )
    if not has_time:
        df2 = read_tab(uploaded_file, "Lista", nrows=nrows, skiprows=None, header=0)
        return df2

    return df


# ---------------------------
# Normalización (genérica)
# ---------------------------

_TIME_CANDIDATES = [
    "tiempo", "time", "timestamp", "fecha", "date", "datetime", "date time", "fecha y hora"
]

_TEMP_CANDIDATES = [
    "temperatura", "temp", "temperature", "°c", "c°", "c", "temperatura°c", "temperatura c"
]

_RH_CANDIDATES = [
    "humedad", "rh", "%rh", "humidity", "humedad%rh", "hr", "%hr"
]


def _find_col(df: pd.DataFrame, candidates: list[str]) -> str | None:
    cols = list(df.columns)
    norm = {c: str(c).strip().lower() for c in cols}
    for c in cols:
        txt = norm[c]
        for k in candidates:
            if k in txt:
                return c
    return None


def infer_and_normalize(df: pd.DataFrame, default_sensor: str = "sensor"):
    from core.importing import normalize_measurements, suggest_columns
    return normalize_measurements(df, default_sensor, **suggest_columns(df))
