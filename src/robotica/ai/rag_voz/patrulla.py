#!/usr/bin/env python3
"""Patrulla del compañero (script original) + guardia de seguridad delante de CADA paso.

QUÉ SE HA CAMBIADO respecto al original (todo lo demás, incluida la comprobación de suelo por MAYORÍA, sigue igual):
  1. Corregidos `_file_`/`_init_`/`_name_` -> `__file__`/`__init__`/`__name__` (con un solo guion bajo no arrancaba).
  2. Antes de cada `forward` decide la guardia (robot_voz/guardia.py): regla de seguridad del equipo con obstáculo mínimo
     de 15 cm; SIN ECO se consulta la cámara (modelo de visión en otro equipo) y solo «suelo libre» permite avanzar.
     El original trataba la lectura -1 como «paso libre»; ahora es «sin eco = denegar».
  3. Tiempos límite: esperar a que se despeje un obstáculo (10 s), rondas de alerta de suelo (3) y denegaciones seguidas
     de la cámara (2). Al agotarse, la patrulla termina en el estado `bloqueado`. Antes esperaba sin fin.
  4. Si durante un paso se pierde el eco (3 lecturas inválidas seguidas): parar, volver a medir y, si sigue sin eco,
     mirar la cámara. Si todo OK, se sigue con un paso NUEVO (con la comprobación de suelo incluida).
  5. Opciones --vision/--panel para la cámara y el panel (external_ai). Sin --vision no hay cámara: sin eco se deniega.
La IA (cámara/modelo) solo INFORMA; decide siempre la regla de seguridad. Probado solo con un Pidog simulado.
"""
import argparse
import csv
import json
from dataclasses import dataclass
from datetime import datetime
from math import isfinite
from pathlib import Path
from queue import Queue
from threading import Thread
from time import sleep
from urllib.request import Request, urlopen

from pidog import Pidog
from pidog.preset_actions import bark

from robot_voz.guardia import Decision, Guardia, PatrullaBloqueada
from robot_voz.suelo import (ANGULO_SUELO, BAJADA_PECHO_MM, ESPERA_ANTES_DE_LEER, INTERVALO_LECTURAS, LECTURAS_SUELO,
                             MAX_RONDAS_SUELO, UMBRAL_SUELO_CM, calcular_posturas, contar_lecturas_suelo)


# Registro de estados
API_ESTADOS = "http://10.150.9.45:8050/api/mission_status"
CSV_ESTADOS = Path(__file__).resolve().with_name("estados_patrulla.csv")
TIMEOUT_API = 2.0

ESTADO_INICIO = "iniciando"
ESTADO_SUELO = "mirando_suelo"
ESTADO_MARCHA = "patrullando"
ESTADO_ALERTA_SUELO = "alerta_suelo"
ESTADO_OBSTACULO = "obstaculo_frontal"
ESTADO_FIN = "finalizado"
ESTADO_ERROR = "error"
ESTADO_BLOQUEADO = "bloqueado"      # NUEVO: la patrulla se detuvo porque no se puede avanzar con seguridad

# Patrulla y obstáculos
DISTANCIA_OBSTACULO_CM = 15
LIMITE_BARRIDO = 35
INCREMENTO_BARRIDO = 5
VELOCIDAD_CABEZA = 80
VELOCIDAD_MARCHA = 98

# Medición del suelo: constantes y lógica en robot_voz/suelo.py (compartidas con el ejecutor de voz)

# NUEVO: límites de espera (propuesta, sin medir en el robot)
LECTURAS_INVALIDAS_SEGUIDAS = 3      # durante un paso: cuántas lecturas sin eco seguidas cuentan como «eco perdido»
ESPERA_OBSTACULO_S = 10.0
INTERVALO_ESPERA_S = 0.5
MAX_DENEGACIONES_CAMARA = 2


