from __future__ import annotations

import math

import matplotlib.colors as colors
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import matplotlib.ticker as ticker
import numpy as np
import pandas as pd
from matplotlib import font_manager
from matplotlib.text import Text

from core.number_format import format_excel


CHART_FONT_SIZE = 11
CHART_FONTS = ("Arial", "Times New Roman", "DejaVu Sans")
PROFILE_FIGSIZE = (8.5, 5.5)

# Paletas exclusivas de temperatura.
TEMPERATURE_PALETTES = {
    "perfil_relativo": "Azul–rojo equilibrado (anterior)",
    "perfil_suave": "Azul–rojo suave",
    "perfil_contraste": "Azul–rojo con contraste",
}

# Azul para frío, neutro para la media y rojo para caliente.
TEMPERATURE_PALETTE_COLORS = {
    "perfil_relativo": ("#215685", "#f7f7f7", "#b71937"),
    "perfil_suave": ("#4f8cb8", "#fafaf7", "#c86558"),
    "perfil_contraste": ("#1f6798", "#f8f8f5", "#b5353e"),
}

# Paletas de humedad: se conservan.
HUMIDITY_PALETTES = {
    "YlGnBu": "Amarillo–verde–azul (original)",
    "GnBu": "Verde–azul",
    "Blues": "Azules",
}

_AVAILABLE_FONTS = {
    font.name for font in font_manager.fontManager.ttflist
}


def resolve_chart_font(font_family: str) -> str:
    """Selecciona una fuente instalada o su sustitución."""
    candidates = {
        "Arial": ("Arial", "Liberation Sans", "DejaVu Sans"),
        "Times New Roman": (
            "Times New Roman",
            "Liberation Serif",
            "DejaVu Serif",
        ),
        "DejaVu Sans": ("DejaVu Sans",),
    }
    return next(
        font
        for font in candidates[font_family]
        if font in _AVAILABLE_FONTS
    )


CHART_FONT = resolve_chart_font("Arial")


def apply_chart_typography(
    fig,
    *,
    font_family: str = "Arial",
    font_size: int = CHART_FONT_SIZE,
):
    """Aplica la tipografía a todos los textos de la figura."""
    family = resolve_chart_font(font_family)
    for text in fig.findobj(Text):
        text.set_fontfamily([family, "DejaVu Sans"])
        text.set_fontsize(font_size)


def _ylabel_from_variable(variable: str) -> str:
    v = (variable or "").strip().lower()
    if v == "temp_c":
        return "Temperatura (°C)"
    if v == "rh_pct":
        return "Humedad relativa (%HR)"
    return variable


def _date_fmt_for_span(
    tmin: pd.Timestamp,
    tmax: pd.Timestamp,
) -> str:
    if pd.isna(tmin) or pd.isna(tmax):
        return "%d-%m-%Y %H:%M"
    if (tmax - tmin) >= pd.Timedelta(days=10):
        return "%d-%m-%Y"
    return "%d-%m-%Y %H:%M"


def format_time_axis(
    ax,
    tmin: pd.Timestamp,
    tmax: pd.Timestamp,
) -> None:
    locator = mdates.AutoDateLocator(minticks=5, maxticks=11)
    ax.xaxis.set_major_locator(locator)
    ax.xaxis.set_major_formatter(
        mdates.DateFormatter(_date_fmt_for_span(tmin, tmax))
    )
    for label in ax.get_xticklabels():
        label.set_rotation(45)
        label.set_ha("right")
        label.set_rotation_mode("anchor")


def add_acceptance_limits(
    ax,
    values,
    low,
    high,
    *,
    shade_outside: bool = True,
    decimals: int = 2,
) -> None:
    """Incluye datos y límites en el rango visible del eje Y."""
    values = np.asarray(values, dtype=float)
    finite = values[np.isfinite(values)]
    bounds = (
        [float(finite.min()), float(finite.max())]
        if finite.size
        else []
    )

    low = float(low) if low is not None and math.isfinite(low) else None
    high = (
        float(high)
        if high is not None and math.isfinite(high)
        else None
    )
    bounds.extend(limit for limit in (low, high) if limit is not None)

    if not bounds:
        return

    minimum, maximum = min(bounds), max(bounds)
    pad = max((maximum - minimum) * 0.10, 0.5)
    locator = ticker.MaxNLocator(
        nbins=8,
        min_n_ticks=1 if decimals == 0 else 4,
        integer=decimals == 0,
    )
    ticks = locator.tick_values(minimum - pad, maximum + pad)

    ax.yaxis.set_major_locator(locator)
    ax.yaxis.set_major_formatter(
        ticker.FuncFormatter(
            lambda value, _: format_excel(value, decimals)
        )
    )
    ax.set_ylim(ticks[0], ticks[-1])

    limit_color = "#b72039"

    if shade_outside and (
        low is None or high is None or low < high
    ):
        if low is not None:
            ax.axhspan(
                ticks[0],
                low,
                facecolor=limit_color,
                alpha=0.12,
                zorder=0.5,
            )
        if high is not None:
            ax.axhspan(
                high,
                ticks[-1],
                facecolor=limit_color,
                alpha=0.12,
                zorder=0.5,
            )

    for limit, label in (
        (low, "Límite bajo"),
        (high, "Límite alto"),
    ):
        if limit is not None:
            ax.axhline(
                limit,
                color=limit_color,
                linestyle="--",
                linewidth=1.5,
                label=f"{label} {format_excel(limit, decimals)}",
                zorder=3,
            )


