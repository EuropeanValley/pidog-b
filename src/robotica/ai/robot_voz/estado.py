from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Estado:
    """Lo que el validador necesita saber del robot en el instante de validar."""
    emergency_stop: bool = False
    network_connected: bool = True      # enlace con el panel (ver reto: pérdida de enlace -> parar)
    obstacle_cm: float | None = None    # None = lectura no fiable -> se deniega movimiento
    postura: str = "tumbado"            # 'tumbado' | 'sentado' | 'de_pie' | 'desconocida'
    minimum_obstacle_cm: float = 25.0   # valor de ejemplo; el real lo fija el equipo (x2)
    vision_ok: bool = False             # la cámara dijo «suelo_libre» en ESTA medición (solo se consulta si no hay eco)
    vision_motivo: str = ""             # texto del veredicto, para el log y los rechazos
