"""Aclaración de órdenes ambiguas: en vez de rechazar «gira», el asistente pregunta «¿girar izquierda o girar derecha?».

Reglas (acordadas con el equipo):
  - Solo se pregunta cuando las REGLAS dudan entre dos comandos (Plan.aclarar). El LLM no interviene.
  - UNA sola pregunta por orden. Se responde con la frase siguiente; si no elige una opción, la orden se cancela.
  - La respuesta no ejecuta nada por sí sola: vuelve a planificar la frase original con esa elección y pasa por el
    validador y la seguridad como cualquier otra orden.
  - Una negación («no a la izquierda») nunca cuenta como elección.
  - «Para» (parada) cancela la pregunta: la parada tiene prioridad absoluta y se decide antes de llegar aquí.
  - La pregunta caduca (`vigencia_s`); con vigencia 0 no se pregunta nunca y todo vuelve a rechazarse como antes.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from .planner import Plan, PlanificadorReglas, resolver_aclaracion
from .rag import Ficha


@dataclass
class _Pendiente:
    texto: str
    segmento: int
    candidatas: list[str]
    hasta: float


class Aclaracion:
    def __init__(self, catalogo: dict[str, Ficha], vigencia_s: float = 15.0, reloj=time.monotonic):
        self.catalogo, self.vigencia_s, self._reloj = catalogo, vigencia_s, reloj
        self._pend: _Pendiente | None = None

    def hay_pendiente(self) -> bool:
        return self._pend is not None

    def cancelar(self) -> None:
        self._pend = None

    def preguntar(self, plan: Plan) -> str | None:
        """Texto de la pregunta, y deja la orden pendiente. None si no procede preguntar (el rechazo sigue como antes)."""
        if self.vigencia_s <= 0 or len(plan.aclarar) < 2 or plan.aclarar_segmento < 0 or plan.acciones:
            return None
        opciones = [i.replace("_", " ") for i in plan.aclarar]
        self._pend = _Pendiente(plan.texto, plan.aclarar_segmento, list(plan.aclarar), self._reloj() + self.vigencia_s)
        return f"¿{' o '.join(opciones)}? (responde con una de las opciones; otra cosa cancela la orden)"

    def responder(self, respuesta: str, reglas: PlanificadorReglas) -> tuple[str, Plan | None, str]:
        """(veredicto, plan, orden_original). La pregunta se consume SIEMPRE: no hay segunda oportunidad.

        veredicto: 'resuelta' (plan listo para validar y ejecutar) | 'cancelada' (la respuesta no elige una opción)
                 | 'caducada' (llegó tarde: la frase es una orden nueva y el que llama la planifica como tal)."""
        pend, self._pend = self._pend, None
        assert pend is not None, "responder() sin pregunta pendiente"
        if self._reloj() > pend.hasta:
            return "caducada", None, pend.texto
        elegida = resolver_aclaracion(respuesta, [self.catalogo[i] for i in pend.candidatas])
        if elegida is None:
            return "cancelada", None, pend.texto
        plan = reglas.planificar(pend.texto, forzar={pend.segmento: elegida})
        plan.aclarar, plan.aclarar_segmento = [], -1        # una sola pregunta por orden: si algo más falla, se rechaza
        return "resuelta", plan, pend.texto
