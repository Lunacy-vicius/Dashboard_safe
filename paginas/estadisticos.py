import pandas as pd
import streamlit as st


def render(df_long, t_low, t_high, rh_low, rh_high):
    st.subheader('Estadísticos')
    if df_long is None or df_long.empty:
        st.info('Primero carga datos en Dataloggers.')
        return
    st.caption('Se usan las lecturas del filtro temporal aplicado en Dataloggers. S es la desviación estándar muestral (n−1).')
    for variable, title, low, high in [('temp_C', 'Temperatura (°C)', t_low, t_high), ('rh_pct', 'Humedad relativa (%)', rh_low, rh_high)]:
        x = df_long[df_long.variable.eq(variable)]
        if x.empty:
            continue
        st.markdown(f'#### {title}')
        def summarize(v):
            return {'N': v.count(), 'Mínimo': v.min(), 'Máximo': v.max(), 'Promedio': v.mean(),
                    'Mediana': v.median(), 'S': v.std(ddof=1), 'Rango': v.max()-v.min(),
                    'Lecturas fuera': int((~v.between(low, high)).sum()),
                    '% fuera': (~v.between(low, high)).mean()*100}
        rows = [{'Sensor': sensor, **summarize(g.value)} for sensor, g in x.groupby('sensor')]
        rows.append({'Sensor': 'Global (todas las lecturas)', **summarize(x.value)})
        table = pd.DataFrame(rows)
        st.dataframe(table, use_container_width=True)
        st.download_button(f'Descargar estadísticos: {title}', table.to_csv(index=False).encode('utf-8-sig'),
                           file_name=f'estadisticos_{variable}.csv', mime='text/csv', key='stats_'+variable)
    st.caption('El promedio global se calcula con todas las lecturas; el porcentaje fuera de límites es por lecturas, no por tiempo. MKT permanece disponible en los resúmenes existentes.')
