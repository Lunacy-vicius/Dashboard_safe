"""Order sensor identifiers by their numbers or by assigned physical position."""

import re
from collections.abc import Iterable, Mapping


def _natural_key(sensor: str):
    parts = re.split(r"([0-9]+)", sensor.casefold())
    return tuple(int(part) if index % 2 else part for index, part in enumerate(parts)), sensor


def ordered_sensors(sensors: Iterable[str], positions: Mapping[str, int] | None = None) -> list[str]:
    positions = positions or {}
    return sorted(
        sensors,
        key=lambda sensor: (sensor not in positions, positions.get(sensor, 0), _natural_key(sensor)),
    )


def validate_positions(pairs: Iterable[tuple[str, int]]) -> dict[str, int]:
    positions = {}
    used = set()
    for sensor, value in pairs:
        try:
            number = int(value)
        except (ValueError, TypeError, OverflowError):
            raise ValueError("Asigna un número entero positivo a cada sensor.") from None
        if number < 1 or number != value:
            raise ValueError("Asigna un número entero positivo a cada sensor.")
        if number in used:
            raise ValueError(f"La posición {number} está repetida. Cada sensor debe tener una posición distinta.")
        positions[sensor] = number
        used.add(number)
    return positions
