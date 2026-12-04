"""Export the current Streamlit analysis to a self-contained Excel report."""
from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import math
import re
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo
from xml.etree import ElementTree

import numpy as np
import pandas as pd
from openpyxl import Workbook, load_workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.drawing.image import Image
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.workbook.properties import CalcProperties
from openpyxl.writer.theme import theme_xml
from openpyxl.worksheet.page import PageMargins
from openpyxl.worksheet.hyperlink import Hyperlink

from core.number_format import format_excel

MAX_DATA_ROWS = 1_048_568  # Headers occupy rows 1–7; never truncate a table.
PROJECT_SHEET = "_Proyecto_Streamlit"
MAX_PROJECT_BYTES = 64 * 1024 * 1024
HEADER, PALE, INK = "233B50", "EAF0F5", "233B50"
LEFT = Alignment(vertical="center", horizontal="left")
RIGHT = Alignment(vertical="center", horizontal="right")


@dataclass
class TableSnapshot:
    title: str
    section: str
    frame: pd.DataFrame
    raw: bool = False
    note: str = ""


@dataclass
class FigureSnapshot:
    title: str
    section: str
    png: bytes


@dataclass
class SessionReport:
    """Recreated on each rerun so removed data cannot leak into a later report."""
    tables: dict[str, TableSnapshot] = field(default_factory=dict)
    figures: dict[str, FigureSnapshot] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def add_table(self, key, title, section, frame, *, raw=False, note=""):
        frame = frame.copy(deep=True)
        if {"sensor", "min", "mean", "max"}.issubset(frame.columns):
            frame = frame.rename(columns={"sensor": "Sensor", "min": "Mínimo", "mean": "Promedio",
                                          "max": "Máximo", "n": "Lecturas", "n_oos": "Lecturas fuera",
                                          "pct_oos": "% fuera", "mkt_C": "MKT (°C)"})
        elif {"timestamp", "sensor"}.issubset(frame.columns):
            frame = frame.rename(columns={"timestamp": "Fecha/hora", "sensor": "Sensor",
                                          "marca": "Marca", "archivo_origen": "Archivo de origen",
                                          "sensor_origen": "Canal de origen"})
        if frame.index.name or isinstance(frame.index, (pd.DatetimeIndex, pd.MultiIndex)):
            frame = frame.reset_index()
        else:
            frame = frame.reset_index(drop=True)
        self.tables[key] = TableSnapshot(title, section, frame, raw, note)

    def add_image(self, key, title, section, png):
        self.figures[key] = FigureSnapshot(title, section, bytes(png))

    def add_note(self, message):
        if message not in self.notes:
            self.notes.append(message)

    def inventory(self):
        return pd.DataFrame(
            [(t.section, "Tabla", t.title, len(t.frame)) for t in self.tables.values()] +
            [(f.section, "Imagen", f.title, None) for f in self.figures.values()],
            columns=["Sección", "Contenido", "Descripción", "Filas"],
        )

    def fingerprint(self, project_bytes=b"", **options):
        digest = hashlib.sha256(project_bytes)
        digest.update(json.dumps(options, sort_keys=True, ensure_ascii=False).encode())
        for key, table in self.tables.items():
            digest.update(repr((key, table.title, table.section, table.raw, table.note,
                                list(table.frame.columns), list(table.frame.dtypes.astype(str)))).encode())
            frame = table.frame.copy()
            for col in frame.select_dtypes(include=["object"]).columns:
                frame[col] = frame[col].map(lambda v: json.dumps(v, sort_keys=True, default=str)
                                           if isinstance(v, (dict, list, tuple)) else v)
            digest.update(pd.util.hash_pandas_object(frame, index=True).values.tobytes())
        for key, figure in self.figures.items():
            digest.update(repr((key, figure.title, figure.section)).encode())
            digest.update(figure.png)
        digest.update(json.dumps(self.notes, ensure_ascii=False).encode())
        return digest.hexdigest()


