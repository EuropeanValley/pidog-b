"""Cámara como segunda comprobación cuando el ultrasonido no da eco.

Solo hay servidores y cámaras FALSOS: nada de esto prueba que un modelo real distinga un borde de mesa.
Cada garantía tiene su contraprueba (la mitad negativa).
"""
import json
import unittest
from unittest import mock

from robot_voz import seguridad
from robot_voz.ejecutor import AdaptadorSim, Ejecutor
from robot_voz.estado import Estado
from robot_voz.planner import Accion, Plan
from robot_voz.rag import cargar_catalogo
from robot_voz.validador import movimiento_permitido, validar
from robot_voz.vision import ClienteVision, Vision, Veredicto
from tests.test_llm import Falso

CAT = cargar_catalogo()
JPEG = b"\xff\xd8falso\xff\xd9"


class CamaraFalsa:
    def __init__(self, jpeg=JPEG, error=None):
        self.jpeg, self.error = jpeg, error

    def capturar_jpeg(self):
        if self.error:
            raise self.error
        return self.jpeg


def mirar(respuesta, retardo=0.0, limite=2.0, camara=None, http=200):
    f = Falso(respuesta, retardo, http)
    try:
        v = Vision(camara or CamaraFalsa(), ClienteVision(f.url, "modelo-falso", limite), limite).mirar()
        return v, f
    finally:
        f.cerrar()


class TestVeredicto(unittest.TestCase):
    def test_cada_clase_del_modelo(self):
        for escena, clase, permite in (("clear", "suelo_libre", True), ("obstacle", "obstaculo", False),
                                       ("drop_edge", "borde", False), ("unsure", "no_seguro", False)):
            v, _ = mirar(json.dumps({"scene": escena}))
            self.assertEqual((v.clase, v.permite), (clase, permite), escena)

    def test_la_peticion_lleva_la_imagen_el_esquema_y_temperatura_cero(self):
        _, f = mirar('{"scene":"clear"}')
        ruta, cuerpo = f.peticiones[0]
        self.assertEqual(ruta, "/api/chat")
        self.assertEqual(len(cuerpo["messages"][0]["images"]), 1)
        self.assertEqual(cuerpo["format"]["properties"]["scene"]["enum"],
                         ["clear", "obstacle", "drop_edge", "unsure"])
        self.assertEqual(cuerpo["options"]["temperature"], 0)

    def test_cualquier_fallo_es_no_seguro_y_no_permite(self):
        casos = {
            "no es JSON": mirar("esto no es json")[0],
            "clase inventada": mirar('{"scene":"todo despejado"}')[0],
            "falta la clave": mirar('{"otra":"clear"}')[0],
            "HTTP 500": mirar('{"scene":"clear"}', http=500)[0],
            "cámara rota": mirar('{"scene":"clear"}', camara=CamaraFalsa(error=OSError("sin cámara")))[0],
            "imagen vacía": mirar('{"scene":"clear"}', camara=CamaraFalsa(jpeg=b""))[0],
        }
        for nombre, v in casos.items():
            self.assertEqual(v.clase, "no_seguro", nombre)
            self.assertFalse(v.permite, nombre)

    def test_el_motivo_del_fallo_dice_que_paso(self):
        v, _ = mirar('{"error":"model \'moondream\' not found"}', http=404)
        self.assertIn("HTTP 404", v.motivo)
        self.assertIn("not found", v.motivo)
        v, _ = mirar('{"scene":"clear"}', camara=CamaraFalsa(error=OSError("sin cámara")))
        self.assertIn("sin cámara", v.motivo)

    def test_el_motivo_del_fallo_incluye_el_mensaje_del_servidor(self):
        v, _ = mirar('model "moondream" not found', http=404)
        self.assertIn("HTTP 404", v.motivo)
        self.assertIn("not found", v.motivo)

    def test_respuesta_demasiado_lenta_se_descarta_aunque_diga_libre(self):
        v, _ = mirar('{"scene":"clear"}', retardo=0.6, limite=0.2)
        self.assertEqual(v.clase, "no_seguro")

    def test_respuesta_tardia_se_descarta_aunque_el_cliente_NO_haya_dado_timeout(self):
        t = [0.0]

        class Lento:                       # contesta «libre», pero el reloj dice que pasaron 10 s
            def pedir(self, jpeg, timeout=None):
                t[0] += 10.0
                return '{"scene":"clear"}'
        v = Vision(CamaraFalsa(), Lento(), limite_s=2.0, reloj=lambda: t[0]).mirar()
        self.assertEqual((v.clase, v.motivo), ("no_seguro", "demasiado lenta"))

    def test_contraprueba_misma_respuesta_dentro_de_plazo_si_permite(self):
        t = [0.0]

        class Rapido:
            def pedir(self, jpeg, timeout=None):
                t[0] += 0.5
                return '{"scene":"clear"}'
        self.assertTrue(Vision(CamaraFalsa(), Rapido(), limite_s=2.0, reloj=lambda: t[0]).mirar().permite)

    def test_contraprueba_sin_retraso_la_misma_respuesta_si_permite(self):
        v, _ = mirar('{"scene":"clear"}', retardo=0.0, limite=0.2)
        self.assertTrue(v.permite)


