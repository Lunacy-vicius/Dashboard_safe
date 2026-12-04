from __future__ import annotations

import datetime as dt
import io
import base64
import hashlib
import json
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import streamlit as st

from core.conagua import (
    classify_seasons,
    load_monthly_summaries,
    list_entidades,
    filter_summaries,
    monthly_climatology,
)
from core.io import list_tabs, read_tab
from core.number_format import format_excel
from paginas.importacion import load_measurements
from paginas.estadisticos import render as render_statistics
from paginas.estadisticos import show_measurements
from core.plots import (
    CHART_FONTS,
    CHART_FONT_SIZE,
    HUMIDITY_PALETTES,
    TEMPERATURE_PALETTES,
    PROFILE_FIGSIZE,
    add_acceptance_limits,
    format_time_axis,
    heatmap_summary,
    layout_profile_figure,
    plot_timeseries,
    resolve_chart_font,
)
from core.reporting import SessionReport, build_excel_report, extract_project_from_excel
from core.sensor_order import ordered_sensors
from core.stats import oos_intervals, sensor_summary
from paginas.orden_sensores import edit_positions, sensor_multiselect

# Imágenes embebidas (opcional)
try:
    from core.media import extract_images_from_sheet_xlsx
except Exception:
    extract_images_from_sheet_xlsx = None

# Pillow (opcional) para exportar PNG con metadata dpi
try:
    from PIL import Image as PILImage  # type: ignore
except Exception:
    PILImage = None



VAR_LABEL = {"temp_C": "Temperatura", "rh_pct": "%HR"}


def _ylabel_from_variable(variable: str) -> str:
    v = (variable or "").strip().lower()
    if v == "temp_c":
        return "Temperatura (°C)"
    if v == "rh_pct":
        return "Humedad relativa (%HR)"
    if v == "tmin_c":
        return "Temp mínima °C"
    if v == "tmean_c":
        return "Temp media °C"
    if v == "tmax_c":
        return "Temp máxima °C"
    if v == "precip_mm":
        return "Precipitación (mm)"
    return variable


def _fig_to_png_bytes(fig, dpi: int = 300) -> bytes:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=dpi, bbox_inches="tight")
    return buf.getvalue()


def _pil_to_png_bytes(img, dpi: int = 300) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG", dpi=(dpi, dpi), compress_level=0)
    return buf.getvalue()


def apply_profile_time_filter(
    df_long: pd.DataFrame,
    start_dt: dt.datetime | None,
    end_dt: dt.datetime | None,
) -> pd.DataFrame:
    """
    Filtra df_long por intervalo de tiempo, ignorando segundos (redondeo a minuto).
    """
    x = df_long.copy()
    x["timestamp"] = pd.to_datetime(x["timestamp"], errors="coerce", dayfirst=True)
    x = x.dropna(subset=["timestamp"])

    x["ts_min"] = x["timestamp"].dt.floor("min")

    if start_dt is not None:
        start_dt = start_dt.replace(second=0, microsecond=0)
        x = x[x["ts_min"] >= pd.Timestamp(start_dt)]

    if end_dt is not None:
        end_dt = end_dt.replace(second=0, microsecond=0)
        x = x[x["ts_min"] <= pd.Timestamp(end_dt)]

    x = x.drop(columns=["ts_min"], errors="ignore").reset_index(drop=True)
    return x


def _any_oos_intervals_union(
    df_long: pd.DataFrame,
    sensors: list[str],
    variable: str,
    low: float | None,
    high: float | None,
    freq: str = "1min",
) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    if low is None and high is None:
        return []
    x = df_long[(df_long["variable"] == variable) & (df_long["sensor"].isin(sensors))].copy()
    if x.empty:
        return []
    x["timestamp"] = pd.to_datetime(x["timestamp"], errors="coerce", dayfirst=True)
    x["value"] = pd.to_numeric(x["value"], errors="coerce")
    x = x.dropna(subset=["timestamp", "value"])
    if x.empty:
        return []
    bad = pd.Series(False, index=x.index)
    if low is not None:
        bad |= x["value"] < low
    if high is not None:
        bad |= x["value"] > high
    x_bad = x.loc[bad, ["timestamp"]].copy()
    if x_bad.empty:
        return []
    x_bad["bin"] = x_bad["timestamp"].dt.floor(freq)
    bins = x_bad["bin"].dropna().sort_values().unique()
    if len(bins) == 0:
        return []
    step = pd.to_timedelta(freq)
    intervals: list[tuple[pd.Timestamp, pd.Timestamp]] = []
    start = pd.Timestamp(bins[0])
    prev = pd.Timestamp(bins[0])
    for b in bins[1:]:
        b = pd.Timestamp(b)
        if (b - prev) <= step:
            prev = b
        else:
            intervals.append((start, prev + step))
            start = b
            prev = b
    intervals.append((start, prev + step))
    return intervals


def plot_overlay_all(
    df_long: pd.DataFrame,
    sensors: list[str],
    variable: str,
    low: float | None,
    high: float | None,
    shade_any_oos: bool = True,
    title: str | None = None,
    figsize=PROFILE_FIGSIZE,
    *,
    shade_outside: bool = True,
    decimals: int = 2,
    font_family: str = "Arial",
    font_size: int = CHART_FONT_SIZE,
):
    x = df_long[(df_long["variable"] == variable) & (df_long["sensor"].isin(sensors))].copy()
    x["timestamp"] = pd.to_datetime(x["timestamp"], errors="coerce", dayfirst=True)
    x["value"] = pd.to_numeric(x["value"], errors="coerce")
    x = x.dropna(subset=["timestamp", "value"]).sort_values("timestamp")

    fig, ax = plt.subplots(figsize=figsize)

    if shade_any_oos and (low is not None or high is not None) and not x.empty:
        intervals = _any_oos_intervals_union(x, sensors, variable, low, high, freq="1min")
        for s, e in intervals:
            ax.axvspan(s, e, facecolor="#bd8835", alpha=0.18, zorder=1)

    for s in sensors:
        xs = x[x["sensor"] == s][["timestamp", "value"]]
        if xs.empty:
            continue
        ax.plot(xs["timestamp"], xs["value"], label=str(s), linewidth=0.8)

    add_acceptance_limits(ax, x["value"], low, high, shade_outside=shade_outside, decimals=decimals)
    ax.set_xlabel("Fecha y hora")
    ax.set_ylabel(_ylabel_from_variable(variable))
    ax.set_title(title or f"Overlay — {variable}", fontsize=font_size)
    ax.grid(True, alpha=0.35)

    tmin = x["timestamp"].min() if not x.empty else pd.NaT
    tmax = x["timestamp"].max() if not x.empty else pd.NaT
    format_time_axis(ax, tmin, tmax)
    layout_profile_figure(fig, ax, font_family=font_family, font_size=font_size)
    return fig


