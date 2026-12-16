#!/usr/bin/env python3
"""Saca fotos con la cámara del robot, lee el ultrasonido y las guarda CON LA ETIQUETA CORRECTA, para evaluar
cualquier método de visión contra respuestas conocidas. La etiqueta la pones TÚ antes de disparar.

  python3 capturar_escenas.py                      # robot + cámara; carpeta por defecto: escenas/
  python3 capturar_escenas.py escenas_test         # otra carpeta (p. ej. el conjunto de prueba, aparte)
  python3 capturar_escenas.py --sin-robot          # solo cámara (sin mover el robot ni leer ultrasonido)
  opciones: --max-pitch 30   (límite de inclinación de la cabeza, en grados)

Órdenes (escribe y pulsa Enter):
  l / o / v [nota]   saca la foto + lee el ultrasonido, con la etiqueta:
                       l = libre      (la superficie sigue sin obstáculos ni huecos, al menos 1 m)
                       o = obstaculo  (un objeto en el camino a menos de 40 cm)
                       v = vacio      (el suelo se acaba a menos de 60 cm: borde de mesa, escalón, hueco)
  p <grados>         inclina la cabeza (p 0 = recta). El signo y el recorrido real los compruebas tú a ojo.
  pie / sentado      cambia la postura (el script NUNCA hace andar al robot)
  ?                  ayuda            q   salir (cierra el robot de forma ordenada)

SEGURIDAD: el robot va de pie y SIN sujetar. Antes de ponerlo de pie, el script te pregunta si está a >= 20 cm del
borde. Las fotos con el borde más cerca de 20 cm hazlas sujetando el robot (con el script quieto).
Anota en la nota la distancia al borde medida con metro desde el morro/cámara, p. ej. «v 30cm sesion=pasillo».
Las fotos van a <carpeta>/<etiqueta>/NNN.jpg y cada una añade una línea a <carpeta>/etiquetas.jsonl con:
etiqueta, nota, cabeza (lo último ordenado y lo que informa la librería), postura y ultrasonido
(mediana, mín, máx, válidas/total de 5 lecturas).
SIN PROBAR con el robot real: la primera vez, con el robot LEJOS del borde.
"""
import json
import sys
import time
from pathlib import Path

from probar_sensor import resumen as resumen_lecturas

ETIQUETAS = {"l": "libre", "o": "obstaculo", "v": "vacio"}
LECTURAS = 5                 # lecturas del ultrasonido por foto
INTERVALO_S = 1
ESPERA_CABEZA_S = 1.0        # tiempo para que se asiente el cuerpo/cabeza antes de la foto
MAX_PITCH = 50.0             # grados; límite conservador, no se conoce el recorrido real de los servos
MARGEN_BORDE_CM = 20
UMBRAL_LIBRE_CM = 100        # «libre» = sigue al menos 1 m: un eco más cerca contradice la etiqueta
UMBRAL_OBSTACULO_CM = 40     # «obstaculo» = objeto a menos de 40 cm: sin eco o más lejos contradice la etiqueta


def interpretar(linea: str) -> tuple[str, str] | None:
    """'l nota' -> ('libre', 'nota'). None si no es una etiqueta válida."""
    partes = linea.strip().split(maxsplit=1)
    if not partes or partes[0].lower() not in ETIQUETAS:
        return None
    return ETIQUETAS[partes[0].lower()], partes[1] if len(partes) > 1 else ""


