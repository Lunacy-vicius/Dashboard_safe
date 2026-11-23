import streamlit as st

from core.dataloggers import read_logger_files


def load_measurements(files):
    frames, diagnostics = [], []
    for index, record in enumerate(read_logger_files(files)):
        filename = record['archivo']
        if 'error' in record:
            st.error(f"{filename}: {record['error']}")
            continue
        result, meta = record['datos'], record['diagnostico']
        if meta['mediciones_excluidas']:
            st.warning(f"{filename}: {meta['mediciones_excluidas']:,} lecturas requieren revisión.")
            if not st.checkbox(
                'Continuar sin las lecturas inválidas', key=f'import::{index}::{filename}::accept::{meta}',
            ):
                continue
        if result.empty:
            st.error(f'{filename}: no hay lecturas válidas.')
            continue
        channels = result['sensor'].nunique()
        st.success(f"{record['formato']} · formato reconocido · {filename} · {channels} canales · {len(result):,} lecturas")
        frames.append(result)
        diagnostics.append({'archivo': filename, 'formato': record['formato'], **meta})
    return frames, diagnostics