def _value(value, *, decimals=None):
    if isinstance(value, (list, tuple, dict, set)):
        return json.dumps(list(value) if isinstance(value, set) else value, ensure_ascii=False, default=str)
    if value is None or pd.isna(value):
        return None
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, (pd.Timestamp, dt.datetime)):
        return pd.Timestamp(value).tz_localize(None).to_pydatetime()
    if isinstance(value, (pd.Timedelta, dt.timedelta)):
        return value.total_seconds()
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return float(format_excel(value, decimals)) if decimals is not None else value
    if isinstance(value, str):
        value = ILLEGAL_CHARACTERS_RE.sub("", value)
        if len(value.encode("utf-16-le")) // 2 > 32767:
            raise ValueError("Hay un texto demasiado largo para una celda de Excel.")
    return value


def _cell(ws, row, column, value, *, font, decimals=None, number_format=None):
    value = _value(value, decimals=decimals)
    cell = ws.cell(row, column, value)
    if isinstance(value, str):
        cell.data_type = "s"  # A sensor named '=...' must never become a formula.
    cell.font = font
    cell.alignment = RIGHT if isinstance(value, (int, float)) else LEFT
    if isinstance(value, (dt.datetime, dt.date)):
        cell.number_format = "dd/mm/yyyy hh:mm:ss" if isinstance(value, dt.datetime) else "dd/mm/yyyy"
    elif isinstance(value, float):
        cell.number_format = number_format or ("0." + "0" * decimals if decimals else "0")
    elif isinstance(value, int) and not isinstance(value, bool):
        cell.number_format = "0"
    return cell


def _sheet(wb, title, section, family, *, name=None, width=8):
    base = re.sub(r"[\\/*?:\[\]]", " ", name or title).strip(" '")[:31] or "Tabla"
    label, index = base, 2
    while label.casefold() in {s.casefold() for s in wb.sheetnames}:
        suffix = f" {index}"
        label, index = base[:31-len(suffix)] + suffix, index + 1
    ws = wb.create_sheet(label)
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 90
    ws.sheet_format.defaultRowHeight = 14
    ws.column_dimensions["A"].width = 2
    for col in range(2, width + 2):
        ws.column_dimensions[get_column_letter(col)].width = 18
    rule = Side(style="thin", color="A9BAC8")
    for col in range(2, width + 2):
        ws.cell(2, col).border = Border(bottom=rule)
    _cell(ws, 2, 2, title, font=Font(name=family, size=14, bold=True, color=INK))
    _cell(ws, 3, 2, ws.title, font=Font(name=family, size=10, color=INK))
    _cell(ws, 5, 2, section, font=Font(name=family, size=10, italic=True, color=INK))
    ws.row_dimensions[2].height = 25
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_LETTER
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_margins = PageMargins(left=.25, right=.25, top=.25, bottom=.25, header=.1, footer=.1)
    return ws


