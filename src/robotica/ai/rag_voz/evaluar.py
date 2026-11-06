#!/usr/bin/env python3
"""Evalúa el planificador sobre un conjunto de frases.

  python3 evaluar.py datos/frases_dev.json                    # modo reglas
  python3 evaluar.py datos/frases_llm.json --llm qwen2.5:1.5b  # con el LLM local (Ollama)
  python3 evaluar.py datos/frases_llm.json --comparar qwen2.5:1.5b   # reglas y LLM, lado a lado

Con LLM, las frases en las que el LLM falló (red, JSON roto, timeout) y se cayó a las reglas se cuentan
APARTE: no son aciertos del LLM.
"""
import argparse
import json
import statistics

from robot_voz.planner import ClienteLLM, PlanificadorHibrido, PlanificadorLLM, PlanificadorReglas
from robot_voz.rag import Recuperador, cargar_catalogo


def evaluar(datos: list[dict], planificador, progreso: bool = False) -> dict:
    ok, fallos, caidas, lat = 0, [], 0, []
    for i, d in enumerate(datos, 1):
        p = planificador.planificar(d["texto"])
        if progreso:
            print(f"  [{i}/{len(datos)}] {p.latencia_s * 1000:.0f} ms  «{d['texto']}» -> "
                  f"{[a.comando for a in p.acciones]} ({p.modo})", flush=True)
        lat.append(p.latencia_s)
        if p.modo == "reglas(llm-fallo)":
            caidas += 1
        obtenido = [a.comando for a in p.acciones]
        if obtenido == d["esperado"] and p.modo != "reglas(llm-fallo)":
            ok += 1
        else:
            fallos.append((d["texto"], d["esperado"], obtenido, p.modo, p.motivo))
    return {"ok": ok, "n": len(datos), "fallos": fallos, "caidas_a_reglas": caidas,
            "lat_mediana_s": statistics.median(lat) if lat else 0.0, "lat_max_s": max(lat) if lat else 0.0}


def mostrar(nombre: str, r: dict) -> None:
    print(f"{nombre}: {r['ok']}/{r['n']} correctas ({100 * r['ok'] / max(r['n'], 1):.0f} %) | "
          f"latencia mediana {r['lat_mediana_s'] * 1000:.0f} ms, máx {r['lat_max_s'] * 1000:.0f} ms | "
          f"caídas a reglas por fallo del LLM: {r['caidas_a_reglas']}")
    for f in r["fallos"]:
        print("  FALLO:", f)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("ruta")
    ap.add_argument("--llm", help="modelo de Ollama")
    ap.add_argument("--comparar", help="modelo de Ollama: evalúa reglas y LLM")
    ap.add_argument("--llm-url", default="http://127.0.0.1:11434")
    ap.add_argument("--llm-backend", default="ollama", choices=["ollama", "openai"])
    ap.add_argument("--timeout", type=float, default=60.0)
    a = ap.parse_args()
    datos = json.load(open(a.ruta, encoding="utf-8"))
    rec = Recuperador(cargar_catalogo())
    reglas = PlanificadorReglas(rec)
    if a.llm is None and a.comparar is None:
        mostrar(f"reglas ({a.ruta})", evaluar(datos, reglas))
        return
    modelo = a.llm or a.comparar
    cli = ClienteLLM(a.llm_url, modelo, a.llm_backend, timeout=a.timeout)
    print(f"Cargando {modelo} en memoria (la primera vez puede tardar)...")
    print(f"  listo en {cli.calentar():.1f} s")
    if a.comparar:
        mostrar(f"reglas ({a.ruta})", evaluar(datos, reglas))
    llm = PlanificadorLLM(rec, cli, respaldo=reglas)
    if a.comparar:
        print("--- híbrido: reglas primero, LLM solo si las reglas no entienden ---")
        mostrar(f"HÍBRIDO {modelo} ({a.ruta})", evaluar(datos, PlanificadorHibrido(reglas, llm), progreso=True))
    print("--- solo LLM ---")
    mostrar(f"LLM {modelo} ({a.ruta})", evaluar(datos, llm, progreso=True))


if __name__ == "__main__":
    main()
