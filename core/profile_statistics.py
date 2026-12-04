"""Descriptive, temporal and spatial statistics for a filtered profile."""
from math import sqrt

import pandas as pd

from core.sensor_order import ordered_sensors


def descriptive_statistics(readings: pd.DataFrame, low: float, high: float, *, positions=None) -> pd.DataFrame:
    def summarize(values):
        outside = ~values.between(low, high)
        return {
            "N": len(values),
            "Mínimo": values.min(),
            "Máximo": values.max(),
            "Promedio": values.mean(),
            "Mediana": values.median(),
            "σ (N)": values.std(ddof=0),
            "S (N−1)": values.std(ddof=1),
            "Rango": values.max() - values.min(),
            "Lecturas fuera": int(outside.sum()),
            "% fuera": 100 * outside.mean(),
        }

    groups = readings.groupby("sensor", sort=False)["value"]
    rows = [{"Sensor": sensor, **summarize(groups.get_group(sensor))}
            for sensor in ordered_sensors(groups.groups, positions)]
    rows.append({"Sensor": "Global (todas las lecturas)", **summarize(readings["value"])})
    return pd.DataFrame(rows)


def thermal_fluctuation(sensor_summary: pd.DataFrame) -> pd.DataFrame:
    table = sensor_summary[["Sensor", "N", "Rango"]].rename(
        columns={"Rango": "Pico a pico (°C)"},
    )
    deviation = pd.concat([
        sensor_summary["Promedio"] - sensor_summary["Mínimo"],
        sensor_summary["Máximo"] - sensor_summary["Promedio"],
    ], axis=1).max(axis=1)
    table["Desvío máximo respecto a la media (°C)"] = deviation
    table["Semiamplitud 2S (°C)"] = 2 * sensor_summary["S (N−1)"]
    table["u temporal rectangular (°C)"] = deviation / sqrt(3)
    table.loc[table["N"] < 2, table.columns[2:]] = float("nan")
    return table


def align_temperatures(
    readings: pd.DataFrame, tolerance_seconds: int = 0,
) -> tuple[pd.DataFrame, pd.Series, int]:
    """Select complete rows by exact timestamp or by minute with a skew limit."""
    if not 0 <= tolerance_seconds <= 59:
        raise ValueError("La tolerancia debe estar entre 0 y 59 segundos.")
    data = readings.assign(
        instant=readings["timestamp"].dt.floor("min") if tolerance_seconds else readings["timestamp"],
    )
    if data.duplicated(["instant", "sensor"]).any():
        raise ValueError(
            "Hay más de una lectura por sensor en una clave temporal. "
            "Usa coincidencia exacta o revisa las marcas de tiempo."
        )
    wide = data.pivot(index="instant", columns="sensor", values="value")
    original = data.groupby("instant")["timestamp"].agg(["min", "max"])
    skew = (original["max"] - original["min"]).dt.total_seconds()
    complete = wide.dropna().loc[skew <= tolerance_seconds]
    return complete, skew.loc[complete.index], len(wide)


def reference_differences(complete: pd.DataFrame, reference: str) -> pd.DataFrame:
    differences = complete.sub(complete[reference], axis=0).abs()
    result = pd.DataFrame({
        "Sensor": differences.columns,
        "Δ máximo frente a la referencia (°C)": differences.max().to_numpy(),
        "Fecha/hora del Δ máximo": differences.idxmax().to_numpy(),
        "u espacial rectangular (°C)": differences.max().to_numpy() / sqrt(3),
    })
    result.attrs["reference_sensor"] = reference
    return result


