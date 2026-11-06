"""Aclaración: una orden ambigua entre dos comandos («gira») se PREGUNTA en vez de rechazarse.

Capas: planificador (reglas) → resolución de la respuesta → máquina de la pregunta → asistente real (subprocess,
robot simulado, con un panel HTTP de verdad). Las pruebas del camino real son las que cuentan; las demás las apoyan.
"""
import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from robot_voz.aclaracion import Aclaracion
from robot_voz.panel import ESTADOS_LOCAL_AI
from robot_voz.planner import (Accion, ClienteLLM, Plan, PlanificadorHibrido, PlanificadorLLM, PlanificadorReglas,
                               resolver_aclaracion)
from robot_voz.rag import Recuperador, cargar_catalogo
from robot_voz.registro import Registro, ultimo_estado
from tests.test_llm import Falso
from tests.test_panel import Servidor

CAT = cargar_catalogo()
REC = Recuperador(CAT)
REGLAS = PlanificadorReglas(REC)
RAIZ = Path(__file__).resolve().parent.parent


def fichas(*ids):
    return [CAT[i] for i in ids]


class TestPlanificadorMarcaLaAmbiguedad(unittest.TestCase):
    def test_gira_ofrece_las_dos_candidatas_y_el_segmento(self):
        p = REGLAS.planificar("gira")
        self.assertEqual((p.acciones, p.causa), ([], "ambigua"))
        self.assertEqual((set(p.aclarar), p.aclarar_segmento), ({"girar_izquierda", "girar_derecha"}, 0))

    def test_el_segmento_es_el_ambiguo_no_el_primero(self):
        p = REGLAS.planificar("mueve la cola y gira")
        self.assertEqual((set(p.aclarar), p.aclarar_segmento), ({"girar_izquierda", "girar_derecha"}, 1))

    def test_ambiguedad_de_parte_del_cuerpo_no_se_pregunta(self):
        """«gira la cabeza a la izquierda» menciona una parte del cuerpo ajena: no es elegir entre dos, es otra cosa."""
        p = REGLAS.planificar("gira la cabeza a la izquierda")
        self.assertEqual(p.causa, "ambigua")
        self.assertEqual((p.acciones, p.aclarar), ([], []))

    def test_no_entendido_y_parametro_no_se_preguntan(self):
        for frase, causa in (("da la vuelta", "no_entendido"), ("anda cincuenta pasos", "parametro")):
            p = REGLAS.planificar(frase)
            self.assertEqual((p.causa, p.aclarar), (causa, []), frase)

    def test_una_orden_clara_no_lleva_aclaracion(self):
        p = REGLAS.planificar("gira a la derecha")
        self.assertEqual(([a.comando for a in p.acciones], p.aclarar), (["girar_derecha"], []))


class TestPlanForzado(unittest.TestCase):
    def test_la_eleccion_se_aplica_solo_a_su_segmento(self):
        p = REGLAS.planificar("gira y anda", forzar={0: "girar_izquierda"})
        self.assertEqual([a.comando for a in p.acciones], ["girar_izquierda", "avanzar"])
        p = REGLAS.planificar("mueve la cola y gira", forzar={1: "girar_derecha"})
        self.assertEqual([a.comando for a in p.acciones], ["mover_cola", "girar_derecha"])

    def test_conserva_los_parametros_de_la_frase_original(self):
        p = REGLAS.planificar("ve dos pasos", forzar={0: "retroceder"})
        self.assertEqual(p.acciones, [Accion("retroceder", {"pasos": 2})])

    def test_la_eleccion_no_se_copia_a_otro_segmento_igual(self):
        """«gira y gira»: se pregunta por el primero; el segundo sigue ambiguo y NO hereda la elección."""
        p = REGLAS.planificar("gira y gira", forzar={0: "girar_izquierda"})
        self.assertEqual((p.acciones, p.causa, p.aclarar_segmento), ([], "ambigua", 1))

    def test_la_parte_del_cuerpo_se_sigue_comprobando_con_la_eleccion_forzada(self):
        """Elegir «girar_izquierda» para «gira la cabeza» no vale: la cabeza no es un giro del cuerpo."""
        p = REGLAS.planificar("gira la cabeza", forzar={0: "girar_izquierda"})
        self.assertEqual(p.acciones, [])
        self.assertIn("cabeza", p.motivo)

    def test_sin_forzar_no_cambia_nada(self):
        for frase in ("siéntate", "avanza tres pasos", "gira", "ve dos pasos", "da la vuelta"):
            a, b = REGLAS.planificar(frase), REGLAS.planificar(frase, forzar={})
            self.assertEqual((a.acciones, a.causa, a.motivo, a.aclarar), (b.acciones, b.causa, b.motivo, b.aclarar), frase)


