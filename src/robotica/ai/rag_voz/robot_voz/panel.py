"""Cliente del panel (dashboard) del reto. Solo INFORMA: nunca decide ni mueve nada.

Dos envíos, ambos POST con JSON (formato dado por ZiHao; los nombres de las claves están en las constantes de abajo
y NO se han podido comprobar contra el panel real):

  POST {base}/api/local_ai     {"voice command": texto, "status": estado, "command": comando}
  POST {base}/api/external_ai  {"result": clase, "status": estado}

Reglas de diseño (todas con test):
  - Los métodos públicos NO bloquean y NO lanzan: el envío va en un hilo aparte, con timeout. Un panel lento, caído o
    que devuelva 500 no puede frenar ni romper al robot.
  - La cola es finita: si el panel no avanza, lo nuevo se DESCARTA (y se cuenta) en vez de acumular o bloquear.
  - Cada envío queda en un JSONL con la hora, el endpoint, lo enviado, el código HTTP o el error y cuánto tardó.
  - Una consulta a la cámara/modelo (external_ai) guarda además, solo en el log, su latencia y el texto de la medida.
"""
from __future__ import annotations

import json
import queue
import threading
import time
import urllib.error
import urllib.request

from robot_voz.registro import ESTADOS as ESTADOS_REGISTRO, anotar

# Claves EXACTAS del JSON, tal como las escribió ZiHao (con espacio en "voice command"). Por confirmar con él.
CLAVE_VOZ, CLAVE_ESTADO, CLAVE_COMANDO = "voice command", "status", "command"
CLAVE_RESULTADO = "result"
RUTA_LOCAL, RUTA_EXTERNA = "/api/local_ai", "/api/external_ai"

# Clases del modelo de visión (robot_voz.vision) -> lo que entiende el panel.
CLASE_A_PANEL = {"suelo_libre": "libre", "obstaculo": "obstaculo", "borde": "vacio", "no_seguro": "no_seguro"}

# Estados del Registro (robot_voz.registro) -> estados del panel. Los que no están aquí se envían tal cual.
ESTADO_A_PANEL = {"procesando": "pensando", "rechazado": "denegado"}


def estado_para_panel(estado: str) -> str:
    return ESTADO_A_PANEL.get(estado, estado)


# Todo lo que se puede enviar (documentado en ESTADOS_DASHBOARD.md; un test impide que se desincronicen).
# «escuchando» no se envía a local_ai: no hay frase a la que asociarlo.
ESTADOS_LOCAL_AI = tuple(sorted({estado_para_panel(e) for e in ESTADOS_REGISTRO if e != "escuchando"}))
ESTADOS_EXTERNAL_AI = ("pensando", "completado", "error")
RESULTADOS_EXTERNAL_AI = ("libre", "obstaculo", "vacio", "no_seguro")      # y «error: <motivo>» cuando status = error


def clase_para_panel(clase: str) -> str:
    """Una clase desconocida NUNCA se manda como si fuera una de las tres: se manda no_seguro."""
    return CLASE_A_PANEL.get(clase, "no_seguro")


# Motivos de no_seguro que son un FALLO TÉCNICO (cámara o modelo caídos), no una duda del modelo.
_PREFIJOS_TECNICOS = ("cámara:", "modelo:")


def veredicto_a_panel(v) -> tuple[str, str]:
    """(result, status) de external_ai para un Veredicto de robot_voz.vision.
    Clase clara -> libre|obstaculo|vacio. Duda, respuesta no válida o lentitud -> no_seguro.
    Fallo técnico (sin imagen, servidor caído) -> «error: motivo»."""
    if v.clase == "no_seguro" and (v.motivo or "").startswith(_PREFIJOS_TECNICOS):
        return f"error: {v.motivo}", "error"
    return clase_para_panel(v.clase), "completado"


def enlace_registro(panel):
    """Observador para Registro(observador=...): traduce cada fila del registro a un envío local_ai.
    «escuchando» no se envía (no hay frase). Si una orden se rechaza o falla, el motivo va en `command`."""
    def reenviar(fila: dict) -> None:
        evento, estado, texto = fila.get("evento"), fila.get("estado"), fila.get("texto")
        comandos = ", ".join(fila.get("comandos") or [])
        if evento == "estado":
            if estado in ("procesando", "ejecutando") and texto is not None:
                panel.local_ai(texto, estado_para_panel(estado), comandos if estado == "ejecutando" else "")
        elif evento == "orden":
            rechazo = (fila.get("resultado") or {}).get("rechazo")
            if estado in ("rechazado", "error") and rechazo:
                etiqueta = "denegado" if estado == "rechazado" else "error"
                comandos = f"{comandos} - {etiqueta}: {rechazo}".strip(" -")[:240]
            panel.local_ai(texto or "", estado_para_panel(estado), comandos)
    return reenviar


