import unittest

from robot_voz.estado import Estado
from robot_voz.planner import Accion, Plan
from robot_voz.rag import cargar_catalogo
from robot_voz.validador import validar

CAT = cargar_catalogo()


def plan(*acciones):
    return Plan(texto="t", acciones=[Accion(c, p) for c, p in acciones])


def estado(**kw):
    base = dict(obstacle_cm=100.0, postura="de_pie")
    base.update(kw)
    return Estado(**base)


class TestRechazos(unittest.TestCase):
    def test_comando_desconocido(self):
        r = validar(plan(("volar", {})), CAT, estado())
        self.assertIn("desconocido", r.rechazo)
        self.assertEqual(r.pasos, [])

    def test_parametros_fuera_de_rango(self):
        for params in ({"pasos": 50}, {"pasos": 0}, {"velocidad": 200}, {"velocidad": 5}):
            r = validar(plan(("avanzar", params)), CAT, estado())
            self.assertIsNotNone(r.rechazo, params)

    def test_parametros_de_tipo_incorrecto(self):
        for params in ({"pasos": "3"}, {"pasos": 2.5}, {"pasos": True}, {"pasos": None}):
            self.assertIsNotNone(validar(plan(("avanzar", params)), CAT, estado()).rechazo, params)

    def test_parametro_no_permitido(self):
        self.assertIn("no permitidos", validar(plan(("avanzar", {"salto": 9})), CAT, estado()).rechazo)

    def test_demasiadas_acciones(self):
        self.assertIsNotNone(validar(plan(*[("sentarse", {})] * 4), CAT, estado()).rechazo)

    def test_un_fallo_rechaza_todo_el_plan(self):
        r = validar(plan(("sentarse", {}), ("avanzar", {"pasos": 99})), CAT, estado())
        self.assertIsNotNone(r.rechazo)
        self.assertEqual(r.pasos, [])


class TestSeguridad(unittest.TestCase):
    def test_movimiento_denegado(self):
        for kw in (dict(obstacle_cm=None), dict(obstacle_cm=20.0), dict(obstacle_cm=25.0), dict(obstacle_cm=0.0),
                   dict(emergency_stop=True), dict(network_connected=False)):
            r = validar(plan(("avanzar", {})), CAT, estado(**kw))
            self.assertIn("seguridad", r.rechazo or "", kw)

    def test_movimiento_permitido(self):
        r = validar(plan(("avanzar", {})), CAT, estado(obstacle_cm=100.0))
        self.assertIsNone(r.rechazo)
        self.assertEqual([p.ficha.id for p in r.pasos], ["avanzar"])

    def test_sentarse_no_es_movimiento_de_marcha(self):
        # sin lectura de obstáculo, quedarse en el sitio sigue permitido
        self.assertIsNone(validar(plan(("sentarse", {})), CAT, estado(obstacle_cm=None)).rechazo)

    def test_parar_siempre_permitido_y_manda(self):
        r = validar(plan(("avanzar", {}), ("parar", {})), CAT,
                    estado(obstacle_cm=None, emergency_stop=True, network_connected=False))
        self.assertIsNone(r.rechazo)
        self.assertEqual([p.ficha.id for p in r.pasos], ["parar"])


class TestPostura(unittest.TestCase):
    def test_levantarse_automatico_antes_de_andar(self):
        for postura in ("tumbado", "sentado", "desconocida"):
            r = validar(plan(("avanzar", {})), CAT, estado(postura=postura))
            self.assertEqual([p.ficha.id for p in r.pasos], ["levantarse", "avanzar"], postura)
            self.assertTrue(r.pasos[0].automatico)

    def test_sin_levantarse_si_ya_esta_de_pie(self):
        r = validar(plan(("avanzar", {})), CAT, estado(postura="de_pie"))
        self.assertEqual([p.ficha.id for p in r.pasos], ["avanzar"])

    def test_secuencia_conserva_postura(self):
        r = validar(plan(("sentarse", {}), ("avanzar", {})), CAT, estado(postura="de_pie"))
        self.assertEqual([p.ficha.id for p in r.pasos], ["sentarse", "levantarse", "avanzar"])

    def test_dormir_pide_sentado(self):
        r = validar(plan(("dormir", {})), CAT, estado(postura="de_pie"))
        self.assertEqual([p.ficha.id for p in r.pasos], ["sentarse", "dormir"])


if __name__ == "__main__":
    unittest.main()