class RegistroEstados:
    def __init__(self):
        self.actual = None
        self.cola = Queue()
        self.hilo = Thread(target=self._enviar_estados, daemon=True)
        self.hilo.start()

    def cambiar(self, nuevo):
        if nuevo == self.actual:
            return

        instante = datetime.now().astimezone().isoformat(timespec="milliseconds")
        self.actual = nuevo
        print(f"[ESTADO] {instante} → {nuevo}", flush=True)

        try:
            with CSV_ESTADOS.open("a", encoding="utf-8", newline="") as archivo:
                escritor = csv.writer(archivo)
                if archivo.tell() == 0:
                    escritor.writerow(["timestamp", "estado"])
                escritor.writerow([instante, nuevo])
        except OSError as error:
            print(f"[CSV] No se pudo guardar {nuevo}: {error}", flush=True)

        self.cola.put(nuevo)

    def _enviar_estados(self):
        while True:
            estado = self.cola.get()
            if estado is None:
                return

            cuerpo = json.dumps({"status": estado}).encode("utf-8")
            peticion = Request(
                API_ESTADOS,
                data=cuerpo,
                headers={"Content-Type": "application/json"},
                method="POST",
            )

            try:
                with urlopen(peticion, timeout=TIMEOUT_API) as respuesta:
                    print(f"[API] {estado} → HTTP {respuesta.status}", flush=True)
            except Exception as error:
                print(f"[API] Falló el envío de {estado}: {error}", flush=True)

    def cerrar(self):
        # El hilo procesa primero los cambios que ya están en la cola.
        self.cola.put(None)
        self.hilo.join(timeout=5)
        if self.hilo.is_alive():
            print("[API] Cierre con envíos aún pendientes.", flush=True)


@dataclass
class Barrido:
    angulo: int = 0
    sentido: int = 1

    def siguiente_angulo(self):
        destino = self.angulo + self.sentido * INCREMENTO_BARRIDO
        return max(-LIMITE_BARRIDO, min(LIMITE_BARRIDO, destino))

    def registrar_llegada(self, angulo):
        self.angulo = angulo
        if angulo >= LIMITE_BARRIDO:
            self.sentido = -1
        elif angulo <= -LIMITE_BARRIDO:
            self.sentido = 1


def obstaculo_frontal(distancia):
    return 0 < distancia < DISTANCIA_OBSTACULO_CM


def lectura_valida(distancia):
    return distancia is not None and isfinite(distancia) and distancia > 0


def recuperar_postura_de_marcha(dog, barrido):
    dog.do_action("stand", speed=50)
    dog.head_move([[barrido.angulo, 0, 0]], speed=VELOCIDAD_CABEZA)
    dog.wait_all_done()
    sleep(0.3)


def comprobar_suelo(dog, postura_suelo, barrido, estados, camara=None):
    """`camara`: () -> (permite, motivo) o None. NUEVO: si una ronda de lecturas hacia abajo no tiene NINGUNA lectura
    válida, se levanta el robot, se pone la cabeza AL FRENTE y decide la cámara (solo «suelo libre» deja seguir; si no,
    PatrullaBloqueada). Con alguna lectura válida sigue decidiendo la mayoría, como el original."""
    dog.body_stop()
    estados.cambiar(ESTADO_SUELO)

    print(
        f"\n[SUELO] Barrido pausado en {barrido.angulo:+d}°. "
        f"Bajando el pecho y mirando a {ANGULO_SUELO}°.",
        flush=True,
    )
    dog.legs_move([postura_suelo], speed=30)
    dog.wait_legs_done()
    dog.head_move([[0, 0, ANGULO_SUELO]], speed=30)
    dog.wait_head_done()
    sleep(ESPERA_ANTES_DE_LEER)

    en_alerta = False
    rondas = 0

    while True:
        votos = contar_lecturas_suelo(dog, dormir=sleep, imprimir=print)
        peligro, suelo = votos
        rondas += 1

        if camara is not None and votos.validas == 0:       # NUEVO: sensor sin eco hacia abajo -> cámara
            print("[SUELO] Sin ninguna lectura válida hacia abajo. Consulto la cámara.", flush=True)
            dog.do_action("stand", speed=50)
            dog.head_move([[0, 0, 0]], speed=VELOCIDAD_CABEZA)       # la cámara mira al FRENTE
            dog.wait_all_done()
            sleep(0.3)
            try:
                permite, motivo = camara()
            except Exception as e:
                permite, motivo = False, f"error: {type(e).__name__}"
            if permite is not True:
                recuperar_postura_de_marcha(dog, barrido)
                raise PatrullaBloqueada(f"sin eco al mirar abajo y la cámara no confirma suelo libre ({motivo})")
            print(f"[SUELO] La cámara confirma suelo libre ({motivo}).", flush=True)
            break

        if not en_alerta and peligro <= suelo:
            break

        if en_alerta and suelo > peligro:
            print("[SUELO] Mayoría de suelo. Fin de la alerta.", flush=True)
            break

        if rondas >= MAX_RONDAS_SUELO:                 # NUEVO: antes esperaba sin fin
            raise PatrullaBloqueada(f"alerta de suelo sin resolverse tras {rondas} rondas")

        if not en_alerta:
            en_alerta = True
            estados.cambiar(ESTADO_ALERTA_SUELO)
            print("[ALERTA SUELO] Mayoría de peligro. Me quedo quieto.", flush=True)

            dog.rgb_strip.set_mode("bark", "red", bps=2)
            bark(dog, [0, 0, ANGULO_SUELO])

            dog.head_move([[0, 0, ANGULO_SUELO]], speed=30)
            dog.wait_head_done()
        else:
            print("[ALERTA SUELO] Sigo quieto. Repito la medición.", flush=True)

        sleep(ESPERA_ANTES_DE_LEER)

    recuperar_postura_de_marcha(dog, barrido)