def _texto(v) -> str:
    return "" if v is None else str(v)


class PanelNulo:
    """Mismo interfaz, no hace nada (sin --panel)."""
    descartados = 0
    enviados = 0
    fallidos = 0

    def local_ai(self, voz, estado, comando="") -> None: ...
    def external_ai(self, resultado, estado, **solo_log) -> None: ...
    def cerrar(self, espera_s: float = 0.0) -> None: ...


class Panel:
    def __init__(self, base_url: str, timeout_s: float = 2.0, ruta_log: str | None = None, log_max_bytes: int = 0,
                 max_cola: int = 100):
        self.base = base_url.rstrip("/")
        self.timeout_s, self.ruta_log, self.log_max_bytes = timeout_s, ruta_log, log_max_bytes
        self._cola: queue.Queue = queue.Queue(maxsize=max_cola)
        self._parar = threading.Event()
        self._limite_cierre = float("inf")
        self._lock_log = threading.Lock()
        self._seq = 0
        self.enviados = self.fallidos = self.descartados = self.fallos_log = 0
        self._hilo = threading.Thread(target=self._bucle, daemon=True, name="panel")
        self._hilo.start()

    # ------------------------------------------------------------------ API pública: no bloquea, no lanza
    def local_ai(self, voz, estado, comando="") -> None:
        self._encolar(RUTA_LOCAL, {CLAVE_VOZ: _texto(voz), CLAVE_ESTADO: _texto(estado), CLAVE_COMANDO: _texto(comando)})

    def external_ai(self, resultado, estado, **solo_log) -> None:
        """solo_log (latencia_s, medida, motivo...) va al log, NO al panel: el panel solo recibe result y status."""
        self._encolar(RUTA_EXTERNA, {CLAVE_RESULTADO: _texto(resultado), CLAVE_ESTADO: _texto(estado)}, solo_log)

    def cerrar(self, espera_s: float = 5.0) -> None:
        """Deja que se envíe lo pendiente, como mucho espera_s segundos; no se queda colgado si el panel no responde."""
        try:
            self._limite_cierre = time.monotonic() + espera_s
            self._parar.set()
            self._hilo.join(timeout=espera_s + 0.5)
        except Exception:
            pass

    # ------------------------------------------------------------------ interno
    def _encolar(self, ruta: str, cuerpo: dict, extra: dict | None = None) -> None:
        try:
            self._cola.put_nowait((ruta, cuerpo, extra or {}))
        except queue.Full:
            self.descartados += 1
        except Exception:                        # lo que sea: el panel nunca rompe al robot
            self.descartados += 1

    def _bucle(self) -> None:
        while True:
            try:
                item = self._cola.get(timeout=0.05)
            except queue.Empty:
                if self._parar.is_set():
                    return
                continue
            if self._parar.is_set() and time.monotonic() > self._limite_cierre:
                return                            # se acabó el tiempo de cierre: lo pendiente se abandona
            try:
                self._enviar(*item)
            except Exception:                     # un fallo inesperado no debe matar el hilo
                self.fallidos += 1

    def _enviar(self, ruta: str, cuerpo: dict, extra: dict) -> None:
        datos = json.dumps(cuerpo, ensure_ascii=False).encode("utf-8")
        peticion = urllib.request.Request(self.base + ruta, data=datos, method="POST",
                                          headers={"Content-Type": "application/json"})
        t0, http, error = time.monotonic(), None, None
        try:
            with urllib.request.urlopen(peticion, timeout=self.timeout_s) as r:
                http = r.status
                r.read()
        except urllib.error.HTTPError as e:
            http, error = e.code, f"HTTPError: {e.code}"
        except Exception as e:
            error = f"{type(e).__name__}: {e}"
        duracion = time.monotonic() - t0
        if error is None and http is not None and 200 <= http < 300:
            self.enviados += 1
        else:
            self.fallidos += 1
        self._anotar({"endpoint": ruta, "enviado": cuerpo, "http": http, "error": error,
                      "duracion_s": round(duracion, 4), **extra})

    def _anotar(self, fila: dict) -> None:
        if not self.ruta_log:
            return
        try:
            with self._lock_log:
                self._seq += 1
                anotar(self.ruta_log, {"seq": self._seq, "hora": time.strftime("%Y-%m-%d %H:%M:%S"), **fila},
                       self.log_max_bytes)
        except Exception:
            self.fallos_log += 1
