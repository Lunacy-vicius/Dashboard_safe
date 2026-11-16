from __future__ import annotations

import pandas as pd

# Recurso CSV (Datamx/CKAN) que declara como fuente el SMN-CONAGUA
# Dataset: "Temperaturas y Lluvias Mensuales en México (1985-2025)"
DATAMX_MONTHLY_URL = (
    "https://datamx.io/dataset/af0e01e5-7867-44bc-84ac-0b31573aa0ae/"
    "resource/917506fc-a09d-4e81-9d75-5e1f11bf1a14/download/data.csv"
)

EXPECTED_COLS = {"PERIODO", "CVE_ENT", "ENTIDAD", "MINIMA", "MEDIA", "MAXIMA", "PRECIPITACION"}


def load_monthly_summaries(url: str = DATAMX_MONTHLY_URL) -> pd.DataFrame:
    """
    Carga resúmenes mensuales por entidad federativa:
      - periodo (datetime, mensual)
      - cve_ent (int)
      - entidad (str)
      - t_min_c, t_mean_c, t_max_c (float)
      - precip_mm (float)
    """
    df = pd.read_csv(url)

    missing = EXPECTED_COLS - set(df.columns)
    if missing:
        raise ValueError(f"CSV no trae columnas esperadas. Faltan: {sorted(missing)}")

    out = df.rename(
        columns={
            "PERIODO": "periodo",
            "CVE_ENT": "cve_ent",
            "ENTIDAD": "entidad",
            "MINIMA": "t_min_c",
            "MEDIA": "t_mean_c",
            "MAXIMA": "t_max_c",
            "PRECIPITACION": "precip_mm",
        }
    ).copy()

    out["periodo"] = pd.to_datetime(out["periodo"], errors="coerce")
    out["cve_ent"] = pd.to_numeric(out["cve_ent"], errors="coerce").astype("Int64")

    for c in ["t_min_c", "t_mean_c", "t_max_c", "precip_mm"]:
        out[c] = pd.to_numeric(out[c], errors="coerce")

    out = out.dropna(subset=["periodo", "entidad"]).sort_values(["entidad", "periodo"]).reset_index(drop=True)
    out["year"] = out["periodo"].dt.year.astype("Int64")
    out["month"] = out["periodo"].dt.month.astype("Int64")
    return out


def list_entidades(df: pd.DataFrame) -> list[str]:
    return sorted(df["entidad"].dropna().astype(str).unique().tolist())


def filter_summaries(
    df: pd.DataFrame,
    entidades: list[str] | None = None,
    year_min: int | None = None,
    year_max: int | None = None,
) -> pd.DataFrame:
    x = df.copy()
    if entidades:
        x = x[x["entidad"].isin(entidades)]
    if year_min is not None:
        x = x[x["year"] >= year_min]
    if year_max is not None:
        x = x[x["year"] <= year_max]
    return x.sort_values(["entidad", "periodo"]).reset_index(drop=True)


def monthly_climatology(
    df: pd.DataFrame,
    baseline_years: tuple[int, int] = (1991, 2020),
    entidades: list[str] | None = None,
) -> pd.DataFrame:
    """
    Climatología mensual promedio (por entidad, mes) para un periodo base (default 1991-2020).
    Devuelve columnas:
      entidad, month, t_min_c, t_mean_c, t_max_c, precip_mm
    """
    x = df.copy()
    if entidades:
        x = x[x["entidad"].isin(entidades)]

    y0, y1 = baseline_years
    x = x[(x["year"] >= y0) & (x["year"] <= y1)]

    clim = (
        x.groupby(["entidad", "month"], as_index=False)[["t_min_c", "t_mean_c", "t_max_c", "precip_mm"]]
        .mean(numeric_only=True)
        .sort_values(["entidad", "month"])
        .reset_index(drop=True)
    )
    return clim


def classify_seasons(
    clim: pd.DataFrame,
    rainy_q: float = 0.75,
    warm_q: float = 0.75,
    cold_q: float = 0.25,
) -> pd.DataFrame:
    """
    Etiqueta estaciones por entidad y mes usando cuantiles de la climatología:
      1) lluviosa: precip >= q(rainy_q)
      2) cálida:   t_mean >= q(warm_q) (solo si NO fue lluviosa)
      3) fría:     t_mean <= q(cold_q) (solo si NO fue lluviosa)
      4) transición: lo demás
    """
    x = clim.copy()

    def _label_group(g: pd.DataFrame) -> pd.DataFrame:
        g = g.copy()
        p_thr = g["precip_mm"].quantile(rainy_q) if g["precip_mm"].notna().any() else None
        w_thr = g["t_mean_c"].quantile(warm_q) if g["t_mean_c"].notna().any() else None
        c_thr = g["t_mean_c"].quantile(cold_q) if g["t_mean_c"].notna().any() else None

        season = []
        for _, r in g.iterrows():
            s = "transición"
            if p_thr is not None and pd.notna(r["precip_mm"]) and r["precip_mm"] >= p_thr:
                s = "lluviosa"
            else:
                if w_thr is not None and pd.notna(r["t_mean_c"]) and r["t_mean_c"] >= w_thr:
                    s = "cálida"
                elif c_thr is not None and pd.notna(r["t_mean_c"]) and r["t_mean_c"] <= c_thr:
                    s = "fría"
            season.append(s)

        g["season"] = season
        g["p_thr"] = p_thr
        g["warm_thr"] = w_thr
        g["cold_thr"] = c_thr
        return g

    groups = [_label_group(group) for _, group in x.groupby("entidad", sort=False)]
    out = pd.concat(groups) if groups else _label_group(x.iloc[:0])
    return out.sort_values(["entidad", "month"]).reset_index(drop=True)
