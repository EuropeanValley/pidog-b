import threading
import time
import unittest

from robot_voz.ejecutor import AdaptadorSim, Ejecutor
from robot_voz.estado import Estado
from robot_voz.planner import Accion, Plan
from robot_voz.rag import cargar_catalogo

CAT = cargar_catalogo()


def plan(*acc):
    return Plan(texto="t", acciones=[Accion(c, p) for c, p in acc])


def hechas(adp):
    return [l for l in adp.llamadas if l[0] == "hacer"]


class TestEjecutor(unittest.TestCase):
    def test_ejecuta_en_orden_y_actualiza_postura(self):
        adp, est = AdaptadorSim(), Estado(postura="tumbado")
        r = Ejecutor(CAT, adp, lambda: est).ejecutar(plan(("avanzar", {"pasos": 2}), ("sentarse", {})))
        self.assertIsNone(r["rechazo"])
        self.assertEqual([h[1] for h in hechas(adp)], ["stand", "forward", "sit"])
        self.assertEqual(hechas(adp)[1], ("hacer", "forward", 2, CAT["avanzar"].params["velocidad"]["default"]))
        self.assertEqual(est.postura, "sentado")

    def test_rechazado_no_llega_al_robot(self):
        adp, est = AdaptadorSim(), Estado(postura="de_pie")
        r = Ejecutor(CAT, adp, lambda: est).ejecutar(plan(("avanzar", {"pasos": 99})))
        self.assertIsNotNone(r["rechazo"])
        self.assertEqual(adp.llamadas, [])

    def test_contraprueba_sin_validador_el_adaptador_obedece_cualquier_cosa(self):
        """Mitad negativa: el adaptador NO filtra; la protección es el validador, no el robot."""
        adp = AdaptadorSim()
        adp.hacer("forward", 99, 200)
        self.assertEqual(hechas(adp), [("hacer", "forward", 99, 200)])

    def test_obstaculo_aparece_entre_pasos(self):
        class Adp(AdaptadorSim):
            def hacer(self, accion, pasos, velocidad):
                super().hacer(accion, pasos, velocidad)
                if accion == "stand":
                    self.obstaculo_cm = 10.0       # aparece justo tras levantarse
        adp, est = Adp(), Estado(postura="tumbado")
        r = Ejecutor(CAT, adp, lambda: est).ejecutar(plan(("avanzar", {})))
        self.assertIn("seguridad", r["rechazo"])
        self.assertEqual([h[1] for h in hechas(adp)], ["stand"])      # 'forward' NO se envió
        self.assertIn(("parar",), adp.llamadas)

    def test_contraprueba_sin_la_regla_de_seguridad_avanza_contra_el_obstaculo(self):
        """Mitad negativa: se desactiva la regla y el robot SÍ avanza con un obstáculo a 10 cm."""
        from robot_voz import validador
        original = validador.seguridad.movement_allowed
        validador.seguridad.movement_allowed = lambda **k: True
        try:
            adp, est = AdaptadorSim(obstaculo_cm=10.0), Estado(postura="de_pie")
            r = Ejecutor(CAT, adp, lambda: est).ejecutar(plan(("avanzar", {})))
        finally:
            validador.seguridad.movement_allowed = original
        self.assertIsNone(r["rechazo"])
        self.assertEqual([h[1] for h in hechas(adp)], ["forward"])

    def test_lectura_de_obstaculo_perdida_niega_movimiento(self):
        adp, est = AdaptadorSim(obstaculo_cm=None), Estado(postura="de_pie")
        r = Ejecutor(CAT, adp, lambda: est).ejecutar(plan(("avanzar", {})))
        self.assertIn("seguridad", r["rechazo"])
        self.assertEqual(hechas(adp), [])

    def test_parada_interrumpe_accion_en_curso(self):
        adp, est = AdaptadorSim(duracion_s=2.0), Estado(postura="de_pie")
        ej = Ejecutor(CAT, adp, lambda: est)
        t0 = time.monotonic()
        ej.ejecutar_async(plan(("avanzar", {}), ("sentarse", {})))
        time.sleep(0.15)
        ej.parar()
        ej._hilo.join(timeout=2)
        self.assertLess(time.monotonic() - t0, 1.0)                # no esperó los 2 s
        self.assertEqual(ej.resultado["rechazo"], "interrumpido por parada")
        self.assertEqual([h[1] for h in hechas(adp)], ["forward"])  # 'sit' no llegó a enviarse
        self.assertEqual(est.postura, "desconocida")

    def test_tras_parar_hay_que_levantarse_otra_vez(self):
        adp, est = AdaptadorSim(), Estado(postura="de_pie")
        ej = Ejecutor(CAT, adp, lambda: est)
        ej.parar()
        ej.ejecutar(plan(("avanzar", {})))
        self.assertEqual([h[1] for h in hechas(adp)], ["stand", "forward"])


