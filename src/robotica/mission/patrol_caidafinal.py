#!/usr/bin/env python3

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


# Registro de estados
API_ESTADOS = "http://10.150.9.87:8050/api/mission_status"
CSV_ESTADOS = Path(__file__).resolve().with_name("estados_patrulla.csv")
TIMEOUT_API = 2.0

ESTADO_INICIO = "iniciando"
ESTADO_SUELO = "mirando_suelo"
ESTADO_MARCHA = "patrullando"
ESTADO_ALERTA_SUELO = "alerta_suelo"
ESTADO_OBSTACULO = "obstaculo_frontal"
ESTADO_FIN = "finalizado"
ESTADO_ERROR = "error"

# Patrulla y obstáculos
DISTANCIA_OBSTACULO_CM = 15
LIMITE_BARRIDO = 35
INCREMENTO_BARRIDO = 5
VELOCIDAD_CABEZA = 80
VELOCIDAD_MARCHA = 98

# Medición del suelo
ANGULO_SUELO = -41
BAJADA_PECHO_MM = 15
UMBRAL_SUELO_CM = 20
LECTURAS_SUELO = 15
ESPERA_ANTES_DE_LEER = 1.5
INTERVALO_LECTURAS = 0.2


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


def recuperar_postura_de_marcha(dog, barrido):
    dog.do_action("stand", speed=50)
    dog.head_move([[barrido.angulo, 0, 0]], speed=VELOCIDAD_CABEZA)
    dog.wait_all_done()
    sleep(0.3)


def contar_lecturas_suelo(dog):
    mayores = 0
    menores = 0
    iguales = 0
    fallidas = 0

    for numero in range(1, LECTURAS_SUELO + 1):
        distancia = dog.read_distance()

        if not isfinite(distancia) or distancia <= 0:
            fallidas += 1
            resultado = f"inválida ({distancia}) → peligro"
        elif distancia > UMBRAL_SUELO_CM:
            mayores += 1
            resultado = f"{distancia:.2f} cm → peligro"
        elif distancia < UMBRAL_SUELO_CM:
            menores += 1
            resultado = f"{distancia:.2f} cm → suelo"
        else:
            iguales += 1
            resultado = f"{distancia:.2f} cm → neutral"

        print(f"[SUELO] {numero:2}/{LECTURAS_SUELO}: {resultado}", flush=True)

        if numero < LECTURAS_SUELO:
            sleep(INTERVALO_LECTURAS)

    peligro = mayores + fallidas
    print(
        f"[RESUMEN] >{UMBRAL_SUELO_CM} cm: {mayores} | "
        f"<{UMBRAL_SUELO_CM} cm: {menores} | "
        f"={UMBRAL_SUELO_CM} cm: {iguales} | fallidas: {fallidas} | "
        f"votos de peligro: {peligro} | votos de suelo: {menores}",
        flush=True,
    )
    return peligro, menores


def comprobar_suelo(dog, postura_suelo, barrido, estados):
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

    while True:
        peligro, suelo = contar_lecturas_suelo(dog)

        if not en_alerta and peligro <= suelo:
            break

        if en_alerta and suelo > peligro:
            print("[SUELO] Mayoría de suelo. Fin de la alerta.", flush=True)
            break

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


def esperar_ante_obstaculo(dog, distancia, postura_alerta, barrido, estados):
    # Detener físicamente el robot antes de registrar la transición.
    dog.body_stop()
    giro_detectado = round(dog.head_current_angles[0])
    barrido.registrar_llegada(giro_detectado)
    estados.cambiar(ESTADO_OBSTACULO)

    print(
        f"\n[OBSTÁCULO] {distancia:.1f} cm con la cabeza "
        f"a {giro_detectado:+d}°. Detenido.",
        flush=True,
    )
    dog.rgb_strip.set_mode("bark", "red", bps=2)
    dog.tail_move([[0]], speed=80)
    dog.legs_move([postura_alerta], speed=70)
    dog.wait_all_done()
    bark(dog, [giro_detectado, 0, 0])

    while True:
        distancia = dog.read_distance()
        if distancia >= DISTANCIA_OBSTACULO_CM:
            print(f"[OBSTÁCULO] Paso libre a {distancia:.1f} cm.", flush=True)
            return
        sleep(0.05)


def avanzar_un_paso(dog, postura_alerta, barrido, estados):
    distancia = dog.read_distance()
    if obstaculo_frontal(distancia):
        esperar_ante_obstaculo(dog, distancia, postura_alerta, barrido, estados)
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

    while True:
        distancia = dog.read_distance()
        if obstaculo_frontal(distancia):
            esperar_ante_obstaculo(dog, distancia, postura_alerta, barrido, estados)
            return

        if dog.is_head_done():
            barrido.registrar_llegada(destino)

            if dog.is_legs_done():
                break

            destino = barrido.siguiente_angulo()
            dog.head_move([[destino, 0, 0]], speed=VELOCIDAD_CABEZA)

        sleep(0.01)

    dog.tail_stop()


def main():
    estados = RegistroEstados()
    dog = None
    barrido = Barrido()
    estado_final = ESTADO_FIN

    try:
        estados.cambiar(ESTADO_INICIO)
        dog = Pidog()

        dog.do_action("stand", speed=60)
        dog.head_move([[0, 0, 0]], speed=40)
        dog.wait_all_done()
        sleep(0.5)

        x = dog.actions_dict.barycenter
        altura_delantera = 95 - BAJADA_PECHO_MM

        postura_suelo = dog.legs_angle_calculation([
            [x, altura_delantera],
            [x, altura_delantera],
            [x + 20, 90],
            [x + 20, 90],
        ])
        postura_alerta = dog.legs_angle_calculation([
            [0, 80], [0, 80], [30, 75], [30, 75],
        ])

        while True:
            comprobar_suelo(dog, postura_suelo, barrido, estados)
            avanzar_un_paso(dog, postura_alerta, barrido, estados)

    except KeyboardInterrupt:
        print("\n[PATRULLA] Finalizada con Ctrl+C.", flush=True)
    except Exception:
        estado_final = ESTADO_ERROR
        raise
    finally:
        try:
            if dog is not None:
                dog.close()
        finally:
            estados.cambiar(estado_final)
            estados.cerrar()


if __name__ == "__main__":
    main()