def thermal_report(
    sensor_summary: pd.DataFrame,
    global_summary: pd.Series,
    fluctuation: pd.DataFrame,
    relative: pd.DataFrame | None,
    positions: dict[str, int],
    codes: dict[str, str],
    *, reference: str | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Build the per-sensor and equipment tables from the report workbook."""
    report = sensor_summary[["Sensor", "N", "S (N−1)", "Promedio", "Mínimo", "Máximo", "Rango", "Lecturas fuera"]].rename(
        columns={
            "N": "No. lecturas", "S (N−1)": "S T (°C)", "Promedio": "Media (°C)",
            "Mínimo": "Mínimo (°C)", "Máximo": "Máximo (°C)", "Rango": "Recorrido (°C)",
            "Lecturas fuera": "Fuera de rango",
        },
    )
    sensor_ids = report["Sensor"]
    if reference is None and relative is not None:
        reference = relative.attrs.get("reference_sensor")
    if reference is not None and reference not in set(sensor_ids):
        raise ValueError("La referencia debe pertenecer a los sensores del reporte.")
    report.insert(0, "Posición", sensor_ids.map(positions).astype("Int64"))
    report.insert(2, "Termorregistrador", sensor_ids.map(lambda sensor: codes.get(sensor, sensor)))
    if relative is None:
        report["Diferencia máx. referencia (°C)"] = float("nan")
    else:
        report["Diferencia máx. referencia (°C)"] = sensor_ids.map(
            relative.set_index("Sensor")["Δ máximo frente a la referencia (°C)"],
        )
    report["Desv. máx. media (°C)"] = sensor_ids.map(
        fluctuation.set_index("Sensor")["Desvío máximo respecto a la media (°C)"],
    )
    # Match the report's treatment of floating-point noise near zero.
    for source, target in (
        ("Diferencia máx. referencia (°C)", "Gradiente T (°C)"),
        ("Desv. máx. media (°C)", "Fluctuación T (°C)"),
    ):
        amplitude = report[source]
        report[target] = amplitude.mask(amplitude.abs() < 1e-10, 0) / sqrt(3)

    stability_points = report.loc[report["Sensor"].ne(reference)]
    rows = []
    for title, column, maximum in (
        ("Punto caliente", "Media (°C)", True),
        ("Punto frío", "Media (°C)", False),
        ("Máximo de máximos", "Máximo (°C)", True),
        ("Mínimo de mínimos", "Mínimo (°C)", False),
        ("Punto más estable (temporal)", "Fluctuación T (°C)", False),
        ("Punto menos estable (temporal)", "Fluctuación T (°C)", True),
        ("Punto más estable (espacial)", "Gradiente T (°C)", False),
        ("Punto menos estable (espacial)", "Gradiente T (°C)", True),
    ):
        candidates = stability_points if "estable" in title else report
        values = candidates[column].dropna()
        if values.empty:
            rows.append((title, float("nan"), None, None, None))
        else:
            row = candidates.loc[values.idxmax() if maximum else values.idxmin()]
            rows.append((title, row[column], row["Posición"], row["Sensor"], row["Termorregistrador"]))

    for title, value in (
        ("Gradiente del sistema", report["Media (°C)"].max() - report["Media (°C)"].min()
         if len(report) > 1 else float("nan")),
        ("Gradiente T máximo", stability_points["Gradiente T (°C)"].max()),
        ("Fluctuación T máxima", stability_points["Fluctuación T (°C)"].max()),
        ("Media global", global_summary["Promedio"]),
        ("Desviación estándar poblacional", global_summary["σ (N)"]),
    ):
        rows.append((title, value, None, None, None))

    characterization = pd.DataFrame(rows, columns=["Indicador", "Resultado (°C)", "Posición", "Sensor", "Termorregistrador"])
    characterization["Posición"] = characterization["Posición"].astype("Int64")
    return report[[
        "Posición", "Sensor", "Termorregistrador", "No. lecturas", "S T (°C)",
        "Diferencia máx. referencia (°C)", "Desv. máx. media (°C)", "Gradiente T (°C)",
        "Fluctuación T (°C)", "Media (°C)", "Mínimo (°C)", "Máximo (°C)", "Recorrido (°C)", "Fuera de rango",
    ]], characterization


def thermal_report_detail(
    readings: pd.DataFrame,
    report: pd.DataFrame,
    complete: pd.DataFrame,
    reference: str | None,
    tolerance_seconds: int,
) -> pd.DataFrame:
    """Trace each result to the original reading and, when aligned, its reference reading."""
    detail = readings[["timestamp", "sensor", "value"]].rename(
        columns={"timestamp": "Fecha/hora", "sensor": "Sensor", "value": "Temperatura (°C)"},
    ).merge(report[["Sensor", "Posición", "Termorregistrador", "Media (°C)"]], on="Sensor", validate="many_to_one")
    detail["Desv. respecto a media (°C)"] = (detail["Temperatura (°C)"] - detail["Media (°C)"]).abs()
    detail["Referencia"] = reference
    detail["Temperatura referencia (°C)"] = float("nan")
    if reference is not None and not complete.empty:
        stamps = detail["Fecha/hora"]
        keys = stamps.dt.floor("min") if tolerance_seconds else stamps
        detail["Temperatura referencia (°C)"] = keys.map(complete[reference])
    detail["Diferencia con referencia (°C)"] = (
        detail["Temperatura (°C)"] - detail["Temperatura referencia (°C)"]
    ).abs()
    return detail.sort_values(["Fecha/hora", "Posición"]).reset_index(drop=True)
