import streamlit as st

from core.number_format import format_excel, round_measurements
from core.profile_statistics import (
    align_temperatures,
    descriptive_statistics,
    reference_differences,
    thermal_fluctuation,
)


def show_measurements(table, decimals: int, *, hide_index: bool = False):
    columns = {
        column: st.column_config.NumberColumn(format=f"%.{decimals}f")
        for column in table.select_dtypes(include="floating").columns
    }
    st.dataframe(
        round_measurements(table, decimals),
        column_config=columns,
        use_container_width=True,
        hide_index=hide_index,
    )


def _show_table(table, label, name, decimals):
    show_measurements(table, decimals, hide_index=True)
    csv = table.to_csv(index=False, float_format=lambda value: format_excel(value, decimals))
    st.download_button(label, csv.encode("utf-8-sig"), file_name=f"{name}.csv",
                       mime="text/csv", key=name)


def _render_thermal(temperatures, sensor_summary, decimals):
    st.markdown("#### Fluctuación térmica")
    fluctuation = thermal_fluctuation(sensor_summary)
    _show_table(fluctuation, "Descargar fluctuación por sensor", "fluctuacion_termica", decimals)
    st.caption(
        "Pico a pico = máximo − mínimo en cada sensor. 2S es la semiamplitud de ±2S. "
        "La u temporal divide el desvío máximo respecto a la media entre √3 "
        "y supone una distribución rectangular. Con menos de dos lecturas no se informa fluctuación."
    )

    st.markdown("#### Gradiente térmico")
    sensors = sensor_summary["Sensor"].tolist()
    if len(sensors) < 2:
        st.info("El gradiente requiere por lo menos dos sensores de temperatura.")
        return
    mode = st.radio("Coincidencia de lecturas", ["Fecha y hora exactas", "Mismo minuto con tolerancia"],
                    horizontal=True, key="stats_alignment")
    tolerance = 0
    if mode == "Mismo minuto con tolerancia":
        tolerance = st.number_input("Diferencia máxima entre relojes (s)", 1, 59, 5,
                                    key="stats_alignment_tolerance")
        st.caption("Usa esta opción cuando los equipos midieron juntos y sabes que sus relojes tienen un desfase.")
    try:
        complete, skew, candidate_count = align_temperatures(temperatures, tolerance)
    except ValueError as exc:
        st.warning(str(exc))
        return

    st.caption(
        f"Instantes comparables: {len(complete):,} de {candidate_count:,} con datos de los "
        f"{len(sensors)} sensores y dentro de la tolerancia. Se conservan las marcas originales."
    )
    if complete.empty:
        st.info("No hay instantes comparables para calcular el gradiente en esta ventana.")
        return
    if len(complete) < candidate_count:
        st.warning("Los gradientes se calculan únicamente en los instantes comparables.")
    if tolerance:
        st.caption(f"Desfase máximo observado entre lecturas comparadas: {format_excel(skew.max(), decimals)} s.")

    complete = complete.reindex(columns=sensors)
    means = complete.mean()
    widest = complete.max(axis=1) - complete.min(axis=1)
    instant = widest.idxmax()
    peak = complete.loc[instant]
    cols = st.columns(2)
    cols[0].metric("Gradiente de medias", f"{format_excel(means.max() - means.min(), decimals)} °C")
    cols[0].caption(f"Medias mínima y máxima: {means.idxmin()} y {means.idxmax()}.")
    cols[1].metric("Gradiente simultáneo máximo", f"{format_excel(widest.max(), decimals)} °C")
    cols[1].caption(f"{instant:%d/%m/%Y %H:%M:%S} · {peak.idxmin()} a {peak.idxmax()}.")
    gradients = widest.rename("Gradiente simultáneo (°C)").reset_index()
    gradients["Desfase entre relojes (s)"] = skew.to_numpy()
    _show_table(gradients, "Descargar gradiente por instante", "gradiente_termico", decimals)

    reference = st.selectbox(
        "Sensor de referencia (opcional)", [None, *sensors],
        format_func=lambda value: "Sin asignar" if value is None else str(value),
        key="stats_reference_sensor",
    )
    if reference is not None:
        table = reference_differences(complete, reference)
        st.caption("Δ máximo = mayor diferencia absoluta con la referencia en los instantes comparables. "
                   "La u espacial divide ese Δ entre √3 bajo hipótesis rectangular.")
        _show_table(table, "Descargar diferencias frente a la referencia", "gradiente_referencia", decimals)
    st.caption("Los límites de aceptación de fluctuación y gradiente se establecen en el protocolo del equipo.")


def render(df_long, t_low, t_high, rh_low, rh_high, *, positions=None, decimals: int = 2):
    st.subheader("Estadísticos")
    if df_long is None or df_long.empty:
        st.info("Primero carga datos en Dataloggers.")
        return
    st.caption(
        "Se usan las lecturas del periodo seleccionado en Dataloggers. "
        "σ usa N y describe la dispersión de las lecturas observadas. "
        "S usa N−1 para conservar la comparación con Excel y calcular 2S. "
        "S requiere al menos dos lecturas."
    )
    units = [("temp_C", "Temperatura (°C)", t_low, t_high),
             ("rh_pct", "Humedad relativa (%)", rh_low, rh_high)]
    temperatures = None
    for variable, title, low, high in units:
        readings = df_long.loc[df_long["variable"].eq(variable)].dropna(subset=["value"])
        if readings.empty:
            continue
        st.markdown(f"#### {title}")
        table = descriptive_statistics(readings, low, high, positions=positions)
        _show_table(table, f"Descargar estadísticos de {title.lower()}", f"estadisticos_{variable}", decimals)
        if variable == "temp_C":
            temperatures, temperature_summary = readings, table.iloc[:-1]
    st.caption(
        "El promedio y la desviación globales usan todas las lecturas individuales. "
        "La desviación global incluye diferencias entre sensores y a lo largo del tiempo. "
        "El porcentaje fuera de límites es por lecturas."
    )
    if temperatures is not None:
        _render_thermal(temperatures, temperature_summary, decimals)
