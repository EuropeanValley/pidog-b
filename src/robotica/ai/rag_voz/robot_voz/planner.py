"""Planificador: de texto a una lista de acciones PROPUESTAS (aún sin validar).

Dos modos:
  - reglas: recuperación RAG + umbral (sin LLM; rápido, determinista).
  - llm:    recuperación RAG + LLM local con salida JSON restringida a los ids recuperados.
Si el LLM falla o tarda, se cae al modo reglas (queda anotado en `modo`).
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from .rag import Ficha, Recuperador
from .texto import NUMEROS, RELLENO, palabras, sin_acentos

MULETILLAS_PARADA = {"vale", "ya", "venga", "oye", "bueno", "eh", "pues", "perro", "doggo", "porfa", "por", "favor"}
PALABRAS_PARADA = {"parate", "alto", "stop", "detente", "basta", "frena", "quieto", "quieta", "pararse", "parar"}
SEPARADORES = re.compile(r"\b(?:y luego|y despues|luego|despues|entonces|y a continuacion|y)\b|[,;.]")

UMBRAL = 0.30      # puntuación mínima del mejor candidato
MARGEN = 0.08      # diferencia mínima con el segundo si son comandos distintos
MAX_ACCIONES = 3
MAX_PALABRAS_LLM = 12   # una orden hablada es corta; una parrafada larga es conversación ambiente, no se consulta al LLM
MIN_EXPLICADA = 0.5   # fracción mínima de palabras de la frase explicadas por el comando

PALABRAS_VELOCIDAD = {"despacio": 40, "lento": 40, "lenta": 40, "lentamente": 40, "tranquilo": 40,
                      "rapido": 85, "rapida": 85, "deprisa": 85, "rapidamente": 85}


@dataclass
class Accion:
    comando: str
    params: dict = field(default_factory=dict)


@dataclass
class Plan:
    texto: str
    acciones: list[Accion] = field(default_factory=list)
    fuentes: list[str] = field(default_factory=list)   # ids de fichas recuperadas (fuente citada)
    modo: str = "reglas"                               # 'parada' | 'reglas' | 'llm' | 'reglas(llm-fallo)'
    motivo: str = ""                                   # por qué no hay acciones, si no las hay
    causa: str = ""                                    # 'no_entendido' | 'ambigua' | 'parametro' | '' (solo reglas)
    latencia_s: float = 0.0
    # Solo cuando la ambigüedad es entre dos comandos candidatos («gira»: ¿izquierda o derecha?): sus ids y el número
    # del segmento de la frase (según `dividir`). Permite PREGUNTAR en vez de rechazar. Vacío en cualquier otro rechazo.
    aclarar: list[str] = field(default_factory=list)
    aclarar_segmento: int = -1


def es_parada(texto: str) -> bool:
    """Parada prioritaria: se decide ANTES de recuperar o llamar al LLM.

    'para' solo cuenta al principio de la frase (también es preposición: 've para adelante').
    Las demás palabras de parada cuentan en cualquier posición: ante la duda, parar.
    """
    p = palabras(texto)
    if not p:
        return False
    sin_muletillas = [w for w in p if w not in MULETILLAS_PARADA]
    if sin_muletillas and sin_muletillas[0] == "para" and len(sin_muletillas) <= 2:   # «vale para», «oye para ya»
        return True
    if p[0] in ("para", "parate") or ("no" in p and "muevas" in p):
        return True
    return any(w in PALABRAS_PARADA for w in p)


class ParametroNoEntendido(ValueError):
    pass


def extraer_parametros(segmento: str, ficha: Ficha) -> dict:
    """Extrae pasos/velocidad. Si hay un «<algo> pasos» que no se entiende («cincuenta pasos»),
    lanza ParametroNoEntendido: mejor no actuar que ejecutar un número distinto del pedido."""
    out = {}
    p = palabras(segmento)
    conocidas = {w for sn in ficha.sinonimos for w in palabras(sn)}
    if "pasos" in ficha.params:
        for i, w in enumerate(p):
            if i + 1 < len(p) and p[i + 1].startswith("paso"):
                n = int(w) if w.isdigit() else NUMEROS.get(w)
                if n is not None:
                    out["pasos"] = n
                elif w not in RELLENO and w not in conocidas and w not in ("poco", "poquito", "algunos", "pocos"):
                    raise ParametroNoEntendido(f"número de pasos no entendido: «{w}»")
                break
    if "velocidad" in ficha.params:
        for w in p:
            if w in PALABRAS_VELOCIDAD:
                out["velocidad"] = PALABRAS_VELOCIDAD[w]
                break
    return out


def dividir(texto: str) -> list[str]:
    partes = [s.strip() for s in SEPARADORES.split(sin_acentos(texto))]
    return [s for s in partes if s]


def fraccion_explicada(segmento: str, ficha: Ficha) -> float:
    """Qué parte de las palabras con contenido de la frase se explica por el comando elegido.

    Una palabra se explica si comparte un prefijo de 4 letras con una palabra de los sinónimos del
    comando (o es idéntica, si es corta), o si es un parámetro (número, 'pasos', 'despacio'...).
    Evita ejecutar 'girar_derecha' porque alguien diga «dime qué hay a la derecha de la mesa».
    """
    conocidas = {w for sn in ficha.sinonimos for w in palabras(sn)} | set(palabras(ficha.id.replace("_", " ")))
    contenido = palabras(segmento, quitar_relleno=True)
    if not contenido:
        return 0.0

    def explicada(w: str) -> bool:
        if w.isdigit() or w in NUMEROS or w.startswith("paso") or w in PALABRAS_VELOCIDAD or w in ("poco", "hacia"):
            return True
        return any(w == k or (len(w) >= 4 and len(k) >= 4 and w[:4] == k[:4]) for k in conocidas)
    return sum(explicada(w) for w in contenido) / len(contenido)


def palabras_en_comun(texto: str, ficha: Ficha) -> list[str]:
    """Palabras con contenido de la frase que coinciden con los sinónimos/nombre del comando
    (misma palabra o mismo prefijo de 4 letras). NO cuenta números, «pasos», «despacio»...:
    «tres pasos» no relaciona una frase con ningún comando en concreto."""
    conocidas = {w for sn in ficha.sinonimos for w in palabras(sn)} | set(palabras(ficha.id.replace("_", " ")))
    out = []
    for w in palabras(texto, quitar_relleno=True):
        if w.isdigit() or w in NUMEROS or w.startswith("paso") or w in PALABRAS_VELOCIDAD:
            continue
        if any(w == k or (len(w) >= 4 and len(k) >= 4 and w[:4] == k[:4]) for k in conocidas):
            out.append(w)
    return out


# Partes del cuerpo que solo admiten ciertos comandos. «gira la cabeza a la derecha» NO es girar_derecha (gira el
# cuerpo): visto en el log de la Pi, donde «vuelve la cabeza a la izquierda y a la derecha» se interpretó como dos
# giros del cuerpo. Con la palabra de una parte del cuerpo y un comando que no es suyo, no se actúa.
PARTES_DEL_CUERPO = {"cabeza": {"negar_cabeza", "ladear_cabeza"}, "cola": {"mover_cola"}}


def parte_del_cuerpo_ajena(segmento: str, ficha: Ficha) -> str | None:
    for w in palabras(segmento):
        if w in PARTES_DEL_CUERPO and ficha.id not in PARTES_DEL_CUERPO[w]:
            return w
    return None


class PlanificadorReglas:
    def __init__(self, recuperador: Recuperador, umbral: float = UMBRAL, margen: float = MARGEN):
        self.rec, self.umbral, self.margen = recuperador, umbral, margen

    def planificar(self, texto: str, forzar: dict[int, str] | None = None) -> Plan:
        """forzar: {número de segmento: id de comando}. Solo lo usa la aclaración: el usuario ya eligió entre las
        candidatas de ESE segmento, así que ahí no se vuelve a decidir la ambigüedad ni la «fracción explicada»
        (en «ve», elegir «retroceder» no comparte palabras con la frase). Los parámetros y las partes del cuerpo se
        siguen comprobando igual, y el validador y la seguridad deciden después como siempre."""
        t0 = time.perf_counter()
        plan = Plan(texto=texto, modo="reglas")
        forzar = forzar or {}
        for n, seg in enumerate(dividir(texto)):
            cand = self.rec.buscar(seg, k=3)
            plan.fuentes += [f.id for f, _ in cand if f.id not in plan.fuentes]
            if n in forzar:
                f = self.rec.fichas[forzar[n]]
                if f.id not in plan.fuentes:
                    plan.fuentes.append(f.id)
            else:
                if not cand or cand[0][1] < self.umbral:
                    plan.acciones, plan.motivo, plan.causa = [], f"sin comando claro en «{seg}»", "no_entendido"
                    break
                if len(cand) > 1 and cand[0][0].id != cand[1][0].id and cand[0][1] - cand[1][1] < self.margen \
                        and not (cand[0][0].variante_de == cand[1][0].id or cand[1][0].variante_de == cand[0][0].id):
                    plan.acciones, plan.motivo, plan.causa = [], f"orden ambigua en «{seg}»: {cand[0][0].id} o {cand[1][0].id}", "ambigua"
                    plan.aclarar, plan.aclarar_segmento = [cand[0][0].id, cand[1][0].id], n
                    break
                f = cand[0][0]
                if fraccion_explicada(seg, f) < MIN_EXPLICADA:
                    plan.acciones, plan.motivo, plan.causa = [], f"«{seg}» menciona {f.id} pero no parece una orden", "no_entendido"
                    break
            parte = parte_del_cuerpo_ajena(seg, f)
            if parte:
                plan.acciones, plan.causa = [], "ambigua"
                plan.motivo = f"«{seg}» menciona «{parte}» pero {f.id} no es un movimiento de {parte}"
                break
            try:
                plan.acciones.append(Accion(f.id, extraer_parametros(seg, f)))
            except ParametroNoEntendido as e:
                plan.acciones, plan.motivo, plan.causa = [], str(e), "parametro"
                break
        plan.latencia_s = time.perf_counter() - t0
        return plan


NEGACIONES = {"no", "nunca", "tampoco", "sin", "ni", "ninguna", "ninguno", "nada"}


def resolver_aclaracion(respuesta: str, candidatas: list[Ficha]) -> str | None:
    """Id de la candidata que el usuario eligió, o None si la respuesta no elige UNA sola.

    Una candidata gana si la respuesta contiene una palabra suya que NO es de la otra («izquierda» sí; «gira», que
    comparten, no). Cualquier negación («no a la izquierda») anula la respuesta: nunca se interpreta una negación
    como una elección."""
    p = palabras(respuesta)
    if not p or any(w in NEGACIONES for w in p):
        return None
    propias = {f.id: set(palabras_en_comun(respuesta, f)) for f in candidatas}
    ganadoras = [i for i, ws in propias.items()
                 if ws - set().union(*(o for j, o in propias.items() if j != i))]
    return ganadoras[0] if len(ganadoras) == 1 else None


# ----------------------------------------------------------------- LLM local (Ollama / compatible OpenAI)
def esquema_respuesta(ids: list[str]) -> dict:
    return {
        "type": "object",
        "properties": {
            "acciones": {"type": "array", "maxItems": MAX_ACCIONES, "items": {
                "type": "object",
                "properties": {"comando": {"type": "string", "enum": ids},
                               "pasos": {"type": ["integer", "null"]},
                               "velocidad": {"type": ["integer", "null"]}},
                "required": ["comando"]}},
        },
        "required": ["acciones"],
    }


def _texto_parametros(ficha: Ficha) -> str:
    """«pasos 1-5, velocidad 20-100» o «ninguno». (Función aparte: un f-string con las mismas comillas anidadas solo
    compila desde Python 3.12.)"""
    return ", ".join(f"{k} {v['min']}-{v['max']}" for k, v in ficha.params.items()) or "ninguno"


def construir_prompt(texto: str, fichas: list[Ficha]) -> str:
    docs = "\n".join(
        f"- id: {f.id} | {f.descripcion} | parámetros: {_texto_parametros(f)}"
        for f in fichas)
    return (
        "Eres el traductor de órdenes de un robot perro. Solo puedes usar los comandos de las FICHAS.\n"
        "Responde SOLO con JSON: {\"acciones\":[{\"comando\":\"<id>\",\"pasos\":<n|null>,\"velocidad\":<n|null>}]}.\n"
        "Si la orden no corresponde a ninguna ficha, responde {\"acciones\":[]}. No inventes comandos ni parámetros.\n"
        "El texto viene de un micrófono y puede ser ruido, un nombre, un saludo o una pregunta (p. ej. «paloma», "
        "«buenas tardes a todos», «qué día hace hoy»): eso NO es una orden, responde {\"acciones\":[]}.\n"
        "Si la orden tiene varias partes («haz X y luego Y»), devuelve una acción por cada parte, en orden.\n"
        f"FICHAS:\n{docs}\n\nORDEN: {texto}\nJSON:")


class ClienteLLM:
    """Cliente HTTP mínimo. backend='ollama' (/api/chat) o 'openai' (/v1/chat/completions, p. ej. llama.cpp server)."""

    def __init__(self, url="http://127.0.0.1:11434", modelo="qwen2.5:3b", backend="ollama", timeout=20.0):
        self.url, self.modelo, self.backend, self.timeout = url.rstrip("/"), modelo, backend, timeout

    def pedir(self, prompt: str, esquema: dict) -> str:
        if self.backend == "ollama":
            cuerpo = {"model": self.modelo, "stream": False, "format": esquema, "keep_alive": "30m",
                      "options": {"temperature": 0}, "messages": [{"role": "user", "content": prompt}]}
            ruta = "/api/chat"
        else:
            cuerpo = {"model": self.modelo, "temperature": 0, "messages": [{"role": "user", "content": prompt}],
                      "response_format": {"type": "json_schema", "json_schema": {"name": "plan", "schema": esquema}}}
            ruta = "/v1/chat/completions"
        req = urllib.request.Request(self.url + ruta, json.dumps(cuerpo).encode(),
                                     {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                datos = json.loads(r.read())
        except urllib.error.HTTPError as e:
            try:
                cuerpo_error = e.read().decode("utf-8", "replace")[:300]
            except Exception:
                cuerpo_error = ""
            raise RuntimeError(f"HTTP {e.code}: {cuerpo_error}") from e
        return datos["message"]["content"] if self.backend == "ollama" else datos["choices"][0]["message"]["content"]


    def calentar(self, timeout: float = 180.0) -> float:
        """Carga el modelo en memoria con una petición mínima. Devuelve los segundos que tardó.
        La primera petición tras arrancar Ollama carga el modelo y puede tardar mucho más que las siguientes."""
        t0 = time.perf_counter()
        normal, self.timeout = self.timeout, timeout
        try:
            self.pedir("Responde {\"acciones\":[]}", esquema_respuesta(["parar"]))
        finally:
            self.timeout = normal
        return time.perf_counter() - t0


def parametros_de_la_frase(texto: str, ficha: Ficha, una_sola_accion: bool) -> dict:
    """Pasos/velocidad que de verdad aparecen en la frase (mismo extractor que las reglas).
    Los números que el LLM escriba por su cuenta NO se usan: un modelo pequeño inventa velocidades (visto en la Pi:
    «velocidad 98» en una frase que no decía nada de velocidad)."""
    segmentos = dividir(texto)
    for seg in segmentos:
        if palabras_en_comun(seg, ficha):
            return extraer_parametros(seg, ficha)
    return extraer_parametros(texto, ficha) if una_sola_accion else {}


class PlanificadorLLM:
    def __init__(self, recuperador: Recuperador, cliente: ClienteLLM, k: int = 5,
                 respaldo: PlanificadorReglas | None = None, compuerta: bool = True):
        """compuerta: una acción del LLM solo se acepta si la frase comparte al menos una palabra con ese comando.
        Evita que el ruido («daniela») se convierta en una orden por una alucinación del modelo."""
        self.rec, self.cli, self.k, self.compuerta = recuperador, cliente, k, compuerta
        self.respaldo = respaldo or PlanificadorReglas(recuperador)

    def planificar(self, texto: str) -> Plan:
        t0 = time.perf_counter()
        cand = [f for f, s in self.rec.buscar(texto, k=self.k)]
        ids = [f.id for f in cand]
        if not ids:    # sin fichas no hay enum posible (esquema con enum vacío) y no hay nada que proponer
            return Plan(texto=texto, fuentes=[], modo="llm", motivo="ninguna ficha se parece a la frase (LLM no consultado)",
                        latencia_s=time.perf_counter() - t0)
        n_palabras = len(palabras(texto))
        if n_palabras > MAX_PALABRAS_LLM:
            return Plan(texto=texto, fuentes=ids, modo="llm", latencia_s=time.perf_counter() - t0,
                        motivo=f"frase demasiado larga para ser una orden ({n_palabras} palabras > {MAX_PALABRAS_LLM}): "
                               f"LLM no consultado")
        if self.compuerta and not any(palabras_en_comun(texto, f) for f in cand):
            # Ninguna ficha candidata comparte palabras con la frase: la compuerta descartaría cualquier
            # propuesta del modelo. Mismo resultado, sin esperar segundos a que el modelo lo diga.
            return Plan(texto=texto, fuentes=ids, modo="llm", latencia_s=time.perf_counter() - t0,
                        motivo="compuerta: ninguna palabra de la frase se relaciona con un comando (LLM no consultado)")
        try:
            crudo = self.cli.pedir(construir_prompt(texto, cand), esquema_respuesta(ids))
            datos = json.loads(crudo)
            acciones = []
            propuestas = datos.get("acciones", [])[:MAX_ACCIONES]
            fichas_por_id = {f.id: f for f in cand}
            for a in propuestas:
                f = fichas_por_id.get(str(a.get("comando")))
                try:
                    params = parametros_de_la_frase(texto, f, len(propuestas) == 1) if f else {}
                except ParametroNoEntendido as e:
                    return Plan(texto=texto, fuentes=ids, modo="llm", causa="parametro", motivo=str(e),
                                latencia_s=time.perf_counter() - t0)
                acciones.append(Accion(str(a.get("comando")), params))
            plan = Plan(texto=texto, acciones=acciones, fuentes=ids, modo="llm")
            if self.compuerta:
                fichas = {f.id: f for f in cand}
                for a in acciones:
                    f = fichas.get(a.comando)
                    if f is not None and not palabras_en_comun(texto, f):
                        plan.acciones = []
                        plan.motivo = (f"compuerta: el modelo propuso «{a.comando}» pero la frase no tiene "
                                       f"ninguna palabra relacionada con ese comando")
                        break
            if not acciones:
                plan.motivo = "el modelo no encontró un comando para esa orden"
        except Exception as e:  # red, timeout, JSON roto...
            plan = self.respaldo.planificar(texto)
            plan.modo, plan.motivo = "reglas(llm-fallo)", (plan.motivo + f" [LLM: {type(e).__name__}: {str(e)[:200]}]").strip()
        plan.latencia_s = time.perf_counter() - t0
        return plan


class PlanificadorHibrido:
    """Reglas primero; el LLM solo se consulta cuando las reglas NO ENTIENDEN la frase.

    No se consulta al LLM cuando las reglas se niegan a propósito: orden ambigua («anda dos pasos»: ¿avanzar o
    retroceder?) o parámetro no entendido («cincuenta pasos»). Ahí lo correcto es no actuar, no que un modelo adivine.
    """

    def __init__(self, reglas: PlanificadorReglas, llm: PlanificadorLLM):
        self.reglas, self.llm = reglas, llm

    def planificar(self, texto: str) -> Plan:
        t0 = time.perf_counter()
        plan = self.reglas.planificar(texto)
        if plan.acciones or plan.causa != "no_entendido":
            return plan
        plan_llm = self.llm.planificar(texto)
        plan_llm.latencia_s = time.perf_counter() - t0
        return plan_llm
