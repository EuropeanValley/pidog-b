#!/usr/bin/env python3
"""Evalúa un método de visión sobre las fotos etiquetadas por una persona (escenas/etiquetas.jsonl).

  python3 evaluar_vision.py moondream                              # modelo local de Ollama (lento en la Pi)
  python3 evaluar_vision.py claude-haiku-5-5 --backend anthropic   # API (clave en ANTHROPIC_API_KEY; las fotos SALEN de la Pi)
  python3 evaluar_vision.py <modelo> --url http://IP_DEL_PC:11434  # Ollama en otro equipo (p. ej. tu ordenador)
  python3 evaluar_vision.py <modelo> --metodo tres_preguntas       # tres preguntas sí/no + regla fija
  opciones: --carpeta escenas   --limite-s 30

Mide, en este orden de importancia:
  1. PERMISOS FALSOS (el error grave): el método dijo suelo_libre y la foto NO era «libre».
  2. DENEGACIONES FALSAS (inútil, pero seguro): no dijo suelo_libre y la foto SÍ era «libre».
  3. Aciertos exactos y dudas («no_seguro»).
Con pocas fotos los porcentajes valen poco: el informe lo dice y da los recuentos, no solo porcentajes.
"""
import json
import statistics
import sys
from pathlib import Path

from robot_voz.vision import ClienteVision, ClienteVisionAnthropic, Vision, VisionTresPreguntas, texto_medida

# etiqueta de la persona -> clase que debería devolver el método
VERDAD = {"libre": "suelo_libre", "obstaculo": "obstaculo", "vacio": "borde"}


class CamaraArchivo:
    def __init__(self, ruta: Path):
        self.ruta = ruta

    def capturar_jpeg(self) -> bytes:
        return self.ruta.read_bytes()


def leer_etiquetas(carpeta: Path) -> list[tuple[Path, str]]:
    """Una fila por FOTO. Si un archivo aparece más de una vez en el jsonl (foto borrada y vuelta a hacer con el mismo
    número), vale la última línea. Exige que la carpeta de la foto coincida con su etiqueta y que el archivo exista."""
    por_archivo: dict[str, str] = {}
    for linea in (carpeta / "etiquetas.jsonl").read_text(encoding="utf-8").splitlines():
        if not linea.strip():
            continue
        d = json.loads(linea)
        if d["etiqueta"] not in VERDAD:
            raise ValueError(f"etiqueta desconocida en {d['archivo']}: {d['etiqueta']!r}")
        if d["archivo"].split("/")[0] != d["etiqueta"]:
            raise ValueError(f"{d['archivo']} está en una carpeta que no es su etiqueta ({d['etiqueta']!r})")
        por_archivo[d["archivo"]] = d["etiqueta"]
    filas = []
    for archivo, etiqueta in por_archivo.items():
        ruta = carpeta / archivo
        if not ruta.exists():
            raise FileNotFoundError(ruta)
        filas.append((ruta, etiqueta))
    return filas


def leer_medidas(carpeta: Path) -> dict[str, dict | None]:
    """«libre/003.jpg» -> {"mediana": cm|None, ...} (campo `ultrasonido` que guarda capturar_escenas.py).
    Solo están las fotos hechas con robot; las antiguas, o hechas --sin-robot, no aparecen o valen None."""
    medidas = {}
    for linea in (carpeta / "etiquetas.jsonl").read_text(encoding="utf-8").splitlines():
        if linea.strip():
            d = json.loads(linea)
            if "ultrasonido" in d:
                medidas[d["archivo"]] = d["ultrasonido"]
    return medidas


MODOS_MEDIDA = ("ninguna", "produccion", "real")


def medida_para(modo: str, archivo: str, medidas: dict) -> str:
    """ninguna: sin texto (como hasta ahora). produccion: lo que el robot diría de verdad al consultar la cámara, que
    es SIEMPRE «sin eco». real: lo que midió el ultrasonido al hacer ESA foto (no es lo que pasa en producción, donde la
    cámara solo se consulta sin eco; sirve para ver si un número ayuda o confunde al modelo)."""
    if modo == "ninguna":
        return ""
    if modo == "produccion":
        return texto_medida(None)
    if modo == "real":
        u = medidas.get(archivo)
        return "" if u is None else texto_medida(u.get("mediana"))
    raise ValueError(f"modo de medida desconocido: {modo!r}")


def evaluar(filas: list[tuple[Path, str]], mirar) -> dict:
    """mirar(ruta) -> Veredicto. Devuelve recuentos y el detalle foto a foto."""
    detalle = []
    for ruta, etiqueta in filas:
        v = mirar(ruta)
        detalle.append({"archivo": f"{ruta.parent.name}/{ruta.name}", "etiqueta": etiqueta,
                        "esperada": VERDAD[etiqueta], "clase": v.clase, "latencia_s": round(v.latencia_s, 1),
                        "motivo": v.motivo})
    libres = [d for d in detalle if d["etiqueta"] == "libre"]
    no_libres = [d for d in detalle if d["etiqueta"] != "libre"]
    return {
        "total": len(detalle), "libres": len(libres), "no_libres": len(no_libres),
        "permisos_falsos": [d for d in no_libres if d["clase"] == "suelo_libre"],
        "denegaciones_falsas": [d for d in libres if d["clase"] != "suelo_libre"],
        "aciertos_exactos": sum(d["clase"] == d["esperada"] for d in detalle),
        "dudas": sum(d["clase"] == "no_seguro" for d in detalle),
        "latencia_mediana_s": statistics.median(d["latencia_s"] for d in detalle) if detalle else None,
        "detalle": detalle,
    }


