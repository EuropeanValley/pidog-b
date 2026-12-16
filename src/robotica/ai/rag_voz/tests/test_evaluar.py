import json
import unittest

from evaluar import evaluar
from robot_voz.planner import ClienteLLM, PlanificadorLLM, PlanificadorReglas
from robot_voz.rag import Recuperador, cargar_catalogo
from tests.test_llm import Falso

CAT = cargar_catalogo()
REC = Recuperador(CAT)
DATOS = [{"texto": "siéntate", "esperado": ["sentarse"]}, {"texto": "cuéntame un chiste", "esperado": []}]


class TestEvaluar(unittest.TestCase):
    def test_reglas_acierta_las_dos(self):
        r = evaluar(DATOS, PlanificadorReglas(REC))
        self.assertEqual((r["ok"], r["n"]), (2, 2))

    def test_llm_que_siempre_dice_sentarse_falla_el_chiste_sin_compuerta(self):
        srv = Falso(json.dumps({"acciones": [{"comando": "sentarse"}]})); self.addCleanup(srv.cerrar)
        r = evaluar(DATOS, PlanificadorLLM(REC, ClienteLLM(srv.url, "m", timeout=2), compuerta=False))
        self.assertEqual(r["ok"], 1)
        self.assertEqual(r["fallos"][0][0], "cuéntame un chiste")

    def test_la_compuerta_corrige_ese_mismo_fallo(self):
        srv = Falso(json.dumps({"acciones": [{"comando": "sentarse"}]})); self.addCleanup(srv.cerrar)
        r = evaluar(DATOS, PlanificadorLLM(REC, ClienteLLM(srv.url, "m", timeout=2)))
        self.assertEqual(r["ok"], 2)

    def test_caida_a_reglas_no_cuenta_como_acierto_del_llm(self):
        """Servidor caído: las reglas acertarían las dos, pero NO deben contarse como aciertos del LLM."""
        datos = [{"texto": "siéntate", "esperado": ["sentarse"]},
                 {"texto": "gira un poco a la izquierda", "esperado": ["girar_izquierda"]}]
        r = evaluar(datos, PlanificadorLLM(REC, ClienteLLM("http://127.0.0.1:1", "m", timeout=1)))
        self.assertEqual(r["ok"], 0)
        self.assertEqual(r["caidas_a_reglas"], 2)


if __name__ == "__main__":
    unittest.main()
