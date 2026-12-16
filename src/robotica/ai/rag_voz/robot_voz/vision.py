"""Segunda comprobación con cámara, SOLO para cuando el ultrasonido no da lectura («sin eco»).

Reglas de diseño (acordadas con el equipo):
  * La cámara nunca anula una lectura de ultrasonido: si hay lectura válida, manda el ultrasonido.
  * Solo la clase «suelo_libre» permite andar. Cualquier otra cosa, un error, una respuesta que no es JSON, una
    clase desconocida o una respuesta más lenta que `limite_s` se convierte en «no_seguro» = DENEGAR.
  * El modelo solo propone una clase; quien decide es el validador (`validador.movimiento_permitido`).
  * No se usa ninguna «confianza» autodeclarada por el modelo: un modelo pequeño no la calibra.

SIN PROBAR con cámara ni modelo reales (en el entorno de desarrollo solo hay servidores y cámaras falsos).
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Protocol

# lo que contesta el modelo -> clase interna
CLASES = {"clear": "suelo_libre", "obstacle": "obstaculo", "drop_edge": "borde", "unsure": "no_seguro"}
PERMITE = "suelo_libre"

PROMPT = (
    "You are the front camera of a small robot dog. The camera is a few centimetres above the floor and looks "
    "straight ahead, where the robot will walk in the next 30 centimetres. Choose exactly ONE answer:\n"
    "clear = the surface the robot stands on clearly continues ahead and nothing blocks the way;\n"
    "obstacle = an object, wall, furniture, animal or person is in the way;\n"
    "drop_edge = you can see the surface end within the next 30 cm (table edge, stairs, ledge, hole) with a lower "
    "level or empty space beyond it;\n"
    "unsure = dark, blurry, covered, or you cannot tell whether the surface continues.\n"
    "If you have any doubt, answer unsure."
)
ESQUEMA = {"type": "object", "properties": {"scene": {"type": "string", "enum": list(CLASES)}},
           "required": ["scene"]}


# Tres preguntas sencillas de sí/no, en lugar de una pregunta compleja («¿se puede pasar?»), que los modelos pequeños
# no resuelven (diagnóstico con qwen2.5vl:7b: ve los objetos pero contesta «clear» a todo).
PREGUNTAS_SI_NO = {
    "objeto_delante": "Is there an object, wall, furniture or person directly ahead, close to the camera, blocking "
                      "the way? Answer yes or no.",
    "borde_visible": "Do you see the edge of a table, a step or a drop, where the surface the camera is on ends and "
                     "a lower level or empty space begins? Answer yes or no.",
    "suelo_sigue": "Does the surface in front of the camera continue forward without any gap or edge for at least "
                   "30 centimetres? Answer yes or no.",
}


def texto_medida(cm: float | None) -> str:
    """Lo que el ultrasonido midió, en pocas palabras. None = sin eco (el único caso en que se consulta la cámara)."""
    return "no echo (no valid reading)" if cm is None else f"{cm:.0f} cm"


def con_medida(prompt: str, medida: str = "") -> str:
    """Antepone al prompt la medida del ultrasonido, como pista DÉBIL (el robot decide por la imagen y la regla, no por
    esto). Sin medida devuelve el prompt tal cual."""
    medida = " ".join(str(medida).split())[:80]
    if not medida:
        return prompt
    return ("For reference only: the ultrasonic distance sensor on the robot's head just reported: " + medida + ". "
            "This is weak extra information. No echo can mean open space, a drop, or a surface that does not reflect "
            "sound; a distance can come from the floor or from something beside the path. Decide mainly from the "
            "image.\n" + prompt)


def interpretar_si_no(texto: str) -> bool | None:
    """«Yes.» / «Yes, there is…» -> True; «No.» / «No, …» -> False; cualquier otra cosa -> None (= duda).
    Se compara la PRIMERA PALABRA entera: «not sure», «nothing» o «none» NO son un «no»."""
    m = re.match(r"[\W_]*([A-Za-z]+)", texto)
    palabra = m.group(1).lower() if m else ""
    return {"yes": True, "no": False}.get(palabra)


def decidir_tres(objeto: bool | None, borde: bool | None, suelo: bool | None) -> tuple[str, str]:
    """Regla fija. SOLO es suelo_libre con (objeto=no, borde=no, suelo sigue=sí); cualquier duda o discrepancia deniega."""
    if objeto is True:
        return "obstaculo", ""
    if borde is True:
        return "borde", ""
    if objeto is False and borde is False and suelo is True:
        return PERMITE, ""
    if None in (objeto, borde, suelo):
        return "no_seguro", "respuesta no válida"
    return "no_seguro", "no consta que el suelo continúe"


@dataclass
class Veredicto:
    clase: str                 # suelo_libre | obstaculo | borde | no_seguro
    latencia_s: float = 0.0
    motivo: str = ""           # por qué es no_seguro, si lo es

    @property
    def permite(self) -> bool:
        return self.clase == PERMITE

    def __str__(self) -> str:
        extra = f", {self.motivo}" if self.motivo else ""
        return f"{self.clase} ({self.latencia_s:.1f} s{extra})"


class Camara(Protocol):
    def capturar_jpeg(self) -> bytes: ...


class CamaraPicamera2:
    """Cámara de la Pi con picamera2, abierta una vez (abrirla en cada foto costaría más de un segundo).
    SIN PROBAR en tu Pi: depende de que `picamera2` esté instalado y de que la cámara esté detectada."""

    def __init__(self, ancho: int = 320, alto: int = 240):
        from picamera2 import Picamera2        # import perezoso: solo existe en la Pi
        self.cam = Picamera2()
        self.cam.configure(self.cam.create_still_configuration(main={"size": (ancho, alto)}))
        self.cam.start()
        time.sleep(0.5)                        # deja que se ajuste la exposición

    def capturar_jpeg(self) -> bytes:
        buf = io.BytesIO()
        self.cam.capture_file(buf, format="jpeg")
        return buf.getvalue()

    def cerrar(self) -> None:
        self.cam.stop()
        self.cam.close()


class ClienteVision:
    """Ollama /api/chat con una imagen. `timeout` corta la espera; Vision además descarta respuestas tardías."""

    def __init__(self, url: str = "http://127.0.0.1:11434", modelo: str = "moondream", timeout: float = 6.0):
        self.url, self.modelo, self.timeout = url.rstrip("/"), modelo, timeout

    def pedir(self, jpeg: bytes, prompt: str = PROMPT, esquema: dict | None = ESQUEMA,
              timeout: float | None = None) -> str:
        """esquema=None: respuesta libre, sin restringir el formato (solo para diagnóstico)."""
        cuerpo = {"model": self.modelo, "stream": False, "keep_alive": "30m",
                  "options": {"temperature": 0},
                  "messages": [{"role": "user", "content": prompt,
                                "images": [base64.b64encode(jpeg).decode()]}]}
        if esquema is not None:
            cuerpo["format"] = esquema
        req = urllib.request.Request(self.url + "/api/chat", json.dumps(cuerpo).encode(),
                                     {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as r:
                return json.loads(r.read())["message"]["content"]
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:200]}") from e


class ClienteVisionAnthropic:
    """API de Anthropic (Messages) con una imagen. Fuerza una herramienta para obtener JSON con la clase.
    La clave se lee de una variable de entorno y NUNCA se imprime ni se guarda en los errores.
    SIN PROBAR contra la API real (aquí solo hay un servidor falso). La imagen sale de la Pi hacia la API."""

    def __init__(self, modelo: str = "claude-haiku-5-5", url: str = "https://api.anthropic.com",
                 timeout: float = 10.0, clave_env: str = "ANTHROPIC_API_KEY"):
        self.modelo, self.url, self.timeout = modelo, url.rstrip("/"), timeout
        self.clave = os.environ.get(clave_env, "")
        if not self.clave:
            raise RuntimeError(f"falta la variable de entorno {clave_env} con la clave de la API")

    def pedir(self, jpeg: bytes, prompt: str = PROMPT, esquema: dict = ESQUEMA, timeout: float | None = None) -> str:
        cuerpo = {"model": self.modelo, "max_tokens": 64,
                  "tools": [{"name": "clasificar_escena", "description": "Registra qué hay delante del robot.",
                             "input_schema": esquema}],
                  "tool_choice": {"type": "tool", "name": "clasificar_escena"},
                  "messages": [{"role": "user", "content": [
                      {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                   "data": base64.b64encode(jpeg).decode()}},
                      {"type": "text", "text": prompt}]}]}
        req = urllib.request.Request(self.url + "/v1/messages", json.dumps(cuerpo).encode(),
                                     {"content-type": "application/json", "x-api-key": self.clave,
                                      "anthropic-version": "2023-06-01"})
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as r:
                datos = json.loads(r.read())
        except urllib.error.HTTPError as e:
            texto = e.read().decode("utf-8", "replace")[:200].replace(self.clave, "***")
            raise RuntimeError(f"HTTP {e.code}: {texto}") from e
        for bloque in datos.get("content", []):
            if bloque.get("type") == "tool_use":
                return json.dumps(bloque["input"])
        raise RuntimeError("la respuesta no trae la herramienta pedida")


class Vision:
    def __init__(self, camara: Camara, cliente: ClienteVision, limite_s: float = 6.0, reloj=time.monotonic):
        self.camara, self.cliente, self.limite_s, self.reloj = camara, cliente, limite_s, reloj

    def mirar(self, medida: str = "") -> Veredicto:
        """Nunca lanza: cualquier fallo es «no_seguro» (= denegar). `medida`: texto del ultrasonido para el prompt."""
        t0 = self.reloj()

        def no_seguro(motivo: str) -> Veredicto:
            return Veredicto("no_seguro", self.reloj() - t0, motivo)

        try:
            jpeg = self.camara.capturar_jpeg()
        except Exception as e:
            return no_seguro(f"cámara: {type(e).__name__}: {str(e)[:100]}")
        if not jpeg:
            return no_seguro("cámara: imagen vacía")
        try:
            if medida:
                bruto = self.cliente.pedir(jpeg, con_medida(PROMPT, medida), timeout=self.limite_s)
            else:
                bruto = self.cliente.pedir(jpeg, timeout=self.limite_s)
        except Exception as e:
            return no_seguro(f"modelo: {type(e).__name__}: {str(e)[:150]}")
        if self.reloj() - t0 > self.limite_s:                    # respuesta vieja: la escena ya pudo cambiar
            return no_seguro("demasiado lenta")
        try:
            escena = json.loads(bruto)["scene"]
            clase = CLASES[escena]
        except Exception:
            return no_seguro("respuesta no válida")
        return Veredicto(clase, self.reloj() - t0)


class VisionTresPreguntas:
    """Misma interfaz que Vision (mirar() -> Veredicto), pero con tres preguntas de sí/no y una regla fija.
    El plazo `limite_s` es para las TRES juntas. Solo para clientes Ollama (respuesta libre, sin formato forzado)."""

    def __init__(self, camara: Camara, cliente: ClienteVision, limite_s: float = 6.0, reloj=time.monotonic):
        self.camara, self.cliente, self.limite_s, self.reloj = camara, cliente, limite_s, reloj

    def mirar(self, medida: str = "") -> Veredicto:
        t0 = self.reloj()

        def no_seguro(motivo: str) -> Veredicto:
            return Veredicto("no_seguro", self.reloj() - t0, motivo)

        try:
            jpeg = self.camara.capturar_jpeg()
        except Exception as e:
            return no_seguro(f"cámara: {type(e).__name__}: {str(e)[:150]}")
        if not jpeg:
            return no_seguro("cámara: imagen vacía")
        respuestas = {}
        for nombre, prompt in PREGUNTAS_SI_NO.items():
            restante = self.limite_s - (self.reloj() - t0)
            if restante <= 0:
                return no_seguro("demasiado lenta")
            try:
                respuestas[nombre] = interpretar_si_no(
                    self.cliente.pedir(jpeg, con_medida(prompt, medida), None, timeout=restante))
            except Exception as e:
                return no_seguro(f"modelo: {type(e).__name__}: {str(e)[:150]}")
        if self.reloj() - t0 > self.limite_s:
            return no_seguro("demasiado lenta")
        clase, motivo = decidir_tres(respuestas["objeto_delante"], respuestas["borde_visible"],
                                     respuestas["suelo_sigue"])
        return Veredicto(clase, self.reloj() - t0, motivo)


def construir_vision(metodo: str, camara, cliente, limite_s: float):
    """Elige el método de consulta. tres_preguntas necesita respuesta libre, solo disponible con ClienteVision (Ollama)."""
    if metodo == "una_pregunta":
        return Vision(camara, cliente, limite_s)
    if metodo == "tres_preguntas":
        if not isinstance(cliente, ClienteVision):
            raise ValueError("tres_preguntas solo funciona con un cliente de Ollama")
        return VisionTresPreguntas(camara, cliente, limite_s)
    raise ValueError(f"método de visión desconocido: {metodo!r}")