# Guardado de proyectos: originales y ajustes; nunca se serializa código ejecutable.
_PROJECT_MAX_BYTES = 64 * 1024 * 1024
_PROJECT_KEYS = {
    "display_decimals", "style_choice", "chart_font_family", "chart_font_size",
    "heatmap_temp_palette", "heatmap_rh_palette", "t_low", "t_high", "rh_low", "rh_high",
    "shade_acceptance", "chart_title_mode", "custom_chart_title", "perfil_fechas",
    "sensor_positions", "sensor_codes", "dash_sensors_sel", "dash_shade_any",
    "rep_sensors_sel", "stats_sensors_sel", "stats_alignment", "stats_alignment_tolerance",
    "stats_reference_sensor", "tab1_sensor_sel", "tab1_var_sel",
    "excel_title", "excel_equipment", "excel_notes", "smn_entities", "smn_year_min",
    "smn_year_max", "smn_variable", "smn_rainy_q", "smn_warm_q", "smn_cold_q",
}


def _project_setting(key):
    return key in _PROJECT_KEYS or (key.startswith("rep_") and key != "rep_logo_upload") or key.startswith("import::")


def _project_encode(value):
    if isinstance(value, (dt.datetime, pd.Timestamp, dt.date, dt.time)):
        return {"__pt_type__": type(value).__name__, "value": value.isoformat()}
    if isinstance(value, tuple):
        return {"__pt_type__": "tuple", "value": [_project_encode(x) for x in value]}
    if isinstance(value, list):
        return [_project_encode(x) for x in value]
    if isinstance(value, dict):
        return {str(k): _project_encode(v) for k, v in value.items()}
    if isinstance(value, np.generic):
        value = value.item()
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float) and np.isfinite(value):
        return value
    raise ValueError("Un ajuste del proyecto no se puede guardar como JSON.")


def _project_decode(value):
    if isinstance(value, list):
        return [_project_decode(x) for x in value]
    if not isinstance(value, dict):
        return value
    kind = value.get("__pt_type__")
    if kind:
        parsers = {"datetime": dt.datetime.fromisoformat, "Timestamp": pd.Timestamp,
                   "date": dt.date.fromisoformat, "time": dt.time.fromisoformat,
                   "tuple": lambda x: tuple(_project_decode(item) for item in x)}
        if kind not in parsers:
            raise ValueError("El proyecto contiene un tipo de ajuste desconocido.")
        return parsers[kind](value["value"])
    return {k: _project_decode(v) for k, v in value.items()}