def layout_profile_figure(
    fig,
    ax,
    *,
    font_family: str = "Arial",
    font_size: int = CHART_FONT_SIZE,
):
    """Acomoda la leyenda sin cubrir las fechas ni los datos."""
    apply_chart_typography(
        fig,
        font_family=font_family,
        font_size=font_size,
    )
    handles, labels = ax.get_legend_handles_labels()

    if not handles:
        fig.tight_layout()
        return

    for ncols in range(min(8, len(labels)), 0, -1):
        legend = fig.legend(
            handles,
            labels,
            loc="lower center",
            ncol=ncols,
            prop={
                "family": [
                    resolve_chart_font(font_family),
                    "DejaVu Sans",
                ],
                "size": font_size,
            },
            bbox_to_anchor=(0.5, 0.005),
            frameon=False,
        )
        fig.canvas.draw()
        bounds = legend.get_window_extent(
            fig.canvas.get_renderer()
        )

        if bounds.width <= fig.bbox.width * 0.98 or ncols == 1:
            break
        legend.remove()

    legend_height = bounds.height / fig.dpi + 0.15
    fig.set_figheight(
        max(fig.get_figheight(), legend_height + 4.5)
    )
    fig.tight_layout(
        rect=(0, legend_height / fig.get_figheight(), 1, 1)
    )


def plot_timeseries(
    df_long: pd.DataFrame,
    sensor: str,
    variable: str,
    low=None,
    high=None,
    intervals=None,
    season_bands=None,
    title=None,
    *,
    shade_outside: bool = True,
    decimals: int = 2,
    font_family: str = "Arial",
    font_size: int = CHART_FONT_SIZE,
):
    """Dibuja la serie de un sensor con sus límites e intervalos."""
    x = df_long[
        (df_long["sensor"] == sensor)
        & (df_long["variable"] == variable)
    ].copy()

    x["timestamp"] = pd.to_datetime(
        x["timestamp"], errors="coerce", dayfirst=True
    )
    x["value"] = pd.to_numeric(x["value"], errors="coerce")
    x = x.dropna(
        subset=["timestamp", "value"]
    ).sort_values("timestamp")

    fig, ax = plt.subplots(figsize=PROFILE_FIGSIZE)
    ax.plot(
        x["timestamp"],
        x["value"],
        linewidth=0.9,
        label=str(sensor),
    )

    add_acceptance_limits(
        ax,
        x["value"],
        low,
        high,
        shade_outside=shade_outside,
        decimals=decimals,
    )

    if intervals:
        for start, end in intervals:
            ax.axvspan(
                start,
                end,
                facecolor="#bd8835",
                alpha=0.18,
                zorder=1,
            )

    if season_bands:
        top = ax.get_ylim()[1]
        for band in season_bands:
            ax.axvspan(
                band["start"], band["end"], alpha=0.10
            )
            ax.text(
                band["start"],
                top,
                band.get("label", ""),
                va="top",
                fontsize=font_size,
            )

    ax.set_xlabel("Fecha y hora")
    ax.set_ylabel(_ylabel_from_variable(variable))
    ax.set_title(
        title or f"Perfil — {sensor}",
        fontsize=font_size,
    )
    ax.grid(True, alpha=0.35)

    tmin = x["timestamp"].min() if not x.empty else pd.NaT
    tmax = x["timestamp"].max() if not x.empty else pd.NaT

    format_time_axis(ax, tmin, tmax)
    layout_profile_figure(
        fig,
        ax,
        font_family=font_family,
        font_size=font_size,
    )
    return fig


