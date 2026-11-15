from collections import defaultdict
from pathlib import Path

import streamlit as st

from core.huato import huato_measurements
from core.io import load_elitech_export, load_huato_export


def _logger_id(metadata, filename):
    return metadata["serie"] or Path(filename).stem


def load_measurements(files):
    frames, diagnostics = [], []
    huato_files, huato_errors = {}, {}
    channel_owners = defaultdict(set)
    for i, f in enumerate(files):
        try:
            detected = load_huato_export(f)
        except Exception as exc:
            huato_errors[i] = exc
            continue
        if detected is not None:
            huato_files[i] = detected
            _, metadata = detected
            identity = _logger_id(metadata, f.name)
            for channel in metadata["canales"]:
                channel_owners[channel].add(identity)

    for i, f in enumerate(files):
        key = f'import::{i}::{f.name}'
        try:
            if i in huato_errors:
                raise huato_errors[i]
            if i in huato_files:
                table, metadata = huato_files[i]
                shared = any(len(channel_owners[ch]) > 1 for ch in metadata["canales"])
                prefix = _logger_id(metadata, f.name) if shared else ""
                result, meta = huato_measurements(table, metadata, prefix)
                meta["hoja"] = "Datos HUATO"
                kind = "HUATO"
            else:
                elitech = load_elitech_export(f)
                if elitech is None:
                    st.warning(
                        f"{f.name}: formato sin reconocer. Sube la exportación original de HUATO o Elitech."
                    )
                    continue
                result, meta = elitech
                kind = "Elitech · formato reconocido"

            if meta["claves_duplicadas"] or meta["fuera_rango_fisico"]:
                st.error(f"{f.name}: hay marcas repetidas o lecturas fuera del rango físico.")
                continue
            if meta["mediciones_excluidas"]:
                st.warning(f"{f.name}: {meta['mediciones_excluidas']:,} lecturas requieren revisión.")
                if not st.checkbox("Continuar sin las lecturas inválidas", key=key+"accept"+str(meta)):
                    continue
            if result.empty:
                st.error(f"{f.name}: no hay lecturas válidas.")
                continue
            channels = result["sensor"].nunique()
            st.success(f"{kind} · {f.name} · {channels} canales · {len(result):,} lecturas")
            frames.append(result)
            diagnostics.append({"archivo": f.name, "formato": kind, **meta})
        except Exception as exc:
            st.error(f"{f.name}: {exc}")
    return frames, diagnostics
