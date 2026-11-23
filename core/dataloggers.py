"""Combine supported logger exports while keeping instrument identities distinct."""
from collections import defaultdict
from pathlib import Path

from core.huato import huato_measurements
from core.io import _bytes_io, load_elitech_export, load_huato_export
from core.testo import load_testo_export


def read_logger(file):
    """Return the recognized brand, normalized measurements and diagnostics."""
    testo = load_testo_export(_bytes_io(file).getvalue(), Path(file.name).stem)
    if testo is not None:
        return "Testo", *testo
    huato = load_huato_export(file)
    if huato is not None:
        frame, metadata = huato_measurements(*huato)
        metadata["hoja"] = "Datos HUATO"
        return "HUATO", frame, metadata
    elitech = load_elitech_export(file)
    if elitech is not None:
        return "Elitech", *elitech
    raise ValueError("Formato sin reconocer. Sube una tabla original de lecturas de Testo, HUATO o Elitech.")


def read_logger_files(files):
    """Isolate file failures and qualify colliding names across physical loggers."""
    records = []
    owners = defaultdict(set)
    for file in files:
        record = {"archivo": file.name}
        try:
            brand, frame, metadata = read_logger(file)
            if metadata["claves_duplicadas"] or metadata["fuera_rango_fisico"]:
                raise ValueError("Hay marcas repetidas o lecturas fuera del rango físico.")
            identity = (brand, str(metadata.get("serie") or metadata.get("instrumento") or Path(file.name).stem))
            record.update(formato=brand, datos=frame, diagnostico=metadata, identidad=identity)
            for sensor in frame["sensor"].unique():
                owners[sensor].add(identity)
        except Exception as exc:
            record["error"] = str(exc)
        records.append(record)

    # Stable prefixes do not depend on upload order or on overlapping timestamps.
    reserved = set(owners)
    assigned = {}
    for sensor, identities in sorted(owners.items()):
        if len(identities) == 1:
            assigned[(sensor, next(iter(identities)))] = sensor
            continue
        for identity in sorted(identities):
            base = f"{identity[0]} {identity[1]} · {sensor}"
            name, suffix = base, 2
            while name in reserved:
                name = f"{base} ({suffix})"
                suffix += 1
            assigned[(sensor, identity)] = name
            reserved.add(name)

    for record in records:
        if "error" in record:
            continue
        frame = record["datos"].copy()
        frame["sensor_origen"] = frame["sensor"]
        frame["sensor"] = frame["sensor"].map(lambda sensor: assigned[(sensor, record["identidad"])])
        frame["marca"] = record["formato"]
        frame["archivo_origen"] = record["archivo"]
        record["datos"] = frame
        record["diagnostico"]["sensores"] = ", ".join(frame["sensor"].unique())
    return records
