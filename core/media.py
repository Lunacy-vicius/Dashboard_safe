from __future__ import annotations

from io import BytesIO
from typing import List

from PIL import Image as PILImage
from openpyxl import load_workbook


def extract_images_from_sheet_xlsx(uploaded_file, sheet_name: str) -> List[PILImage.Image]:
    """
    Extrae IMÁGENES embebidas de una hoja en un .xlsx.
    Nota: No renderiza gráficos de Excel (Chart). Sólo imágenes.
    """
    b = uploaded_file.getvalue()
    wb = load_workbook(BytesIO(b), data_only=True)

    if sheet_name not in wb.sheetnames:
        return []

    ws = wb[sheet_name]
    imgs = []

    for img in getattr(ws, "_images", []):
        try:
            data = img._data()  # bytes de la imagen
            pil = PILImage.open(BytesIO(data))
            imgs.append(pil)
        except Exception:
            # si una imagen viene en formato raro o falla el parseo, la saltamos
            continue

    return imgs
