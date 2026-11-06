import time
import unittest
from unittest import mock

from robot_voz import leds as L
from robot_voz.leds import ESTADOS, Leds


class FakeRgb:
    def __init__(self, falla=False):
        self.llamadas, self.falla = [], falla

    def set_mode(self, **kw):
        if self.falla:
            raise RuntimeError("i2c")
        self.llamadas.append(kw)


class TestLeds(unittest.TestCase):
    def test_escuchando_y_procesando_son_patrones_distintos(self):
        self.assertNotEqual((ESTADOS["escuchando"]["style"], ESTADOS["escuchando"]["color"]),
                            (ESTADOS["procesando"]["style"], ESTADOS["procesando"]["color"]))

    def test_secuencia(self):
        rgb = FakeRgb(); l = Leds(rgb)
        l.escuchando(respetar_minimo=False); l.procesando(); l.escuchando(respetar_minimo=False)
        self.assertEqual(rgb.llamadas, [ESTADOS["escuchando"], ESTADOS["procesando"], ESTADOS["escuchando"]])

    def test_procesando_se_ve_al_menos_el_minimo(self):
        rgb = FakeRgb(); l = Leds(rgb)
        l.procesando()
        t0 = time.monotonic(); l.escuchando()
        self.assertGreaterEqual(time.monotonic() - t0, L.MIN_PROCESANDO_S - 0.05)

    def test_contraprueba_sin_minimo_vuelve_al_instante(self):
        l = Leds(FakeRgb()); l.procesando()
        t0 = time.monotonic(); l.escuchando(respetar_minimo=False)
        self.assertLess(time.monotonic() - t0, 0.1)

    def test_reescribe_tras_cambio_externo_de_la_patrulla(self):
        rgb = FakeRgb(); l = Leds(rgb)
        l.escuchando(respetar_minimo=False)
        rgb.set_mode(style="bark", color="red", bps=2)          # la patrulla cambia el LED
        l.escuchando(respetar_minimo=False)
        self.assertEqual(rgb.llamadas[-1], ESTADOS["escuchando"])

    def test_fallo_del_led_no_rompe(self):
        l = Leds(FakeRgb(falla=True))
        l.procesando(); l.escuchando(respetar_minimo=False)

    def test_sin_tira_no_hace_nada(self):
        l = Leds(None)
        l.procesando(); l.escuchando(respetar_minimo=False)
        self.assertEqual(l.actual, "escuchando")


if __name__ == "__main__":
    unittest.main()