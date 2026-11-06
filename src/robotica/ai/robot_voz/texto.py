"""Normalización de texto en español (minúsculas, sin acentos, sin signos)."""
import re
import unicodedata

RELLENO = {
    "por", "favor", "ahora", "robot", "perro", "doggo", "perrito", "quiero", "que", "puedes", "podrias",
    "te", "me", "lo", "la", "el", "un", "una", "unos", "unas", "de", "a", "al", "en", "y", "pero",
    "venga", "vamos", "oye", "hey", "bueno", "pues", "ya", "mas", "muy", "se", "tu", "tus", "mi",
}


def sin_acentos(t: str) -> str:
    t = unicodedata.normalize("NFD", t.lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


def normalizar(t: str) -> str:
    t = sin_acentos(t)
    t = re.sub(r"[^a-z0-9ñ ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def palabras(t: str, quitar_relleno: bool = False) -> list[str]:
    p = normalizar(t).split()
    if quitar_relleno:
        p = [w for w in p if w not in RELLENO]
    return p


NUMEROS = {"un": 1, "uno": 1, "una": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7,
           "ocho": 8, "nueve": 9, "diez": 10, "once": 11, "doce": 12, "veinte": 20, "cien": 100}
