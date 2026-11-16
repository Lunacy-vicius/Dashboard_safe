import pandas as pd
import streamlit as st

from core.number_format import format_excel, round_measurements
from core.profile_statistics import (
    align_temperatures,
    descriptive_statistics,
    reference_differences,
    thermal_fluctuation,
    thermal_report,
    thermal_report_detail,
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


def _download_table(table, label, name, decimals=None):
    formatter = None if decimals is None else lambda value: format_excel(value, decimals)
    csv = table.to_csv(index=False, float_format=formatter)
    st.download_button(label, csv.encode("utf-8-sig"), file_name=f"{name}.csv",
                       mime="text/csv", key=name)


def _show_table(table, label, name, decimals):
    show_measurements(table, decimals, hide_index=True)
    _download_table(table, label, name, decimals)


def _select_alignment(temperatures, sensors):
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
        return pd.DataFrame(), pd.Series(dtype=float), tolerance

    st.caption(
        f"Instantes comparables: {len(complete):,} de {candidate_count:,} con datos de los "
        f"{len(sensors)} sensores y dentro de la tolerancia. Se conservan las marcas originales."
    )
    if complete.empty:
        st.info("Esta ventana no tiene instantes comparables con todos los sensores.")
    elif len(complete) < candidate_count:
        st.warning("La comparación entre sensores se limita a los instantes comparables.")
    return complete.reindex(columns=sensors), skew, tolerance


def _show_aligned_statistics(complete, skew, relative, decimals):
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

    if relative is not None:
        _show_table(relative, "Descargar diferencias frente a la referencia", "gradiente_referencia", decimals)


def _render_thermal(temperatures, summary, low, high, positions, codes, decimals):
    sensor_summary = summary.iloc[:-1]
    sensors = sensor_summary["Sensor"].tolist()
    fluctuation = thermal_fluctuation(sensor_summary)
    st.markdown("#### Resultados para reporte térmico")

    reference = None
    complete, skew, tolerance = pd.DataFrame(), pd.Series(dtype=float), 0
    if len(sensors) > 1:
        reference = st.selectbox(
            "Sensor junto al controlador", [None, *sensors],
            format_func=lambda value: "Sin asignar" if value is None else
            f"Posición {positions[value]} · {codes.get(value, value)}",
            key="stats_reference_sensor",
        )
        complete, skew, tolerance = _select_alignment(temperatures, sensors)
    else:
        st.info("La comparación entre sensores requiere al menos dos sensores de temperatura.")

    relative = reference_differences(complete, reference) if reference is not None and not complete.empty else None
    report, characterization = thermal_report(sensor_summary, summary.iloc[-1], fluctuation, relative, positions, codes)
    if low >= high:
        report["Fuera de rango"] = pd.NA
        st.warning("Corrige los límites de temperatura para calcular las lecturas fuera de rango.")
    else:
        st.caption(f"Rango de aceptación de temperatura de {format_excel(low, decimals)} a "
                   f"{format_excel(high, decimals)} °C, extremos incluidos.")
    if reference is None and len(sensors) > 1:
        st.info("Selecciona el sensor junto al controlador para calcular el gradiente T del reporte.")
    st.caption(
        "S T es la desviación estándar muestral. Gradiente T = máxima diferencia absoluta frente "
        "a la referencia ÷ √3. Fluctuación T = máxima desviación absoluta frente a la media del "
        "sensor ÷ √3. Se aplica el criterio de cálculo del Excel de referencia."
    )
    _show_table(report, "Descargar resultados por termorregistrador (CSV)", "reporte_termico_sensores", decimals)

    st.markdown("##### Caracterización del equipo")
    st.caption(
        "Puntos caliente y frío según la media de cada sensor. El gradiente del sistema es la "
        "diferencia entre esas medias. En empate se muestra la primera posición. "
        "La referencia se incluye en la estabilidad espacial y su diferencia consigo misma es cero."
    )
    _show_table(characterization, "Descargar caracterización del equipo (CSV)", "reporte_termico_equipo", decimals)
    detail = thermal_report_detail(temperatures, report, complete, reference, tolerance)
    _download_table(detail, "Descargar cálculo por lectura (CSV)", "reporte_termico_lecturas")

    with st.expander("Estadísticos complementarios de fluctuación y gradiente"):
        st.markdown("##### Fluctuación térmica")
        _show_table(fluctuation, "Descargar fluctuación por sensor", "fluctuacion_termica", decimals)
        st.caption("Pico a pico = máximo − mínimo. 2S es la semiamplitud de ±2S. "
                   "Con menos de dos lecturas no se informa fluctuación.")
        if not complete.empty:
            st.markdown("##### Gradiente térmico")
            if tolerance:
                st.caption(f"Desfase máximo observado entre lecturas comparadas: {format_excel(skew.max(), decimals)} s.")
            _show_aligned_statistics(complete, skew, relative, decimals)


def render(df_long, t_low, t_high, rh_low, rh_high, *, positions=None, sensor_codes=None, decimals: int = 2):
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
            temperatures, temperature_summary = readings, table
    st.caption(
        "El promedio y la desviación globales usan todas las lecturas individuales. "
        "La desviación global incluye diferencias entre sensores y a lo largo del tiempo. "
        "El porcentaje fuera de límites es por lecturas."
    )
    if temperatures is not None:
        if not positions:
            positions = {sensor: index for index, sensor in enumerate(temperature_summary["Sensor"].iloc[:-1], 1)}
        _render_thermal(temperatures, temperature_summary, t_low, t_high, positions, sensor_codes or {}, decimals)