class TestAdaptadorPidog(unittest.TestCase):
    class Perro:
        def __init__(self):
            self.l = []

        def do_action(self, nombre, step_count, speed):
            self.l.append(("do_action", nombre, step_count, speed))

        def wait_all_done(self):
            self.l.append(("esperar",))

        def body_stop(self):
            self.l.append(("body_stop",))

        def read_distance(self):
            return -1

    class PerroSensor(Perro):
        def __init__(self, seq):
            super().__init__()
            self.seq = list(seq)

        def read_distance(self):
            return self.seq.pop(0) if len(self.seq) > 1 else self.seq[0]

    def test_sensor_aun_sin_dato_se_espera_y_no_bloquea_para_siempre(self):
        """Reproduce el fallo real: primeras lecturas en 0 (sin dato) y luego ~70 cm."""
        from robot_voz.ejecutor import AdaptadorPidog
        a = AdaptadorPidog(self.PerroSensor([0, 0, 70.5, 70.2, 70.1, 70.3]))
        self.assertEqual(a.leer_obstaculo_cm(intervalo_s=0.01), 70.2)      # mediana de 3 válidas

    def test_mediana_ignora_un_pico(self):
        from robot_voz.ejecutor import AdaptadorPidog
        a = AdaptadorPidog(self.PerroSensor([70, 5, 71]))                  # un pico de 5 cm no manda
        self.assertEqual(a.leer_obstaculo_cm(intervalo_s=0.01), 70)

    def test_sensor_sin_lecturas_validas_devuelve_none_y_se_deniega(self):
        from robot_voz.ejecutor import AdaptadorPidog
        a = AdaptadorPidog(self.PerroSensor([-1]))
        self.assertIsNone(a.leer_obstaculo_cm(intervalo_s=0.01, max_s=0.1))
        est = Estado(postura="de_pie")
        r = Ejecutor(CAT, a, lambda: est).ejecutar(plan(("avanzar", {})))
        self.assertIn("seguridad", r["rechazo"])

    def test_traduce_a_la_api_de_pidog(self):
        from robot_voz.ejecutor import AdaptadorPidog
        d = self.Perro()
        a = AdaptadorPidog(d)
        a.hacer("forward", 4, 60)
        a.esperar()
        a.parar()
        self.assertEqual(d.l, [("do_action", "forward", 4, 60), ("esperar",), ("body_stop",)])
        self.assertIsNone(a.leer_obstaculo_cm(intervalo_s=0.01, max_s=0.1))   # -1 = sin dato -> None

    def test_accion_propia_sustituye_la_de_la_libreria(self):
        from robot_voz.ejecutor import AdaptadorPidog
        d = self.Perro()
        llamadas = []
        a = AdaptadorPidog(d, {"forward": lambda dog, n, v: llamadas.append((n, v))})
        a.hacer("forward", 2, 50)
        a.hacer("sit", 1, 50)
        self.assertEqual(llamadas, [(2, 50)])
        self.assertEqual(d.l, [("do_action", "sit", 1, 50)])


if __name__ == "__main__":
    unittest.main()