def heatmap_summary(
    summary: pd.DataFrame,
    variable: str,
    low: float | None,
    high: float | None,
    title: str,
    *,
    decimals: int = 2,
    font_family: str = "Arial",
    font_size: int = CHART_FONT_SIZE,
    palette_name: str | None = None,
):
    """Heatmap de mínimo, máximo, promedio y MKT cuando corresponda."""
    v = (variable or "").strip().lower()
    allowed_palettes = (
        TEMPERATURE_PALETTES
        if v == "temp_c"
        else HUMIDITY_PALETTES
    )

    if palette_name is None:
        palette_name = (
            "perfil_relativo" if v == "temp_c" else "YlGnBu"
        )

    if palette_name not in allowed_palettes:
        raise ValueError(
            f"La paleta {palette_name!r} "
            f"no está permitida para {variable}."
        )

    if summary is None or summary.empty:
        fig, ax = plt.subplots(figsize=(8, 3))
        ax.axis("off")
        ax.set_title(title)
        apply_chart_typography(
            fig,
            font_family=font_family,
            font_size=font_size,
        )
        fig.tight_layout()
        return fig

    cols = []
    labels = []

    if "min" in summary.columns:
        cols.append("min")
        labels.append("Mínimo")

    if "max" in summary.columns:
        cols.append("max")
        labels.append("Máximo")

    if "mean" in summary.columns:
        cols.append("mean")
        labels.append("Promedio")

    if v == "temp_c" and "mkt_C" in summary.columns:
        cols.append("mkt_C")
        labels.append("MKT")

    data = summary.set_index("sensor")[cols]
    values = np.ma.masked_invalid(
        data.to_numpy(dtype=float, na_value=np.nan)
    )

    row_height = max(0.32, (font_size + 10) / 72)
    fig, ax = plt.subplots(
        figsize=(8.5, max(3.0, 1.3 + row_height * len(data)))
    )

    if values.count() == 0:
        ax.axis("off")
        ax.set_title(title)
        apply_chart_typography(
            fig,
            font_family=font_family,
            font_size=font_size,
        )
        fig.tight_layout()
        return fig

    minimum = float(values.min())
    maximum = float(values.max())
    reference = (minimum + maximum) / 2

    if "mean" in summary:
        means = pd.to_numeric(
            summary["mean"], errors="coerce"
        )
        weights = (
            pd.to_numeric(summary["n"], errors="coerce")
            if "n" in summary
            else pd.Series(1, index=summary.index)
        )
        included = (
            np.isfinite(means)
            & np.isfinite(weights)
            & (weights > 0)
        )
        if included.any():
            reference = float(
                np.average(
                    means[included],
                    weights=weights[included],
                )
            )

    # Cada variable utiliza exclusivamente sus propias paletas.
    if v == "temp_c":
        palette = colors.LinearSegmentedColormap.from_list(
            palette_name,
            TEMPERATURE_PALETTE_COLORS[palette_name],
            N=257,
        )
    else:
        palette = plt.get_cmap(palette_name).copy()

    if minimum < maximum:
        if not minimum < reference < maximum:
            reference = minimum + (maximum - minimum) / 2

        if v == "temp_c":
            norm = colors.TwoSlopeNorm(
                vmin=minimum,
                vcenter=reference,
                vmax=maximum,
            )
        else:
            norm = colors.Normalize(
                vmin=minimum,
                vmax=maximum,
            )

        unique_ticks = {}
        for value in (reference, minimum, maximum):
            unique_ticks.setdefault(
                format_excel(value, decimals),
                value,
            )
        ticks = sorted(unique_ticks.values())

    else:
        palette = colors.ListedColormap([palette(0.5)])
        norm = colors.Normalize(
            vmin=minimum - 0.5,
            vmax=maximum + 0.5,
        )
        ticks = [minimum]

    palette.set_bad("#e0e0e0")

    im = ax.imshow(
        values,
        aspect="auto",
        cmap=palette,
        norm=norm,
        interpolation="nearest",
    )

    ax.set_yticks(range(len(data.index)))
    ax.set_yticklabels(data.index)
    ax.set_xticks(range(len(labels)))
    ax.set_xticklabels(labels, rotation=0)

    ax.set_title(
        title,
        fontsize=font_size,
        fontweight="bold",
    )
    ax.grid(False)

    for index, val in np.ndenumerate(values.data):
        if not np.isfinite(val):
            continue

        warn = (
            (low is not None and val < low)
            or (high is not None and val > high)
        )
        number = format_excel(val, decimals)
        text = f"⚠ {number}" if warn else number

        rgb = np.array(palette(norm(val))[:3])
        linear = np.where(
            rgb <= 0.04045,
            rgb / 12.92,
            ((rgb + 0.055) / 1.055) ** 2.4,
        )
        luminance = linear @ [0.2126, 0.7152, 0.0722]

        row, column = index
        ax.text(
            column,
            row,
            text,
            ha="center",
            va="center",
            fontsize=font_size,
            color="white" if luminance < 0.179 else "black",
        )

    colorbar = fig.colorbar(
        im,
        ax=ax,
        fraction=0.02,
        pad=0.02,
        ticks=ticks,
    )
    colorbar.set_label("°C" if v == "temp_c" else "%HR")
    colorbar.ax.yaxis.set_major_formatter(
        ticker.FuncFormatter(
            lambda value, _: format_excel(value, decimals)
        )
    )

    apply_chart_typography(
        fig,
        font_family=font_family,
        font_size=font_size,
    )
    fig.tight_layout()

    # Amplía el ancho solo si los textos no caben en sus celdas.
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    cell_width = (
        ax.get_window_extent(renderer).width / len(cols)
    )
    cell_texts = list(ax.texts) + ax.get_xticklabels()
    text_width = max(
        (
            text.get_window_extent(renderer).width
            for text in cell_texts
        ),
        default=0,
    )

    if text_width > cell_width * 0.9:
        extra_width = (
            (text_width / 0.9 - cell_width)
            * len(cols)
            / fig.dpi
        )
        fig.set_figwidth(fig.get_figwidth() + extra_width)
        fig.tight_layout()

    return fig