class TestResolverRespuesta(unittest.TestCase):
    IZQ_DER = fichas("girar_izquierda", "girar_derecha")
    AV_RE = fichas("avanzar", "retroceder")

    def test_respuestas_que_eligen_una(self):
        for r, esperado in (("izquierda", "girar_izquierda"), ("a la izquierda", "girar_izquierda"),
                            ("gira a la izquierda", "girar_izquierda"), ("derecha", "girar_derecha"),
                            ("la derecha por favor", "girar_derecha"), ("girar derecha", "girar_derecha")):
            self.assertEqual(resolver_aclaracion(r, self.IZQ_DER), esperado, r)
        self.assertEqual(resolver_aclaracion("avanzar", self.AV_RE), "avanzar")
        self.assertEqual(resolver_aclaracion("atrás", self.AV_RE), "retroceder")

    def test_respuestas_que_no_eligen_una_sola(self):
        for r in ("", "gira", "las dos", "izquierda y derecha", "ni izquierda ni derecha", "siéntate", "el rojo"):
            self.assertIsNone(resolver_aclaracion(r, self.IZQ_DER), repr(r))

    def test_una_negacion_nunca_es_una_eleccion(self):
        for r in ("no a la izquierda", "no izquierda", "nunca a la derecha", "sin girar a la izquierda", "tampoco la derecha"):
            self.assertIsNone(resolver_aclaracion(r, self.IZQ_DER), r)


class TestMaquinaDeLaPregunta(unittest.TestCase):
    def setUp(self):
        self.t = [100.0]
        self.a = Aclaracion(CAT, vigencia_s=15.0, reloj=lambda: self.t[0])

    def pregunta(self, frase="gira"):
        return self.a.preguntar(REGLAS.planificar(frase))

    def test_pregunta_con_las_dos_opciones(self):
        q = self.pregunta()
        self.assertIn("girar izquierda", q)
        self.assertIn("girar derecha", q)
        self.assertTrue(self.a.hay_pendiente())

    def test_no_pregunta_si_no_procede(self):
        for frase in ("siéntate", "da la vuelta", "anda cincuenta pasos", "gira la cabeza a la izquierda"):
            self.assertIsNone(self.pregunta(frase), frase)
            self.assertFalse(self.a.hay_pendiente(), frase)

    def test_vigencia_cero_desactiva_las_preguntas(self):
        a = Aclaracion(CAT, vigencia_s=0)
        self.assertIsNone(a.preguntar(REGLAS.planificar("gira")))
        self.assertFalse(a.hay_pendiente())

    def test_respuesta_correcta_da_un_plan_listo_para_validar(self):
        self.pregunta("ve dos pasos")
        veredicto, plan, original = self.a.responder("atrás", REGLAS)
        self.assertEqual((veredicto, original), ("resuelta", "ve dos pasos"))
        self.assertEqual(plan.acciones, [Accion("retroceder", {"pasos": 2})])

    def test_la_pregunta_se_consume_siempre(self):
        for respuesta in ("izquierda", "siéntate"):
            self.pregunta()
            self.a.responder(respuesta, REGLAS)
            self.assertFalse(self.a.hay_pendiente(), respuesta)

    def test_respuesta_que_no_elige_cancela(self):
        self.pregunta()
        veredicto, plan, _ = self.a.responder("no a la izquierda", REGLAS)
        self.assertEqual((veredicto, plan), ("cancelada", None))

    def test_caduca(self):
        self.pregunta()
        self.t[0] += 15.5
        veredicto, plan, _ = self.a.responder("izquierda", REGLAS)
        self.assertEqual((veredicto, plan), ("caducada", None))

    def test_no_caduca_antes_de_tiempo(self):
        self.pregunta()
        self.t[0] += 14.0
        self.assertEqual(self.a.responder("izquierda", REGLAS)[0], "resuelta")

    def test_una_sola_pregunta_por_orden(self):
        """«gira y gira»: tras elegir el primero, el segundo sigue ambiguo y se rechaza, sin segunda pregunta."""
        self.pregunta("gira y gira")
        veredicto, plan, _ = self.a.responder("izquierda", REGLAS)
        self.assertEqual((veredicto, plan.acciones, plan.aclarar), ("resuelta", [], []))
        self.assertIsNone(self.a.preguntar(plan))
        self.assertFalse(self.a.hay_pendiente())

    def test_cancelar_borra_la_pregunta(self):
        self.pregunta()
        self.a.cancelar()
        self.assertFalse(self.a.hay_pendiente())


