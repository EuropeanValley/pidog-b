#!/usr/bin/env python3
"""Diagnóstico del sensor de distancia: ¿qué fracción de lecturas son válidas, y en qué postura?

Motivo: en el log de la Pi, «obstáculo=None» salía en muchas lecturas y el robot se negaba a andar.
La librería devuelve -1 cuando el sensor no recibe eco (superficie que no refleja o inclinada, o nada dentro del
alcance), y el sensor NO distingue eso de un fallo. Este script cuenta cuántas lecturas son válidas.

  python3 probar_sensor.py [segundos]            # de pie -> sentado -> de pie (mueve el robot a «stand» y «sit»)
  python3 probar_sensor.py [segundos] --cabeza-recta   # igual, pero tras cada postura pone la cabeza a 0,0,0
  python3 probar_sensor.py [segundos] --quieto   # no mueve nada: lee en la postura actual (útil con una pared delante)
"""
import collections
import statistics
import sys
import time


def resumen(lecturas: list) -> dict:
    """Una lectura es válida si es un número > 0 (la librería da 0 o -1 cuando no hay eco)."""
    validas = [x for x in lecturas if x is not None and x > 0]
    return {"total": len(lecturas), "validas": len(validas), "invalidas": len(lecturas) - len(validas),
            "menos_uno": sum(1 for x in lecturas if x == -1), "cero_o_none": sum(1 for x in lecturas if not x),
            "invalidos_por_valor": dict(collections.Counter(x for x in lecturas if x is None or x <= 0)),
            "min": min(validas) if validas else None, "max": max(validas) if validas else None,
            "mediana": statistics.median(validas) if validas else None}


def medir(dog, segundos: float, intervalo: float = 0.1, reloj=time.monotonic, dormir=time.sleep) -> list:
    fin, lecturas = reloj() + segundos, []
    while reloj() < fin:
        lecturas.append(dog.read_distance())
        dormir(intervalo)
    return lecturas


def linea(nombre: str, r: dict) -> str:
    return (f"{nombre:>18}: {r['validas']}/{r['total']} válidas ({100 * r['validas'] / max(r['total'], 1):.0f} %) | "
            f"inválidas por valor: {r['invalidos_por_valor']} | mín {r['min']} máx {r['max']} mediana {r['mediana']} cm")


def main(segundos: float = 5.0, quieto: bool = False, cabeza_recta: bool = False) -> None:
    from pidog import Pidog
    dog = Pidog()
    try:
        if quieto:
            print(linea("postura actual", resumen(medir(dog, segundos))), flush=True)
            return
        for nombre, accion in (("de pie", "stand"), ("sentado", "sit"), ("de pie (otra vez)", "stand")):
            dog.do_action(accion, speed=60)
            dog.wait_all_done()
            if cabeza_recta:
                dog.head_move([[0, 0, 0]], speed=80)
                dog.wait_all_done()
            time.sleep(1.0)
            angulos = [round(a) for a in getattr(dog, "head_current_angles", [])]
            print(f"{'':>18}  (ángulos de cabeza [yaw, roll, pitch]: {angulos})", flush=True)
            print(linea(nombre, resumen(medir(dog, segundos))), flush=True)
    finally:
        dog.close()


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    main(float(args[0]) if args else 5.0, quieto="--quieto" in sys.argv, cabeza_recta="--cabeza-recta" in sys.argv)