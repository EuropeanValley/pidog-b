#!/usr/bin/env python3
"""Mide latencia de planificación y memoria, y imprime filas para la tabla de docs/ia.md.

  python3 medir.py                       # modo reglas
  python3 medir.py --llm qwen2.5:3b      # con el LLM local (Ollama)

Ejecútalo EN LA RASPBERRY PI, con Internet desconectado, y pega las filas en ia.md.
Mide tú aparte la memoria del modelo con `free -m` antes/después de cargarlo (o `ollama ps`).
"""
import argparse
import json
import statistics
import time
from pathlib import Path

from robot_voz.planner import ClienteLLM, PlanificadorLLM, PlanificadorReglas
from robot_voz.rag import Recuperador, cargar_catalogo

CASOS = [("anda hacia delante", "avanzar"), ("siéntate", "sentarse"), ("gira a la derecha", "girar_derecha"),
         ("levántate y camina dos pasos", "levantarse,avanzar"), ("cuéntame un chiste", "(ninguna)")]


def rss_mb() -> float:
    for l in open("/proc/self/status"):
        if l.startswith("VmRSS"):
            return int(l.split()[1]) / 1024
    return float("nan")


ap = argparse.ArgumentParser()
ap.add_argument("--llm")
ap.add_argument("--veces", type=int, default=5)
ap.add_argument("--version", default="v0")
a = ap.parse_args()

rec = Recuperador(cargar_catalogo())
plan = PlanificadorLLM(rec, ClienteLLM(modelo=a.llm)) if a.llm else PlanificadorReglas(rec)
print(f"RSS del proceso Python (sin contar el servidor del LLM): {rss_mb():.0f} MB\n")
print("| Fecha | Versión | Caso | Salida esperada | Salida observada | Latencia | Estado del robot |")
print("| --- | --- | --- | --- | --- | --- | --- |")
for texto, esperado in CASOS:
    lat, p = [], None
    for _ in range(a.veces):
        t0 = time.perf_counter()
        p = plan.planificar(texto)
        lat.append(time.perf_counter() - t0)
    obs = ",".join(x.comando for x in p.acciones) or "(ninguna)"
    print(f"| {time.strftime('%Y-%m-%d')} | {a.version}/{p.modo} | «{texto}» | {esperado} | {obs} | "
          f"mediana {statistics.median(lat) * 1000:.2f} ms (máx {max(lat) * 1000:.2f}) | sin robot |")
