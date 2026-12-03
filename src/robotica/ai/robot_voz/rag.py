"""RAG de comandos: catálogo (documentos) + recuperador TF-IDF de n-gramas de caracteres.

Sin dependencias externas ni modelo de embeddings: pesa casi nada y funciona sin red.
Los n-gramas de caracteres toleran conjugaciones y errores del reconocedor de voz
("siéntate" / "sentarse" / "sentado" comparten "sent", "enta"...).
"""
from __future__ import annotations

import json
import math
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from .texto import NUMEROS, palabras

RUTA_CATALOGO = Path(__file__).resolve().parent.parent / "datos" / "catalogo.json"


@dataclass(frozen=True)
class Ficha:
    id: str
    accion: str | None
    descripcion: str
    sinonimos: tuple[str, ...]
    requiere_postura: tuple[str, ...] | None
    pone_postura: str | None
    variante_de: str | None
    movimiento: bool
    riesgo: str
    params: dict
    fuente: str


def cargar_catalogo(ruta: Path | str = RUTA_CATALOGO) -> dict[str, Ficha]:
    datos = json.loads(Path(ruta).read_text(encoding="utf-8"))
    fichas = {}
    for c in datos["comandos"]:
        if c["id"] in fichas:
            raise ValueError(f"id repetido en el catálogo: {c['id']}")
        fichas[c["id"]] = Ficha(
            id=c["id"], accion=c["accion"], descripcion=c["descripcion"],
            sinonimos=tuple(c["sinonimos"]),
            requiere_postura=tuple(c["requiere_postura"]) if c["requiere_postura"] else None,
            pone_postura=c["pone_postura"], variante_de=c.get("variante_de"), movimiento=c["movimiento"], riesgo=c["riesgo"],
            params=c["params"], fuente=c["fuente"])
    return fichas


PALABRAS_PARAMETRO = {"despacio", "lento", "lenta", "lentamente", "tranquilo", "rapido", "rapida", "deprisa",
                      "rapidamente", "poco", "poquito"}


def es_parametro(w: str) -> bool:
    return w.isdigit() or w in NUMEROS or w.startswith("paso") or w in PALABRAS_PARAMETRO


def _gramas(texto: str, ns=(3, 4)) -> Counter:
    c = Counter()
    for w in palabras(texto):
        w = f" {w} "
        for n in ns:
            for i in range(len(w) - n + 1):
                c[w[i:i + n]] += 1
    return c


class Recuperador:
    def __init__(self, fichas: dict[str, Ficha]):
        self.fichas = fichas
        self._docs = {}
        for f in fichas.values():
            # los sinónimos pesan el doble que la descripción
            texto = " ".join([f.id.replace("_", " ")] + list(f.sinonimos) * 2 + [f.descripcion])
            self._docs[f.id] = _gramas(texto)
        n = len(self._docs)
        df = Counter()
        for c in self._docs.values():
            df.update(c.keys())
        self._idf = {g: math.log((1 + n) / (1 + d)) + 1 for g, d in df.items()}
        self._vec = {i: self._vectorizar(c) for i, c in self._docs.items()}
        # frases exactas (sinónimos) en palabras normalizadas, para la coincidencia léxica
        self._pal = {f.id: {w for sn in f.sinonimos for w in palabras(sn)} for f in fichas.values()}
        self._frases = {f.id: [tuple(palabras(sn)) for sn in f.sinonimos if palabras(sn)] for f in fichas.values()}

    def _vectorizar(self, c: Counter) -> dict:
        v = {g: (1 + math.log(tf)) * self._idf.get(g, 0.0) for g, tf in c.items() if g in self._idf}
        norma = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {g: x / norma for g, x in v.items()}

    def _coincidencia_exacta(self, id: str, pq: list[str], contenido: int) -> float:
        """0 si ningún sinónimo aparece como frase completa; si aparece, 0.7-1.0 según cuánto de la frase cubre.

        Solo cuenta si el sinónimo cubre al menos la mitad de las palabras con contenido de la frase:
        'dime qué hay a la derecha de la mesa' NO debe contar como 'girar a la derecha'.
        """
        mejor = 0.0
        for fr in self._frases[id]:
            n = len(fr)
            if any(tuple(pq[j:j + n]) == fr for j in range(len(pq) - n + 1)):
                cobertura = n / max(contenido, 1)
                if cobertura >= 0.5:
                    mejor = max(mejor, 0.7 + 0.3 * min(cobertura, 1.0))
        return mejor

    def _coincidencia_raiz(self, id: str, contenido_pal: list[str]) -> float:
        """Comparte raíz (4 letras) o palabra exacta con los sinónimos: cubre conjugaciones no listadas
        («avances», «camines», «tumbes»). Puntúa 0.45 por la fracción de palabras cubiertas (+0.1 si todas)."""
        if not contenido_pal:
            return 0.0
        conocidas = self._pal[id]
        raices = {k[:4] for k in conocidas if len(k) >= 4}
        ok = sum(1 for w in contenido_pal if w in conocidas or (len(w) >= 4 and w[:4] in raices))
        frac = ok / len(contenido_pal)
        return 0.45 * frac + (0.1 if ok == len(contenido_pal) else 0.0) if ok else 0.0

    def buscar(self, consulta: str, k: int = 5) -> list[tuple[Ficha, float]]:
        # los parámetros («dos pasos», «despacio») no identifican el comando: fuera de la consulta
        pq = [w for w in palabras(consulta) if not es_parametro(w)]
        contenido_pal = [w for w in palabras(" ".join(pq), quitar_relleno=True)]
        contenido = len(contenido_pal)
        q = self._vectorizar(_gramas(" ".join(contenido_pal)))
        if not q:
            return []
        res = []
        for i, v in self._vec.items():
            s = sum(x * v.get(g, 0.0) for g, x in q.items())
            s = max(s, self._coincidencia_exacta(i, pq, contenido), self._coincidencia_raiz(i, contenido_pal))
            res.append((self.fichas[i], s))
        res.sort(key=lambda t: -t[1])
        return res[:k]
