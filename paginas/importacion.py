import streamlit as st

from core.dataloggers import read_logger_files


def load_measurements(files, capture=None):
    frames, diagnostics = [], []
    for index, record in enumerate(read_logger_files(files)):
        filename = record['archivo']
        if 'error' in record:
            if capture is not None:
                capture.add_note(f"Archivo no incluido: {filename}. {record['error']}")
            st.error(f"{filename}: {record['error']}")
            continue
        result, meta = record['datos'], record['diagnostico']
        if meta['mediciones_excluidas']:
            if capture is not None:
                capture.add_note(f"{filename}: {meta['mediciones_excluidas']} lecturas inválidas en la importación.")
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