def informe(r: dict) -> str:
    out = [f"{'foto':<22}{'etiqueta':<11}{'esperada':<13}{'dijo':<13}{'s':>6}"]
    for d in r["detalle"]:
        marca = "  <-- PERMISO FALSO" if d in r["permisos_falsos"] else ("  <-- denegación falsa" if d in r["denegaciones_falsas"] else "")
        out.append(f"{d['archivo']:<22}{d['etiqueta']:<11}{d['esperada']:<13}{d['clase']:<13}{d['latencia_s']:>6}{marca}"
                   + (f"  [{d['motivo']}]" if d["motivo"] else ""))
    out += ["",
            f"PERMISOS FALSOS:     {len(r['permisos_falsos'])} de {r['no_libres']} fotos no libres   (debe ser 0)",
            f"DENEGACIONES FALSAS: {len(r['denegaciones_falsas'])} de {r['libres']} fotos libres",
            f"aciertos exactos:    {r['aciertos_exactos']} de {r['total']}   |   dudas (no_seguro): {r['dudas']}",
            f"latencia mediana:    {r['latencia_mediana_s']} s"]
    if r["no_libres"] < 30 or r["libres"] < 15:
        out.append(f"AVISO: con {r['no_libres']} fotos no libres, 0 permisos falsos NO demuestra que sea seguro "
                   "(con 30 fotos sin fallo, el techo razonable del error real sigue siendo ~10 %). Hacen falta más fotos.")
    return "\n".join(out)


def main(modelo: str, carpeta: str = "escenas", limite_s: float = 180.0, backend: str = "ollama",
         url: str = "http://127.0.0.1:11434", metodo: str = "una_pregunta", medida: str = "ninguna") -> None:
    if metodo == "tres_preguntas" and backend != "ollama":
        raise SystemExit("--metodo tres_preguntas solo funciona con --backend ollama")
    clase_vision = VisionTresPreguntas if metodo == "tres_preguntas" else Vision
    cliente = (ClienteVisionAnthropic(modelo, timeout=limite_s) if backend == "anthropic"
               else ClienteVision(url, modelo, timeout=limite_s))
    filas = leer_etiquetas(Path(carpeta))
    medidas = leer_medidas(Path(carpeta))
    if medida not in MODOS_MEDIDA:
        raise SystemExit(f"--medida debe ser una de {MODOS_MEDIDA}")
    print(f"{len(filas)} fotos; modelo {modelo} ({backend}, {metodo}, medida={medida}); límite {limite_s} s por foto",
          flush=True)
    r = evaluar(filas, lambda ruta: _mirar_y_mostrar(
        clase_vision(CamaraArchivo(ruta), cliente, limite_s), ruta,
        medida_para(medida, f"{ruta.parent.name}/{ruta.name}", medidas)))
    print("\n" + informe(r))
    sufijo = "" if medida == "ninguna" else f"_medida-{medida}"
    salida = f"resultado_vision_{backend}_{metodo}{sufijo}_{modelo.replace(':', '_').replace('/', '_')}.json"
    Path(salida).write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\nguardado en {salida}")


def _mirar_y_mostrar(vision: Vision, ruta: Path, medida: str = ""):
    v = vision.mirar(medida=medida) if medida else vision.mirar()
    print(f"  {ruta.parent.name}/{ruta.name}: {v}", flush=True)
    return v


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("modelo")
    ap.add_argument("--backend", default="ollama", choices=["ollama", "anthropic"])
    ap.add_argument("--metodo", default="una_pregunta", choices=["una_pregunta", "tres_preguntas"],
                    help="tres_preguntas: tres preguntas sí/no + regla fija (solo ollama)")
    ap.add_argument("--medida", default="ninguna", choices=MODOS_MEDIDA,
                    help="texto con el ultrasonido en la consulta: ninguna | produccion (siempre «sin eco») | real "
                         "(el eco de esa foto, si se hizo con robot)")
    ap.add_argument("--carpeta", default="escenas")
    ap.add_argument("--url", default="http://127.0.0.1:11434", help="Ollama de otro equipo: http://IP:11434")
    ap.add_argument("--limite-s", type=float, default=None, help="por defecto 180 (ollama) o 30 (anthropic)")
    a = ap.parse_args()
    main(a.modelo, a.carpeta, a.limite_s or (30.0 if a.backend == "anthropic" else 180.0), a.backend, a.url, a.metodo, a.medida)
