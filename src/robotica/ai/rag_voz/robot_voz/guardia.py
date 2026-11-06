"""Guardia de la patrulla: la regla de seguridad del equipo + la cámara (solo sin eco) delante de CADA paso.

Reutiliza lo que ya está probado: la medida y la consulta a la cámara son las de Ejecutor.medir, y la decisión es
validador.movimiento_permitido (= seguridad.movement_allowed). Aquí solo se añade la ESPERA con límites:
  - obstáculo delante: se vuelve a medir cada `intervalo_s` hasta `espera_max_s`; si sigue, PatrullaBloqueada.
  - sin eco y la cámara no dice «suelo libre»: a la `max_denegaciones_camara`-ésima denegación seguida, PatrullaBloqueada.
Todo lo que no sea un permiso claro es una denegación. Los valores por defecto son una PROPUESTA sin medir en el robot.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from .estado import Estado
from .validador import movimiento_permitido


class PatrullaBloqueada(Exception):
    """La patrulla debe terminar: no se puede avanzar con seguridad y esperar más no ayuda."""


@dataclass
class Decision:
    permite: bool
    motivo: str
    con_eco: bool            # había lectura del ultrasonido (si no, la decisión pasó por la cámara)


class Guardia:
    def __init__(self, ejecutor, ficha_avanzar, umbral_cm: float = 15.0, reloj=time.monotonic, dormir=time.sleep,
                 espera_max_s: float = 10.0, intervalo_s: float = 0.5, max_denegaciones_camara: int = 2):
        """ejecutor: robot_voz.ejecutor.Ejecutor (para .medir). ficha_avanzar: la ficha «avanzar» del catálogo.
        umbral_cm: obstáculo mínimo (15 = el de la patrulla del equipo; el resto de comandos usan 25)."""
        self.ejecutor, self.ficha, self.umbral_cm = ejecutor, ficha_avanzar, umbral_cm
        self.reloj, self.dormir = reloj, dormir
        self.espera_max_s, self.intervalo_s, self.max_denegaciones_camara = espera_max_s, intervalo_s, max_denegaciones_camara

    def autorizar(self) -> Decision:
        """¿Se puede dar un paso AHORA? Nunca lanza: cualquier fallo es una denegación."""
        try:
            estado = Estado(obstacle_cm=None, postura="de_pie", minimum_obstacle_cm=self.umbral_cm,
                            network_connected=True)      # el enlace con el panel se gestiona fuera (decisión del equipo)
            self.ejecutor.medir(estado, True)
            permite = movimiento_permitido(self.ficha, estado)
            motivo = f"obstáculo={estado.obstacle_cm} cm"
            if estado.vision_motivo:
                motivo += f", cámara={estado.vision_motivo}"
            return Decision(bool(permite), motivo, estado.obstacle_cm is not None)
        except Exception as e:
            return Decision(False, f"error: {type(e).__name__}: {str(e)[:100]}", False)

    def esperar_paso_libre(self, inicial: Decision) -> Decision:
        """Vuelve a medir hasta que se pueda avanzar. Lanza PatrullaBloqueada si se agota el tiempo o la cámara
        deniega demasiadas veces seguidas. Devuelve la Decision que permitió."""
        t0, denegaciones_camara, d = self.reloj(), 0, inicial
        while not d.permite:
            if not d.con_eco:
                denegaciones_camara += 1
                if denegaciones_camara >= self.max_denegaciones_camara:
                    raise PatrullaBloqueada(f"sin eco y la cámara no confirma suelo libre ({d.motivo})")
            if self.reloj() - t0 >= self.espera_max_s:
                raise PatrullaBloqueada(f"obstáculo sin despejarse en {self.espera_max_s:g} s ({d.motivo})")
            self.dormir(self.intervalo_s)
            d = self.autorizar()
        return d
