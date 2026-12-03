"""Validador determinista: lo único que decide si una propuesta de la IA llega al robot.

No confía en el planificador ni en el LLM: comprueba contra el catálogo, rangos, postura y seguridad.
Una propuesta con CUALQUIER fallo se rechaza entera (no se ejecuta una parte): bloquear y avisar.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .estado import Estado
from .planner import MAX_ACCIONES, Plan
from .rag import Ficha
from . import seguridad

PRERREQUISITO = {"de_pie": "levantarse", "sentado": "sentarse"}


@dataclass
class Paso:
    ficha: Ficha
    params: dict
    automatico: bool = False       # añadido por el validador (p. ej. levantarse antes de andar)


@dataclass
class Resultado:
    pasos: list[Paso] = field(default_factory=list)
    rechazo: str | None = None


def movimiento_permitido(ficha: Ficha, estado: Estado, obstaculo_ya_medido: bool = True) -> bool:
    """obstaculo_ya_medido=False: no se mira el obstáculo (parada de emergencia y enlace SÍ). Solo para pasos que van
    DESPUÉS de un cambio de postura dentro del plan: la lectura actual es de otra postura y no vale (en la Pi, sentado
    el sensor daba None). El Ejecutor vuelve a medir y a comprobar la regla completa justo antes de cada paso."""
    if not ficha.movimiento:
        return True
    if not obstaculo_ya_medido:
        obstaculo = float("inf")
    elif estado.obstacle_cm is None and estado.vision_ok:
        # Sin eco del ultrasonido, pero la cámara vio suelo libre: «no hay nada al alcance» (inf). La cámara NUNCA se
        # usa si el ultrasonido dio una lectura, y emergency_stop/enlace los sigue decidiendo la regla del equipo.
        obstaculo = float("inf")
    else:
        obstaculo = estado.obstacle_cm
    return seguridad.movement_allowed(
        emergency_stop=estado.emergency_stop, network_connected=estado.network_connected,
        obstacle_cm=obstaculo,
        minimum_obstacle_cm=estado.minimum_obstacle_cm)


def _texto_camara(estado: Estado) -> str:
    return f", cámara={estado.vision_motivo}" if estado.vision_motivo else ""


def _completar(ficha: Ficha, params: dict) -> dict | str:
    """Devuelve los parámetros completos o un texto con el motivo del rechazo."""
    desconocidos = set(params) - set(ficha.params)
    if desconocidos:
        return f"{ficha.id}: parámetros no permitidos {sorted(desconocidos)}"
    out = {}
    for nombre, lim in ficha.params.items():
        v = params.get(nombre, lim["default"])
        if isinstance(v, bool) or not isinstance(v, int):
            return f"{ficha.id}: {nombre} debe ser un entero (recibido {v!r})"
        if not lim["min"] <= v <= lim["max"]:
            return f"{ficha.id}: {nombre}={v} fuera de rango ({lim['min']}-{lim['max']})"
        out[nombre] = v
    return out


def validar(plan: Plan, catalogo: dict[str, Ficha], estado: Estado) -> Resultado:
    if not plan.acciones:
        return Resultado(rechazo=plan.motivo or "no hay acciones")
    if len(plan.acciones) > MAX_ACCIONES:
        return Resultado(rechazo=f"demasiadas acciones ({len(plan.acciones)} > {MAX_ACCIONES})")
    for a in plan.acciones:
        if a.comando not in catalogo:
            return Resultado(rechazo=f"comando desconocido: {a.comando!r}")
    if any(a.comando == "parar" for a in plan.acciones):
        return Resultado(pasos=[Paso(catalogo["parar"], {})])      # parar manda sobre todo lo demás

    pasos, postura = [], estado.postura
    postura_cambia = False        # ¿algún paso anterior de este plan cambia la postura?
    for a in plan.acciones:
        f = catalogo[a.comando]
        params = _completar(f, a.params)
        if isinstance(params, str):
            return Resultado(rechazo=params)
        if f.requiere_postura and postura not in f.requiere_postura:
            pre = catalogo[PRERREQUISITO[f.requiere_postura[0]]]
            if not movimiento_permitido(pre, estado):
                return Resultado(rechazo=f"{pre.id}: movimiento no permitido por seguridad")
            pasos.append(Paso(pre, {}, automatico=True))
            postura_cambia = postura_cambia or (pre.pone_postura is not None and pre.pone_postura != postura)
            postura = pre.pone_postura
        if not movimiento_permitido(f, estado, obstaculo_ya_medido=not postura_cambia):
            return Resultado(rechazo=f"{f.id}: movimiento no permitido por seguridad "
                                     f"(parada={estado.emergency_stop}, enlace={estado.network_connected}, "
                                     f"obstáculo={estado.obstacle_cm} cm, mínimo={estado.minimum_obstacle_cm} cm"
                                     f"{_texto_camara(estado)})")
        pasos.append(Paso(f, params))
        postura_cambia = postura_cambia or (f.pone_postura is not None and f.pone_postura != postura)
        postura = f.pone_postura or postura
    return Resultado(pasos=pasos)