class TestElLlmSoloSiLasReglasNoEncuentranNada(unittest.TestCase):
    def montar(self, respuesta):
        srv = Falso(respuesta)
        self.addCleanup(srv.cerrar)
        llm = PlanificadorLLM(REC, ClienteLLM(srv.url, "m", timeout=2), respaldo=REGLAS)
        return srv, PlanificadorHibrido(REGLAS, llm)

    def test_ambigua_pregunta_y_el_llm_no_se_entera(self):
        srv, h = self.montar(json.dumps({"acciones": [{"comando": "girar_izquierda"}]}))
        p = h.planificar("gira")
        self.assertEqual((srv.peticiones, p.acciones), ([], []))
        self.assertTrue(Aclaracion(CAT).preguntar(p))

    def test_no_entendido_va_al_llm_y_si_el_llm_no_sabe_se_rechaza_sin_preguntar(self):
        srv, h = self.montar(json.dumps({"acciones": []}))
        p = h.planificar("da la vuelta")
        self.assertEqual(len(srv.peticiones), 1, "las reglas no encuentran nada: aquí SÍ se consulta al LLM")
        self.assertEqual((p.acciones, p.aclarar), ([], []))
        self.assertIsNone(Aclaracion(CAT).preguntar(p))

    def test_no_entendido_con_propuesta_del_llm_se_planifica_como_siempre(self):
        srv, h = self.montar(json.dumps({"acciones": [{"comando": "sentarse"}]}))
        p = h.planificar("oye perro, ¿puedes sentarte un momento?")
        self.assertEqual(([a.comando for a in p.acciones], p.modo), (["sentarse"], "llm"))


class TestRegistroLocal(unittest.TestCase):
    def test_las_filas_de_aclaracion_no_van_al_panel_ni_confunden_ultimo_estado(self):
        with tempfile.TemporaryDirectory() as d:
            vistas = []
            reg = Registro(str(Path(d) / "l.jsonl"), observador=vistas.append)
            reg.orden("gira", Plan("gira"), {"ejecutadas": [], "rechazo": "orden ambigua"})
            n = len(vistas)
            reg.aclaracion("pregunta", orden="gira", pregunta="¿izquierda o derecha?")
            reg.aclaracion("cancelada", orden="gira", respuesta="no sé")
            self.assertEqual(len(vistas), n, "la aclaración solo se anota en el archivo local")
            u = ultimo_estado(str(Path(d) / "l.jsonl"))
            self.assertEqual((u["texto"], u["resultado"], u["estado"]), ("gira", "sin_orden", "escuchando"))


