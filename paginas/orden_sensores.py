import pandas as pd
import streamlit as st

from core.sensor_order import ordered_sensors, validate_positions


def edit_positions(sensors: list[str]) -> dict[str, int]:
    """Apply physical position edits together so users can swap two sensors."""
    positions = st.session_state.get("sensor_positions", {})
    with st.expander("Asignar posiciones a los sensores"):
        st.caption("Escribe la posición física de cada sensor. Usa un número diferente para cada uno.")
        table = pd.DataFrame({
            "Sensor": sensors,
            "Posición": [positions.get(sensor, index) for index, sensor in enumerate(sensors, start=1)],
        })
        version = st.session_state.get("sensor_positions_editor_version", 0)
        with st.form("sensor_positions_form"):
            edited = st.data_editor(
                table,
                key=f"sensor_positions_editor_{version}",
                disabled=["Sensor"],
                column_config={
                    "Posición": st.column_config.NumberColumn(
                        "Posición", min_value=1, step=1, format="%d", required=True,
                    ),
                },
                hide_index=True,
            )
            save = st.form_submit_button("Aplicar posiciones")
            reset = st.form_submit_button("Restaurar orden automático")
        if reset:
            st.session_state.pop("sensor_positions", None)
            st.session_state["sensor_positions_editor_version"] = version + 1
            st.rerun()
        if save:
            try:
                positions = validate_positions(edited.itertuples(index=False, name=None))
            except ValueError as exc:
                st.error(str(exc))
            else:
                st.session_state["sensor_positions"] = positions
                st.success("Posiciones aplicadas al perfil.")
    return positions


def sensor_multiselect(label, sensors, default, key, positions):
    # Preserve the selected subset when the user changes its physical order.
    previous = st.session_state.get(key)
    if previous is not None:
        selection = ordered_sensors((sensor for sensor in previous if sensor in sensors), positions)
        if selection != previous:
            st.session_state[key] = selection
    else:
        selection = default
    chosen = st.multiselect(label, sensors, default=selection if previous is None else None, key=key)
    return ordered_sensors(chosen, positions)
