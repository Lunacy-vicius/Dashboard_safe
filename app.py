from __future__ import annotations

import datetime as dt
import io
from pathlib import Path

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import matplotlib.ticker as ticker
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
from core.io import infer_and_normalize, list_tabs, read_tab, read_lista_raw
from core.plots import heatmap_summary, plot_timeseries
from core.reporting import compile_latex, render_template
from core.stats import oos_intervals, sensor_summary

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
        return "Temperatura °C"
    if v == "rh_pct":
        return "%HR"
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


def _date_fmt_for_span(tmin: pd.Timestamp, tmax: pd.Timestamp) -> str:
    if pd.isna(tmin) or pd.isna(tmax):
        return "%d-%m-%Y %H:%M"
    span = (tmax - tmin)
    if span >= pd.Timedelta(days=10):
        return "%d-%m-%Y"
    return "%d-%m-%Y %H:%M"


def _format_time_axis(ax, fig, tmin: pd.Timestamp, tmax: pd.Timestamp) -> None:
    locator = mdates.AutoDateLocator(minticks=10, maxticks=22)
    ax.xaxis.set_major_locator(locator)
    ax.xaxis.set_major_formatter(mdates.DateFormatter(_date_fmt_for_span(tmin, tmax)))
    for lbl in ax.get_xticklabels():
        lbl.set_rotation(90)
        lbl.set_ha("center")
        lbl.set_va("top")
    fig.subplots_adjust(bottom=0.30)


def _nice_step(data_range: float) -> float:
    if data_range <= 0.0 or not np.isfinite(data_range):
        return 1.0
    if data_range <= 10:
        return 1.0
    if data_range <= 20:
        return 2.0
    if data_range <= 50:
        return 5.0
    return 10.0


def _apply_y_limits_data_only(ax, y_min: float, y_max: float) -> tuple[float, float]:
    if not (np.isfinite(y_min) and np.isfinite(y_max)):
        return ax.get_ylim()
    if y_max == y_min:
        pad = 0.5
    else:
        pad = max((y_max - y_min) * 0.10, 0.5)
    y0 = y_min - pad
    y1 = y_max + pad
    ax.set_ylim(y0, y1)
    return float(y0), float(y1)


def _set_y_ticks(ax, y0: float, y1: float) -> None:
    rng = float(y1 - y0)
    step = _nice_step(rng)
    start = np.floor(y0 / step) * step
    end = np.ceil(y1 / step) * step
    ticks = np.arange(start, end + step * 0.5, step)
    ax.set_yticks(ticks)
    ax.yaxis.set_major_formatter(ticker.FormatStrFormatter("%.1f"))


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
    figsize=(10.4, 3.8),
):
    x = df_long[(df_long["variable"] == variable) & (df_long["sensor"].isin(sensors))].copy()
    x["timestamp"] = pd.to_datetime(x["timestamp"], errors="coerce", dayfirst=True)
    x["value"] = pd.to_numeric(x["value"], errors="coerce")
    x = x.dropna(subset=["timestamp", "value"]).sort_values("timestamp")

    fig, ax = plt.subplots(figsize=figsize)

    if shade_any_oos and (low is not None or high is not None) and not x.empty:
        intervals = _any_oos_intervals_union(x, sensors, variable, low, high, freq="1min")
        for s, e in intervals:
            ax.axvspan(s, e, alpha=0.20)

    for s in sensors:
        xs = x[x["sensor"] == s][["timestamp", "value"]]
        if xs.empty:
            continue
        ax.plot(xs["timestamp"], xs["value"], label=str(s), linewidth=0.8)

    if not x.empty:
        y0, y1 = _apply_y_limits_data_only(ax, float(x["value"].min()), float(x["value"].max()))
        _set_y_ticks(ax, y0, y1)
    else:
        y0, y1 = ax.get_ylim()

    # límites solo si son visibles (evita deformar escala)
    if low is not None and (y0 <= float(low) <= y1):
        ax.axhline(y=float(low), color="red", linestyle="--", linewidth=1.5, label=f"Límite bajo {low:g}")
    if high is not None and (y0 <= float(high) <= y1):
        ax.axhline(y=float(high), color="red", linestyle="--", linewidth=1.5, label=f"Límite alto {high:g}")

    ax.set_xlabel("Tiempo")
    ax.set_ylabel(_ylabel_from_variable(variable))
    ax.set_title(title or f"Overlay — {variable}", fontsize=12.5)
    ax.grid(True, alpha=0.35)

    tmin = x["timestamp"].min() if not x.empty else pd.NaT
    tmax = x["timestamp"].max() if not x.empty else pd.NaT
    _format_time_axis(ax, fig, tmin, tmax)

    if len(sensors) <= 24:
        ax.legend(ncol=4, fontsize=7.0, loc="upper right")
    else:
        ax.legend([], [], frameon=False)

    fig.tight_layout()
    return fig


