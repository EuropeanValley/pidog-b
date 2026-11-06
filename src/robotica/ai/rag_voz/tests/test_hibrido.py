import json
import unittest

from robot_voz.planner import ClienteLLM, PlanificadorHibrido, PlanificadorLLM, PlanificadorReglas
from robot_voz.rag import Recuperador, cargar_catalogo
from tests.test_llm import Falso

CAT = cargar_catalogo()
REC = Recuperador(CAT)


def montar(respuesta, estado_http=200):
    srv = Falso(respuesta, estado_http=estado_http)
    reglas = PlanificadorReglas(REC)
    llm = PlanificadorLLM(REC, ClienteLLM(srv.url, "m", timeout=2), respaldo=reglas)
    return srv, PlanificadorHibrido(reglas, llm), llm


SENTARSE = json.dumps({"acciones": [{"comando": "sentarse"}]})


class TestHibrido(unittest.TestCase):
    def test_orden_normal_no_toca_el_llm(self):
        srv, h, _ = montar(SENTARSE); self.addCleanup(srv.cerrar)
        for frase in ("siéntate", "anda", "avanza tres pasos", "gira a la derecha"):
            p = h.planificar(frase)
            self.assertEqual(p.modo, "reglas", frase)
            self.assertTrue(p.acciones, frase)
        self.assertEqual(srv.peticiones, [], "ninguna orden normal debe llegar al LLM")

    def test_frase_libre_que_las_reglas_no_entienden_va_al_llm(self):
        srv, h, _ = montar(SENTARSE); self.addCleanup(srv.cerrar)
        p = h.planificar("oye perro, ¿puedes sentarte un momento?")
        self.assertEqual(len(srv.peticiones), 1)
        self.assertEqual((p.modo, [a.comando for a in p.acciones]), ("llm", ["sentarse"]))

    def test_contraprueba_solo_llm_consulta_incluso_las_ordenes_normales(self):
        srv, _, llm = montar(SENTARSE); self.addCleanup(srv.cerrar)
        llm.planificar("siéntate")
        self.assertEqual(len(srv.peticiones), 1)

    def test_propuesta_sin_relacion_con_la_frase_la_descarta_la_compuerta(self):
        """El LLM SÍ se consulta (hay una palabra relacionada: «derecha») y propone algo sin relación: se descarta."""
        srv, h, _ = montar(json.dumps({"acciones": [{"comando": "patrullar"}]})); self.addCleanup(srv.cerrar)
        p = h.planificar("dime qué hay a la derecha de la mesa")
        self.assertEqual(len(srv.peticiones), 1)
        self.assertEqual(p.acciones, [])
        self.assertIn("compuerta", p.motivo)

    def test_ambigua_no_consulta_al_llm(self):
        srv, h, _ = montar(json.dumps({"acciones": [{"comando": "girar_izquierda"}]})); self.addCleanup(srv.cerrar)
        self.assertEqual(h.reglas.planificar("gira").causa, "ambigua")      # precondición: de verdad es ambigua
        p = h.planificar("gira")
        self.assertEqual((srv.peticiones, p.acciones, p.causa), ([], [], "ambigua"))

    def test_contraprueba_solo_llm_adivina_en_una_orden_ambigua(self):
        """Lo que el híbrido evita: preguntado, el modelo elige una dirección al azar (aquí, la del servidor falso)."""
        srv, _, llm = montar(json.dumps({"acciones": [{"comando": "girar_izquierda"}]})); self.addCleanup(srv.cerrar)
        self.assertEqual([a.comando for a in llm.planificar("gira").acciones], ["girar_izquierda"])

    def test_parametro_no_entendido_no_consulta_al_llm(self):
        srv, h, _ = montar(json.dumps({"acciones": [{"comando": "avanzar", "pasos": 3}]})); self.addCleanup(srv.cerrar)
        p = h.planificar("anda cincuenta pasos")
        self.assertEqual(srv.peticiones, [])
        self.assertEqual((p.acciones, p.causa), ([], "parametro"))

    def test_llm_caido_con_frase_libre_no_ejecuta_nada_raro(self):
        srv, h, _ = montar("boom", estado_http=500); self.addCleanup(srv.cerrar)
        p = h.planificar("oye perro, ¿puedes sentarte un momento?")
        self.assertEqual(p.modo, "reglas(llm-fallo)")
        self.assertEqual(p.acciones, [])

    def test_llm_caido_las_ordenes_normales_siguen_funcionando(self):
        srv, h, _ = montar("boom", estado_http=500); self.addCleanup(srv.cerrar)
        self.assertEqual([a.comando for a in h.planificar("siéntate").acciones], ["sentarse"])

    def test_frase_sin_ninguna_palabra_relacionada_no_espera_al_llm(self):
        """Ruido medido en la Pi: antes tardaba 4-13 s en que el modelo dijera «nada»."""
        srv, h, _ = montar(json.dumps({"acciones": [{"comando": "avanzar"}]})); self.addCleanup(srv.cerrar)
        for frase in ("daniela", "bueno de mentiras", "cuéntame un chiste", "qué hora es", "hola qué tal"):
            self.assertEqual(h.planificar(frase).acciones, [], frase)
        self.assertEqual(srv.peticiones, [])

    def test_frase_con_palabra_relacionada_si_se_consulta(self):
        srv, h, _ = montar('{"acciones":[]}'); self.addCleanup(srv.cerrar)
        h.planificar("dime qué hay a la derecha de la mesa")      # «derecha» se relaciona con girar_derecha
        self.assertEqual(len(srv.peticiones), 1)

    def test_contraprueba_sin_compuerta_ni_el_ruido_se_ahorra_la_consulta(self):
        srv = Falso('{"acciones":[]}'); self.addCleanup(srv.cerrar)
        reglas = PlanificadorReglas(REC)
        PlanificadorLLM(REC, ClienteLLM(srv.url, "m", timeout=2), respaldo=reglas, compuerta=False).planificar("daniela")
        self.assertEqual(len(srv.peticiones), 1)

    def test_la_compuerta_sigue_activa_en_el_hibrido(self):
        srv, h, llm = montar(json.dumps({"acciones": [{"comando": "estirarse"}]})); self.addCleanup(srv.cerrar)
        self.assertEqual(h.planificar("bueno de mentiras").acciones, [])


if __name__ == "__main__":
    unittest.main()