def esperar_ante_obstaculo(dog, decision, postura_alerta, barrido, estados, guardia):
    # Detener físicamente el robot antes de registrar la transición.
    dog.body_stop()
    giro_detectado = round(dog.head_current_angles[0])
    barrido.registrar_llegada(giro_detectado)
    estados.cambiar(ESTADO_OBSTACULO)

    print(
        f"\n[OBSTÁCULO] {decision.motivo} con la cabeza "
        f"a {giro_detectado:+d}°. Detenido.",
        flush=True,
    )
    dog.rgb_strip.set_mode("bark", "red", bps=2)
    dog.tail_move([[0]], speed=80)
    dog.legs_move([postura_alerta], speed=70)
    dog.wait_all_done()
    bark(dog, [giro_detectado, 0, 0])

    # NUEVO: antes era un `while True` sin límite que solo miraba la distancia. Ahora vuelve a pasar por la guardia
    # (con cámara si no hay eco) y lanza PatrullaBloqueada si se agota el tiempo o la cámara deniega demasiado.
    libre = guardia.esperar_paso_libre(decision)
    print(f"[OBSTÁCULO] Paso libre ({libre.motivo}).", flush=True)


def avanzar_un_paso(dog, postura_alerta, barrido, estados, guardia):
    decision = guardia.autorizar()                      # NUEVO: antes `obstaculo_frontal(dog.read_distance())`
    if not decision.permite:
        esperar_ante_obstaculo(dog, decision, postura_alerta, barrido, estados, guardia)
        return

    # Solo anunciar la marcha después de comprobar el frente.
    estados.cambiar(ESTADO_MARCHA)
    print(
        f"\n[PATRULLA] Un paso. Continúo el barrido desde "
        f"{barrido.angulo:+d}° hacia "
        f"{barrido.sentido * LIMITE_BARRIDO:+d}°.",
        flush=True,
    )
    dog.rgb_strip.set_mode("breath", "white", bps=0.5)
    dog.do_action("forward", step_count=1, speed=VELOCIDAD_MARCHA)
    dog.do_action("wag_tail", step_count=5, speed=99)

    destino = barrido.siguiente_angulo()
    dog.head_move([[destino, 0, 0]], speed=VELOCIDAD_CABEZA)

    invalidas = 0
    while True:
        distancia = dog.read_distance()
        if obstaculo_frontal(distancia):
            esperar_ante_obstaculo(dog, Decision(False, f"obstáculo={distancia} cm", True),
                                   postura_alerta, barrido, estados, guardia)
            return

        if lectura_valida(distancia):
            invalidas = 0
        else:
            invalidas += 1
            if invalidas >= LECTURAS_INVALIDAS_SEGUIDAS:    # NUEVO: eco perdido durante el paso
                dog.body_stop()
                de_nuevo = guardia.autorizar()              # mide otra vez y, si sigue sin eco, mira la cámara
                if not de_nuevo.permite:
                    esperar_ante_obstaculo(dog, de_nuevo, postura_alerta, barrido, estados, guardia)
                dog.tail_stop()
                return                                      # se sigue con un paso NUEVO (con comprobación de suelo)

        if dog.is_head_done():
            barrido.registrar_llegada(destino)

            if dog.is_legs_done():
                break

            destino = barrido.siguiente_angulo()
            dog.head_move([[destino, 0, 0]], speed=VELOCIDAD_CABEZA)

        sleep(0.01)

    dog.tail_stop()


