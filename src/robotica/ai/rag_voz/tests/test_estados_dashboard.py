"""ESTADOS_DASHBOARD.md y el código no pueden desincronizarse; y lo que de verdad se envía está dentro de lo documentado."""
import re
import tempfile
import unittest
from pathlib import Path

import tests.test_patrulla as tp
from robot_voz import panel as pm
from robot_voz.panel import enlace_registro, veredicto_a_panel
from robot_voz.planner import Accion, Plan
from robot_voz.registro import ESTADOS, Registro
from robot_voz.vision import Veredicto

DOC = (Path(__file__).resolve().parent.parent / "ESTADOS_DASHBOARD.md").read_text(encoding="utf-8")


def seccion(titulo):
    m = re.search(r"^## `POST " + re.escape(titulo) + r"`.*?(?=^## |\Z)", DOC, re.S | re.M)
    assert m, titulo
    return m.group(0)


def valores_en_tabla(texto):
    """Primera columna de una tabla: `valor`."""
    return set(re.findall(r"^\| `([a-z_]+)` \|", texto, re.M)) - {"status"}      # «status» es el encabezado


class FalsoPanel:
    def __init__(self):
        self.local, self.externo = [], []

    def local_ai(self, voz, estado, comando=""):
        self.local.append(estado)

    def external_ai(self, resultado, estado, **extra):
        self.externo.append((resultado, estado))


class TestDocumentoYCodigo(unittest.TestCase):
    def test_local_ai_documentado_es_lo_que_el_codigo_puede_enviar(self):
        self.assertEqual(valores_en_tabla(seccion("/api/local_ai")), set(pm.ESTADOS_LOCAL_AI))

    def test_external_ai_documentado(self):
        sec = seccion("/api/external_ai")
        self.assertEqual({v for v in valores_en_tabla(sec)}, set(pm.ESTADOS_EXTERNAL_AI))
        for r in pm.RESULTADOS_EXTERNAL_AI:
            self.assertIn(f"`{r}`", sec)

    def test_mission_status_documentado_es_el_de_la_patrulla(self):
        en_codigo = {v for k, v in vars(tp.pt).items() if k.startswith("ESTADO_") and isinstance(v, str)}
        sec = seccion("/api/mission_status")
        for v in en_codigo:
            self.assertIn(f"`{v}`", sec)
        self.assertEqual(len(en_codigo), 8)

    def test_escuchando_no_se_envia(self):
        self.assertNotIn("escuchando", pm.ESTADOS_LOCAL_AI)


class TestLoQueSeEnviaDeVerdad(unittest.TestCase):
    def test_todos_los_estados_del_registro_salen_documentados(self):
        with tempfile.TemporaryDirectory() as d:
            p = FalsoPanel()
            reg = Registro(str(Path(d) / "l.jsonl"), observador=enlace_registro(p))
            for e in ESTADOS:
                if e in ("procesando", "ejecutando", "escuchando"):
                    reg.estado(e, "frase", ["avanzar"])
            plan = Plan("frase", acciones=[Accion("avanzar", {})])
            for res in ({"ejecutadas": ["avanzar"], "rechazo": None},
                        {"ejecutadas": [], "rechazo": "avanzar: seguridad"},
                        {"ejecutadas": [], "rechazo": "error: OSError: x"},
                        {"ejecutadas": [], "rechazo": "interrumpido por parada"}):
                reg.orden("frase", plan, res)
            reg.orden("para", Plan("para", modo="parada"), {"ejecutadas": ["parar"], "rechazo": None})
            reg.orden("hmm", Plan("hmm"), {"ejecutadas": [], "rechazo": "no entendido"})
            self.assertEqual(set(p.local), set(pm.ESTADOS_LOCAL_AI))      # salen TODOS y ninguno de más

    def test_external_ai_solo_emite_lo_documentado(self):
        vistos = set()
        for clase in ("suelo_libre", "obstaculo", "borde", "no_seguro", "rara"):
            for motivo in ("", "demasiado lenta", "respuesta no válida", "cámara: imagen vacía", "modelo: X: y"):
                resultado, estado = veredicto_a_panel(Veredicto(clase, 1.0, motivo))
                self.assertIn(estado, pm.ESTADOS_EXTERNAL_AI)
                if estado == "completado":
                    self.assertIn(resultado, pm.RESULTADOS_EXTERNAL_AI)
                else:
                    self.assertTrue(resultado.startswith("error: "))
                vistos.add(resultado)
        self.assertTrue(set(pm.RESULTADOS_EXTERNAL_AI) <= vistos)


if __name__ == "__main__":
    unittest.main()
