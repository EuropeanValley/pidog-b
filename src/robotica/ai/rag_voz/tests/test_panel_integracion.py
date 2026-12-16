"""El panel enganchado al asistente (subprocess = camino real), al registro y al ejecutor."""
import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from robot_voz import panel as pm
from robot_voz.ejecutor import AdaptadorSim, Ejecutor
from robot_voz.estado import Estado
from robot_voz.panel import Panel, enlace_registro, veredicto_a_panel
from robot_voz.planner import Accion, Plan
from robot_voz.rag import cargar_catalogo
from robot_voz.registro import Registro, estado_final
from robot_voz.vision import Veredicto
from tests.test_panel import Servidor, esperar, puerto_cerrado

CAT = cargar_catalogo()


class PanelFalso:
    def __init__(self):
        self.local, self.externo = [], []

    def local_ai(self, voz, estado, comando=""):
        self.local.append((voz, estado, comando))

    def external_ai(self, resultado, estado, **extra):
        self.externo.append((resultado, estado, extra))


class VisionFalsa:
    def __init__(self, v):
        self.v, self.llamadas = v, 0

    def mirar(self, **kw):
        self.llamadas += 1
        return self.v


class TestTraduccionDelRegistro(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.p = PanelFalso()
        self.reg = Registro(str(Path(self.d.name) / "log.jsonl"), observador=enlace_registro(self.p))

    def test_orden_normal_pensando_ejecutando_completado(self):
        plan = Plan("avanza", acciones=[Accion("avanzar", {})])
        self.reg.estado("procesando", "avanza")
        self.reg.estado("ejecutando", "avanza", ["avanzar"])
        self.reg.orden("avanza", plan, {"ejecutadas": ["avanzar"], "rechazo": None})
        self.reg.estado("escuchando")
        self.assertEqual(self.p.local, [("avanza", "pensando", ""), ("avanza", "ejecutando", "avanzar"),
                                        ("avanza", "completado", "avanzar")])        # «escuchando» no se envía

    def test_rechazo_de_seguridad_se_envia_como_denegado_con_el_motivo(self):
        plan = Plan("avanza", acciones=[Accion("avanzar", {})])
        self.reg.orden("avanza", plan, {"ejecutadas": [], "rechazo": "avanzar: movimiento no permitido por seguridad"})
        voz, estado, cmd = self.p.local[0]
        self.assertEqual(estado, "denegado")
        self.assertIn("avanzar - denegado: avanzar: movimiento no permitido", cmd)

    def test_error_del_ejecutor_se_envia_como_error(self):
        plan = Plan("avanza", acciones=[Accion("avanzar", {})])
        self.reg.orden("avanza", plan, {"ejecutadas": [], "rechazo": "error: OSError: servo desconectado"})
        self.assertEqual(self.p.local[0][1], "error")
        self.assertIn("servo desconectado", self.p.local[0][2])

    def test_parada_e_interrumpido_e_sin_orden(self):
        self.reg.orden("para", Plan("para", modo="parada"), {"ejecutadas": ["parar"], "rechazo": None})
        self.reg.orden("baila", Plan("baila", acciones=[]), {"ejecutadas": [], "rechazo": "sin comando claro"})
        self.reg.orden("patrulla", Plan("patrulla", acciones=[Accion("patrullar", {})]),
                       {"ejecutadas": [], "rechazo": "interrumpido por parada"})
        self.assertEqual([s for _, s, _ in self.p.local], ["parada", "sin_orden", "interrumpido"])

    def test_si_el_observador_falla_el_registro_se_escribe_igual(self):
        def roto(fila):
            raise RuntimeError("panel roto")
        reg = Registro(str(Path(self.d.name) / "b.jsonl"), observador=roto)
        reg.estado("procesando", "hola")
        reg.estado("escuchando")
        self.assertEqual(len(Path(self.d.name, "b.jsonl").read_text().splitlines()), 2)

    def test_estado_final_error(self):
        self.assertEqual(estado_final("reglas", ["avanzar"], {"ejecutadas": [], "rechazo": "error: OSError: x"}), "error")


class TestVeredictoAPanel(unittest.TestCase):
    def test_tabla_acordada(self):
        casos = [(Veredicto("suelo_libre", 1.0), ("libre", "completado")),
                 (Veredicto("obstaculo", 1.0), ("obstaculo", "completado")),
                 (Veredicto("borde", 1.0), ("vacio", "completado")),
                 (Veredicto("no_seguro", 1.0, "respuesta no válida"), ("no_seguro", "completado")),
                 (Veredicto("no_seguro", 6.0, "demasiado lenta"), ("no_seguro", "completado")),
                 (Veredicto("no_seguro", 0.1, "cámara: imagen vacía"), ("error: cámara: imagen vacía", "error")),
                 (Veredicto("no_seguro", 0.1, "modelo: RuntimeError: caído"), ("error: modelo: RuntimeError: caído", "error"))]
        for v, esperado in casos:
            self.assertEqual(veredicto_a_panel(v), esperado, v)


class TestEjecutorYPanel(unittest.TestCase):
    def ejecutor(self, v, panel, obstaculo=None):
        est = Estado(obstacle_cm=obstaculo, postura="de_pie")
        return Ejecutor(CAT, AdaptadorSim(obstaculo_cm=obstaculo), lambda: est, vision=VisionFalsa(v), panel=panel), est

    def avanzar(self, ej):
        return ej.ejecutar(Plan("a", acciones=[Accion("avanzar", {})]))

    def test_sin_eco_consulta_la_camara_e_informa_pensando_y_resultado(self):
        p = PanelFalso()
        ej, _ = self.ejecutor(Veredicto("suelo_libre", 1.25), p)
        res = self.avanzar(ej)
        self.assertIn("avanzar", res["ejecutadas"])
        self.assertEqual([(r, s) for r, s, _ in p.externo[:2]], [("", "pensando"), ("libre", "completado")])
        self.assertEqual(p.externo[1][2]["latencia_s"], 1.25)
        self.assertEqual(p.externo[1][2]["medida"], "no echo (no valid reading)")

    def test_con_eco_no_se_consulta_la_camara_ni_se_informa(self):
        p = PanelFalso()
        ej, _ = self.ejecutor(Veredicto("suelo_libre", 1.0), p, obstaculo=100.0)
        self.avanzar(ej)
        self.assertEqual((ej.vision.llamadas, p.externo), (0, []))

    def test_borde_se_informa_como_vacio_y_se_deniega(self):
        p = PanelFalso()
        ej, _ = self.ejecutor(Veredicto("borde", 1.0), p)
        res = self.avanzar(ej)
        self.assertEqual(res["ejecutadas"], [])
        self.assertEqual(p.externo[1][:2], ("vacio", "completado"))

    def test_la_decision_es_la_misma_con_panel_roto_caido_o_ausente(self):
        class Roto:
            def external_ai(self, *a, **k):
                raise RuntimeError("boom")
        for clase in ("suelo_libre", "borde", "obstaculo", "no_seguro"):
            resultados = []
            for panel in (None, PanelFalso(), Roto(), Panel(puerto_cerrado(), timeout_s=0.2)):
                ej, _ = self.ejecutor(Veredicto(clase, 1.0), panel)
                resultados.append(self.avanzar(ej))
                if isinstance(panel, Panel):
                    panel.cerrar(0.3)
            self.assertTrue(all(r == resultados[0] for r in resultados), (clase, resultados))
        # y el único caso que permite es suelo_libre
        ej, _ = self.ejecutor(Veredicto("suelo_libre", 1.0), None)
        self.assertTrue(self.avanzar(ej)["ejecutadas"])

    def test_lo_que_conteste_el_panel_nunca_mueve_el_robot(self):
        """Un panel que responde «avanza» (y con 200) no provoca ninguna acción: la respuesta ni se interpreta."""
        s = Servidor(cuerpo=json.dumps({"command": "avanzar", "status": "ejecutando", "result": "libre"}).encode())
        self.addCleanup(s.cerrar)
        p = Panel(s.url)
        self.addCleanup(p.cerrar, 0.3)
        ej, _ = self.ejecutor(Veredicto("borde", 1.0), p)          # la cámara dice borde: debe denegar
        self.avanzar(ej)
        self.assertTrue(esperar(lambda: s.recibido))
        self.assertTrue(esperar(lambda: p.enviados >= 1))
        self.assertEqual([l for l in ej.adp.llamadas if l[0] == "hacer"], [])
        # contraprueba: con suelo_libre el mismo montaje SÍ mueve el robot, así que la lista vacía de arriba significa algo
        ej2, _ = self.ejecutor(Veredicto("suelo_libre", 1.0), p)
        self.avanzar(ej2)
        self.assertTrue([l for l in ej2.adp.llamadas if l[0] == "hacer"])

    def test_panel_lento_no_retrasa_la_decision(self):
        s = Servidor(retraso_s=2.0)
        self.addCleanup(s.cerrar)
        p = Panel(s.url, timeout_s=0.3)
        self.addCleanup(p.cerrar, 0.3)
        ej, _ = self.ejecutor(Veredicto("suelo_libre", 0.1), p)
        t = time.monotonic()
        self.avanzar(ej)
        self.assertLess(time.monotonic() - t, 0.5)

    def test_excepcion_del_ejecutor_deja_resultado_de_error_y_para(self):
        class Roto(AdaptadorSim):
            def hacer(self, *a, **k):
                raise OSError("servo desconectado")
        est = Estado(obstacle_cm=100.0, postura="de_pie")
        adp = Roto()
        ej = Ejecutor(CAT, adp, lambda: est)
        ej.ejecutar_async(Plan("a", acciones=[Accion("avanzar", {})])).join()
        self.assertIsNotNone(ej.resultado)
        self.assertTrue(ej.resultado["rechazo"].startswith("error: OSError"))
        self.assertEqual(estado_final("reglas", ["avanzar"], ej.resultado), "error")


class TestAsistenteConPanel(unittest.TestCase):
    """Camino real: python asistente.py --sim --texto --panel URL, con un servidor HTTP de verdad."""

    def correr(self, entrada, url, **kw):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        log, plog = str(Path(d.name) / "log.jsonl"), str(Path(d.name) / "panel.jsonl")
        extra = ["--panel", url, "--panel-log", plog, "--panel-timeout-s", str(kw.get("timeout", 2.0))] if url else []
        out = subprocess.run([sys.executable, "asistente.py", "--sim", "--texto", "--log", log, *extra],
                             input=entrada, capture_output=True, text=True, timeout=60)
        return out, plog

    def test_una_orden_llega_al_panel_con_pensando_ejecutando_completado(self):
        s = Servidor()
        self.addCleanup(s.cerrar)
        out, plog = self.correr("siéntate\n", s.url)
        self.assertEqual(out.returncode, 0, out.stderr)
        local = [c for ruta, _, c in s.recibido if ruta == "/api/local_ai"]
        self.assertEqual([(c["status"], c["voice command"]) for c in local],
                         [("pensando", "siéntate"), ("ejecutando", "siéntate"), ("completado", "siéntate")])
        self.assertEqual(local[1]["command"], "sentarse")
        filas = [json.loads(l) for l in Path(plog).read_text().splitlines()]
        self.assertEqual(len(filas), 3)
        self.assertTrue(all(f["http"] == 200 and f["duracion_s"] >= 0 for f in filas))

    def test_con_el_panel_caido_el_asistente_funciona_igual_y_no_se_cuelga(self):
        t = time.monotonic()
        out, plog = self.correr("siéntate\n", puerto_cerrado(), timeout=0.3)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("resultado: {'ejecutadas': ['sentarse']", out.stdout)
        self.assertLess(time.monotonic() - t, 30)
        filas = [json.loads(l) for l in Path(plog).read_text().splitlines()]
        self.assertTrue(filas and all(f["error"] for f in filas))

    def test_sin_panel_no_se_crea_log_de_panel(self):
        out, plog = self.correr("siéntate\n", None)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertFalse(Path(plog).exists())


if __name__ == "__main__":
    unittest.main()
