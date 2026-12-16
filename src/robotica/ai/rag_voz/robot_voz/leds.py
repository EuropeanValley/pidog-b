"""Indicador de estado con la tira RGB del PiDog (SIN probar en el robot real).

escuchando -> cian, patrón 'listen' (respira hacia los lados), lenta
procesando  -> amarillo, patrón 'boom' (pulsos rápidos)
Un fallo del LED nunca debe romper el control del robot: todo va dentro de try/except.
"""
from __future__ import annotations

import threading
import time

ESTADOS = {
    "escuchando": dict(style="listen", color="cyan", bps=0.5, brightness=0.8),
    "procesando": dict(style="boom", color="yellow", bps=3, brightness=0.8),
}
MIN_PROCESANDO_S = 0.5     # con reglas se planifica en ~1 ms: sin mínimo no se vería


class Leds:
    def __init__(self, rgb_strip=None):
        self.rgb, self.actual, self._t_proc = rgb_strip, None, 0.0
        self._lock = threading.Lock()

    def _poner(self, estado: str) -> None:
        # Sin «si ya estaba así, no hacer nada»: la patrulla cambia el LED por su cuenta y este
        # objeto no se entera, así que siempre se reescribe al volver a «escuchando».
        with self._lock:
            self.actual = estado
            if self.rgb is None:
                return
            try:
                self.rgb.set_mode(**ESTADOS[estado])
            except Exception:
                pass

    def procesando(self) -> None:
        self._t_proc = time.monotonic()
        self._poner("procesando")

    def escuchando(self, respetar_minimo: bool = True) -> None:
        """Vuelve a «escuchando». Si hace falta, espera lo que falte para que «procesando» se vea
        (se llama desde un hilo aparte, no desde el bucle que oye)."""
        if respetar_minimo and self.actual == "procesando":
            falta = MIN_PROCESANDO_S - (time.monotonic() - self._t_proc)
            if falta > 0:
                time.sleep(falta)
        self._poner("escuchando")