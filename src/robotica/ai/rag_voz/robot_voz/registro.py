"""Registro JSONL en UN solo archivo, que se sobrescribe al llegar a `max_bytes`.

Cuando el archivo alcanza el tamaño máximo, la siguiente línea lo SOBRESCRIBE (empieza de cero): no se guarda copia.
Se decidió así con el equipo: un solo archivo y nada que comprobar. Coste: al sobrescribir se pierde todo lo anterior.
Es por TAMAÑO y no por fecha a propósito: el reloj de la Pi se descuadra al reiniciar (vimos 2026-11-06 en pleno
24-11), y borrar «lo de hace X días» con una hora falsa borraría lo equivocado.
"""
from __future__ import annotations

import json
import os
import threading
import time


def anotar(ruta: str, fila: dict, max_bytes: int = 0) -> bool:
    """Añade una línea. Si el archivo ya ha alcanzado `max_bytes`, lo sobrescribe (True si lo hizo).
    max_bytes <= 0: sin límite, el archivo crece siempre."""
    sobrescribir = False
    if max_bytes > 0:
        try:
            sobrescribir = os.path.getsize(ruta) >= max_bytes
        except FileNotFoundError:
            pass
    with open(ruta, "w" if sobrescribir else "a", encoding="utf-8") as f:
        f.write(json.dumps(fila, ensure_ascii=False) + "\n")
    return sobrescribir


ESTADOS = ("escuchando", "procesando", "ejecutando", "completado", "interrumpido", "rechazado", "sin_orden", "parada",
           "error")


def estado_final(modo: str, comandos: list[str], res: dict) -> str:
    """Estado con el que acaba una orden, para el panel:
    parada | interrumpido (cortada por «para») | completado | sin_orden (no se entendió / no es una orden)
    | rechazado (se entendió pero el validador o la seguridad la rechazaron)."""
    if modo == "parada":
        return "parada"
    rechazo = res.get("rechazo")
    if rechazo and str(rechazo).startswith("error"):       # el ejecutor lanzó una excepción (no es un rechazo de seguridad)
        return "error"
    if rechazo and str(rechazo).startswith("interrumpido"):
        return "interrumpido"
    if res.get("ejecutadas") and not rechazo:
        return "completado"
    if not comandos:
        return "sin_orden"
    return "rechazado"


class Registro:
    """Un JSONL con DOS tipos de línea, para poder seguirlo en tiempo real (tail -f) desde un panel:

      {"evento": "estado", "estado": "procesando", "texto": ..., "comandos": [...]}   cambios de estado
      {"evento": "orden",  "estado": "completado", "texto": ..., "comandos": [...], ...}   una orden ya resuelta

    `seq` crece de uno en uno desde que arranca el asistente: ordena los eventos aunque el reloj de la Pi esté mal.
    """

    def __init__(self, ruta: str, max_bytes: int = 0, observador=None):
        """observador: función(fila) llamada tras escribir cada fila (p. ej. para enviarla al panel). Si lanza, se ignora:
        el registro y el robot no dependen de ella."""
        self.ruta, self.max_bytes, self._seq, self._lock = ruta, max_bytes, 0, threading.Lock()
        self.observador = observador

    def _escribir(self, fila: dict, observar: bool = True) -> None:
        with self._lock:                       # el hilo principal y el de «fin de orden» escriben a la vez
            self._seq += 1
            fila = {"seq": self._seq, "hora": time.strftime("%Y-%m-%d %H:%M:%S"), **fila}
            anotar(self.ruta, fila, self.max_bytes)
        if observar and self.observador is not None:
            try:
                self.observador(fila)
            except Exception:
                pass

    def estado(self, estado: str, texto: str | None = None, comandos: list[str] | None = None) -> None:
        assert estado in ESTADOS, estado
        fila = {"evento": "estado", "estado": estado}
        if texto is not None:
            fila["texto"] = texto
        if comandos is not None:
            fila["comandos"] = comandos
        self._escribir(fila)

    def aclaracion(self, estado: str, **datos) -> None:
        """Solo para el archivo local: la pregunta de aclaración y cómo acabó (pregunta | resuelta | cancelada | caducada).
        NO va al panel (se acordó no mostrar las preguntas). Sin clave «texto» a propósito: `ultimo_estado` no debe
        confundirla con la última frase oída."""
        assert estado in ("pregunta", "resuelta", "cancelada", "caducada"), estado
        assert "texto" not in datos
        self._escribir({"evento": "aclaracion", "estado": estado, **datos}, observar=False)

    def orden(self, texto: str, plan, res: dict) -> None:
        comandos = [a.comando for a in plan.acciones]
        self._escribir({"evento": "orden", "estado": estado_final(plan.modo, comandos, res), "texto": texto,
                        "comandos": comandos, "modo": plan.modo, "fuentes": plan.fuentes,
                        "acciones": [a.__dict__ for a in plan.acciones],
                        "latencia_planificacion_s": round(plan.latencia_s, 3), "resultado": res})


def ultimo_estado(ruta: str, leer_bytes: int = 65536) -> dict | None:
    """Lo que necesita un panel cada cierto tiempo: la última frase con su comando y el estado.

      {"estado": estado actual (escuchando|procesando|ejecutando),
       "texto": última frase oída, "comandos": sus comandos,
       "resultado": cómo acabó esa frase (completado|interrumpido|rechazado|sin_orden|parada) o None si aún no acabó,
       "seq": ..., "hora": ...}

    Lee solo el final del archivo. Devuelve None si no existe o está vacío.
    """
    try:
        with open(ruta, "rb") as f:
            f.seek(0, os.SEEK_END)
            tam = f.tell()
            f.seek(max(0, tam - leer_bytes))
            crudo = f.read().decode("utf-8", "replace")
    except FileNotFoundError:
        return None
    filas = []
    for linea in crudo.splitlines():
        try:
            filas.append(json.loads(linea))
        except ValueError:
            continue                                  # primera línea cortada por el seek, o línea a medio escribir
    if not filas:
        return None
    ultima = filas[-1]
    estado_actual = ultima["estado"] if ultima.get("evento") == "estado" else "escuchando"
    texto = comandos = resultado = None
    for fila in reversed(filas):
        if fila.get("texto") is not None:
            texto, comandos = fila["texto"], fila.get("comandos", [])
            resultado = fila["estado"] if fila.get("evento") == "orden" else None
            break
    return {"estado": estado_actual, "texto": texto, "comandos": comandos if texto is not None else [],
            "resultado": resultado, "seq": ultima.get("seq"), "hora": ultima.get("hora")}
