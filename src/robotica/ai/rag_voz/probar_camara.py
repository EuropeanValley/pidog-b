#!/usr/bin/env python3
"""Prueba de la cámara y del modelo de visión EN LA PI (aquí no se pudo probar). Mide latencia y guarda las fotos.

  python3 probar_camara.py moondream            # 5 fotos seguidas, con el robot donde esté
  python3 probar_camara.py moondream 10         # 10 fotos
Mira las fotos guardadas (foto_1.jpg...) para comprobar que la cámara apunta donde crees. Para validar el modelo,
repite con: suelo libre delante / una caja delante / el borde de una mesa delante (con el robot SUJETO por ti).
"""
import statistics
import sys
import time

from robot_voz.vision import CamaraPicamera2, ClienteVision, Vision


def main(modelo: str, n: int = 5) -> None:
    camara = CamaraPicamera2()
    try:
        vision = Vision(camara, ClienteVision(modelo=modelo, timeout=180.0), limite_s=180.0)
        tiempos = []
        for i in range(1, n + 1):
            with open(f"foto_{i}.jpg", "wb") as f:
                f.write(camara.capturar_jpeg())
            v = vision.mirar()
            tiempos.append(v.latencia_s)
            print(f"{i}: {v}", flush=True)
        print(f"latencia: mediana {statistics.median(tiempos):.1f} s, máx {max(tiempos):.1f} s "
              f"(la 1.ª incluye cargar el modelo)")
    finally:
        camara.cerrar()


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 5)
