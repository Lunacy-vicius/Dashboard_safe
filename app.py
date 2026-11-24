from __future__ import annotations

import datetime as dt
import io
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
from core.reporting import compile_latex, render_template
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


APP_DIR = Path(__file__).parent
TEX_TEMPLATE_PATH = APP_DIR / "report" / "template.tex.j2"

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


# ---------------- UI
st.set_page_config(page_title="Perfiles térmicos", layout="wide")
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
    help="Se aplica a títulos, ejes, leyendas y anotaciones de gráficas y heatmaps, incluidos PNG e imágenes del PDF.",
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

t_low = st.sidebar.number_input("Temp baja (°C)", value=18.0)
t_high = st.sidebar.number_input("Temp alta (°C)", value=25.0)
rh_low = st.sidebar.number_input("HR baja (%)", value=30.0)
rh_high = st.sidebar.number_input("HR alta (%)", value=65.0)
shade_acceptance = st.sidebar.checkbox(
    "Sombrear zonas fuera de límites",
    value=True,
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
    help="Se aplica a las gráficas y mapas de calor de la app, los PNG y las imágenes del PDF.",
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

tab1, tab2, tab_stats, tab3, tab4 = st.tabs(["1) Dataloggers", "2) Dashboard", "3) Estadísticos", "4) CONAGUA (SMN mensual)", "5) Reporte PDF"])


# ==========================
# TAB 1: Dataloggers
# ==========================
sensor_positions: dict[str, int] = {}

with tab1:
    st.subheader("Carga automática de dataloggers")

    files = st.file_uploader(
        "Sube tus archivos Testo, HUATO o Elitech (puedes combinar marcas)",
        type=["xls", "xlsx", "csv", "txt", "tsv"],
        accept_multiple_files=True,
    )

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

                # Imágenes embebidas + descarga (si aplica)
                if extract_images_from_sheet_xlsx is not None:
                    try:
                        imgs = extract_images_from_sheet_xlsx(fobj, tab_sel)
                    except Exception:
                        imgs = []

                    if imgs:
                        st.markdown("#### Imágenes embebidas detectadas")
                        for i, im in enumerate(imgs, start=1):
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
        df_long_list, meta_rows = load_measurements(files)
        if df_long_list:
            combined = pd.concat(df_long_list, ignore_index=True)
            if combined.duplicated(["timestamp", "sensor", "variable"]).any():
                st.error("Hay lecturas repetidas entre archivos para el mismo sensor, variable y fecha. Revisa identificadores y archivos solapados.")
                df_long_list = []

        if not df_long_list:
            st.info("Aún no hay archivos listos para graficar. Revisa el estado de la carga.")
        else:
            # ------------------------------------------------------------
            # 3) Consolidación RAW + filtro global por tiempo (inicio/fin)
            # ------------------------------------------------------------
            df_long_raw = pd.concat(df_long_list, ignore_index=True)
            if len(df_long_list) < len(files):
                st.warning(f"Perfil parcial: {len(df_long_list)} de {len(files)} archivos incluidos.")
            upload_set = tuple((getattr(file, "file_id", None), file.name) for file in files)
            if st.session_state.get("profile_upload_set") != upload_set:
                st.session_state.pop("perfil_fechas", None)
                st.session_state.pop("sensor_positions", None)
                st.session_state.pop("sensor_codes", None)
                st.session_state.pop("stats_reference_sensor", None)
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
                    var_sel = st.selectbox(
                        "Variable",
                        variables,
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
                st.download_button(
                    "Descargar gráfica (PNG, 300 dpi)",
                    data=_fig_to_png_bytes(fig_ts, dpi=300),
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
                st.download_button(
                    "Descargar heatmap (PNG, 300 dpi)",
                    data=_fig_to_png_bytes(fig_hm, dpi=300),
                    file_name=f"heatmap_{var_sel}_300dpi.png",
                    mime="image/png",
                    key="dl_tab1_hm",
                )

                # Para el PDF
                st.session_state["heatmap_png"] = _fig_to_png_bytes(fig_hm, dpi=300)
                st.session_state["timeseries_png"] = _fig_to_png_bytes(fig_ts, dpi=300)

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

                    fig_hm_t_export = heatmap_summary(
                        summ_t,
                        variable="temp_C",
                        low=t_low,
                        high=t_high,
                        title=chart_title("Resumen de Temperatura + MKT (°C)"),
                        decimals=display_decimals,
                        palette_name=heatmap_palettes["temp_C"],
                        **chart_font_kwargs,
                    )
                    hm_t_bytes = _fig_to_png_bytes(fig_hm_t_export, dpi=EXPORT_DPI)
                    plt.close(fig_hm_t_export)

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

                    fig_hm_h_export = heatmap_summary(
                        summ_h,
                        variable="rh_pct",
                        low=rh_low,
                        high=rh_high,
                        title=chart_title("Resumen de Humedad (%HR)"),
                        decimals=display_decimals,
                        palette_name=heatmap_palettes["rh_pct"],
                        **chart_font_kwargs,
                    )
                    hm_h_bytes = _fig_to_png_bytes(fig_hm_h_export, dpi=EXPORT_DPI)
                    plt.close(fig_hm_h_export)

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

                    fig_temp_export = plot_overlay_all(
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
                    temp_bytes = _fig_to_png_bytes(fig_temp_export, dpi=EXPORT_DPI)
                    plt.close(fig_temp_export)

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

                    fig_rh_export = plot_overlay_all(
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
                    rh_bytes = _fig_to_png_bytes(fig_rh_export, dpi=EXPORT_DPI)
                    plt.close(fig_rh_export)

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

        entidades = list_entidades(dfm)
        years = dfm["year"].dropna().astype(int)
        y_min, y_max = int(years.min()), int(years.max())

        c1, c2, c3 = st.columns([2.5, 1, 1])
        with c1:
            ent_sel = st.multiselect(
                "Entidad(es)",
                entidades,
                default=["CIUDAD DE MEXICO"] if "CIUDAD DE MEXICO" in entidades else entidades[:1],
            )
        with c2:
            year_min = st.number_input("Año inicial", value=y_min, min_value=y_min, max_value=y_max)
        with c3:
            year_max = st.number_input("Año final", value=y_max, min_value=y_min, max_value=y_max)

        var_map = {
            "Temperatura mínima (°C)": ("tmin_c", "t_min_c"),
            "Temperatura media (°C)": ("tmean_c", "t_mean_c"),
            "Temperatura máxima (°C)": ("tmax_c", "t_max_c"),
            "Precipitación (mm)": ("precip_mm", "precip_mm"),
        }
        v_label = st.selectbox("Variable a graficar", list(var_map.keys()), index=1)
        var_key, col = var_map[v_label]

        x = filter_summaries(dfm, ent_sel, int(year_min), int(year_max))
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
            st.download_button(
                "Descargar gráfica CONAGUA (PNG, 300 dpi)",
                data=_fig_to_png_bytes(fig, dpi=300),
                file_name=f"conagua_{var_key}_{year_min}_{year_max}.png",
                mime="image/png",
            )

            st.markdown("### Climatología mensual y clasificación de temporadas")
            rainy_q = st.slider("Cuantil 'lluviosa' (precipitación)", 0.50, 0.95, 0.75, 0.01)
            warm_q = st.slider("Cuantil 'cálida' (T media)", 0.50, 0.95, 0.75, 0.01)
            cold_q = st.slider("Cuantil 'fría' (T media)", 0.05, 0.50, 0.25, 0.01)

            clim = monthly_climatology(dfm, baseline_years=(1991, 2020), entidades=ent_sel if ent_sel else None)
            lab = classify_seasons(clim, rainy_q=rainy_q, warm_q=warm_q, cold_q=cold_q)

            if ent_sel and len(ent_sel) <= 6:
                lab_view = lab[lab["entidad"].isin(ent_sel)].copy()
            else:
                lab_view = lab.copy()

            show_measurements(lab_view, display_decimals)


# ==========================
# TAB 4: Reporte PDF
# ==========================
# ==========================
# TAB 4: Reporte PDF
# ==========================
with tab4:
    st.header("Reporte PDF (LaTeX)")

    import numpy as np
    import pandas as pd
    import datetime as dt
    import matplotlib.pyplot as plt

    # ============================================================
    # REQUISITOS (ya existen en tu app.py)
    # - sensor_summary(df_long_subset, variable, low, high) -> DataFrame resumen (incluye MKT si variable=temp_C)
    # - heatmap_summary(summary_df, variable, low, high, title) -> matplotlib.figure.Figure
    # - _fig_to_png_bytes(fig, dpi=300) -> bytes PNG
    # - render_template(template_str, ctx) -> str (jinja2)
    # - compile_latex(tex_str, assets_dict) -> obj con pdf_bytes / tex / build_log
    # - TEX_TEMPLATE_PATH, APP_DIR
    # ============================================================

    df_long = st.session_state.get("df_long")
    if df_long is None or df_long.empty:
        st.warning("Primero procesa datos en TAB1 (Dataloggers).")
        st.stop()

    # ----------------------------
    # Selección de sensores
    # ----------------------------
    sensors_all = ordered_sensors(df_long["sensor"].dropna().unique(), sensor_positions)
    dashboard_selection = st.session_state.get("dash_sensors_sel", sensors_all)
    default_sel = ordered_sensors(
        (sensor for sensor in dashboard_selection if sensor in sensors_all), sensor_positions,
    )
    sensors_sel = sensor_multiselect(
        "Sensores incluidos en el reporte", sensors_all, default_sel, "rep_sensors_sel", sensor_positions,
    )
    if not sensors_sel:
        st.error("Selecciona al menos un sensor para generar el reporte.")
        st.stop()

    variables = sorted(df_long["variable"].dropna().unique().tolist())
    has_temp = "temp_C" in variables
    has_rh = "rh_pct" in variables

    if not (has_temp or has_rh):
        st.error("No hay variables reconocidas (temp_C / rh_pct) en df_long.")
        st.stop()

    # ----------------------------
    # Variable para reporte
    # ----------------------------
    opts = []
    if has_temp:
        opts.append(("temp_C", "Temperatura"))
    if has_rh:
        opts.append(("rh_pct", "%HR"))

    var_pair = st.selectbox(
        "Variable para tabla (y para el reporte)",
        options=opts,
        index=0,
        format_func=lambda x: x[1],
        key="rep_var_pair",
    )
    var_key = var_pair[0]

    # ============================================================
    # PARÁMETROS DE ACEPTACIÓN (ÚNICA FUENTE = SIDEBAR GLOBAL)
    # NO se piden aquí. Se usan EXACTAMENTE los del sidebar:
    # t_low, t_high, rh_low, rh_high, style_choice
    # ============================================================
    try:
        t_low_ = float(t_low)
        t_high_ = float(t_high)
        rh_low_ = float(rh_low)
        rh_high_ = float(rh_high)
    except Exception:
        st.error("Los parámetros del sidebar no son numéricos. Revisa 'Estilo y parámetros de aceptación'.")
        st.stop()

    if var_key == "temp_C":
        if not np.isfinite(t_low_) or not np.isfinite(t_high_):
            st.error("Límites de Temperatura inválidos. Revisa el sidebar.")
            st.stop()
        if t_high_ <= t_low_:
            st.error("Temp alta debe ser mayor que Temp baja. Revisa el sidebar.")
            st.stop()
        low, high = t_low_, t_high_
    else:
        if not np.isfinite(rh_high_):
            st.error("Límite de Humedad inválido. Revisa el sidebar.")
            st.stop()
        low, high = rh_low_, rh_high_

    # Aplica el mismo estilo elegido en el sidebar (sin tocar nada fuera de TAB4)
    if style_choice != "default":
        try:
            plt.style.use(style_choice)
        except Exception:
            pass

    # ----------------------------
    # Encabezado / metadatos (SAFE)
    # ----------------------------
    st.subheader("Encabezado")

    nombre_prueba = st.text_input(
        "PQ.XX Nombre de la prueba (centrado en el cuerpo)",
        value="PQ.XX Nombre de la prueba",
        key="rep_nombre_prueba",
    )

    clase_doc = st.selectbox(
        "Clase de documento",
        ["PROTOCOLO PQ", "PROTOCOLO OQ", "PROTOCOLO IQ", "PROTOCOLO DQ"],
        index=0,
        key="rep_clase_doc",
    )

    aplicacion = st.text_input("Aplicación", value="PH-LB", key="rep_aplicacion")
    formato_id = st.text_input("Clave/Formato (celda izquierda)", value="PQ.08 A", key="rep_formato_id")
    codigo = st.text_input("Código", value="PH-VAL-LB-XX-XX-XX-XX", key="rep_codigo")
    fecha_txt = st.text_input("Fecha (texto)", value=dt.datetime.now().strftime("%b-%y"), key="rep_fecha_txt")
    pagina_txt = st.text_input("Página (texto)", value="\\thepage de \\pageref{LastPage}", key="rep_pagina_txt")
    sustituye_a = st.text_input("Sustituye a", value="PH-VAL-LB-21-25-PQ-P", key="rep_sustituye")

    titulo_reporte = st.text_input(
        "Título del reporte",
        value="Reporte de monitoreo (Temperatura / Humedad relativa)",
        key="rep_titulo_reporte",
    )
    subtitulo_reporte = st.text_input(
        "Subtítulo",
        value="Centro de Mezclas SAFE — Perfil térmico",
        key="rep_subtitulo_reporte",
    )

    st.divider()

    # ----------------------------
    # Logo SAFE
    # ----------------------------
    st.subheader("Logo SAFE")
    logo_upload = st.file_uploader("Logo SAFE (PNG)", type=["png"], key="rep_logo_upload")

    # ----------------------------
    # Subset por sensores seleccionados
    # ----------------------------
    df_rep = df_long[df_long["sensor"].isin(sensors_sel)].copy()

    # ======================================================================
    # HEATMAP (mismo enfoque TAB2: sensor_summary + heatmap_summary)
    # ======================================================================
    st.subheader("Heatmap (para el reporte)")

    EXPORT_DPI = 300

    heatmap_bytes = None

    if var_key == "temp_C":
        summ_t = sensor_summary(df_rep, "temp_C", low=t_low_, high=t_high_, positions=sensor_positions)
        fig_hm = heatmap_summary(
            summ_t,
            variable="temp_C",
            low=t_low_,
            high=t_high_,
            title=chart_title("Resumen de Temperatura + MKT (°C)"),
            decimals=display_decimals,
            palette_name=heatmap_palettes["temp_C"],
            **chart_font_kwargs,
        )
    else:
        summ_h = sensor_summary(df_rep, "rh_pct", low=rh_low_, high=rh_high_, positions=sensor_positions)
        fig_hm = heatmap_summary(
            summ_h,
            variable="rh_pct",
            low=rh_low_,
            high=rh_high_,
            title=chart_title("Resumen de Humedad (%HR)"),
            decimals=display_decimals,
            palette_name=heatmap_palettes["rh_pct"],
            **chart_font_kwargs,
        )

    st.pyplot(fig_hm, use_container_width=True)
    plt.close(fig_hm)

    # export
    if var_key == "temp_C":
        fig_hm_export = heatmap_summary(
            summ_t, variable="temp_C", low=t_low_, high=t_high_,
            title=chart_title("Resumen de Temperatura + MKT (°C)"), decimals=display_decimals,
            palette_name=heatmap_palettes["temp_C"],
            **chart_font_kwargs,
        )
    else:
        fig_hm_export = heatmap_summary(
            summ_h, variable="rh_pct", low=rh_low_, high=rh_high_,
            title=chart_title("Resumen de Humedad (%HR)"), decimals=display_decimals,
            palette_name=heatmap_palettes["rh_pct"],
            **chart_font_kwargs,
        )

    heatmap_bytes = _fig_to_png_bytes(fig_hm_export, dpi=EXPORT_DPI)
    plt.close(fig_hm_export)

    st.download_button(
        "Descargar Heatmap (PNG, 300 dpi)",
        data=heatmap_bytes,
        file_name=("reporte_heatmap_temp_mkt_300dpi.png" if var_key == "temp_C" else "reporte_heatmap_hr_300dpi.png"),
        mime="image/png",
        key="dl_rep_hm",
    )

    st.divider()

    # ======================================================================
    # GRÁFICA TODOS LOS SENSORES (overlay) para el reporte
    # ======================================================================
    st.subheader("Gráfica (todos los sensores) para el reporte")

    plot_title = chart_title(
        "Perfil de temperatura: (todos los sensores)"
        if var_key == "temp_C" else "Perfil de humedad relativa: (todos los sensores)"
    )

    # Reutiliza tu función overlay (misma que TAB2)
    fig_ts = plot_overlay_all(
        df_long=df_long,               # intencional: usa TODO el df_long filtrado por tiempo (como TAB2)
        sensors=sensors_sel,
        variable=var_key,
        low=low,
        high=high,
        shade_any_oos=True,
        shade_outside=shade_acceptance,
        title=plot_title,
        figsize=PROFILE_FIGSIZE,
        decimals=display_decimals,
        **chart_font_kwargs,
    )
    st.pyplot(fig_ts, use_container_width=True)

    timeseries_bytes = _fig_to_png_bytes(fig_ts, dpi=300)
    plt.close(fig_ts)

    st.download_button(
        "Descargar gráfica (PNG, 300 dpi)",
        data=timeseries_bytes,
        file_name=("reporte_grafica_temperatura_300dpi.png" if var_key == "temp_C" else "reporte_grafica_hr_300dpi.png"),
        mime="image/png",
        key="dl_rep_ts",
    )

    st.divider()

    # ======================================================================
    # Datos crudos (tabla para LaTeX)
    # ======================================================================
    st.subheader("Datos crudos")

    max_rows = st.number_input(
        "Máximo de filas en tabla (ahorra hojas)",
        min_value=30,
        max_value=5000,
        value=200,
        step=10,
        key="rep_table_maxrows",
    )

    gran = st.selectbox(
        "Granularidad (reduce filas)",
        ["1 min", "5 min", "10 min", "15 min"],
        index=0,
        key="rep_table_gran",
    )
    gran_rule = {"1 min": "1min", "5 min": "5min", "10 min": "10min", "15 min": "15min"}[gran]

    # Tabla a partir de df_rep (variable elegida)
    df_plot = df_rep[df_rep["variable"] == var_key].copy()
    df_plot["timestamp"] = pd.to_datetime(df_plot["timestamp"], errors="coerce", dayfirst=True).dt.floor("min")
    df_plot["value"] = pd.to_numeric(df_plot["value"], errors="coerce")
    df_plot = df_plot.dropna(subset=["timestamp", "value", "sensor"])

    df_tbl = df_plot.copy()
    df_tbl = df_tbl.set_index("timestamp")
    df_tbl["timestamp_bin"] = df_tbl.index.floor(gran_rule)
    df_tbl = df_tbl.reset_index(drop=False)

    pv_tbl = (
        df_tbl.pivot_table(index="timestamp_bin", columns="sensor", values="value", aggfunc="mean")
        .sort_index()
    )
    pv_tbl = pv_tbl.reindex(ordered_sensors(pv_tbl.columns, sensor_positions), axis=1)

    if len(pv_tbl) > int(max_rows):
        idx = np.linspace(0, len(pv_tbl) - 1, int(max_rows), dtype=int)
        pv_tbl = pv_tbl.iloc[idx]

    ns = int(pv_tbl.shape[1])
    usable_cm = 22.0
    w = usable_cm / max(ns, 1)
    w = max(0.55, min(0.90, w))
    ts_w = 3.1
    colspec = "|p{%.1fcm}|" % ts_w + ("p{%.2fcm}|" % w) * ns

    rows = []
    for ts, row in pv_tbl.iterrows():
        vals = []
        for c in pv_tbl.columns:
            v = row[c]
            vals.append(format_excel(v, display_decimals))
        rows.append({"ts": ts.strftime("%d-%m-%Y %H:%M"), "vals": vals})

    table_ctx = {
        "var_label": ("Temperatura (°C)" if var_key == "temp_C" else "Humedad (%HR)"),
        "granularity": gran,
        "sensors": [str(c) for c in pv_tbl.columns],
        "nsensors": ns,
        "nrows": int(len(pv_tbl)),
        "colspec": colspec,
        "rows": rows,
    }

    with st.expander("Vista previa (primeras 20 filas)", expanded=False):
        show_measurements(pv_tbl.head(20), display_decimals)

    st.divider()

    # ======================================================================
    # Generar PDF (LaTeX)
    # ======================================================================
    if st.button("Generar PDF", key="btn_make_pdf"):
        if not TEX_TEMPLATE_PATH.exists():
            st.error(f"No encontré la plantilla LaTeX: {TEX_TEMPLATE_PATH}")
            st.stop()

        # Logo bytes
        logo_bytes = None
        if logo_upload is not None:
            logo_bytes = logo_upload.getvalue()
        else:
            local_logo = APP_DIR / "report" / "safe_logo.png"
            if local_logo.exists():
                logo_bytes = local_logo.read_bytes()

        if logo_bytes is None:
            st.error("No hay logo SAFE. Sube el PNG o coloca report/safe_logo.png en tu proyecto.")
            st.stop()

        # Periodo
        tmin = pd.to_datetime(df_long["timestamp"], errors="coerce", dayfirst=True).min()
        tmax = pd.to_datetime(df_long["timestamp"], errors="coerce", dayfirst=True).max()
        period = "N/D"
        if pd.notna(tmin) and pd.notna(tmax):
            period = f"{tmin.strftime('%d-%m-%Y %H:%M')} a {tmax.strftime('%d-%m-%Y %H:%M')}"

        ctx = {
            "title": titulo_reporte,
            "subtitle": subtitulo_reporte,
            "generated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "period": period,
            "header": {
                "test_name": nombre_prueba,
                "application": aplicacion,
                "doc_class": clase_doc,
                "format_id": formato_id,
                "code": codigo,
                "date": fecha_txt,
                "page": pagina_txt,
                "replaces": sustituye_a,
            },
            "table": table_ctx,
        }

        tex_template = TEX_TEMPLATE_PATH.read_text(encoding="utf-8")
        tex = render_template(tex_template, ctx)

        assets = {
            "safe_logo.png": logo_bytes,
            "timeseries.png": timeseries_bytes,
            "heatmap.png": heatmap_bytes,
        }

        built = compile_latex(tex, assets)

        if built.pdf_bytes is None:
            st.error("No se pudo compilar el PDF. Descarga el .tex para inspeccionar/compilar fuera.")
            st.download_button(
                "Descargar report.tex",
                data=built.tex.encode("utf-8"),
                file_name="report.tex",
                mime="text/plain",
            )
            st.text_area("Log de compilación", built.build_log, height=300)
        else:
            st.success("PDF generado.")
            st.download_button(
                "Descargar reporte.pdf",
                data=built.pdf_bytes,
                file_name="reporte.pdf",
                mime="application/pdf",
            )