def _project_snapshot():
    settings = {key: _project_encode(st.session_state[key])
                for key in st.session_state if _project_setting(key)}
    project = {"format": "perfiles-termicos", "version": 1,
               "files": st.session_state.get("_project_sources", []), "settings": settings}
    monthly = st.session_state.get("smn_monthly")
    if isinstance(monthly, pd.DataFrame):
        project["smn_monthly"] = monthly.to_json(orient="table", date_format="iso", index=False)
    content = json.dumps(project, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8")
    if len(content) > _PROJECT_MAX_BYTES:
        raise ValueError("El proyecto excede el límite de 64 MiB para guardado de sesión.")
    return content


def _project_validate(content):
    if len(content) > _PROJECT_MAX_BYTES:
        raise ValueError("El proyecto excede 64 MiB.")
    project = json.loads(content)
    if not isinstance(project, dict) or project.get("format") != "perfiles-termicos" or project.get("version") != 1:
        raise ValueError("Este archivo no es un proyecto compatible de Perfiles térmicos.")
    files, settings = project.get("files"), project.get("settings")
    if not isinstance(files, list) or not isinstance(settings, dict):
        raise ValueError("El proyecto no contiene una lista de archivos y ajustes válida.")
    sources = []
    for record in files:
        if not isinstance(record, dict) or not isinstance(record.get("name"), str):
            raise ValueError("Hay un archivo sin nombre válido en el proyecto.")
        data = base64.b64decode(record["data"], validate=True)
        if hashlib.sha256(data).hexdigest() != record.get("sha256"):
            raise ValueError(f"El contenido guardado de {record['name']} está dañado.")
        if Path(record["name"]).suffix.lower() not in {".xls", ".xlsx", ".csv", ".txt", ".tsv"}:
            raise ValueError("El proyecto contiene un formato de datalogger no admitido.")
        sources.append({"name": record["name"], "data": record["data"], "sha256": record["sha256"]})
    restored = {key: _project_decode(value) for key, value in settings.items() if _project_setting(key)}
    if project.get("smn_monthly") is not None:
        restored["smn_monthly"] = pd.read_json(io.StringIO(project["smn_monthly"]), orient="table")
    return sources, restored


def _project_restore(content):
    # Validate everything before replacing the current profile.
    sources, settings = _project_validate(content)
    for key in list(st.session_state):
        if _project_setting(key) or key in {"df_long", "df_long_raw", "heatmap_png", "timeseries_png", "smn_monthly", "_excel_export"}:
            st.session_state.pop(key, None)
    st.session_state.update(settings)
    st.session_state["_project_sources"] = sources
    st.session_state["profile_upload_set"] = tuple((r["sha256"], r["name"]) for r in sources)
    st.session_state["_project_browser_ready"] = True
    st.session_state["_project_uploader_epoch"] = st.session_state.get("_project_uploader_epoch", 0) + 1
    st.session_state["sensor_positions_editor_version"] = st.session_state.get("sensor_positions_editor_version", 0) + 1


def _remember_uploads(key):
    st.session_state["_project_sources"] = [
        {"name": file.name, "data": base64.b64encode(file.getvalue()).decode("ascii"),
         "sha256": hashlib.sha256(file.getvalue()).hexdigest()}
        for file in st.session_state.get(key, [])
    ]
    st.session_state["_project_browser_ready"] = True


def _project_files():
    files = []
    for record in st.session_state.get("_project_sources", []):
        file = io.BytesIO(base64.b64decode(record["data"]))
        file.name, file.file_id = record["name"], record["sha256"]
        files.append(file)
    return files


def _project_open():
    upload = st.session_state.get("_project_open_upload")
    if upload is not None:
        try:
            content = upload.getvalue()
            if upload.name.lower().endswith(".xlsx"):
                content = extract_project_from_excel(content)
            _project_restore(content)
            st.session_state["_project_notice"] = "Proyecto recuperado. Se conservan originales y ajustes."
        except Exception as exc:
            st.session_state["_project_error"] = f"No se pudo abrir el proyecto: {exc}"


def _project_clear():
    empty = json.dumps({"format": "perfiles-termicos", "version": 1, "files": [], "settings": {}}).encode()
    _project_restore(empty)
    st.session_state["_project_notice"] = "Perfil vaciado; puedes iniciar una nueva calificación."


_PROJECT_JS = r'''
export default function ({data, parentElement, setStateValue}) {
  const status = parentElement.querySelector("[data-project-status]");
  if (status._lastToken === data.token) return;
  status._lastToken = data.token;
  status.textContent = data.operation === "load" ? "Buscando sesión guardada…" : "Guardando sesión…";
  const previous = status._queue || Promise.resolve();
  const task = previous.catch(() => {}).then(async () => {
    let db;
    try {
      db = await new Promise((resolve, reject) => {
        const request = indexedDB.open("perfiles-termicos", 1);
        request.onupgradeneeded = () => request.result.createObjectStore("projects");
        request.onsuccess = () => resolve(request.result);
        request.onerror = () => reject(request.error);
        request.onblocked = () => reject(new Error("Almacenamiento ocupado por otra pestaña."));
      });
      const projectKey = window.location.pathname;
      const content = await new Promise((resolve, reject) => {
        const tx = db.transaction("projects", data.operation === "load" ? "readonly" : "readwrite");
        const store = tx.objectStore("projects");
        const request = data.operation === "load" ? store.get(projectKey) : store.put(data.content, projectKey);
        let value = null;
        request.onsuccess = () => {value = request.result;};
        tx.oncomplete = () => resolve(value);
        tx.onerror = () => reject(tx.error);
        tx.onabort = () => reject(tx.error || new Error("Guardado interrumpido."));
      });
      status.textContent = data.operation === "load" ? (content ? "Sesión encontrada." : "Sin sesión anterior.") : "Sesión guardada en este navegador.";
      setStateValue("event", {token: data.token, operation: data.operation,
        content: data.operation === "load" ? (content || null) : null, ok: true});
    } catch (error) {
      status.textContent = "No se pudo guardar en este navegador. Descarga el proyecto como respaldo.";
      setStateValue("event", {token: data.token, operation: data.operation, ok: false,
        error: String(error.message || error)});
    } finally {
      if (db) db.close();
    }
  });
  status._queue = task;
}
'''


@st.cache_resource
def _project_component():
    return st.components.v2.component(
        "perfiles_termicos_browser_project",
        html='<div data-project-status role="status" style="font-size:0.85rem"></div>',
        js=_PROJECT_JS,
    )


def _project_sidebar():
    # Process the previous frontend response before instantiating any settings widgets.
    event = st.session_state.get("_project_browser_bridge", {}).get("event")
    if event and event.get("token") != st.session_state.get("_project_event_seen"):
        st.session_state["_project_event_seen"] = event.get("token")
        if event.get("ok"):
            if event.get("operation") == "load" and not st.session_state.get("_project_browser_ready"):
                if event.get("content"):
                    try:
                        _project_restore(event["content"].encode("utf-8"))
                        st.session_state["_project_notice"] = "Sesión recuperada automáticamente."
                    except (ValueError, KeyError, TypeError, RecursionError) as exc:
                        st.session_state["_project_error"] = f"No se pudo recuperar la sesión: {exc}"
                st.session_state["_project_browser_ready"] = True
        else:
            st.session_state["_project_browser_ready"] = True
            st.session_state["_project_error"] = "El navegador no permite guardar la sesión. Usa Descargar proyecto."

    st.sidebar.subheader("Sesión y proyectos")
    st.sidebar.caption("Guardado automático en este navegador. Para conservar una copia o cambiar de equipo, descarga el proyecto.")
    try:
        snapshot = _project_snapshot()
    except (ValueError, TypeError, RecursionError) as exc:
        st.sidebar.warning(str(exc))
        snapshot = None
    if snapshot is not None:
        st.sidebar.download_button("Descargar proyecto", snapshot, "perfil_termico.ptproj",
                                   "application/json", key="_project_download")
    st.sidebar.file_uploader("Abrir proyecto o informe", type=["ptproj", "xlsx"], key="_project_open_upload",
                             on_change=_project_open)
    st.sidebar.button("Vaciar perfil guardado", on_click=_project_clear, key="_project_clear_button")
    if notice := st.session_state.pop("_project_notice", None):
        st.sidebar.success(notice)
    if error := st.session_state.pop("_project_error", None):
        st.sidebar.warning(error)
    ready = st.session_state.get("_project_browser_ready", False)
    if snapshot is not None:
        payload = {"operation": "save" if ready else "load", "content": snapshot.decode("utf-8") if ready else None}
        payload["token"] = ("save:" + hashlib.sha256(snapshot).hexdigest()) if ready else "load"
        with st.sidebar:
            _project_component()(data=payload, key="_project_browser_bridge", default={"event": None},
                                 on_event_change=lambda: None)


# ---------------- UI
st.set_page_config(page_title="Perfiles térmicos", layout="wide")
_project_sidebar()
session_report = SessionReport()
st.title("Perfiles térmicos")

display_decimals = st.radio(
    "Decimales de resultados",
    options=list(range(7)),
    index=2,
    horizontal=True,
    key="display_decimals",
    help="Se aplica a indicadores, tablas de resultados, gráficas y PNG.",
)

# Sidebar
st.sidebar.header("Estilo y parámetros de aceptación")
styles = sorted(plt.style.available)
style_choice = st.sidebar.selectbox(
    "Estilo (Matplotlib)",
    ["default"] + styles,
    index=(["default"] + styles).index("bmh") if "bmh" in (["default"] + styles) else 0,
    key="style_choice",
)
plt.rcdefaults()
if style_choice != "default":
    try:
        plt.style.use(style_choice)
    except Exception:
        pass

chart_font_family = st.sidebar.selectbox(
    "Fuente de las gráficas",
    options=CHART_FONTS,
    key="chart_font_family",
    help="Se aplica a títulos, ejes, leyendas y anotaciones de gráficas y heatmaps, incluidos los PNG y el informe Excel.",
)
chart_font_size = st.sidebar.number_input(
    "Tamaño de fuente (pt)",
    min_value=6,
    max_value=24,
    value=CHART_FONT_SIZE,
    step=1,
    key="chart_font_size",
    help="Elige de 6 a 24 puntos. El mismo tamaño se usa en todos los textos de las figuras.",
)
chart_font_kwargs = {"font_family": chart_font_family, "font_size": chart_font_size}
actual_chart_font = resolve_chart_font(chart_font_family)
if actual_chart_font != chart_font_family:
    st.sidebar.caption(
        f"{chart_font_family} no está instalada aquí. Se usará {actual_chart_font} a {chart_font_size} pt."
    )

st.sidebar.subheader("Paletas de los heatmaps")
heatmap_temp_palette = st.sidebar.selectbox(
    "Paleta de temperatura",
    options=list(TEMPERATURE_PALETTES),
    format_func=TEMPERATURE_PALETTES.__getitem__,
    key="heatmap_temp_palette",
    help="Solo paletas de azul (frío) a rojo (caliente), con un tono neutro en la media del perfil.",
)
heatmap_rh_palette = st.sidebar.selectbox(
    "Paleta de humedad relativa",
    options=list(HUMIDITY_PALETTES),
    format_func=HUMIDITY_PALETTES.__getitem__,
    key="heatmap_rh_palette",
    help="Solo gradientes de humedad: tonos claros para menor %HR y oscuros para mayor %HR.",
)
heatmap_palettes = {"temp_C": heatmap_temp_palette, "rh_pct": heatmap_rh_palette}

t_low = st.sidebar.number_input("Temp baja (°C)", value=18.0, key="t_low")
t_high = st.sidebar.number_input("Temp alta (°C)", value=25.0, key="t_high")
rh_low = st.sidebar.number_input("HR baja (%)", value=30.0, key="rh_low")
rh_high = st.sidebar.number_input("HR alta (%)", value=65.0, key="rh_high")
shade_acceptance = st.sidebar.checkbox(
    "Sombrear zonas fuera de límites",
    value=True,
    key="shade_acceptance",
    help="Colorea las franjas por debajo y por encima de los límites de aceptación.",
)
if t_low >= t_high or rh_low >= rh_high:
    st.sidebar.warning("El límite bajo debe ser menor que el límite alto.")


def apply_chart_title():
    value = st.session_state["custom_chart_title"].strip()
    st.session_state["chart_title_mode"] = "Personalizado" if value else "Sin título"


chart_title_mode = st.sidebar.selectbox(
    "Título de las gráficas",
    ["Predeterminado", "Personalizado", "Sin título"],
    key="chart_title_mode",
    help="Se aplica a las gráficas y mapas de calor de la app, los PNG y las imágenes del informe Excel.",
)
custom_chart_title = st.sidebar.text_input(
    "Escribe el título",
    placeholder="Ej. Perfil térmico del ultracongelador",
    help="Pulsa Enter para aplicar el texto. Si lo borras, la gráfica queda sin título.",
    key="custom_chart_title",
    on_change=apply_chart_title,
)


def chart_title(default: str) -> str:
    if chart_title_mode == "Predeterminado":
        return default
    if chart_title_mode == "Personalizado" and custom_chart_title.strip():
        return custom_chart_title.strip()
    # A space reserves the title area and bypasses the plot functions' default text.
    return " "

tab1, tab2, tab_stats, tab3, tab4 = st.tabs(["1) Dataloggers", "2) Dashboard", "3) Estadísticos", "4) CONAGUA (SMN mensual)", "5) Informe Excel"])


# ==========================
# TAB 1: Dataloggers
# ==========================
sensor_positions: dict[str, int] = {}

with tab1:
    st.subheader("Carga automática de dataloggers")

    uploader_key = f"_logger_uploads_{st.session_state.get("_project_uploader_epoch", 0)}"
    uploaded_files = st.file_uploader(
        "Sube tus archivos Testo, HUATO o Elitech (puedes combinar marcas)",
        type=["xls", "xlsx", "csv", "txt", "tsv"],
        accept_multiple_files=True,
        key=uploader_key,
        on_change=_remember_uploads,
        args=(uploader_key,),
    )
    files = _project_files()
    if files and not uploaded_files:
        st.caption("Archivos recuperados: " + ", ".join(file.name for file in files))

    # Rebuild data on every run; never retain results of removed or failed uploads.
    for data_key in ("df_long", "df_long_raw", "heatmap_png", "timeseries_png"):
        st.session_state.pop(data_key, None)

    if not files:
        st.info("Sube al menos un archivo para empezar.")
    else:
        with st.expander("Vista previa del archivo original"):
            file_names = [f.name for f in files]
            file_sel = st.selectbox("Archivo a visualizar", file_names, key="tab1_file_sel")
            fobj = next(f for f in files if f.name == file_sel)

            try:
                tabs = list_tabs(fobj)
            except Exception as e:
                st.warning(f"No se pudo abrir la vista previa de {fobj.name}. {e}")
                tabs = []

            if tabs:
                default_tab_idx = next(
                    (index for index, name in enumerate(tabs) if name.casefold() in {"lista", "list"}),
                    0,
                )
                tab_sel = st.selectbox("Pestaña a visualizar", tabs, index=default_tab_idx, key="tab1_sheet_sel")

                try:
                    df_preview = read_tab(fobj, tab_sel, nrows=120)
                except Exception as e:
                    st.warning(f"No se pudo leer la hoja {tab_sel}. {e}")
                else:
                    if df_preview.empty:
                        st.info("La hoja seleccionada no contiene celdas de datos.")
                    else:
                        st.dataframe(df_preview, use_container_width=True)
                        session_report.add_table("vista_original", "Vista previa original", "Dataloggers",
                                                 df_preview, raw=True, note=f"{fobj.name}, hoja {tab_sel}. Hasta 120 filas.")

                # Imágenes embebidas + descarga (si aplica)
                if extract_images_from_sheet_xlsx is not None:
                    try:
                        imgs = extract_images_from_sheet_xlsx(fobj, tab_sel)
                    except Exception:
                        imgs = []

                    if imgs:
                        st.markdown("#### Imágenes embebidas detectadas")
                        for i, im in enumerate(imgs, start=1):
                            session_report.add_image(f"original_{i}", f"Imagen original {i}",
                                                     "Archivo original", _pil_to_png_bytes(im))
                            st.image(im, caption=f"{tab_sel} — Imagen {i}", use_container_width=True)

                            if PILImage is not None:
                                st.download_button(
                                    label="Descargar imagen embebida (PNG, 300 dpi)",
                                    data=_pil_to_png_bytes(im, dpi=300),
                                    file_name=f"{Path(fobj.name).stem}_{tab_sel}_img{i}_300dpi.png",
                                    mime="image/png",
                                    key=f"dl_embed::{fobj.name}::{tab_sel}::{i}",
                                )
                            else:
                                st.warning(
                                    "Para descargar imágenes embebidas instala Pillow: "
                                    "conda install -c conda-forge pillow"
                                )
                    else:
                        st.caption("No se detectaron imágenes embebidas en esa hoja (o el archivo no es .xlsx).")

        st.markdown("### Archivos cargados")
        df_long_list, meta_rows = load_measurements(files, capture=session_report)
        if df_long_list:
            combined = pd.concat(df_long_list, ignore_index=True)
            if combined.duplicated(["timestamp", "sensor", "variable"]).any():
                st.error("Hay lecturas repetidas entre archivos para el mismo sensor, variable y fecha. Revisa identificadores y archivos solapados.")
                session_report.add_note("No se procesó el perfil: hay lecturas duplicadas entre archivos.")
                df_long_list = []

        if not df_long_list:
            st.info("Aún no hay archivos listos para graficar. Revisa el estado de la carga.")
        else:
            # ------------------------------------------------------------
            # 3) Consolidación RAW + filtro global por tiempo (inicio/fin)
            # ------------------------------------------------------------
            df_long_raw = pd.concat(df_long_list, ignore_index=True)
            if len(df_long_list) < len(files):
                session_report.add_note(f"Perfil parcial: {len(df_long_list)} de {len(files)} archivos incluidos.")
                st.warning(f"Perfil parcial: {len(df_long_list)} de {len(files)} archivos incluidos.")
            upload_set = tuple((getattr(file, "file_id", None), file.name) for file in files)
            if st.session_state.get("profile_upload_set") != upload_set:
                st.session_state.pop("perfil_fechas", None)
                st.session_state.pop("sensor_positions", None)
                st.session_state.pop("sensor_codes", None)
                st.session_state.pop("stats_reference_sensor", None)
                st.session_state.pop("stats_sensors_sel", None)
                st.session_state.pop("dash_sensors_sel", None)
                st.session_state.pop("rep_sensors_sel", None)
                version = st.session_state.get("sensor_positions_editor_version", 0)
                st.session_state["sensor_positions_editor_version"] = version + 1
                st.session_state["profile_upload_set"] = upload_set
            st.session_state["df_long_raw"] = df_long_raw.copy()

            tmin = df_long_raw["timestamp"].min().floor("min")
            tmax = df_long_raw["timestamp"].max().floor("min")
            active_start, active_end = st.session_state.get("perfil_fechas", (tmin, tmax))
            st.markdown("### Periodo del perfil")
            with st.form("profile_filter"):
                start_col, end_col = st.columns(2)
                with start_col:
                    start_date = st.date_input("Fecha inicial", value=active_start.date())
                    start_time = st.time_input("Hora inicial", value=active_start.time(), step=60)
                with end_col:
                    end_date = st.date_input("Fecha final", value=active_end.date())
                    end_time = st.time_input("Hora final", value=active_end.time(), step=60)
                st.caption("El filtro incluye los minutos de inicio y fin y se aplica a todos los canales.")
                apply_filter = st.form_submit_button("Aplicar filtro", type="primary")
                reset_filter = st.form_submit_button("Usar todo el periodo")

            if reset_filter:
                active_start, active_end = tmin, tmax
                st.session_state.pop("perfil_fechas", None)
                st.rerun()
            elif apply_filter:
                start = pd.Timestamp(dt.datetime.combine(start_date, start_time))
                end = pd.Timestamp(dt.datetime.combine(end_date, end_time))
                if start > end:
                    st.warning("La fecha final debe ser igual o posterior a la inicial.")
                elif apply_profile_time_filter(df_long_raw, start, end).empty:
                    st.warning("Ese intervalo no contiene lecturas. Revisa las fechas y horas.")
                else:
                    active_start, active_end = start, end
                    st.session_state["perfil_fechas"] = (start, end)

            df_long = apply_profile_time_filter(df_long_raw, active_start, active_end)
            st.session_state["df_long"] = df_long
            st.caption(f"Periodo analizado: {active_start:%d/%m/%Y %H:%M} a {active_end:%d/%m/%Y %H:%M} · {len(df_long):,} lecturas.")

            all_profile_sensors = ordered_sensors(df_long_raw["sensor"].unique())
            sensor_positions = edit_positions(all_profile_sensors)
            rank = {sensor: index for index, sensor in enumerate(
                ordered_sensors(all_profile_sensors, sensor_positions),
            )}
            raw_table = df_long_raw.pivot(
                index=["timestamp", "sensor"], columns="variable", values="value",
            ).reset_index().rename(columns={"temp_C": "Temperatura °C", "rh_pct": "Humedad %HR"})
            provenance = df_long_raw.groupby(["timestamp", "sensor"], as_index=False)[
                ["marca", "archivo_origen", "sensor_origen"]
            ].agg(lambda values: ", ".join(sorted(values.unique())))
            raw_table = raw_table.merge(provenance, on=["timestamp", "sensor"], validate="one_to_one")
            raw_table = raw_table.sort_values(
                ["timestamp", "sensor"],
                key=lambda column: column.map(rank) if column.name == "sensor" else column,
            )
            session_report.add_table("datos_sin_filtro", "Datos sin filtro", "Dataloggers", raw_table, raw=True)
            session_report.add_table("datos_analizados", "Datos analizados", "Dataloggers",
                                     raw_table[raw_table["timestamp"].isin(df_long["timestamp"])], raw=True)
            assignments = df_long_raw[["sensor", "marca", "archivo_origen", "sensor_origen"]].drop_duplicates()
            assignments = assignments.assign(
                posición=assignments["sensor"].map(sensor_positions),
                código=assignments["sensor"].map(lambda sensor: st.session_state.get("sensor_codes", {}).get(sensor, sensor)),
            ).sort_values("posición")
            session_report.add_table("sensores", "Identificación de sensores", "Dataloggers", assignments)
            session_report.add_table("importacion", "Diagnóstico de importación", "Dataloggers", pd.DataFrame(meta_rows))
            st.download_button(
                "Descargar datos estandarizados (sin filtro)",
                raw_table.to_csv(index=False).encode("utf-8-sig"),
                "datos_estandarizados.csv", "text/csv",
            )


            # ------------------------------------------------------------
            # 4) Diagnóstico + graficación por sensor (con descarga 300 dpi)
            # ------------------------------------------------------------
            sensors = ordered_sensors(df_long["sensor"].unique(), sensor_positions)
            variables = sorted(df_long["variable"].unique())

            st.markdown("### Diagnóstico breve")
            st.write(f"Filas normalizadas (tras filtro si aplica): {len(df_long):,}")
            st.write(f"Sensores: {len(sensors)}")
            st.write("Variables:", ", ".join([VAR_LABEL.get(v, v) for v in variables]))

            if meta_rows:
                with st.expander("Diagnóstico de importación"):
                    st.dataframe(pd.DataFrame(meta_rows), use_container_width=True)

            if sensors and variables:
                cA, cB = st.columns(2)
                with cA:
                    sensor_sel = st.selectbox("Sensor", sensors, key="tab1_sensor_sel")
                with cB:
                    sensor_variables = sorted(df_long.loc[df_long["sensor"].eq(sensor_sel), "variable"].unique())
                    if st.session_state.get("tab1_var_sel") not in sensor_variables:
                        st.session_state.pop("tab1_var_sel", None)
                    var_sel = st.selectbox(
                        "Variable",
                        sensor_variables,
                        index=sensor_variables.index("temp_C") if "temp_C" in sensor_variables else 0,
                        format_func=lambda v: VAR_LABEL.get(v, v),
                        key="tab1_var_sel",
                    )

                low = t_low if var_sel == "temp_C" else rh_low
                high = t_high if var_sel == "temp_C" else rh_high

                dff = df_long[(df_long["sensor"] == sensor_sel) & (df_long["variable"] == var_sel)].copy()
                intervals = oos_intervals(dff, "timestamp", "value", low, high)

                fig_ts = plot_timeseries(
                    df_long,
                    sensor_sel,
                    var_sel,
                    low=low,
                    high=high,
                    intervals=intervals,
                    shade_outside=shade_acceptance,
                    title=chart_title("Serie de tiempo con excursiones (sombreado)"),
                    decimals=display_decimals,
                    **chart_font_kwargs,
                )
                st.pyplot(fig_ts, use_container_width=True)
                tab1_ts_bytes = _fig_to_png_bytes(fig_ts, dpi=300)
                session_report.add_image("datalogger_serie", "Serie del sensor seleccionado", "Dataloggers", tab1_ts_bytes)
                session_report.add_table("datalogger_excursiones", "Intervalos fuera de límites", "Dataloggers",
                                         pd.DataFrame(intervals, columns=["Inicio", "Fin"]), raw=True,
                                         note=f"Sensor {sensor_sel}; variable {VAR_LABEL.get(var_sel, var_sel)}.")
                st.download_button(
                    "Descargar gráfica (PNG, 300 dpi)",
                    data=tab1_ts_bytes,
                    file_name=f"timeseries_{sensor_sel}_{var_sel}_300dpi.png",
                    mime="image/png",
                    key="dl_tab1_ts",
                )

                summ = sensor_summary(df_long, var_sel, low=low, high=high, positions=sensor_positions)
                fig_hm = heatmap_summary(
                    summ, variable=var_sel, low=low, high=high,
                    title=chart_title("Heatmap resumen"), decimals=display_decimals,
                    palette_name=heatmap_palettes[var_sel],
                    **chart_font_kwargs,
                )
                st.pyplot(fig_hm, use_container_width=True)
                tab1_hm_bytes = _fig_to_png_bytes(fig_hm, dpi=300)
                session_report.add_image("datalogger_heatmap", "Heatmap de Dataloggers", "Dataloggers", tab1_hm_bytes)
                session_report.add_table("datalogger_resumen", "Resumen de Dataloggers", "Dataloggers", summ)
                st.download_button(
                    "Descargar heatmap (PNG, 300 dpi)",
                    data=tab1_hm_bytes,
                    file_name=f"heatmap_{var_sel}_300dpi.png",
                    mime="image/png",
                    key="dl_tab1_hm",
                )

                plt.close(fig_ts)
                plt.close(fig_hm)

# ==========================
# TAB 2: Dashboard
# ==========================
with tab2:
    st.subheader("Dashboard")

    df_long = st.session_state.get("df_long")
    if df_long is None or df_long.empty:
        st.warning("Primero sube y procesa datos en TAB1 (Dataloggers).")
    else:
        sensors_all = ordered_sensors(df_long["sensor"].unique(), sensor_positions)
        variables = sorted(df_long["variable"].unique().tolist())

        # Resolución de las imágenes descargadas
        EXPORT_DPI = 300

        # Selección
        top_left, top_right = st.columns([2.5, 1.2])
        with top_left:
            default_sel = sensors_all if len(sensors_all) <= 20 else sensors_all[:20]
            sensors_sel = sensor_multiselect(
                "Sensores", sensors_all, default_sel, "dash_sensors_sel", sensor_positions,
            )
        with top_right:
            shade_any = st.checkbox(
                "Sombrear tiempos fuera de rango",
                value=True,
                key="dash_shade_any",
            )

        if not sensors_sel:
            st.info("Selecciona al menos un sensor.")
        else:
            # ---------------------------
            # KPIs (máx, mín, prom)
            # ---------------------------
            kcols = st.columns(6)

            def _kpi(var: str):
                x = df_long[(df_long["variable"] == var) & (df_long["sensor"].isin(sensors_sel))].copy()
                x["value"] = pd.to_numeric(x["value"], errors="coerce")
                x = x.dropna(subset=["value"])
                if x.empty:
                    return None
                return float(x["value"].min()), float(x["value"].mean()), float(x["value"].max())

            temp_k = _kpi("temp_C") if "temp_C" in variables else None
            rh_k   = _kpi("rh_pct") if "rh_pct" in variables else None

            if temp_k is not None:
                kcols[0].metric("Temp mín (°C)", format_excel(temp_k[0], display_decimals))
                kcols[1].metric("Temp prom (°C)", format_excel(temp_k[1], display_decimals))
                kcols[2].metric("Temp máx (°C)", format_excel(temp_k[2], display_decimals))
            else:
                kcols[0].metric("Temp mín (°C)", "N/D")
                kcols[1].metric("Temp prom (°C)", "N/D")
                kcols[2].metric("Temp máx (°C)", "N/D")

            if rh_k is not None:
                kcols[3].metric("HR mín (%)", format_excel(rh_k[0], display_decimals))
                kcols[4].metric("HR prom (%)", format_excel(rh_k[1], display_decimals))
                kcols[5].metric("HR máx (%)", format_excel(rh_k[2], display_decimals))
            else:
                kcols[3].metric("HR mín (%)", "N/D")
                kcols[4].metric("HR prom (%)", "N/D")
                kcols[5].metric("HR máx (%)", "N/D")

            dashboard_kpis = pd.DataFrame([
                {"Variable": name, "Mínimo": values[0], "Promedio": values[1], "Máximo": values[2]}
                for name, values in [("Temperatura (°C)", temp_k), ("Humedad relativa (%)", rh_k)]
                if values is not None
            ])
            session_report.add_table("dashboard_kpis", "Indicadores Dashboard", "Dashboard", dashboard_kpis)

            st.divider()

            # ===========================
            # HEATMAPS (siempre disponibles, sin checkbox)
            # ===========================
            with st.expander("Heatmaps (resumen por sensor)", expanded=False):
                st.caption("Temperatura: azul → neutro → rojo, de frío a caliente; el neutro corresponde a la media del perfil.")
                st.caption("Humedad: tonos claros para menor %HR y oscuros para mayor %HR. ⚠ indica fuera de límites.")
                # Temperatura + MKT
                if "temp_C" in variables:
                    summ_t = sensor_summary(
                        df_long[df_long["sensor"].isin(sensors_sel)],
                        "temp_C",
                        low=t_low,
                        high=t_high,
                        positions=sensor_positions,
                    )

                    session_report.add_table("dashboard_resumen_t", "Resumen Dashboard temperatura", "Dashboard", summ_t)

                    fig_hm_t = heatmap_summary(
                        summ_t,
                        variable="temp_C",
                        low=t_low,
                        high=t_high,
                        title=chart_title("Resumen de Temperatura + MKT (°C)"),
                        decimals=display_decimals,
                        palette_name=heatmap_palettes["temp_C"],
                        **chart_font_kwargs,
                    )
                    st.pyplot(fig_hm_t, use_container_width=True)

                    hm_t_bytes = _fig_to_png_bytes(fig_hm_t, dpi=EXPORT_DPI)
                    session_report.add_image("dashboard_heatmap_t", "Heatmap de temperatura", "Dashboard", hm_t_bytes)
                    plt.close(fig_hm_t)

                    st.download_button(
                        "Descargar Heatmap Temp (PNG, 300 dpi, grande)",
                        data=hm_t_bytes,
                        file_name="dashboard_heatmap_temp_mkt_300dpi_grande.png",
                        mime="image/png",
                        key="dl_dash_hm_temp_big",
                    )
                else:
                    st.info("No hay datos de Temperatura para heatmap.")

                # Humedad
                if "rh_pct" in variables:
                    summ_h = sensor_summary(
                        df_long[df_long["sensor"].isin(sensors_sel)],
                        "rh_pct",
                        low=rh_low,
                        high=rh_high,
                        positions=sensor_positions,
                    )

                    session_report.add_table("dashboard_resumen_hr", "Resumen Dashboard humedad", "Dashboard", summ_h)

                    fig_hm_h = heatmap_summary(
                        summ_h,
                        variable="rh_pct",
                        low=rh_low,
                        high=rh_high,
                        title=chart_title("Resumen de Humedad (%HR)"),
                        decimals=display_decimals,
                        palette_name=heatmap_palettes["rh_pct"],
                        **chart_font_kwargs,
                    )
                    st.pyplot(fig_hm_h, use_container_width=True)

                    hm_h_bytes = _fig_to_png_bytes(fig_hm_h, dpi=EXPORT_DPI)
                    session_report.add_image("dashboard_heatmap_hr", "Heatmap de humedad", "Dashboard", hm_h_bytes)
                    plt.close(fig_hm_h)

                    st.download_button(
                        "Descargar Heatmap HR (PNG, 300 dpi, grande)",
                        data=hm_h_bytes,
                        file_name="dashboard_heatmap_hr_300dpi_grande.png",
                        mime="image/png",
                        key="dl_dash_hm_rh_big",
                    )
                else:
                    st.info("No hay datos de Humedad para heatmap.")

            st.divider()

            # ===========================
            # GRÁFICAS (cada una en su expander)
            # ===========================
            with st.expander("Gráfica — Temperatura (overlay)", expanded=True):
                if "temp_C" in variables:
                    fig_temp = plot_overlay_all(
                        df_long=df_long,
                        sensors=sensors_sel,
                        variable="temp_C",
                        low=t_low,
                        high=t_high,
                        shade_any_oos=shade_any,
                        shade_outside=shade_acceptance,
                        title=chart_title("Temperatura (overlay)"),
                        figsize=PROFILE_FIGSIZE,
                        decimals=display_decimals,
                        **chart_font_kwargs,
                    )
                    st.pyplot(fig_temp, use_container_width=True)

                    temp_bytes = _fig_to_png_bytes(fig_temp, dpi=EXPORT_DPI)
                    session_report.add_image("dashboard_serie_t", "Perfil de temperatura", "Dashboard", temp_bytes)
                    plt.close(fig_temp)

                    st.download_button(
                        "Descargar Temperatura (PNG, 300 dpi, grande)",
                        data=temp_bytes,
                        file_name="dashboard_temperatura_300dpi_grande.png",
                        mime="image/png",
                        key="dl_dash_temp_big",
                    )
                else:
                    st.info("No hay datos de Temperatura en los archivos cargados.")

            with st.expander("Gráfica — Humedad relativa (overlay)", expanded=True):
                if "rh_pct" in variables:
                    fig_rh = plot_overlay_all(
                        df_long=df_long,
                        sensors=sensors_sel,
                        variable="rh_pct",
                        low=rh_low,
                        high=rh_high,
                        shade_any_oos=shade_any,
                        shade_outside=shade_acceptance,
                        title=chart_title("Humedad relativa (overlay)"),
                        figsize=PROFILE_FIGSIZE,
                        decimals=display_decimals,
                        **chart_font_kwargs,
                    )
                    st.pyplot(fig_rh, use_container_width=True)

                    rh_bytes = _fig_to_png_bytes(fig_rh, dpi=EXPORT_DPI)
                    session_report.add_image("dashboard_serie_hr", "Perfil de humedad", "Dashboard", rh_bytes)
                    plt.close(fig_rh)

                    st.download_button(
                        "Descargar Humedad (PNG, 300 dpi, grande)",
                        data=rh_bytes,
                        file_name="dashboard_humedad_300dpi_grande.png",
                        mime="image/png",
                        key="dl_dash_rh_big",
                    )
                else:
                    st.info("No hay datos de Humedad en los archivos cargados.")

# ==========================
# TAB 4: CONAGUA (SMN mensual)
# ==========================
with tab_stats:
    render_statistics(
        st.session_state.get("df_long"), t_low, t_high, rh_low, rh_high,
        positions=sensor_positions, sensor_codes=st.session_state.get("sensor_codes"), decimals=display_decimals,
        capture=session_report,
    )

with tab3:
    st.subheader("SMN/CONAGUA — Resúmenes mensuales por Entidad Federativa")

    @st.cache_data(show_spinner=False)
    def _cached_monthly():
        return load_monthly_summaries()

    if st.button("Cargar datos mensuales (SMN/CONAGUA)"):
        try:
            dfm = _cached_monthly()
            st.session_state["smn_monthly"] = dfm
            st.success(f"Datos cargados: {dfm.shape[0]:,} filas, {dfm.shape[1]} columnas.")
        except Exception as e:
            st.error(f"No se pudo cargar el dataset mensual: {e}")

    dfm = st.session_state.get("smn_monthly")
    if dfm is not None:
        show_measurements(dfm.head(30), display_decimals)
        session_report.add_table("smn_todos", "CONAGUA datos mensuales", "CONAGUA", dfm, raw=True,
                                 note="Dataset completo cargado; la vista previa muestra hasta 30 filas.")

        entidades = list_entidades(dfm)
        years = dfm["year"].dropna().astype(int)
        y_min, y_max = int(years.min()), int(years.max())

        c1, c2, c3 = st.columns([2.5, 1, 1])
        with c1:
            ent_sel = st.multiselect(
                "Entidad(es)",
                entidades,
                default=["CIUDAD DE MEXICO"] if "CIUDAD DE MEXICO" in entidades else entidades[:1],
                key="smn_entities",
            )
        with c2:
            year_min = st.number_input("Año inicial", value=y_min, min_value=y_min, max_value=y_max, key="smn_year_min")
        with c3:
            year_max = st.number_input("Año final", value=y_max, min_value=y_min, max_value=y_max, key="smn_year_max")

        var_map = {
            "Temperatura mínima (°C)": ("tmin_c", "t_min_c"),
            "Temperatura media (°C)": ("tmean_c", "t_mean_c"),
            "Temperatura máxima (°C)": ("tmax_c", "t_max_c"),
            "Precipitación (mm)": ("precip_mm", "precip_mm"),
        }
        v_label = st.selectbox("Variable a graficar", list(var_map.keys()), index=1, key="smn_variable")
        var_key, col = var_map[v_label]

        x = filter_summaries(dfm, ent_sel, int(year_min), int(year_max))
        session_report.add_table("smn_filtrado", "CONAGUA selección", "CONAGUA", x, raw=True)
        if x.empty:
            st.warning("No hay datos para ese filtro.")
        else:
            dfl = pd.DataFrame(
                {
                    "timestamp": x["periodo"],
                    "sensor": x["entidad"],
                    "variable": var_key,
                    "value": x[col],
                }
            ).dropna(subset=["timestamp", "sensor", "value"])

            fig = plot_overlay_all(
                df_long=dfl,
                sensors=sorted(dfl["sensor"].unique().tolist()),
                variable=var_key,
                low=None,
                high=None,
                shade_any_oos=False,
                title=chart_title(f"SMN/CONAGUA — {v_label}"),
                figsize=PROFILE_FIGSIZE,
                decimals=display_decimals,
                **chart_font_kwargs,
            )
            st.pyplot(fig, use_container_width=True)
            conagua_png = _fig_to_png_bytes(fig, dpi=300)
            session_report.add_image("conagua", "Gráfica CONAGUA", "CONAGUA", conagua_png)
            plt.close(fig)
            st.download_button(
                "Descargar gráfica CONAGUA (PNG, 300 dpi)",
                data=conagua_png,
                file_name=f"conagua_{var_key}_{year_min}_{year_max}.png",
                mime="image/png",
            )

            st.markdown("### Climatología mensual y clasificación de temporadas")
            rainy_q = st.slider("Cuantil 'lluviosa' (precipitación)", 0.50, 0.95, 0.75, 0.01, key="smn_rainy_q")
            warm_q = st.slider("Cuantil 'cálida' (T media)", 0.50, 0.95, 0.75, 0.01, key="smn_warm_q")
            cold_q = st.slider("Cuantil 'fría' (T media)", 0.05, 0.50, 0.25, 0.01, key="smn_cold_q")

            clim = monthly_climatology(dfm, baseline_years=(1991, 2020), entidades=ent_sel if ent_sel else None)
            lab = classify_seasons(clim, rainy_q=rainy_q, warm_q=warm_q, cold_q=cold_q)

            if ent_sel and len(ent_sel) <= 6:
                lab_view = lab[lab["entidad"].isin(ent_sel)].copy()
            else:
                lab_view = lab.copy()

            show_measurements(lab_view, display_decimals)
            session_report.add_table("smn_climatologia", "Climatología y temporadas", "CONAGUA", lab_view)
            session_report.add_note("CONAGUA: climatología base 1991–2020; temporadas definidas por los cuantiles seleccionados.")


# ==========================
# TAB 5: Informe Excel
# ==========================
with tab4:
    st.header("Informe Excel")
    st.caption("Descarga las tablas de esta sesión, los datos sin filtro y analizados, "
               "los ajustes y las imágenes de las gráficas y los heatmaps.")
    report_title = st.text_input("Título del informe", value="Informe de perfiles térmicos", key="excel_title")
    equipment = st.text_input("Equipo o estudio (opcional)", key="excel_equipment")
    observations = st.text_area("Observaciones (opcional)", key="excel_notes")
    settings_rows = [
        ("Equipo o estudio", equipment), ("Observaciones", observations),
        ("Temperatura baja (°C)", t_low), ("Temperatura alta (°C)", t_high),
        ("Humedad baja (%)", rh_low), ("Humedad alta (%)", rh_high),
        ("Decimales", display_decimals), ("Estilo de gráficas", style_choice),
        ("Fuente elegida", chart_font_family), ("Fuente disponible", actual_chart_font),
        ("Tamaño de fuente (pt)", chart_font_size),
        ("Paleta temperatura", heatmap_temp_palette), ("Paleta humedad", heatmap_rh_palette),
        ("Modo de título", chart_title_mode), ("Título de gráficas", custom_chart_title),
        ("Sombrear fuera de límites", shade_acceptance),
        ("Sensores Dashboard", st.session_state.get("dash_sensors_sel", [])),
        ("Sensores Estadísticos", st.session_state.get("stats_sensors_sel", [])),
        ("Referencia", st.session_state.get("stats_reference_sensor")),
        ("Coincidencia de lecturas", st.session_state.get("stats_alignment", "Fecha y hora exactas")),
        ("Tolerancia (s)", st.session_state.get("stats_alignment_tolerance", 0)
         if st.session_state.get("stats_alignment") == "Mismo minuto con tolerancia" else 0),
        ("Sensor mostrado en Dataloggers", st.session_state.get("tab1_sensor_sel")),
        ("Variable mostrada en Dataloggers", st.session_state.get("tab1_var_sel")),
        ("Sombrear tiempos fuera de rango", st.session_state.get("dash_shade_any", True)),
    ]
    period_data = st.session_state.get("df_long")
    if period_data is not None and not period_data.empty:
        start, end = st.session_state.get("perfil_fechas", (
            period_data["timestamp"].min().floor("min"), period_data["timestamp"].max().floor("min")))
        settings_rows += [("Inicio del filtro", start), ("Fin del filtro", end)]
    if st.session_state.get("smn_monthly") is not None:
        settings_rows += [(key, st.session_state.get(key)) for key in [
            "smn_entities", "smn_year_min", "smn_year_max", "smn_variable",
            "smn_rainy_q", "smn_warm_q", "smn_cold_q"]]
    content_available = bool(session_report.tables or session_report.figures)
    session_report.add_table("configuracion", "Configuración del análisis", "Sesión",
                             pd.DataFrame(settings_rows, columns=["Parámetro", "Valor"]), raw=True)
    with st.expander("Contenido del informe"):
        st.dataframe(session_report.inventory(), hide_index=True, width="stretch")
    st.caption("Las tablas se guardan como valores del análisis, con fechas y números editables. "
               "Las figuras son imágenes PNG con el diseño elegido. El informe no guarda el historial "
               "de cambios de filtros. Puedes volver a abrirlo desde «Abrir proyecto o informe» para "
               "retomar el análisis original; editar celdas en Excel no modifica ese respaldo.")

    try:
        project_backup = _project_snapshot()
    except (ValueError, TypeError, RecursionError) as exc:
        project_backup = None
        session_report.add_note(f"Recuperación del proyecto no incluida: {exc}")
        st.warning(f"Se exportarán resultados e imágenes, pero no el respaldo para recuperar la sesión: {exc}")
    options = {"title": report_title.strip() or "Informe de perfiles térmicos",
               "decimals": display_decimals, "font_family": chart_font_family}
    report_key = session_report.fingerprint(project_backup or b"", **options)
    previous = st.session_state.get("_excel_export")
    if previous and previous["key"] != report_key:
        st.session_state.pop("_excel_export", None)
        st.info("El análisis cambió. Genera el informe de nuevo para incluir los resultados actuales.")
    if not content_available:
        st.info("Primero carga datos de sensores o CONAGUA para generar el informe.")
    if st.button("Generar informe Excel", type="primary", disabled=not content_available, key="_excel_generate"):
        try:
            with st.spinner("Preparando tablas, figuras y respaldo del proyecto…"):
                data = build_excel_report(session_report, project_bytes=project_backup, **options)
            st.session_state["_excel_export"] = {
                "key": report_key, "data": data,
                "name": f"informe_perfiles_termicos_{dt.datetime.now():%Y%m%d_%H%M%S}.xlsx",
            }
        except Exception as exc:
            st.error(f"No se pudo generar el informe completo: {exc}")
    exported = st.session_state.get("_excel_export")
    if exported and exported["key"] == report_key:
        st.success("Informe generado con los resultados actuales de la sesión.")
        st.download_button("Descargar informe Excel (.xlsx)", exported["data"], exported["name"],
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                           on_click="ignore", key="_excel_download")
