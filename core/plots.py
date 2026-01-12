from __future__ import annotations

import math
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import matplotlib.ticker as ticker
import pandas as pd


def _ylabel_from_variable(variable: str) -> str:
    v = (variable or "").strip().lower()
    if v == "temp_c":
        return "Temperatura °C"
    if v == "rh_pct":
        return "%HR"
    return variable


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
    # Paso “humano” para ticks en Y
    if data_range <= 0.0 or not math.isfinite(data_range):
        return 1.0
    if data_range <= 10:
        return 1.0
    if data_range <= 20:
        return 2.0
    if data_range <= 50:
        return 5.0
    return 10.0


def _apply_y_limits_data_only(ax, y_min: float, y_max: float) -> tuple[float, float]:
    """
    Normaliza eje Y con base en datos (no incluye límites).
    Devuelve (y0, y1) = límites del eje.
    """
    if not (math.isfinite(y_min) and math.isfinite(y_max)):
        return ax.get_ylim()

    if y_max == y_min:
        pad = 0.5
    else:
        pad = max((y_max - y_min) * 0.10, 0.5)

    y0 = y_min - pad
    y1 = y_max + pad
    ax.set_ylim(y0, y1)
    return y0, y1


def _set_y_ticks(ax, y0: float, y1: float) -> None:
    rng = float(y1 - y0)
    step = _nice_step(rng)
    start = math.floor(y0 / step) * step
    end = math.ceil(y1 / step) * step
    ticks = []
    v = start
    # evita bucle infinito por floats
    for _ in range(2000):
        if v > end + 1e-9:
            break
        ticks.append(v)
        v += step

    ax.set_yticks(ticks)
    ax.yaxis.set_major_formatter(ticker.FormatStrFormatter("%.1f"))


def plot_timeseries(
    df_long: pd.DataFrame,
    sensor: str,
    variable: str,
    low=None,
    high=None,
    intervals=None,
    season_bands=None,
    title=None,
):
    """
    Serie por sensor.
    - Sombreado OOS se mantiene (intervalos ya calculados en app)
    - Eje Y se normaliza por datos
    - Límites se dibujan SOLO si caen dentro del rango visible
    """
    x = df_long[(df_long["sensor"] == sensor) & (df_long["variable"] == variable)].copy()
    x["timestamp"] = pd.to_datetime(x["timestamp"], errors="coerce", dayfirst=True)
    x["value"] = pd.to_numeric(x["value"], errors="coerce")
    x = x.dropna(subset=["timestamp", "value"]).sort_values("timestamp")

    fig, ax = plt.subplots(figsize=(14, 7))
    ax.plot(x["timestamp"], x["value"], linewidth=0.9, label=str(sensor))

    # Normaliza eje Y por datos
    if not x.empty:
        y_min = float(x["value"].min())
        y_max = float(x["value"].max())
        y0, y1 = _apply_y_limits_data_only(ax, y_min, y_max)
        _set_y_ticks(ax, y0, y1)
    else:
        y0, y1 = ax.get_ylim()

    # Dibujar límites solo si son “visibles”
    if low is not None and (y0 <= float(low) <= y1):
        ax.axhline(y=float(low), color="red", linestyle="--", linewidth=1.5, label=f"Límite bajo {low:g}")
    if high is not None and (y0 <= float(high) <= y1):
        ax.axhline(y=float(high), color="red", linestyle="--", linewidth=1.5, label=f"Límite alto {high:g}")

    # Sombreado fuera de rango
    if intervals:
        for s, e in intervals:
            ax.axvspan(s, e, alpha=0.20)

    # Bandas CONAGUA (opcional)
    if season_bands:
        top = ax.get_ylim()[1]
        for b in season_bands:
            ax.axvspan(b["start"], b["end"], alpha=0.10)
            ax.text(b["start"], top, b.get("label", ""), va="top", fontsize=9)

    ax.set_xlabel("Tiempo")
    ax.set_ylabel(_ylabel_from_variable(variable))
    ax.set_title(title or f"Perfil — {sensor}", fontsize=15)
    ax.grid(True, alpha=0.35)

    tmin = x["timestamp"].min() if not x.empty else pd.NaT
    tmax = x["timestamp"].max() if not x.empty else pd.NaT
    _format_time_axis(ax, fig, tmin, tmax)

    ax.legend(ncol=4, fontsize=8, loc="upper right")
    fig.tight_layout()
    return fig


def heatmap_summary(
    summary: pd.DataFrame,
    variable: str,
    low: float | None,
    high: float | None,
    title: str,
):
    """
    Heatmap tipo tabla con ⚠:
      - Temp: Mínimo, Máximo, Promedio, MKT (si existe)
      - HR:   Mínimo, Máximo, Promedio
    """
    if summary is None or summary.empty:
        fig, ax = plt.subplots(figsize=(8, 3))
        ax.axis("off")
        ax.set_title(title)
        return fig

    cols = []
    labels = []
    if "min" in summary.columns:
        cols.append("min"); labels.append("Mínimo")
    if "max" in summary.columns:
        cols.append("max"); labels.append("Máximo")
    if "mean" in summary.columns:
        cols.append("mean"); labels.append("Promedio")

    v = (variable or "").strip().lower()
    if v == "temp_c" and ("mkt_C" in summary.columns):
        cols.append("mkt_C"); labels.append("MKT")

    data = summary.set_index("sensor")[cols].copy()
    cmap = "coolwarm" if v == "temp_c" else "YlGnBu"

    fig, ax = plt.subplots(figsize=(10, max(4, 0.42 * len(data))))
    im = ax.imshow(data.to_numpy(), aspect="auto", cmap=cmap)

    ax.set_yticks(range(len(data.index)))
    ax.set_yticklabels(data.index)

    ax.set_xticks(range(len(labels)))
    ax.set_xticklabels(labels, rotation=0)

    ax.set_title(title, fontsize=14, fontweight="bold")
    ax.grid(False)

    for i in range(data.shape[0]):
        for j in range(data.shape[1]):
            val = data.iat[i, j]
            if pd.isna(val):
                txt = ""
            else:
                warn = False
                if low is not None and float(val) < float(low):
                    warn = True
                if high is not None and float(val) > float(high):
                    warn = True
                txt = f"⚠ {float(val):.2f}" if warn else f"{float(val):.2f}"

            ax.text(j, i, txt, ha="center", va="center", fontsize=11)

    fig.colorbar(im, ax=ax, fraction=0.02, pad=0.02)
    fig.tight_layout()
    return fig
