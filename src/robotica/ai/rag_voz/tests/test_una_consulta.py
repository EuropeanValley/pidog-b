"""Cambio A: la medida (y la consulta a la cámara) hecha al validar vale para el PRIMER paso si es reciente."""
import unittest

from robot_voz.ejecutor import AdaptadorSim, Ejecutor
from robot_voz.estado import Estado
from robot_voz.planner import Accion, Plan
from robot_voz.rag import cargar_catalogo
from robot_voz.vision import Veredicto

CAT = cargar_catalogo()


class Vision:
    def __init__(self):
        self.n = 0

    def mirar(self, medida=""):
        self.n += 1
        return Veredicto("suelo_libre", 0.1)


class Reloj:
    def __init__(self, tiempos=None):
        self.tiempos, self.t = list(tiempos or []), 0.0

    def __call__(self):
        if self.tiempos:
            self.t = self.tiempos.pop(0)
        return self.t


def correr(postura="de_pie", obstaculo=None, reloj=None, pasos=None, comando="avanzar", params=None):
    est = Estado(obstacle_cm=obstaculo, postura=postura)
    v = Vision()
    ej = Ejecutor(CAT, AdaptadorSim(obstaculo_cm=obstaculo), lambda: est, vision=v, reloj=reloj or Reloj())
    res = ej.ejecutar(Plan("a", acciones=[Accion(comando, params or {})]))
    return v.n, res, ej


class TestUnaConsulta(unittest.TestCase):
    def test_de_pie_sin_eco_consulta_la_camara_una_sola_vez(self):
        n, res, ej = correr()
        self.assertEqual(n, 1)
        self.assertEqual(res["ejecutadas"], ["avanzar"])
        hacer = [l for l in ej.adp.llamadas if l[0] == "hacer"]
        self.assertEqual([l[1] for l in hacer], ["forward"])               # sin suelo: una sola llamada, como siempre

    def test_sentado_se_repite_tras_levantarse_porque_la_postura_cambia(self):
        n, res, _ = correr(postura="sentado")
        self.assertEqual(res["ejecutadas"], ["levantarse", "avanzar"])
        self.assertEqual(n, 2)                    # validar (sentado) + justo antes de avanzar (ya de pie)

    def test_una_medida_vieja_no_se_reutiliza(self):
        # al validar t=0; al llegar al primer paso han pasado 5 s (> 1 s): se vuelve a consultar
        n, _, _ = correr(reloj=Reloj([0.0, 5.0, 5.0, 5.0]))
        self.assertEqual(n, 2)

    def test_una_medida_de_menos_de_1s_si(self):
        n, _, _ = correr(reloj=Reloj([0.0, 0.4, 0.4]))
        self.assertEqual(n, 1)

    def test_con_eco_no_hay_consulta_en_ningun_caso(self):
        n, res, _ = correr(obstaculo=100.0)
        self.assertEqual((n, res["ejecutadas"]), (0, ["avanzar"]))

    def test_la_decision_no_cambia_con_la_reutilizacion(self):
        """Mismo plan, misma cámara: permite igual con medida reutilizada o con medida fresca."""
        _, res_reutilizada, _ = correr(reloj=Reloj([0.0, 0.1, 0.1]))
        _, res_fresca, _ = correr(reloj=Reloj([0.0, 9.0, 9.0]))
        self.assertEqual(res_reutilizada, res_fresca)

    def test_la_medida_se_gasta_una_vez(self):
        est = Estado(obstacle_cm=None, postura="de_pie")
        v = Vision()
        ej = Ejecutor(CAT, AdaptadorSim(obstaculo_cm=None), lambda: est, vision=v, reloj=Reloj())
        ej.ejecutar(Plan("a", acciones=[Accion("avanzar", {}), Accion("avanzar", {})]))
        self.assertEqual(v.n, 2)                  # 1.º paso reutiliza; el 2.º mide de nuevo


if __name__ == "__main__":
    unittest.main()
