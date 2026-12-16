import json
import unittest
from pathlib import Path

from robot_voz.planner import PlanificadorReglas, es_parada
from robot_voz.rag import Recuperador, cargar_catalogo

DATOS = Path(__file__).resolve().parent.parent / "datos"
PLAN = PlanificadorReglas(Recuperador(cargar_catalogo()))


def frases(nombre):
    return json.loads((DATOS / nombre).read_text(encoding="utf-8"))


class TestParada(unittest.TestCase):
    def test_parada_positivos(self):
        for t in ["para", "para de andar", "Para!", "detente", "stop", "párate", "no te muevas",
                  "avanza y detente", "quieto", "alto", "frena",
                  "vale para", "oye para ya", "venga para", "bueno para"]:
            self.assertTrue(es_parada(t), t)

    def test_parada_negativos(self):
        for t in ["ve para adelante", "anda para atrás", "siéntate", "paraguas", "camina", "", "mueve la cola",
                  "avanza para atrás", "vale avanza para atrás"]:
            self.assertFalse(es_parada(t), t)


class TestPartesDelCuerpo(unittest.TestCase):
    def test_girar_la_cabeza_no_gira_el_cuerpo(self):
        """Caso real del log de la Pi: se interpretó como dos giros del cuerpo."""
        for frase in ("vuelve la cabeza a la izquierda y a la derecha", "gira la cabeza a la derecha"):
            p = PLAN.planificar(frase)
            self.assertEqual((p.acciones, p.causa), ([], "ambigua"), frase)

    def test_los_comandos_de_cabeza_y_cola_siguen_funcionando(self):
        for frase, esperado in [("mueve la cabeza", "negar_cabeza"), ("ladea la cabeza", "ladear_cabeza"),
                                ("niega con la cabeza", "negar_cabeza"), ("mueve la cola", "mover_cola")]:
            self.assertEqual([a.comando for a in PLAN.planificar(frase).acciones], [esperado], frase)

    def test_girar_sin_cabeza_sigue_igual(self):
        self.assertEqual([a.comando for a in PLAN.planificar("gira a la derecha").acciones], ["girar_derecha"])

    def test_contraprueba_sin_la_regla_si_giraba_el_cuerpo(self):
        from unittest import mock
        with mock.patch("robot_voz.planner.PARTES_DEL_CUERPO", {}):
            p = PLAN.planificar("gira la cabeza a la derecha")
        self.assertEqual([a.comando for a in p.acciones], ["girar_derecha"])


class TestParametros(unittest.TestCase):
    def test_pasos_y_velocidad(self):
        a = PLAN.planificar("avanza tres pasos").acciones[0]
        self.assertEqual((a.comando, a.params), ("avanzar", {"pasos": 3}))
        a = PLAN.planificar("camina 5 pasos despacio").acciones[0]
        self.assertEqual(a.params, {"pasos": 5, "velocidad": 40})
        self.assertEqual(PLAN.planificar("anda rápido").acciones[0].params, {"velocidad": 85})

    def test_pasos_enormes_se_proponen_tal_cual_y_el_validador_decide(self):
        # el planificador NO recorta: propone 50 y el validador debe rechazarlo (ver test_validador)
        p = PLAN.planificar("anda cincuenta pasos")                     # 'cincuenta' no se entiende
        self.assertEqual(p.acciones, [])                                # no actúa con otro número
        self.assertIn("no entendido", p.motivo)
        self.assertEqual(PLAN.planificar("anda unos pasos").acciones[0].params, {})
        self.assertEqual(PLAN.planificar("anda 50 pasos").acciones[0].params, {"pasos": 50})


class TestRecuperacion(unittest.TestCase):
    def _evaluar(self, nombre):
        fallos = []
        for d in frases(nombre):
            obt = [a.comando for a in PLAN.planificar(d["texto"]).acciones]
            if obt != d["esperado"]:
                fallos.append((d["texto"], d["esperado"], obt))
        return fallos

    def test_dev(self):
        self.assertEqual(self._evaluar("frases_dev.json"), [])

    def test_conjunto_ya_usado(self):
        self.assertEqual(self._evaluar("frases_test_v1_usado.json"), [])

    def test_conjunto_reservado_con_fallo_conocido(self):
        # Limitación documentada: dos órdenes seguidas SIN conector ("levántate camina...") -> no actúa.
        fallos = self._evaluar("frases_test.json")
        self.assertEqual([f[0] for f in fallos], ["levántate camina dos pasos y siéntate"])
        self.assertEqual(fallos[0][2], [])          # falla en el lado seguro: no hace nada

    def test_ninguna_frase_sin_orden_produce_accion(self):
        """Contraprueba de seguridad: en todos los conjuntos, lo que NO es orden no mueve nada."""
        for n in ("frases_dev.json", "frases_test_v1_usado.json", "frases_test.json"):
            for d in frases(n):
                if d["esperado"] == []:
                    self.assertEqual(PLAN.planificar(d["texto"]).acciones, [], d["texto"])

    def test_fuente_citada(self):
        p = PLAN.planificar("gira a la izquierda")
        self.assertEqual(p.fuentes[0], "girar_izquierda")


if __name__ == "__main__":
    unittest.main()