def capturar(camara, carpeta: Path, etiqueta: str, nota: str = "", extra: dict | None = None) -> Path:
    """Guarda una foto en carpeta/etiqueta/NNN.jpg y la anota en etiquetas.jsonl (con los campos extra, si los hay).
    Lanza si la imagen está vacía; en ese caso no guarda nada."""
    if etiqueta not in ETIQUETAS.values():
        raise ValueError(f"etiqueta desconocida: {etiqueta!r}")
    jpeg = camara.capturar_jpeg()
    if not jpeg:
        raise RuntimeError("la cámara devolvió una imagen vacía")
    destino = carpeta / etiqueta
    destino.mkdir(parents=True, exist_ok=True)
    usados = [int(p.stem) for p in destino.glob("*.jpg") if p.stem.isdigit()]
    registro = carpeta / "etiquetas.jsonl"
    if registro.exists():       # también los números ya anotados aunque la foto se haya borrado: no se reutilizan
        for linea in registro.read_text(encoding="utf-8").splitlines():
            a = json.loads(linea)["archivo"] if linea.strip() else ""
            if a.startswith(etiqueta + "/") and Path(a).stem.isdigit():
                usados.append(int(Path(a).stem))
    n = 1 + max(usados or [0])
    ruta = destino / f"{n:03d}.jpg"
    ruta.write_bytes(jpeg)
    fila = {"archivo": f"{etiqueta}/{ruta.name}", "etiqueta": etiqueta, "nota": nota, **(extra or {})}
    with open(registro, "a", encoding="utf-8") as f:
        f.write(json.dumps(fila, ensure_ascii=False) + "\n")
    return ruta


def resumen(carpeta: Path) -> dict[str, int]:
    return {e: len(list((carpeta / e).glob("*.jpg"))) for e in ETIQUETAS.values()}


# ------------------------------------------------------------------------------------------------ robot
class RobotPidog:
    """Solo mueve la cabeza y cambia entre de pie y sentado. NO hay ninguna orden de andar."""

    def __init__(self, dog, dormir=time.sleep):
        self.dog, self.dormir = dog, dormir
        self.postura: str | None = None
        self.pitch: float | None = None          # último pitch ORDENADO (None = nunca ordenado)

    def de_pie(self) -> None:
        self.dog.do_action("stand", speed=60)
        self.dog.wait_all_done()
        self.postura = "de_pie"

    def sentado(self) -> None:
        self.dog.do_action("sit", speed=60)
        self.dog.wait_all_done()
        self.postura = "sentado"

    def cabeza(self, pitch: float) -> None:
        self.dog.head_move([[0, 0, pitch]], speed=60)
        self.dog.wait_head_done()
        self.pitch = pitch

    def angulos_cabeza(self) -> list:
        return [round(a) for a in getattr(self.dog, "head_current_angles", [])]

    def leer(self, n: int = LECTURAS, intervalo: float = INTERVALO_S) -> list:
        out = []
        for i in range(n):
            out.append(self.dog.read_distance())
            if i < n - 1:
                self.dormir(intervalo)
        return out

    def cerrar(self) -> None:
        self.dog.close()


def avisos(etiqueta: str, us: dict) -> list[str]:
    """Contradicciones entre la etiqueta y el eco. SOLO avisan: la foto se guarda igual."""
    med, nota = us["mediana"], "(con la cabeza inclinada el eco puede ser el suelo)"
    if etiqueta == "libre" and med is not None and med < UMBRAL_LIBRE_CM:
        return [f"AVISO: dijiste libre pero el ultrasonido da {med} cm (< {UMBRAL_LIBRE_CM}). Revisa la etiqueta {nota}"]
    if etiqueta == "obstaculo" and (med is None or med >= UMBRAL_OBSTACULO_CM):
        que = "sin eco" if med is None else f"{med} cm"
        return [f"AVISO: dijiste obstaculo (< {UMBRAL_OBSTACULO_CM} cm) pero el ultrasonido da {que}. Revisa la etiqueta {nota}"]
    return []


AYUDA = """  l / o / v [nota]  foto + ultrasonido (libre / obstaculo / vacio)     p <grados>  inclina la cabeza (p 0 = recta)
  pie / sentado     postura (nunca anda)                                  q  salir"""