class TestAsistenteReal(unittest.TestCase):
    """python asistente.py --sim --texto (robot simulado) con un panel HTTP de verdad: el camino de producción."""

    def correr(self, lineas, extra=(), panel=True):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        log = Path(d.name) / "log.jsonl"
        self.srv = Servidor() if panel else None
        if self.srv:
            self.addCleanup(self.srv.cerrar)
        cmd = [sys.executable, "asistente.py", "--sim", "--texto", "--log", str(log), *extra]
        if self.srv:
            cmd += ["--panel", self.srv.url, "--panel-log", str(Path(d.name) / "panel.jsonl")]
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=RAIZ)
        for linea, espera in lineas:
            p.stdin.write(linea + "\n")
            p.stdin.flush()
            time.sleep(espera)
        out, err = p.communicate(timeout=60)           # cierra stdin él mismo (cerrarlo antes falla en 3.11/3.12)
        self.assertEqual(p.returncode, 0, err)
        filas = [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()]
        self.out = out
        self.ordenes = [f for f in filas if f.get("evento") == "orden"]
        self.aclaraciones = [f for f in filas if f.get("evento") == "aclaracion"]
        return out

    def estados_panel(self):
        return [(c["voice command"], c["status"], c["command"]) for r, _, c in self.srv.recibido if r == "/api/local_ai"]

    def test_gira_pregunta_y_la_respuesta_ejecuta_ese_giro(self):
        out = self.correr([("gira", 0.4), ("izquierda", 2.0)])
        self.assertIn("¿girar izquierda o girar derecha?", out)
        self.assertEqual([a["estado"] for a in self.aclaraciones], ["pregunta", "resuelta"])
        ejecutada = self.ordenes[-1]
        self.assertEqual(ejecutada["comandos"], ["girar_izquierda"])
        self.assertIn("girar_izquierda", ejecutada["resultado"]["ejecutadas"])
        self.assertEqual(ejecutada["texto"], "gira (respuesta: izquierda)")

    def test_la_otra_opcion_ejecuta_la_otra(self):
        self.correr([("gira", 0.4), ("derecha", 2.0)], panel=False)
        self.assertEqual(self.ordenes[-1]["comandos"], ["girar_derecha"])

    def test_mientras_se_pregunta_no_se_ejecuta_nada(self):
        self.correr([("gira", 0.6)], panel=False)
        self.assertEqual([o["resultado"]["ejecutadas"] for o in self.ordenes], [[]])
        self.assertEqual([a["estado"] for a in self.aclaraciones], ["pregunta"])

    def test_el_panel_no_recibe_nada_nuevo(self):
        """Se acordó no mostrar las preguntas: el panel ve «gira» como sin_orden (igual que antes) y, si hay respuesta,
        la orden resuelta como cualquier otra. Ningún estado fuera de los documentados."""
        self.correr([("gira", 0.4), ("izquierda", 2.0)])
        recibidos = self.estados_panel()
        self.assertEqual([(v, s) for v, s, _ in recibidos[:2]], [("gira", "pensando"), ("gira", "sin_orden")])
        self.assertEqual([s for _, s, _ in recibidos[2:]], ["pensando", "ejecutando", "completado"])
        self.assertTrue(all(v == "gira (respuesta: izquierda)" for v, _, _ in recibidos[2:]))
        self.assertTrue({s for _, s, _ in recibidos} <= set(ESTADOS_LOCAL_AI), recibidos)
        self.assertFalse([1 for r, _, _ in self.srv.recibido if r != "/api/local_ai"])

    def test_respuesta_que_no_elige_cancela_y_no_ejecuta(self):
        for respuesta in ("siéntate", "no a la izquierda", "gira", "no sé"):
            with self.subTest(respuesta):
                self.correr([("gira", 0.4), (respuesta, 0.8)], panel=False)
                self.assertEqual([a["estado"] for a in self.aclaraciones], ["pregunta", "cancelada"])
                self.assertEqual([o["resultado"]["ejecutadas"] for o in self.ordenes], [[]], "no se ejecutó nada")
                self.assertIn("cancelada", self.out)
                self.assertEqual(self.out.count("¿girar izquierda o girar derecha?"), 1, "no se vuelve a preguntar")

    def test_cancelada_no_manda_nada_al_panel(self):
        self.correr([("gira", 0.4), ("siéntate", 0.8)])
        self.assertEqual([(s) for _, s, _ in self.estados_panel()], ["pensando", "sin_orden"])

    def test_la_respuesta_se_atiende_una_sola_vez(self):
        """Tras resolver la pregunta, la frase siguiente es una orden normal y no otra respuesta."""
        self.correr([("gira", 0.4), ("izquierda", 2.0), ("siéntate", 2.0)], panel=False)
        self.assertEqual([o["comandos"] for o in self.ordenes[1:]], [["girar_izquierda"], ["sentarse"]])
        self.assertEqual([o["texto"] for o in self.ordenes[1:]], ["gira (respuesta: izquierda)", "siéntate"])

    def test_la_parada_cancela_la_pregunta(self):
        self.correr([("gira", 0.4), ("para", 0.5), ("izquierda", 2.0)], panel=False)
        self.assertEqual([o["texto"] for o in self.ordenes], ["gira", "para", "izquierda"])
        self.assertEqual([a["estado"] for a in self.aclaraciones], ["pregunta"], "la respuesta tardía ya no resuelve nada")

    def test_una_sola_pregunta_en_gira_y_gira(self):
        out = self.correr([("gira y gira", 0.4), ("izquierda", 1.0)], panel=False)
        self.assertEqual(out.count("¿girar izquierda o girar derecha?"), 1)
        self.assertEqual(self.ordenes[-1]["resultado"]["ejecutadas"], [])
        self.assertIn("orden ambigua", self.ordenes[-1]["resultado"]["rechazo"])

    def test_caducada_la_respuesta_es_una_orden_nueva(self):
        self.correr([("gira", 0.9), ("derecha", 2.0)], extra=("--aclaracion-s", "0.5"), panel=False)
        self.assertEqual([a["estado"] for a in self.aclaraciones], ["pregunta", "caducada"])
        self.assertEqual(self.ordenes[-1]["texto"], "derecha", "sin «(respuesta: …)»: es una orden nueva")

    def test_con_aclaracion_cero_se_rechaza_como_antes(self):
        out = self.correr([("gira", 0.6)], extra=("--aclaracion-s", "0"), panel=False)
        self.assertNotIn("¿", out)
        self.assertEqual(self.aclaraciones, [])
        self.assertIn("orden ambigua", self.ordenes[0]["resultado"]["rechazo"])

    def test_ambiguedad_de_cuerpo_se_rechaza_sin_preguntar(self):
        out = self.correr([("gira la cabeza a la izquierda", 0.6)], panel=False)
        self.assertNotIn("¿", out)
        self.assertEqual(self.aclaraciones, [])
        self.assertEqual(self.ordenes[0]["resultado"]["ejecutadas"], [])

    def test_la_respuesta_pasa_por_la_seguridad_igual_que_cualquier_orden(self):
        """Con el obstáculo por debajo del mínimo, elegir «avanzar» NO mueve al robot: decide el validador."""
        self.correr([("ve dos pasos", 0.4), ("avanzar", 2.0)], extra=("--obstaculo-min", "200"), panel=False)
        res = self.ordenes[-1]
        self.assertEqual(res["comandos"], ["avanzar"])
        self.assertNotIn("avanzar", res["resultado"]["ejecutadas"])      # el «levantarse» previo sí puede hacerse; andar, no
        self.assertIn("seguridad", str(res["resultado"]["rechazo"]))
        self.assertEqual(res["estado"], "rechazado")

    def test_contraprueba_con_via_libre_la_misma_respuesta_si_anda(self):
        self.correr([("ve dos pasos", 0.4), ("avanzar", 2.5)], panel=False)
        res = self.ordenes[-1]
        self.assertIn("avanzar", res["resultado"]["ejecutadas"])
        self.assertIsNone(res["resultado"]["rechazo"])


if __name__ == "__main__":
    unittest.main()