class VisionFalsa:
    def __init__(self, clase="suelo_libre"):
        self.clase, self.llamadas = clase, 0

    def mirar(self, **kw):
        self.llamadas += 1
        return Veredicto(self.clase, 0.1)


def ejecutar(comando, obstaculo, vision, estado=None):
    adp = AdaptadorSim(obstaculo_cm=obstaculo)
    est = estado or Estado(postura="de_pie")
    ej = Ejecutor(CAT, adp, lambda: est, vision=vision)
    r = ej.ejecutar(Plan(texto="t", acciones=[Accion(comando)]))
    return r, adp, est


def movio(adp):
    return [l[1] for l in adp.llamadas if l[0] == "hacer"]


class TestIntegracion(unittest.TestCase):
    def test_sin_eco_y_suelo_libre_permite_andar(self):
        r, adp, _ = ejecutar("avanzar", None, VisionFalsa("suelo_libre"))
        self.assertIsNone(r["rechazo"])
        self.assertIn("forward", movio(adp))

    def test_sin_eco_y_borde_obstaculo_o_duda_NO_andan_y_lo_dicen(self):
        for clase in ("borde", "obstaculo", "no_seguro"):
            r, adp, _ = ejecutar("avanzar", None, VisionFalsa(clase))
            self.assertEqual(movio(adp), [], clase)
            self.assertIn("seguridad", r["rechazo"], clase)
            self.assertIn(f"cámara={clase}", r["rechazo"], clase)

    def test_sin_camara_el_comportamiento_es_el_de_siempre(self):
        r, adp, _ = ejecutar("avanzar", None, None)
        self.assertEqual(movio(adp), [])
        self.assertIn("seguridad", r["rechazo"])

    def test_la_camara_NUNCA_anula_una_lectura_valida_cercana(self):
        v = VisionFalsa("suelo_libre")
        r, adp, _ = ejecutar("avanzar", 10.0, v)
        self.assertEqual(movio(adp), [])
        self.assertEqual(v.llamadas, 0, "con lectura válida ni siquiera se consulta")

    def test_con_lectura_valida_lejana_no_se_consulta(self):
        v = VisionFalsa("borde")
        r, adp, _ = ejecutar("avanzar", 100.0, v)
        self.assertIn("forward", movio(adp))
        self.assertEqual(v.llamadas, 0)

    def test_orden_que_no_es_movimiento_no_gasta_tiempo_en_la_camara(self):
        v = VisionFalsa("suelo_libre")
        ejecutar("mover_cola", None, v)
        self.assertEqual(v.llamadas, 0)

    def test_parada_de_emergencia_y_enlace_siguen_mandando(self):
        for campo in ("emergency_stop", "network_connected"):
            est = Estado(postura="de_pie", **{campo: campo == "emergency_stop"})
            r, adp, _ = ejecutar("avanzar", None, VisionFalsa("suelo_libre"), est)
            self.assertEqual(movio(adp), [], campo)

    def test_una_camara_que_lanza_excepcion_deniega(self):
        class Rota:
            def mirar(self, **kw):
                raise RuntimeError("boom")
        r, adp, _ = ejecutar("avanzar", None, Rota())
        self.assertEqual(movio(adp), [])
        self.assertIn("cámara=error: RuntimeError", r["rechazo"])

    def test_el_veredicto_no_se_arrastra_a_la_medicion_siguiente(self):
        est = Estado(postura="de_pie")
        adp = AdaptadorSim(obstaculo_cm=None)
        ej = Ejecutor(CAT, adp, lambda: est, vision=VisionFalsa("suelo_libre"))
        ej._medir(est)
        self.assertTrue(est.vision_ok)
        adp.obstaculo_cm = 100.0
        ej._medir(est)
        self.assertFalse(est.vision_ok)
        self.assertEqual(est.vision_motivo, "")

    def test_contraprueba_si_la_regla_se_vuelve_permisiva_el_caso_cercano_SI_se_mueve(self):
        # demuestra que el test «nunca anula» depende de la regla de seguridad, no de otra cosa
        with mock.patch.object(seguridad, "movement_allowed", lambda **k: True):
            r, adp, _ = ejecutar("avanzar", 10.0, VisionFalsa("borde"))
        self.assertIn("forward", movio(adp))

    def test_validador_solo_sube_de_none_a_libre(self):
        f = CAT["avanzar"]
        est = Estado(postura="de_pie", obstacle_cm=None, vision_ok=True)
        self.assertTrue(movimiento_permitido(f, est))
        est.vision_ok = False
        self.assertFalse(movimiento_permitido(f, est))
        est.obstacle_cm, est.vision_ok = 10.0, True
        self.assertFalse(movimiento_permitido(f, est))

    def test_patrulla_sin_eco_y_borde_no_avanza_y_consulta_la_camara(self):
        adp = AdaptadorSim(obstaculo_cm=None)
        est = Estado(postura="de_pie")
        v = VisionFalsa("borde")
        ej = Ejecutor(CAT, adp, lambda: est, vision=v)
        ej.PATRULLA_MAX_S, ej.INTERVALO_PELIGRO_S = 0.2, 0.01
        ej.ejecutar(Plan(texto="t", acciones=[Accion("patrullar")]))
        self.assertNotIn("forward", movio(adp))
        self.assertGreaterEqual(v.llamadas, 1)


