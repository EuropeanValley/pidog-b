"""Reconocimiento de voz local con Vosk (SIN probar: aquí no hay micrófono ni modelo).

Captura con `arecord` (viene en Raspberry Pi OS) y no necesita más dependencias de audio.
Modelo español pequeño de Vosk: descargar a la Pi y pasar su carpeta con --modelo-voz.
"""
from __future__ import annotations

import json
import subprocess
from typing import Iterator


def escuchar(ruta_modelo: str, dispositivo: str | None = None) -> Iterator[tuple[str, str]]:
    """Genera ('parcial'|'final', texto). Los parciales sirven para detectar 'para' sin esperar al final."""
    from vosk import KaldiRecognizer, Model, SetLogLevel   # import tardío: solo hace falta con voz
    SetLogLevel(-1)
    rec = KaldiRecognizer(Model(ruta_modelo), 16000)
    cmd = ["arecord", "-q", "-f", "S16_LE", "-r", "16000", "-c", "1", "-t", "raw"]
    if dispositivo:
        cmd += ["-D", dispositivo]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    ultimo_parcial = ""
    try:
        while True:
            datos = proc.stdout.read(4000)
            if not datos:
                break
            if rec.AcceptWaveform(datos):
                texto = json.loads(rec.Result()).get("text", "")
                ultimo_parcial = ""
                if texto:
                    yield "final", texto
            else:
                parcial = json.loads(rec.PartialResult()).get("partial", "")
                if parcial and parcial != ultimo_parcial:
                    ultimo_parcial = parcial
                    yield "parcial", parcial
    finally:
        proc.terminate()