def procesar(linea: str, camara, robot, carpeta: Path, max_pitch: float = MAX_PITCH, preguntar=input,
             espera=time.sleep) -> tuple[bool, str]:
    """Ejecuta una orden. Devuelve (seguir, mensaje). No lanza por una orden mal escrita ni por un fallo de la cámara."""
    partes = linea.strip().split(maxsplit=1)
    if not partes:
        return True, ""
    orden, resto = partes[0].lower(), (partes[1] if len(partes) > 1 else "")
    if orden == "q":
        return False, ""
    if orden in ("?", "ayuda"):
        return True, AYUDA
    if orden in ("p", "pie", "sentado") and robot is None:
        return True, "  no hay robot (--sin-robot): esa orden no está disponible"
    if orden == "p":
        try:
            grados = float(resto.replace(",", "."))
        except ValueError:
            return True, "  uso: p <grados>   (por ejemplo p -20 o p 0)"
        if abs(grados) > max_pitch:
            return True, f"  rechazado: {grados:g}° pasa del límite de ±{max_pitch:g}° (--max-pitch lo cambia)"
        robot.cabeza(grados)
        return True, f"  cabeza ordenada a {grados:g}° | la librería informa: {robot.angulos_cabeza()}"
    if orden == "pie":
        if preguntar(f"¿El robot está a >= {MARGEN_BORDE_CM} cm de cualquier borde y lo has soltado? (s/n) "
                     ).strip().lower() not in ("s", "si", "sí"):
            return True, "  cancelado: no se ha movido el robot"
        robot.de_pie()
        return True, "  de pie"
    if orden == "sentado":
        robot.sentado()
        return True, "  sentado"
    et = interpretar(linea)
    if et is None:
        return True, "  orden no válida: usa l, o, v, p, pie, sentado, ? o q"
    etiqueta, nota = et
    extra: dict = {"ultrasonido": None}
    msgs = []
    if robot is not None:
        espera(ESPERA_CABEZA_S)
        r = resumen_lecturas(robot.leer())
        us = {"mediana": r["mediana"], "min": r["min"], "max": r["max"], "validas": r["validas"], "total": r["total"]}
        extra = {"postura": robot.postura, "cabeza_ordenada": robot.pitch, "cabeza_libreria": robot.angulos_cabeza(),
                 "ultrasonido": us}
        msgs = avisos(etiqueta, us)
    try:
        ruta = capturar(camara, carpeta, etiqueta, nota, extra)
    except Exception as e:
        return True, f"  NO se guardó: {type(e).__name__}: {e}"
    us = extra["ultrasonido"]
    texto_us = ("sin robot" if us is None else
                f"sin eco ({us['validas']}/{us['total']} válidas)" if us["mediana"] is None else
                f"mediana {us['mediana']} cm ({us['validas']}/{us['total']} válidas)")
    return True, "\n".join([f"  guardada {ruta}  ({etiqueta}) | ultrasonido: {texto_us}"] + ["  " + m for m in msgs])


def main(carpeta: str = "escenas", max_pitch: float = MAX_PITCH, sin_robot: bool = False) -> None:
    from robot_voz.vision import CamaraPicamera2
    base = Path(carpeta)
    print(__doc__)
    robot = None
    if not sin_robot:
        input(f"El robot puede moverse al arrancar. Déjalo LEJOS de cualquier borde (>= {MARGEN_BORDE_CM} cm) y pulsa Enter. ")
        from pidog import Pidog
        robot = RobotPidog(Pidog())
    camara = CamaraPicamera2()
    try:
        while True:
            print(f"fotos hechas: {resumen(base)}")
            try:
                linea = input("orden (l/o/v [nota], p <grados>, pie, sentado, ?, q): ")
            except EOFError:
                break
            seguir, msg = procesar(linea, camara, robot, base, max_pitch)
            if msg:
                print(msg)
            if not seguir:
                break
    except KeyboardInterrupt:
        print()
    finally:
        camara.cerrar()
        if robot is not None:
            robot.cerrar()
        print(f"resultado final: {resumen(base)}")


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("carpeta", nargs="?", default="escenas")
    ap.add_argument("--max-pitch", type=float, default=MAX_PITCH)
    ap.add_argument("--sin-robot", action="store_true")
    a = ap.parse_args()
    main(a.carpeta, a.max_pitch, a.sin_robot)