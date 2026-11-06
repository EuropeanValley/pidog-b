"""Regla de seguridad de movimiento.

Usa `robotica.safety.movement_allowed` del repo del equipo si está disponible; si no, una copia
con la MISMA lógica (copiada de la plantilla, src/robotica/safety.py). Un test comprueba la copia.
"""
from __future__ import annotations

try:  # el repo del equipo
    from robotica.safety import movement_allowed  # type: ignore
    ORIGEN = "robotica.safety (repo del equipo)"
except Exception:  # pragma: no cover - depende del entorno
    ORIGEN = "copia local de la plantilla"

    def movement_allowed(*, emergency_stop: bool, network_connected: bool,
                         obstacle_cm: float | None, minimum_obstacle_cm: float) -> bool:
        if emergency_stop or not network_connected:
            return False
        if obstacle_cm is None or obstacle_cm <= 0:
            return False
        if minimum_obstacle_cm < 0:
            raise ValueError("minimum_obstacle_cm no puede ser negativo")
        return obstacle_cm > minimum_obstacle_cm