class TestCLI(unittest.TestCase):
    def test_vision_exige_robot_real(self):
        import subprocess
        import sys
        from pathlib import Path
        raiz = Path(__file__).resolve().parent.parent
        out = subprocess.run([sys.executable, "asistente.py", "--sim", "--texto", "--vision", "moondream"],
                             input="", capture_output=True, text=True, cwd=raiz, timeout=30)
        self.assertEqual(out.returncode, 2)
        self.assertIn("--vision necesita el robot real", out.stderr)


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------- API de Anthropic (servidor falso)
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

from robot_voz.vision import ClienteVisionAnthropic

CLAVE = "sk-ant-SECRETA-123"


class FalsoAnthropic:
    def __init__(self, respuesta=None, estado=200, retardo=0.0, eco_clave=False):
        self.peticiones = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                cuerpo = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.peticiones.append((self.path, {k.lower(): v for k, v in self.headers.items()}, cuerpo))
                time.sleep(retardo)
                if estado != 200:
                    datos = {"error": {"message": "x-api-key inválida: " + self.headers.get("X-api-key", "")
                                       if eco_clave else "no autorizado"}}
                else:
                    datos = respuesta if respuesta is not None else {
                        "content": [{"type": "tool_use", "name": "clasificar_escena", "input": {"scene": "clear"}}]}
                self.send_response(estado)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                try:
                    self.wfile.write(json.dumps(datos).encode())
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def log_message(self, *a):
                pass

        self.srv = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_port}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def cerrar(self):
        self.srv.shutdown()
        self.srv.server_close()


class TestAnthropic(unittest.TestCase):
    def setUp(self):
        self.entorno = mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": CLAVE})
        self.entorno.start()
        self.addCleanup(self.entorno.stop)

    def mirar(self, **kw):
        f = FalsoAnthropic(**{k: kw.pop(k) for k in ("respuesta", "estado", "retardo", "eco_clave") if k in kw})
        try:
            cli = ClienteVisionAnthropic("claude-haiku-5-5", url=f.url, timeout=kw.get("timeout", 2.0))
            return Vision(CamaraFalsa(), cli, kw.get("timeout", 2.0)).mirar(), f
        finally:
            f.cerrar()

    def test_peticion_con_imagen_herramienta_forzada_y_cabeceras(self):
        v, f = self.mirar()
        self.assertTrue(v.permite)
        ruta, cab, cuerpo = f.peticiones[0]
        self.assertEqual(ruta, "/v1/messages")
        self.assertEqual(cab["x-api-key"], CLAVE)
        self.assertEqual(cab["anthropic-version"], "2023-06-01")
        self.assertEqual(cuerpo["model"], "claude-haiku-5-5")
        self.assertEqual(cuerpo["tool_choice"], {"type": "tool", "name": "clasificar_escena"})
        self.assertEqual(cuerpo["tools"][0]["input_schema"]["properties"]["scene"]["enum"],
                         ["clear", "obstacle", "drop_edge", "unsure"])
        imagen = cuerpo["messages"][0]["content"][0]
        self.assertEqual((imagen["type"], imagen["source"]["media_type"]), ("image", "image/jpeg"))

    def test_cada_clase(self):
        for escena, clase in (("obstacle", "obstaculo"), ("drop_edge", "borde"), ("unsure", "no_seguro")):
            v, _ = self.mirar(respuesta={"content": [{"type": "tool_use", "input": {"scene": escena}}]})
            self.assertEqual(v.clase, clase)
            self.assertFalse(v.permite)

    def test_fallos_son_no_seguro(self):
        casos = {
            "401": self.mirar(estado=401)[0],
            "sin herramienta": self.mirar(respuesta={"content": [{"type": "text", "text": "despejado"}]})[0],
            "clase inventada": self.mirar(respuesta={"content": [{"type": "tool_use", "input": {"scene": "ok"}}]})[0],
            "lenta": self.mirar(retardo=0.6, timeout=0.2)[0],
        }
        for nombre, v in casos.items():
            self.assertEqual(v.clase, "no_seguro", nombre)

    def test_la_clave_nunca_aparece_en_el_motivo_aunque_el_servidor_la_repita(self):
        v, _ = self.mirar(estado=401, eco_clave=True)
        self.assertNotIn(CLAVE, v.motivo)
        self.assertNotIn(CLAVE, str(v))
        self.assertIn("***", v.motivo)

    def test_sin_clave_falla_al_crear_el_cliente_y_sin_filtrar_nada(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ANTHROPIC_API_KEY", None)
            with self.assertRaises(RuntimeError) as cm:
                ClienteVisionAnthropic("claude-haiku-5-5")
        self.assertIn("ANTHROPIC_API_KEY", str(cm.exception))