def patrullar(dog, postura_suelo, postura_alerta, barrido, estados, guardia, max_ciclos=None):
    """Bucle principal. max_ciclos solo se usa en los tests; en el robot es None (hasta Ctrl+C o PatrullaBloqueada)."""
    ciclos = 0
    ejecutor = getattr(guardia, "ejecutor", None)
    camara = ejecutor.camara_suelo if getattr(ejecutor, "vision", None) is not None else None
    while max_ciclos is None or ciclos < max_ciclos:
        comprobar_suelo(dog, postura_suelo, barrido, estados, camara=camara)
        avanzar_un_paso(dog, postura_alerta, barrido, estados, guardia)
        ciclos += 1


def crear_guardia(adp, vision, panel, catalogo, enviar_medida=True, reloj=None, dormir=None):
    """reloj/dormir: solo los cambian los tests (por defecto, los reales)."""
    import time
    from robot_voz.ejecutor import Ejecutor
    from robot_voz.estado import Estado
    ejecutor = Ejecutor(catalogo, adp, lambda: Estado(), vision=vision, panel=panel, enviar_medida=enviar_medida)
    return Guardia(ejecutor, catalogo["avanzar"], umbral_cm=DISTANCIA_OBSTACULO_CM,
                   espera_max_s=ESPERA_OBSTACULO_S, intervalo_s=INTERVALO_ESPERA_S,
                   max_denegaciones_camara=MAX_DENEGACIONES_CAMARA,
                   reloj=reloj or time.monotonic, dormir=dormir or time.sleep)


def leer_argumentos(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--vision", help="modelo de visión en Ollama (p. ej. qwen2.5vl:7b); sin esto, sin eco = denegar")
    ap.add_argument("--vision-url", default="http://127.0.0.1:11434", help="Ollama en OTRO equipo: http://IP:11434")
    ap.add_argument("--vision-metodo", default="una_pregunta", choices=["una_pregunta", "tres_preguntas"])
    ap.add_argument("--vision-limite-s", type=float, default=6.0)
    ap.add_argument("--vision-medida", default="si", choices=["si", "no"])
    ap.add_argument("--panel", help="URL base del panel del reto (envía external_ai); sin esto no se envía nada")
    ap.add_argument("--panel-log", default="panel_log.jsonl")
    return ap.parse_args(argv)


def main(argv=None):
    a = leer_argumentos(argv)
    from robot_voz.ejecutor import AdaptadorPidog
    from robot_voz.panel import Panel, PanelNulo
    from robot_voz.rag import cargar_catalogo

    estados = RegistroEstados()
    dog = None
    camara = None
    panel = PanelNulo()
    barrido = Barrido()
    estado_final = ESTADO_FIN

    try:
        estados.cambiar(ESTADO_INICIO)
        dog = Pidog()

        dog.do_action("stand", speed=60)
        dog.head_move([[0, 0, 0]], speed=40)
        dog.wait_all_done()
        sleep(0.5)

        postura_suelo, postura_alerta = calcular_posturas(dog)

        vision = None
        if a.vision:
            from robot_voz.vision import CamaraPicamera2, ClienteVision, construir_vision
            camara = CamaraPicamera2()
            cliente = ClienteVision(a.vision_url, a.vision, timeout=a.vision_limite_s)
            vision = construir_vision(a.vision_metodo, camara, cliente, a.vision_limite_s)
            print(f"[VISIÓN] Probando {a.vision}; la primera vez puede tardar...", flush=True)
            print(f"[VISIÓN] prueba: {construir_vision(a.vision_metodo, camara, ClienteVision(a.vision_url, a.vision, timeout=180.0), 180.0).mirar()}",
                  flush=True)
        if a.panel:
            panel = Panel(a.panel, ruta_log=a.panel_log)
        guardia = crear_guardia(AdaptadorPidog(dog), vision, panel, cargar_catalogo(), a.vision_medida == "si")

        patrullar(dog, postura_suelo, postura_alerta, barrido, estados, guardia)

    except KeyboardInterrupt:
        print("\n[PATRULLA] Finalizada con Ctrl+C.", flush=True)
    except PatrullaBloqueada as bloqueo:
        estado_final = ESTADO_BLOQUEADO
        print(f"\n[PATRULLA] Detenida: {bloqueo}", flush=True)
    except Exception:
        estado_final = ESTADO_ERROR
        raise
    finally:
        try:
            if dog is not None:
                dog.close()
        finally:
            try:
                if camara is not None:
                    camara.cerrar()
                panel.cerrar()
            finally:
                estados.cambiar(estado_final)
                estados.cerrar()


if __name__ == "__main__":
    main()
