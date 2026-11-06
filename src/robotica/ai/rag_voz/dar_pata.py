#!/usr/bin/env python3
"""PiDog: se sienta, da la pata y vuelve a sentarse.

Usa `hand_shake` de la librería (pidog/preset_actions.py). Mueve la pata delantera DERECHA
(servos 3 y 4 de la lista de patas). Sin probar en el robot real.

Cambia ACCION a "high_five" para «choca esos cinco» (también viene en la librería).
"""
import time

from pidog import Pidog
from pidog.preset_actions import hand_shake, high_five

# ---- AJUSTES ----
ACCION = "hand_shake"     # "hand_shake" (dar la pata) o "high_five" (chocar la mano)
VECES = 1                 # cuántas veces
PAUSA_S = 1.0             # pausa entre veces
# -----------------

ACCIONES = {"hand_shake": hand_shake, "high_five": high_five}

my_dog = Pidog()
try:
    # la acción de la librería parte de la postura sentado: las otras tres patas ya están en ella
    my_dog.do_action("sit", speed=50)
    my_dog.wait_all_done()
    time.sleep(1)
    for i in range(VECES):
        ACCIONES[ACCION](my_dog)
        my_dog.wait_all_done()
        time.sleep(PAUSA_S)
except KeyboardInterrupt:
    print("\nInterrumpido: volviendo a sentarse...")
finally:
    try:
        my_dog.body_stop()
        my_dog.do_action("sit", speed=40)
        my_dog.wait_all_done()
        time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    my_dog.close()
