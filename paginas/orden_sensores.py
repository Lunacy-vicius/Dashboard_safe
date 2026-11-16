from itertools import count

import pandas as pd
import streamlit as st

from core.sensor_order import ordered_sensors, validate_positions


def edit_positions(sensors: list[str]) -> dict[str, int]:
    """Apply physical position edits together so users can swap two sensors."""
    saved = st.session_state.get("sensor_positions", {})
    used = {saved[sensor] for sensor in sensors if sensor in saved}
    available = (position for position in count(1) if position not in used)
    positions = {sensor: saved[sensor] if sensor in saved else next(available) for sensor in sensors}
    codes = st.session_state.get("sensor_codes", {})
    with st.expander("Asignar posiciones a los sensores"):
        st.caption(
            "Asigna una posición física distinta a cada sensor. "
            "Si el código del termorregistrador es distinto al identificador importado, escríbelo aquí."
        )
        table = pd.DataFrame({
            "Sensor": sensors,
            "Posición": [positions[sensor] for sensor in sensors],
            "Código del termorregistrador": [codes.get(sensor, "") for sensor in sensors],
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
                positions = validate_positions(edited[["Sensor", "Posición"]].itertuples(index=False, name=None))
            except ValueError as exc:
                st.error(str(exc))
            else:
                st.session_state["sensor_positions"] = positions
                st.session_state["sensor_codes"] = {
                    sensor: code for sensor, code in zip(
                        edited["Sensor"], edited["Código del termorregistrador"].fillna("").str.strip(),
                    ) if code
                }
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
