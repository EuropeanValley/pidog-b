"""Comprobación de suelo (¿hay borde delante?): la lógica del script de patrulla del compañero, en un módulo común.

Se baja el pecho, se mira al suelo con la cabeza a ANGULO_SUELO y se leen LECTURAS_SUELO distancias con el ultrasonido.
Cada lectura vota: > UMBRAL_SUELO_CM o inválida = PELIGRO (no hay suelo cerca: borde/vacío); < umbral = SUELO.
Decide la MAYORÍA (peligro > suelo = alerta); los empates y las lecturas iguales al umbral no cuentan como peligro.
Los números son los del script original, copiados tal cual: NO están validados con datos (ver PANEL_Y_PATRULLA.md).

Lo usan patrulla.py (con sus luces y estados) y el Ejecutor (antes de cada paso de `avanzar`).
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from math import isfinite

# --- valores del script original ---
ANGULO_SUELO = -41
BAJADA_PECHO_MM = 15
UMBRAL_SUELO_CM = 20
LECTURAS_SUELO = 15
ESPERA_ANTES_DE_LEER = 1.5
INTERVALO_LECTURAS = 0.2
VELOCIDAD_CABEZA = 80
# --- NUEVO (propuesta mía): rondas de alerta antes de rendirse ---
MAX_RONDAS_SUELO = 3


# Lo que ve la cámara cuando el sensor hacia abajo no da NINGUNA lectura válida (hasta 80 caracteres: límite de con_medida).
MEDIDA_SUELO = "no echo while pointing down at the floor ahead (no valid reading)"


class Votos(tuple):
    """(votos_de_peligro, votos_de_suelo), como siempre; además `.validas` = lecturas con eco válido (>0, finitas).
    Sigue desempaquetándose en dos: `peligro, suelo = contar_lecturas_suelo(...)`."""
    validas: int = 0

    def __new__(cls, peligro, suelo, validas):
        o = super().__new__(cls, (peligro, suelo))
        o.validas = validas
        return o


def contar_lecturas_suelo(dog, dormir=time.sleep, imprimir=print, cancelado=None, detalle=True):
    """Devuelve (votos_de_peligro, votos_de_suelo). `cancelado()` True corta la serie (el llamador debe ignorar el
    resultado). detalle=False solo imprime el resumen."""
    mayores = 0
    menores = 0
    iguales = 0
    fallidas = 0

    for numero in range(1, LECTURAS_SUELO + 1):
        if cancelado is not None and cancelado():
            break
        distancia = dog.read_distance()

        if distancia is None or not isfinite(distancia) or distancia <= 0:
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

        if detalle:
            imprimir(f"[SUELO] {numero:2}/{LECTURAS_SUELO}: {resultado}", flush=True)

        if numero < LECTURAS_SUELO:
            dormir(INTERVALO_LECTURAS)

    peligro = mayores + fallidas
    imprimir(
        f"[RESUMEN] >{UMBRAL_SUELO_CM} cm: {mayores} | "
        f"<{UMBRAL_SUELO_CM} cm: {menores} | "
        f"={UMBRAL_SUELO_CM} cm: {iguales} | fallidas: {fallidas} | "
        f"votos de peligro: {peligro} | votos de suelo: {menores}",
        flush=True,
    )
    return Votos(peligro, menores, mayores + menores + iguales)


def calcular_posturas(dog):
    """(postura_suelo, postura_alerta) exactamente como en el script original."""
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
    return postura_suelo, postura_alerta


@dataclass
class ResultadoSuelo:
    seguro: bool
    peligro: int
    suelo: int
    rondas: int
    motivo: str


class SueloPidog:
    """Comprobación de suelo para el Ejecutor. Nunca lanza: cualquier fallo es «no seguro». Siempre deja al robot de
    pie con la cabeza al frente. SIN PROBAR en el robot real."""

    def __init__(self, dog, dormir=time.sleep, imprimir=print, max_rondas: int = MAX_RONDAS_SUELO):
        self.dog, self.dormir, self.imprimir, self.max_rondas = dog, dormir, imprimir, max_rondas
        self._recuperado = False

    def _recuperar(self) -> None:
        """De pie y con la cabeza al frente (también la deja así la cámara: mira al FRENTE, no al suelo)."""
        dog = self.dog
        self._recuperado = True
        try:
            dog.do_action("stand", speed=50)
            dog.head_move([[0, 0, 0]], speed=VELOCIDAD_CABEZA)
            dog.wait_all_done()
            self.dormir(0.3)
        except Exception:
            pass

    def comprobar(self, cancelado=None, camara=None) -> ResultadoSuelo:
        """`camara`: función () -> (permite: bool, motivo: str) o None. Solo se llama si una ronda de lecturas NO
        tiene NINGUNA lectura válida (sensor sin eco hacia abajo): entonces decide la cámara, con el robot ya de pie
        y la cabeza al frente. Con alguna lectura válida decide siempre la mayoría, como el script original.
        Si la cámara falla o lanza, no es seguro."""
        dog = self.dog
        self._recuperado = False
        try:
            postura_suelo, _ = calcular_posturas(dog)
            dog.body_stop()
            dog.legs_move([postura_suelo], speed=30)
            dog.wait_legs_done()
            dog.head_move([[0, 0, ANGULO_SUELO]], speed=30)
            dog.wait_head_done()
            self.dormir(ESPERA_ANTES_DE_LEER)
            peligro = suelo = rondas = 0
            while rondas < self.max_rondas:
                votos = contar_lecturas_suelo(dog, self.dormir, self.imprimir, cancelado, detalle=False)
                peligro, suelo = votos
                rondas += 1
                if cancelado is not None and cancelado():
                    return ResultadoSuelo(False, peligro, suelo, rondas, "cancelado")
                if camara is not None and votos.validas == 0:
                    self._recuperar()
                    try:
                        permite, motivo = camara()
                    except Exception as e:
                        permite, motivo = False, f"error: {type(e).__name__}"
                    return ResultadoSuelo(bool(permite) is True, peligro, suelo, rondas,
                                          f"sin eco al mirar abajo; cámara: {motivo}")
                if peligro <= suelo:
                    return ResultadoSuelo(True, peligro, suelo, rondas, f"peligro={peligro}, suelo={suelo}")
                self.dormir(ESPERA_ANTES_DE_LEER)
            return ResultadoSuelo(False, peligro, suelo, rondas,
                                  f"peligro={peligro} contra suelo={suelo} tras {rondas} rondas")
        except Exception as e:
            return ResultadoSuelo(False, 0, 0, 0, f"error: {type(e).__name__}: {str(e)[:100]}")
        finally:
            if not self._recuperado:              # pase lo que pase, el robot vuelve a la postura de marcha
                self._recuperar()
