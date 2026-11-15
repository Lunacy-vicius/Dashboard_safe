import numpy as np
import pandas as pd

from core.sensor_order import ordered_sensors

def mean_kinetic_temperature(temp_c: pd.Series, ea_kj_mol: float = 83.144) -> float:
    """
    MKT en °C. Fórmula estándar:
      MKT = ( -Ea/R ) / ln( mean( exp( -Ea/(R*T) ) ) )
    con T en Kelvin, Ea en kJ/mol, R = 0.008314 kJ/mol/K.
    """
    t = pd.to_numeric(temp_c, errors="coerce").dropna()
    if t.empty:
        return float("nan")
    T = t.to_numpy(dtype=float) + 273.15
    R = 0.008314  # kJ/mol/K
    ea = float(ea_kj_mol)
    return float(( -ea / R ) / np.log(np.mean(np.exp(-ea / (R * T)))) - 273.15)

def oos_intervals(df: pd.DataFrame, ts_col: str, val_col: str, low: float | None, high: float | None):
    """
    Devuelve lista de intervalos (start, end) donde value está fuera de [low, high].
    Asume df ordenado por ts_col.
    """
    x = df[[ts_col, val_col]].dropna().sort_values(ts_col)
    if x.empty:
        return []

    v = x[val_col].to_numpy(dtype=float)
    bad = np.zeros(len(v), dtype=bool)
    if low is not None:
        bad |= v < low
    if high is not None:
        bad |= v > high

    ts = pd.to_datetime(x[ts_col]).to_numpy()
    intervals = []
    i = 0
    while i < len(bad):
        if not bad[i]:
            i += 1
            continue
        j = i
        while j + 1 < len(bad) and bad[j + 1]:
            j += 1
        intervals.append((pd.to_datetime(ts[i]), pd.to_datetime(ts[j])))
        i = j + 1
    return intervals

def sensor_summary(df_long: pd.DataFrame, variable: str, low: float | None, high: float | None, *, positions=None) -> pd.DataFrame:
    """
    df_long: timestamp, sensor, variable, value
    """
    x = df_long[df_long["variable"] == variable].copy()
    x["value"] = pd.to_numeric(x["value"], errors="coerce")
    g = x.groupby("sensor")["value"]

    out = pd.DataFrame({
        "min": g.min(),
        "mean": g.mean(),
        "max": g.max(),
        "n": g.count(),
    })

    bad = pd.Series(False, index=x.index)
    if low is not None:
        bad |= x["value"] < low
    if high is not None:
        bad |= x["value"] > high

    oos = x.assign(bad=bad).groupby("sensor")["bad"].agg(["sum", "mean"]).rename(columns={"sum":"n_oos","mean":"pct_oos"})
    out = out.join(oos, how="left")
    out["pct_oos"] = (out["pct_oos"] * 100.0).round(3)

    if variable == "temp_C":
        out["mkt_C"] = x.groupby("sensor")["value"].apply(mean_kinetic_temperature)
    return out.reindex(ordered_sensors(out.index, positions)).reset_index()
