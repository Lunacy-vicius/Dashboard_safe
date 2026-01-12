from __future__ import annotations

import io
import re
from typing import Any

import pandas as pd


# ---------------------------
# Utilidades de archivo
# ---------------------------

def _ext(uploaded_file) -> str:
    name = getattr(uploaded_file, "name", "")
    name = (name or "").lower().strip()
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


def list_tabs(uploaded_file) -> list[str]:
    """
    Devuelve nombres de hojas.
    """
    ext = _ext(uploaded_file)
    buf = _bytes_io(uploaded_file)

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
) -> pd.DataFrame:
    """
    Lee una hoja de Excel (.xls/.xlsx) de forma robusta.
    """
    ext = _ext(uploaded_file)
    buf = _bytes_io(uploaded_file)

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


def infer_and_normalize(df: pd.DataFrame, default_sensor: str = "sensor") -> tuple[pd.DataFrame, dict[str, Any]]:
    """
    Devuelve df_long con columnas:
      timestamp, sensor, variable, value

    Variables:
      - temp_C
      - rh_pct
    """
    meta: dict[str, Any] = {}

    if df is None or df.empty:
        return pd.DataFrame(columns=["timestamp", "sensor", "variable", "value"]), {"reason": "empty"}

    # Limpieza básica: elimina columnas totalmente vacías
    df2 = df.copy()
    df2 = df2.dropna(axis=1, how="all")

    time_col = _find_col(df2, _TIME_CANDIDATES)
    temp_col = _find_col(df2, _TEMP_CANDIDATES)
    rh_col = _find_col(df2, _RH_CANDIDATES)

    meta["time_col"] = time_col
    meta["temp_col"] = temp_col
    meta["rh_col"] = rh_col

    if time_col is None:
        raise ValueError("No pude inferir la columna de tiempo (Tiempo/Fecha/Time).")

    # Parseo tiempo: dayfirst=True por tu formato Dia/Mes/Año
    ts = pd.to_datetime(df2[time_col], errors="coerce", dayfirst=True)

    out_frames = []

    if temp_col is not None:
        v = pd.to_numeric(df2[temp_col], errors="coerce")
        tmp = pd.DataFrame(
            {"timestamp": ts, "sensor": default_sensor, "variable": "temp_C", "value": v}
        )
        out_frames.append(tmp)

    if rh_col is not None:
        v = pd.to_numeric(df2[rh_col], errors="coerce")
        tmp = pd.DataFrame(
            {"timestamp": ts, "sensor": default_sensor, "variable": "rh_pct", "value": v}
        )
        out_frames.append(tmp)

    if not out_frames:
        raise ValueError("No pude inferir columnas de temperatura ni humedad en la hoja de datos.")

    df_long = pd.concat(out_frames, ignore_index=True)
    df_long = df_long.dropna(subset=["timestamp", "value"]).sort_values("timestamp").reset_index(drop=True)

    return df_long, meta