def build_excel_report(capture: SessionReport, *, title="Informe de perfiles térmicos",
                       decimals=2, font_family="Arial", project_bytes=None):
    """A dated snapshot, not a second calculation engine. Raw readings retain precision."""
    if not 0 <= decimals <= 6:
        raise ValueError("Selecciona entre 0 y 6 decimales.")
    wb = Workbook()
    wb.remove(wb.active)
    body = Font(name=font_family, size=10, color=INK)
    wb._named_styles[0].font = body
    theme = ElementTree.fromstring(theme_xml)
    namespace = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
    for role in ("majorFont", "minorFont"):
        theme.find(f".//a:{role}/a:latin", namespace).set("typeface", font_family)
    wb.loaded_theme = ElementTree.tostring(theme, encoding="utf-8")
    wb.calculation = CalcProperties(calcMode="autoNoTable", iterate=True, iterateCount=100, iterateDelta=.001)
    cover = _sheet(wb, title, "Resultados de la sesión al generar el informe", font_family, name="Informe")
    cover.column_dimensions["B"].width = 30
    cover.column_dimensions["C"].width = 32
    cover.column_dimensions["D"].width = 60
    now = dt.datetime.now(ZoneInfo("America/Mexico_City")).replace(tzinfo=None)
    for row, label, value in [(5, "Exportado (Ciudad de México)", now),
                              (6, "Tablas", len(capture.tables)), (7, "Imágenes", len(capture.figures)),
                              (8, "Decimales de resultados", decimals),
                              (9, "Recuperación del proyecto", "Incluida" if project_bytes is not None else "No incluida")]:
        _cell(cover, row, 2, label, font=body)
        _cell(cover, row, 3, value, font=body)
    _cell(cover, 11, 2, "Las tablas son valores de la sesión; las figuras conservan el diseño exportado.", font=body)
    entries = []

    for snapshot in capture.tables.values():
        frame = snapshot.frame
        if len(frame.columns) > 16383:
            raise ValueError(f"La tabla {snapshot.title} excede las columnas admitidas por Excel.")
        for offset in range(0, max(1, len(frame)), MAX_DATA_ROWS):
            chunk = frame.iloc[offset:offset + MAX_DATA_ROWS]
            ws = _sheet(wb, snapshot.title, snapshot.section, font_family, width=max(4, len(frame.columns)))
            if snapshot.note:
                _cell(ws, 5, 2, f"{snapshot.section}. {snapshot.note}",
                      font=Font(name=font_family, size=10, italic=True, color=INK))
            for col, label in enumerate(frame.columns, 2):
                cell = _cell(ws, 7, col, str(label), font=Font(name=font_family, size=10, bold=True, color="FFFFFF"))
                cell.fill = PatternFill("solid", fgColor=HEADER)
                cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
                lengths = [len(str(label)), *[len(str(_value(v))) for v in chunk.iloc[:150, col-2]]]
                ws.column_dimensions[get_column_letter(col)].width = min(44, max(16, max(lengths) + 2))
                if pd.api.types.is_datetime64_any_dtype(frame.iloc[:, col-2]):
                    ws.column_dimensions[get_column_letter(col)].width = 24
            ws.row_dimensions[7].height = 42
            for row, values in enumerate(chunk.itertuples(index=False, name=None), 8):
                for col, value in enumerate(values, 2):
                    cell = _cell(ws, row, col, value, font=body, decimals=None if snapshot.raw else decimals,
                                 number_format="0.###############" if snapshot.raw else None)
                    if isinstance(cell.value, str):
                        width = ws.column_dimensions[get_column_letter(col)].width
                        lines = sum(max(1, math.ceil(len(part) / max(1, width-2)))
                                    for part in cell.value.split("\n"))
                        if lines > 1:
                            cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
                            ws.row_dimensions[row].height = max(ws.row_dimensions[row].height or 14, lines*14)
                if any(str(v) == "Global (todas las lecturas)" for v in values):
                    for cell in ws[row][1:len(values)+1]:
                        cell.fill = PatternFill("solid", fgColor=PALE)
                        cell.font = Font(name=font_family, size=10, bold=True, color=INK)
            last_col = get_column_letter(max(2, len(frame.columns)+1))
            ws.auto_filter.ref = f"B7:{last_col}{max(7, ws.max_row)}"
            ws.freeze_panes = "C8"
            ws.print_title_rows = "1:7"
            ws.print_area = f"B2:{last_col}{max(8, ws.max_row)}"
            entries.append((snapshot.section, ws.title, snapshot.title, len(chunk)))

    # One sheet per image avoids covering tables and allows independent printing.
    for figure in capture.figures.values():
        ws = _sheet(wb, figure.title, figure.section, font_family, width=12)
        for col in range(2, 14):
            ws.column_dimensions[get_column_letter(col)].width = 10
        image = Image(io.BytesIO(figure.png))
        original_width, original_height = image.width, image.height
        image.width = 880
        image.height = original_height * image.width / original_width
        ws.add_image(image, "B7")
        final_row = 7 + math.ceil(image.height / (14 * 96 / 72))
        ws.print_area = f"B2:M{final_row}"
        entries.append((figure.section, ws.title, figure.title, None))

    for col, label in enumerate(["Sección", "Hoja", "Contenido", "Filas"], 2):
        cell = _cell(cover, 13, col, label, font=Font(name=font_family, size=10, bold=True, color="FFFFFF"))
        cell.fill = PatternFill("solid", fgColor=HEADER)
    for row, values in enumerate(entries, 14):
        for col, value in enumerate(values, 2):
            _cell(cover, row, col, value, font=body)
        link_cell = cover.cell(row, 3)
        link_cell.hyperlink = Hyperlink(ref=link_cell.coordinate,
                                       location="'" + values[1].replace("'", "''") + "'!B2")
        cover.cell(row, 3).font = Font(name=font_family, size=10, color="336B87", underline="single")
    row = 16 + len(entries)
    notes = ["El informe contiene el estado actual, no el historial de cambios de filtros.",
             "Los datos sin filtro y analizados conservan su precisión original.",
             "Las celdas vacías representan resultados no disponibles, no ceros.", *capture.notes]
    if project_bytes is not None:
        if len(project_bytes) > MAX_PROJECT_BYTES:
            raise ValueError("El respaldo del proyecto excede 64 MiB.")
        metadata = wb.create_sheet(PROJECT_SHEET)
        metadata.append(["Perfiles térmicos / proyecto", 1, hashlib.sha256(project_bytes).hexdigest()])
        text = project_bytes.decode("utf-8")
        # Excel counts UTF-16 code units; this also fits non-BMP characters.
        for index, start in enumerate(range(0, len(text), 15000)):
            metadata.append([index, text[start:start+15000]])
            metadata.cell(index+2, 2).data_type = "s"
        metadata.sheet_state = "veryHidden"
        for cells in metadata.iter_rows():
            for cell in cells:
                cell.font = body
                cell.alignment = LEFT
        notes.append("Para retomar el análisis, usa Abrir proyecto o informe en la app. Las ediciones de celdas no modifican ese respaldo.")
    for message in notes:
        _cell(cover, row, 2, message, font=body)
        cover.merge_cells(start_row=row, start_column=2, end_row=row, end_column=5)
        cover.cell(row, 2).alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        cover.row_dimensions[row].height = max(14, math.ceil(len(message)/130)*14)
        row += 1
    cover.print_area = f"B2:E{row}"
    wb.active = 0
    output = io.BytesIO()
    wb.save(output)
    return output.getvalue()


def extract_project_from_excel(content: bytes) -> bytes:
    """Read only embedded JSON; Excel formulas and macros are never evaluated."""
    wb = load_workbook(io.BytesIO(content), read_only=True, data_only=False, keep_links=False)
    try:
        if PROJECT_SHEET not in wb.sheetnames:
            raise ValueError("Este Excel no contiene un respaldo de Perfiles térmicos.")
        rows = wb[PROJECT_SHEET].iter_rows(values_only=True)
        header = next(rows, ())
        if len(header) < 3 or header[:2] != ("Perfiles térmicos / proyecto", 1):
            raise ValueError("La versión del respaldo del informe no es compatible.")
        chunks, size = [], 0
        for index, row in enumerate(rows):
            if len(row) < 2 or row[0] != index or not isinstance(row[1], str):
                raise ValueError("El respaldo del informe está incompleto.")
            size += len(row[1].encode("utf-8"))
            if size > MAX_PROJECT_BYTES:
                raise ValueError("El respaldo del informe excede 64 MiB.")
            chunks.append(row[1])
        result = "".join(chunks).encode("utf-8")
        if hashlib.sha256(result).hexdigest() != header[2]:
            raise ValueError("El respaldo del informe está dañado.")
        return result
    finally:
        wb.close()
