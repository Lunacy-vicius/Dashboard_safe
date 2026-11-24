"""Use the installed Excel readers consistently for imports and previews."""
from __future__ import annotations

import io
from pathlib import Path

import pandas as pd


class ExcelDependencyError(ImportError):
    """The selected Excel reader is missing or incompatible with pandas."""


def open_excel(file) -> pd.ExcelFile:
    """Choose XLS/XLSX readers by file content, regardless of the filename."""
    if isinstance(file, (bytes, bytearray)):
        data = bytes(file)
    elif hasattr(file, "getvalue"):
        data = file.getvalue()
    else:
        data = Path(file).read_bytes()
    if data.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        engine, dependency = "xlrd", "xlrd>=2.0.2"
    elif data.startswith(b"PK\x03\x04"):
        engine, dependency = "openpyxl", "openpyxl>=3.1.5"
    else:
        engine, dependency = None, "xlrd>=2.0.2 y openpyxl>=3.1.5"
    try:
        return pd.ExcelFile(io.BytesIO(data), engine=engine)
    except ImportError as exc:
        raise ExcelDependencyError(
            f"El lector Excel requiere {dependency} en el Python que ejecuta la app. "
            "Detén Streamlit, ejecuta python -m pip install --upgrade -r requirements.txt "
            f"en la carpeta del proyecto y vuelve a iniciarlo. Detalle: {exc}"
        ) from exc
