"""Sentado, el sensor puede no dar lectura (log de la Pi: «obstáculo=None» y «camina dos pasos» denegado).
La orden debe levantarse primero y comprobar el obstáculo DESPUÉS, ya de pie, sin relajar la seguridad."""
import unittest
from unittest import mock

from robot_voz import validador
from robot_voz.ejecutor import AdaptadorSim, Ejecutor
from robot_voz.estado import Estado
from robot_voz.planner import Accion, Plan
from robot_voz.rag import cargar_catalogo

CAT = cargar_catalogo()


class SimSensorPorPostura(AdaptadorSim):
    """El sensor da `sentado` mientras no se haya ejecutado «stand», y `de_pie` después."""

    def __init__(self, sentado, de_pie):
        super().__init__()
        self.sentado, self.de_pie, self.en_pie = sentado, de_pie, False

    def hacer(self, accion, pasos, velocidad):
        super().hacer(accion, pasos, velocidad)
        if accion == "stand":
            self.en_pie = True
        if accion == "sit":
            self.en_pie = False

    def leer_obstaculo_cm(self):
        return self.de_pie if self.en_pie else self.sentado


def plan(*cmds):
    return Plan(texto="t", acciones=[Accion(c) for c in cmds])


def hechas(adp):
    return [l[1] for l in adp.llamadas if l[0] == "hacer"]


class TestPosturaYObstaculo(unittest.TestCase):
    def ejecutar(self, adp, *cmds, estado=None):
        est = estado or Estado(postura="sentado")
        return Ejecutor(CAT, adp, lambda: est).ejecutar(plan(*cmds)), est

    def test_sentado_sin_lectura_se_levanta_y_anda_si_de_pie_hay_camino(self):
        adp = SimSensorPorPostura(sentado=None, de_pie=100.0)
        r, _ = self.ejecutar(adp, "avanzar")
        self.assertIsNone(r["rechazo"])
        self.assertEqual(hechas(adp), ["stand", "forward"])

    def test_sentado_sin_lectura_se_levanta_pero_NO_anda_si_de_pie_hay_obstaculo(self):
        """Mitad negativa: el aplazamiento no se salta la seguridad."""
        adp = SimSensorPorPostura(sentado=None, de_pie=10.0)
        r, _ = self.ejecutar(adp, "avanzar")
        self.assertEqual(hechas(adp), ["stand"])
        self.assertIn("seguridad", r["rechazo"])

    def test_sentado_sin_lectura_y_de_pie_tampoco_hay_lectura_no_anda(self):
        adp = SimSensorPorPostura(sentado=None, de_pie=None)
        r, _ = self.ejecutar(adp, "avanzar")
        self.assertEqual(hechas(adp), ["stand"])
        self.assertIn("seguridad", r["rechazo"])

    def test_ya_de_pie_y_sin_lectura_sigue_rechazado_de_entrada(self):
        adp = SimSensorPorPostura(sentado=None, de_pie=None); adp.en_pie = True
        r, _ = self.ejecutar(adp, "avanzar", estado=Estado(postura="de_pie"))
        self.assertEqual(hechas(adp), [])
        self.assertIn("seguridad", r["rechazo"])

    def test_parada_de_emergencia_no_se_aplaza(self):
        adp = SimSensorPorPostura(sentado=None, de_pie=100.0)
        r, _ = self.ejecutar(adp, "avanzar", estado=Estado(postura="sentado", emergency_stop=True))
        self.assertEqual(hechas(adp), [])
        self.assertIsNotNone(r["rechazo"])

    def test_sin_enlace_no_se_aplaza(self):
        adp = SimSensorPorPostura(sentado=None, de_pie=100.0)
        r, _ = self.ejecutar(adp, "avanzar", estado=Estado(postura="sentado", network_connected=False))
        self.assertEqual(hechas(adp), [])
        self.assertIsNotNone(r["rechazo"])

    def test_contraprueba_sin_el_aplazamiento_se_rechaza_todo_de_entrada(self):
        """Lo que pasaba en la Pi: el plan entero se rechazaba por una lectura tomada sentado."""
        original = validador.movimiento_permitido
        adp = SimSensorPorPostura(sentado=None, de_pie=100.0)
        with mock.patch.object(validador, "movimiento_permitido",
                               lambda f, e, obstaculo_ya_medido=True: original(f, e, True)):
            r, _ = self.ejecutar(adp, "avanzar")
        self.assertEqual(hechas(adp), [])
        self.assertIn("seguridad", r["rechazo"])

    def test_la_patrulla_tambien_desde_sentado(self):
        adp = SimSensorPorPostura(sentado=None, de_pie=100.0)
        est = Estado(postura="sentado")
        ej = Ejecutor(CAT, adp, lambda: est)
        ej.PATRULLA_MAX_S, ej.INTERVALO_PELIGRO_S = 0.2, 0.01
        r = ej.ejecutar(plan("patrullar"))
        self.assertEqual(hechas(adp)[0], "stand")
        self.assertIn("forward", hechas(adp))
        self.assertIsNone(r["rechazo"])


if __name__ == "__main__":
    unittest.main()
