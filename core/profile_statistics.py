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
    return pd.DataFrame({
        "Sensor": differences.columns,
        "Δ máximo frente a la referencia (°C)": differences.max().to_numpy(),
        "Fecha/hora del Δ máximo": differences.idxmax().to_numpy(),
        "u espacial rectangular (°C)": differences.max().to_numpy() / sqrt(3),
    })