# ---------------- UI
st.set_page_config(page_title="Dashboard Dataloggers + CONAGUA", layout="wide")
st.title("Dashboard: Dataloggers (Temp/HR) + CONAGUA + Reporte PDF (LaTeX)")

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

t_low = st.sidebar.number_input("Temp baja (°C)", value=18.0)
t_high = st.sidebar.number_input("Temp alta (°C)", value=25.0)
rh_low = st.sidebar.number_input("HR baja (%)", value=30.0)
rh_high = st.sidebar.number_input("HR alta (%)", value=65.0)

tab1, tab2, tab3, tab4 = st.tabs(["1) Dataloggers", "2) Dashboard", "3) CONAGUA (SMN mensual)", "4) Reporte PDF"])


# ==========================
# TAB 1: Dataloggers
# ==========================
with tab1:
    st.subheader("Carga, visualización de pestañas y análisis automático")

    files = st.file_uploader(
        "Sube archivos Excel (.xls/.xlsx) del datalogger",
        type=["xls", "xlsx"],
        accept_multiple_files=True,
    )

    if not files:
        st.info("Sube al menos un archivo para empezar.")
    else:
        # ------------------------------------------------------------
        # 1) Visualización de pestañas (por archivo) + imágenes embebidas
        # ------------------------------------------------------------
        st.markdown("### Visualización de pestañas (por archivo)")
        file_names = [f.name for f in files]
        file_sel = st.selectbox("Archivo a visualizar", file_names, key="tab1_file_sel")
        fobj = next(f for f in files if f.name == file_sel)

        try:
            tabs = list_tabs(fobj)
        except Exception as e:
            st.error(f"No pude listar pestañas en {fobj.name}: {e}")
            tabs = []

        if tabs:
            default_tab_idx = tabs.index("Lista") if "Lista" in tabs else 0
            tab_sel = st.selectbox("Pestaña a visualizar", tabs, index=default_tab_idx, key="tab1_sheet_sel")

            try:
                df_preview = read_tab(fobj, tab_sel, nrows=120)
            except Exception:
                df_preview = None

            if isinstance(df_preview, pd.DataFrame) and not df_preview.empty:
                st.dataframe(df_preview, use_container_width=True)
            else:
                st.info("Esta pestaña no parece contener tabla (puede ser gráfico/imagen embebida).")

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

        # ------------------------------------------------------------
        # 2) Hoja de datos para análisis (FIJA: 'Lista')
        #    * Si 'Lista' trae resumen arriba, leemos crudos desde fila 35.
        # ------------------------------------------------------------
        st.markdown("### Hoja de DATOS para análisis (por archivo)")
        st.caption("Se usa la hoja 'Lista'. Si trae resumen arriba, se toman crudos desde la fila 35.")

        df_long_list: list[pd.DataFrame] = []
        meta_rows: list[dict] = []

        for f in files:
            try:
                sheets = list_tabs(f)
            except Exception as e:
                st.error(f"{f.name}: no pude listar pestañas: {e}")
                continue

            if "Lista" not in sheets:
                st.error(f"{f.name}: no encontré la hoja 'Lista'. Se omitirá este archivo.")
                continue

            with st.expander(f"Archivo: {f.name}", expanded=False):
                st.write("Hoja usada como datos:", "Lista")
                try:
                    quick = read_tab(f, "Lista", nrows=30)
                    st.dataframe(quick, use_container_width=True)
                except Exception as e:
                    st.warning(f"No pude previsualizar 'Lista': {e}")

            try:
                # Lee crudos desde fila 35 (fallback dentro de read_lista_raw)
                df_data = read_lista_raw(f, start_row_excel=35, nrows=None)

                df_long_i, meta = infer_and_normalize(df_data, default_sensor=f.name)
                if not df_long_i.empty:
                    df_long_list.append(df_long_i)
                    meta_rows.append({"archivo": f.name, "hoja": "Lista", **meta})
                else:
                    st.warning(f"{f.name}: normalización devolvió 0 filas útiles.")
            except Exception as e:
                st.error(f"{f.name}: no pude normalizar automáticamente: {e}")

        if not df_long_list:
            st.error("No se pudo normalizar ningún archivo. Sin datos no hay gráficas.")
        else:
            # ------------------------------------------------------------
            # 3) Consolidación RAW + filtro global por tiempo (inicio/fin)
            # ------------------------------------------------------------
            df_long_raw = pd.concat(df_long_list, ignore_index=True)
            st.session_state["df_long_raw"] = df_long_raw.copy()

            st.markdown("### Filtro por tiempo (inicio real del perfil)")
            st.caption("Se aplica a todos los sensores. Los segundos se ignoran (redondeo a minuto).")

            _tmp = df_long_raw.copy()
            _tmp["timestamp"] = pd.to_datetime(_tmp["timestamp"], errors="coerce", dayfirst=True)
            _tmp = _tmp.dropna(subset=["timestamp"])
            tmin = _tmp["timestamp"].min() if not _tmp.empty else None
            tmax = _tmp["timestamp"].max() if not _tmp.empty else None

            if tmin is not None and tmax is not None:
                st.info(
                    f"Rango detectado: {tmin.strftime('%d-%m-%Y %H:%M:%S')}  a  "
                    f"{tmax.strftime('%d-%m-%Y %H:%M:%S')}"
                )

            active = st.session_state.get("time_filter_active", False)
            active_start = st.session_state.get("profile_start_dt", None)
            active_end = st.session_state.get("profile_end_dt", None)

            def _to_dt_floor(x: pd.Timestamp | None) -> dt.datetime:
                if x is None or pd.isna(x):
                    return dt.datetime.combine(dt.date.today(), dt.time(0, 0))
                return x.to_pydatetime().replace(second=0, microsecond=0)

            start_default = active_start if isinstance(active_start, dt.datetime) else _to_dt_floor(tmin)
            end_default = active_end if isinstance(active_end, dt.datetime) else _to_dt_floor(tmax)

            c1, c2 = st.columns(2)
            with c1:
                start_date = st.date_input("Fecha inicio", value=start_default.date(), key="profile_start_date")
            with c2:
                start_time = st.time_input("Hora inicio (HH:MM)", value=start_default.time(), key="profile_start_time")

            c3, c4 = st.columns(2)
            with c3:
                end_date = st.date_input("Fecha fin", value=end_default.date(), key="profile_end_date")
            with c4:
                end_time = st.time_input("Hora fin (HH:MM)", value=end_default.time(), key="profile_end_time")

            start_dt = dt.datetime.combine(start_date, start_time).replace(second=0, microsecond=0)
            end_dt = dt.datetime.combine(end_date, end_time).replace(second=0, microsecond=0)

            b1, b2 = st.columns([1, 1])
            with b1:
                do_reset = st.button("Restablecer filtro", key="reset_time_filter_btn")
            with b2:
                do_apply = st.button("Aplicar ahora", key="apply_time_filter_btn")

            if active and isinstance(active_start, dt.datetime) and isinstance(active_end, dt.datetime):
                st.success(
                    f"Filtro activo: {active_start.strftime('%d-%m-%Y %H:%M')}  a  {active_end.strftime('%d-%m-%Y %H:%M')}"
                )
            else:
                st.caption("Filtro inactivo: se usan todos los datos.")

            if do_reset:
                st.session_state["time_filter_active"] = False
                st.session_state.pop("profile_start_dt", None)
                st.session_state.pop("profile_end_dt", None)
                st.session_state["df_long"] = st.session_state["df_long_raw"].copy()
                st.success("Filtro restablecido. Se usan todos los datos.")

            elif do_apply:
                if end_dt < start_dt:
                    st.error("La fecha/hora fin no puede ser anterior a la fecha/hora inicio.")
                    st.session_state["df_long"] = st.session_state["df_long_raw"].copy()
                    st.session_state["time_filter_active"] = False
                    st.session_state.pop("profile_start_dt", None)
                    st.session_state.pop("profile_end_dt", None)
                else:
                    st.session_state["profile_start_dt"] = start_dt
                    st.session_state["profile_end_dt"] = end_dt
                    st.session_state["time_filter_active"] = True

                    filtered = apply_profile_time_filter(st.session_state["df_long_raw"], start_dt, end_dt)
                    st.session_state["df_long"] = filtered
                    st.success(
                        f"Filtro aplicado. Filas: {len(filtered):,} (antes: {len(st.session_state['df_long_raw']):,})."
                    )

            else:
                # mantener estado actual (si había filtro activo, re-aplicarlo; si no, raw)
                if (
                    st.session_state.get("time_filter_active", False)
                    and isinstance(active_start, dt.datetime)
                    and isinstance(active_end, dt.datetime)
                ):
                    st.session_state["df_long"] = apply_profile_time_filter(
                        st.session_state["df_long_raw"], active_start, active_end
                    )
                else:
                    st.session_state["df_long"] = st.session_state["df_long_raw"].copy()

            df_long = st.session_state["df_long"]

            # ------------------------------------------------------------
            # 4) Diagnóstico + graficación por sensor (con descarga 300 dpi)
            # ------------------------------------------------------------
            sensors = sorted(df_long["sensor"].unique())
            variables = sorted(df_long["variable"].unique())

            st.markdown("### Diagnóstico breve")
            st.write(f"Filas normalizadas (tras filtro si aplica): {len(df_long):,}")
            st.write(f"Sensores: {len(sensors)}")
            st.write("Variables:", ", ".join([VAR_LABEL.get(v, v) for v in variables]))

            if meta_rows:
                st.caption("Auditoría (columnas inferidas):")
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
                    title="Serie de tiempo con excursiones (sombreado)",
                )
                st.pyplot(fig_ts, use_container_width=True)
                st.download_button(
                    "Descargar gráfica (PNG, 300 dpi)",
                    data=_fig_to_png_bytes(fig_ts, dpi=300),
                    file_name=f"timeseries_{sensor_sel}_{var_sel}_300dpi.png",
                    mime="image/png",
                    key="dl_tab1_ts",
                )

                summ = sensor_summary(df_long, var_sel, low=low, high=high)
                fig_hm = heatmap_summary(summ, variable=var_sel, low=low, high=high, title="Heatmap resumen")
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
        sensors_all = sorted(df_long["sensor"].unique().tolist())
        variables = sorted(df_long["variable"].unique().tolist())

        # Tamaños (como pediste)
        DISPLAY_FIGSIZE = (14.0, 7.5)   # similar a TAB1, sin “achatado”
        EXPORT_FIGSIZE  = (20.0, 10.5)  # export grande
        DISPLAY_HM_FIGSIZE = (9.5, 5.2)
        EXPORT_HM_FIGSIZE  = (14.0, 7.5)
        EXPORT_DPI = 300

        # Selección
        top_left, top_right = st.columns([2.5, 1.2])
        with top_left:
            default_sel = sensors_all if len(sensors_all) <= 20 else sensors_all[:20]
            sensors_sel = st.multiselect(
                "Sensores",
                sensors_all,
                default=default_sel,
                key="dash_sensors_sel",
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
                kcols[0].metric("Temp mín (°C)", f"{temp_k[0]:.2f}")
                kcols[1].metric("Temp prom (°C)", f"{temp_k[1]:.2f}")
                kcols[2].metric("Temp máx (°C)", f"{temp_k[2]:.2f}")
            else:
                kcols[0].metric("Temp mín (°C)", "N/D")
                kcols[1].metric("Temp prom (°C)", "N/D")
                kcols[2].metric("Temp máx (°C)", "N/D")

            if rh_k is not None:
                kcols[3].metric("HR mín (%)", f"{rh_k[0]:.2f}")
                kcols[4].metric("HR prom (%)", f"{rh_k[1]:.2f}")
                kcols[5].metric("HR máx (%)", f"{rh_k[2]:.2f}")
            else:
                kcols[3].metric("HR mín (%)", "N/D")
                kcols[4].metric("HR prom (%)", "N/D")
                kcols[5].metric("HR máx (%)", "N/D")

            st.divider()

            # ===========================
            # HEATMAPS (siempre disponibles, sin checkbox)
            # ===========================
            with st.expander("Heatmaps (resumen por sensor)", expanded=False):
                # Temperatura + MKT
                if "temp_C" in variables:
                    summ_t = sensor_summary(
                        df_long[df_long["sensor"].isin(sensors_sel)],
                        "temp_C",
                        low=t_low,
                        high=t_high,
                    )

                    fig_hm_t = heatmap_summary(
                        summ_t,
                        variable="temp_C",
                        low=t_low,
                        high=t_high,
                        title="Resumen de Temperatura + MKT (°C)",
                    )
                    fig_hm_t.set_size_inches(*DISPLAY_HM_FIGSIZE)
                    st.pyplot(fig_hm_t, use_container_width=True)

                    fig_hm_t_export = heatmap_summary(
                        summ_t,
                        variable="temp_C",
                        low=t_low,
                        high=t_high,
                        title="Resumen de Temperatura + MKT (°C)",
                    )
                    fig_hm_t_export.set_size_inches(*EXPORT_HM_FIGSIZE)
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
                    )

                    fig_hm_h = heatmap_summary(
                        summ_h,
                        variable="rh_pct",
                        low=rh_low,
                        high=rh_high,
                        title="Resumen de Humedad (%HR)",
                    )
                    fig_hm_h.set_size_inches(*DISPLAY_HM_FIGSIZE)
                    st.pyplot(fig_hm_h, use_container_width=True)

                    fig_hm_h_export = heatmap_summary(
                        summ_h,
                        variable="rh_pct",
                        low=rh_low,
                        high=rh_high,
                        title="Resumen de Humedad (%HR)",
                    )
                    fig_hm_h_export.set_size_inches(*EXPORT_HM_FIGSIZE)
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
                        title="Temperatura (overlay)",
                        figsize=DISPLAY_FIGSIZE,
                    )
                    st.pyplot(fig_temp, use_container_width=True)

                    fig_temp_export = plot_overlay_all(
                        df_long=df_long,
                        sensors=sensors_sel,
                        variable="temp_C",
                        low=t_low,
                        high=t_high,
                        shade_any_oos=shade_any,
                        title="Temperatura (overlay)",
                        figsize=EXPORT_FIGSIZE,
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
                        title="Humedad relativa (overlay)",
                        figsize=DISPLAY_FIGSIZE,
                    )
                    st.pyplot(fig_rh, use_container_width=True)

                    fig_rh_export = plot_overlay_all(
                        df_long=df_long,
                        sensors=sensors_sel,
                        variable="rh_pct",
                        low=rh_low,
                        high=rh_high,
                        shade_any_oos=shade_any,
                        title="Humedad relativa (overlay)",
                        figsize=EXPORT_FIGSIZE,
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
# TAB 3: CONAGUA (SMN mensual)
# ==========================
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
        st.dataframe(dfm.head(30), use_container_width=True)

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
                title=f"SMN/CONAGUA — {v_label}",
                figsize=(12.5, 4.3),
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

            st.dataframe(lab_view, use_container_width=True)


# ==========================
# TAB 4: Reporte PDF
# ==========================
# ==========================
# TAB 4: Reporte PDF
# ==========================
with tab4:
    st.header("Reporte PDF (LaTeX)")

    import re
    import numpy as np
    import pandas as pd
    import datetime as dt
    import matplotlib.pyplot as plt
    import matplotlib.dates as mdates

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
    def _sensor_sort_key(s: str):
        s = str(s).strip()
        m = re.search(r"(\d+)$", s)
        return (0, int(m.group(1))) if m else (1, s)

    sensors_all = sorted(df_long["sensor"].dropna().unique().tolist(), key=_sensor_sort_key)
    default_sel = st.session_state.get("dash_sensors_sel", sensors_all)  # si TAB2 existe, úsalo; si no, todos

    sensors_sel = st.multiselect(
        "Sensores incluidos en el reporte",
        options=sensors_all,
        default=default_sel,
        key="rep_sensors_sel",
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

    DISPLAY_HM_FIGSIZE = (14, 7.5)
    EXPORT_HM_FIGSIZE = (14, 7.5)
    EXPORT_DPI = 300

    heatmap_bytes = None

    if var_key == "temp_C":
        summ_t = sensor_summary(df_rep, "temp_C", low=t_low_, high=t_high_)
        fig_hm = heatmap_summary(
            summ_t,
            variable="temp_C",
            low=t_low_,
            high=t_high_,
            title="Resumen de Temperatura + MKT (°C)",
        )
    else:
        summ_h = sensor_summary(df_rep, "rh_pct", low=rh_low_, high=rh_high_)
        fig_hm = heatmap_summary(
            summ_h,
            variable="rh_pct",
            low=rh_low_,
            high=rh_high_,
            title="Resumen de Humedad (%HR)",
        )

    fig_hm.set_size_inches(*DISPLAY_HM_FIGSIZE)
    st.pyplot(fig_hm, use_container_width=True)
    plt.close(fig_hm)

    # export
    if var_key == "temp_C":
        fig_hm_export = heatmap_summary(summ_t, variable="temp_C", low=t_low_, high=t_high_, title="Resumen de Temperatura + MKT (°C)")
    else:
        fig_hm_export = heatmap_summary(summ_h, variable="rh_pct", low=rh_low_, high=rh_high_, title="Resumen de Humedad (%HR)")

    fig_hm_export.set_size_inches(*EXPORT_HM_FIGSIZE)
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

    plot_title = st.text_input(
        "Título de la gráfica (todos los sensores)",
        value=("Perfil de temperatura: (todos los sensores)" if var_key == "temp_C" else "Perfil de humedad relativa: (todos los sensores)"),
        key="rep_plot_title",
    )

    # Reutiliza tu función overlay (misma que TAB2)
    fig_ts = plot_overlay_all(
        df_long=df_long,               # intencional: usa TODO el df_long filtrado por tiempo (como TAB2)
        sensors=sensors_sel,
        variable=var_key,
        low=low,
        high=high,
        shade_any_oos=True,
        title=plot_title,
        figsize=(14.0, 7.5),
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
    pv_tbl = pv_tbl.reindex(sorted(pv_tbl.columns, key=_sensor_sort_key), axis=1)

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
            vals.append("" if pd.isna(v) else f"{v:.1f}")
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
        st.dataframe(pv_tbl.head(20), use_container_width=True)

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












