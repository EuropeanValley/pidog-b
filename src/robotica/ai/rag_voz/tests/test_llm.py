"""El cliente LLM contra un servidor falso (no hay modelo real en este entorno)."""
import json
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from robot_voz.estado import Estado
from robot_voz.planner import ClienteLLM, PlanificadorLLM
from robot_voz.rag import Recuperador, cargar_catalogo
from robot_voz.validador import validar

CAT = cargar_catalogo()
REC = Recuperador(CAT)


class Falso:
    """Servidor local que imita Ollama (/api/chat) y la API compatible con OpenAI."""

    def __init__(self, respuesta, retardo=0.0, estado_http=200):
        self.peticiones = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                cuerpo = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.peticiones.append((self.path, cuerpo))
                time.sleep(retardo)
                if self.path == "/api/chat":
                    datos = {"message": {"content": respuesta}}
                else:
                    datos = {"choices": [{"message": {"content": respuesta}}]}
                self.send_response(estado_http)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                try:
                    self.wfile.write(json.dumps(datos).encode())
                except (BrokenPipeError, ConnectionResetError):
                    pass    # el cliente ya se rindió por timeout (es lo que prueba el test de timeout)

            def log_message(self, *a):
                pass

        self.srv = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_port}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def cerrar(self):
        self.srv.shutdown()
        self.srv.server_close()


def planificar(respuesta, texto="avanza tres pasos", backend="ollama", retardo=0.0, timeout=2.0):
    f = Falso(respuesta, retardo)
    try:
        p = PlanificadorLLM(REC, ClienteLLM(f.url, "modelo-falso", backend, timeout)).planificar(texto)
        return p, f
    finally:
        f.cerrar()


class TestLLM(unittest.TestCase):
    def test_respuesta_valida(self):
        p, f = planificar('{"acciones":[{"comando":"avanzar","pasos":3,"velocidad":null}]}')
        self.assertEqual(p.modo, "llm")
        self.assertEqual([(a.comando, a.params) for a in p.acciones], [("avanzar", {"pasos": 3})])

    def test_peticion_restringida_a_los_ids_recuperados_y_determinista(self):
        p, f = planificar('{"acciones":[]}')
        ruta, cuerpo = f.peticiones[0]
        enum = cuerpo["format"]["properties"]["acciones"]["items"]["properties"]["comando"]["enum"]
        self.assertEqual(enum, p.fuentes)
        self.assertLessEqual(len(enum), 5)
        self.assertEqual(cuerpo["options"]["temperature"], 0)

    def test_ollama_mantiene_el_modelo_cargado(self):
        srv = Falso('{"acciones":[]}'); self.addCleanup(srv.cerrar)
        ClienteLLM(srv.url, "m").pedir("x", {"type": "object"})
        self.assertEqual(srv.peticiones[0][1]["keep_alive"], "30m")

    def test_calentar_devuelve_segundos_y_restaura_timeout(self):
        srv = Falso('{"acciones":[]}', retardo=0.05); self.addCleanup(srv.cerrar)
        c = ClienteLLM(srv.url, "m", timeout=3.0)
        self.assertGreaterEqual(c.calentar(timeout=10), 0.05)
        self.assertEqual(c.timeout, 3.0)

    def test_calentar_con_servidor_caido_lanza_y_restaura_timeout(self):
        c = ClienteLLM("http://127.0.0.1:1", "m", timeout=3.0)
        with self.assertRaises(Exception):
            c.calentar(timeout=1)
        self.assertEqual(c.timeout, 3.0)

    def test_compuerta_ruido_convertido_en_orden_se_descarta(self):
        """Caso real medido en la Pi con qwen2.5:1.5b: «daniela» -> avanzar."""
        p, _ = planificar('{"acciones":[{"comando":"avanzar"}]}', texto="daniela")
        self.assertEqual(p.acciones, [])
        self.assertIn("compuerta", p.motivo)

    def test_contraprueba_sin_compuerta_el_ruido_pasa_a_orden(self):
        srv = Falso('{"acciones":[{"comando":"avanzar"}]}'); self.addCleanup(srv.cerrar)
        pl = PlanificadorLLM(REC, ClienteLLM(srv.url, "m", timeout=2), compuerta=False)
        self.assertEqual([a.comando for a in pl.planificar("daniela").acciones], ["avanzar"])

    def test_compuerta_deja_pasar_una_parafrasis_con_palabra_relacionada(self):
        p, _ = planificar('{"acciones":[{"comando":"patrullar"}]}', texto="hazme una ronda de vigilancia por la habitación")
        self.assertEqual([a.comando for a in p.acciones], ["patrullar"])

    def test_compuerta_con_varias_acciones_basta_una_sin_relacion_para_descartar_todo(self):
        p, _ = planificar('{"acciones":[{"comando":"levantarse"},{"comando":"mover_cola"}]}', texto="ponte de pie")
        self.assertEqual(p.acciones, [])

    def test_ruido_real_medido_se_descarta(self):
        for texto, cmd in [("bueno de mentiras", "estirarse"), ("daniela", "avanzar"),
                           ("dime qué hay a la derecha de la mesa", "patrullar")]:
            p, _ = planificar('{"acciones":[{"comando":"%s"}]}' % cmd, texto=texto)
            self.assertEqual(p.acciones, [], texto)

    def test_error_http_incluye_el_cuerpo(self):
        srv = Falso("boom", estado_http=500); self.addCleanup(srv.cerrar)
        with self.assertRaises(RuntimeError) as cm:
            ClienteLLM(srv.url, "m").pedir("x", {"type": "object"})
        self.assertIn("HTTP 500", str(cm.exception))

    def test_prompt_pide_vacio_para_ruido_y_una_accion_por_parte(self):
        from robot_voz.planner import construir_prompt
        t = construir_prompt("x", [CAT["avanzar"]])
        self.assertIn("ruido", t)
        self.assertIn("una acción por cada parte", t)

    def test_sin_fichas_recuperadas_no_se_consulta_al_llm(self):
        """«la» no recupera ninguna ficha: el esquema tendría un enum vacío (en tu Pi dio error HTTP)."""
        p, f = planificar('{"acciones":[{"comando":"avanzar"}]}', texto="la")
        self.assertEqual(f.peticiones, [])
        self.assertEqual(p.acciones, [])
        self.assertEqual(p.modo, "llm")

    def test_fallo_del_llm_deja_el_mensaje_en_el_motivo(self):
        srv = Falso("boom", estado_http=500); self.addCleanup(srv.cerrar)
        p = PlanificadorLLM(REC, ClienteLLM(srv.url, "m", timeout=2)).planificar("avanza tres pasos")
        self.assertEqual(p.modo, "reglas(llm-fallo)")
        self.assertIn("HTTP 500", p.motivo)

    def test_backend_openai(self):
        p, f = planificar('{"acciones":[{"comando":"sentarse"}]}', backend="openai")
        self.assertEqual(f.peticiones[0][0], "/v1/chat/completions")
        self.assertEqual(p.acciones[0].comando, "sentarse")

    def test_modelo_alucina_un_comando_el_validador_lo_rechaza(self):
        p, _ = planificar('{"acciones":[{"comando":"saltar_por_la_ventana"}]}')
        r = validar(p, CAT, Estado(obstacle_cm=100, postura="de_pie"))
        self.assertIn("desconocido", r.rechazo)
        self.assertEqual(r.pasos, [])

    def test_parametros_inventados_por_el_modelo_se_ignoran(self):
        """Antes se usaban: en la Pi el modelo puso velocidad 98 en una frase que no hablaba de velocidad."""
        p, _ = planificar('{"acciones":[{"comando":"avanzar","pasos":500,"velocidad":98}]}', texto="avanza")
        self.assertEqual([(a.comando, a.params) for a in p.acciones], [("avanzar", {})])

    def test_parametros_que_si_dice_la_frase_se_conservan(self):
        p, _ = planificar('{"acciones":[{"comando":"avanzar","pasos":500,"velocidad":98}]}',
                          texto="avanza dos pasos despacio")
        self.assertEqual(p.acciones[0].params, {"pasos": 2, "velocidad": 40})

    def test_parametros_por_accion_en_ordenes_dobles(self):
        p, _ = planificar('{"acciones":[{"comando":"avanzar"},{"comando":"retroceder"}]}',
                          texto="avanza dos pasos y luego retrocede cuatro pasos")
        self.assertEqual([a.params for a in p.acciones], [{"pasos": 2}, {"pasos": 4}])

    def test_numero_no_entendido_en_la_frase_no_actua(self):
        p, _ = planificar('{"acciones":[{"comando":"avanzar"}]}', texto="avanza cincuenta pasos")
        self.assertEqual((p.acciones, p.causa), ([], "parametro"))

    def test_frase_larga_de_conversacion_no_se_consulta(self):
        """Caso real (log de la Pi): una parrafada de 25 palabras con «darte la vuelta» acabó en girar_derecha."""
        larga = ("encontrarás es darte la vuelta la más que no me está escuchando acallar callarse momento "
                 "de que no podemos anciana que es ante ti")
        p, f = planificar('{"acciones":[{"comando":"girar_derecha"}]}', texto=larga)
        self.assertEqual((f.peticiones, p.acciones), ([], []))
        self.assertIn("demasiado larga", p.motivo)

    def test_contraprueba_sin_el_limite_de_palabras_esa_parrafada_si_gira(self):
        from unittest import mock
        larga = ("encontrarás es darte la vuelta la más que no me está escuchando acallar callarse momento "
                 "de que no podemos anciana que es ante ti")
        with mock.patch("robot_voz.planner.MAX_PALABRAS_LLM", 1000):
            p, _ = planificar('{"acciones":[{"comando":"girar_derecha"}]}', texto=larga)
        self.assertEqual([a.comando for a in p.acciones], ["girar_derecha"])

    def test_modelo_pide_pasos_enormes_no_llegan_al_validador(self):
        p, _ = planificar('{"acciones":[{"comando":"avanzar","pasos":500,"velocidad":100}]}')
        r = validar(p, CAT, Estado(obstacle_cm=100, postura="de_pie"))
        self.assertIsNone(r.rechazo)
        self.assertEqual(r.pasos[-1].params["pasos"], 3)      # «avanza tres pasos», no 500

    def test_modelo_manda_mas_acciones_de_las_permitidas(self):
        p, _ = planificar(json.dumps({"acciones": [{"comando": "sentarse"}] * 10}))
        self.assertLessEqual(len(p.acciones), 3)

    def test_json_roto_cae_a_reglas(self):
        p, _ = planificar("esto no es json", texto="siéntate")
        self.assertEqual(p.modo, "reglas(llm-fallo)")
        self.assertEqual([a.comando for a in p.acciones], ["sentarse"])

    def test_timeout_cae_a_reglas_sin_colgarse(self):
        p, _ = planificar('{"acciones":[]}', texto="siéntate", retardo=1.0, timeout=0.2)
        self.assertLess(p.latencia_s, 0.6)        # mide solo el planificador (el servidor falso tarda 1 s)
        self.assertEqual(p.modo, "reglas(llm-fallo)")

    def test_servidor_caido_cae_a_reglas(self):
        cli = ClienteLLM("http://127.0.0.1:1", "m", "ollama", 0.5)
        p = PlanificadorLLM(REC, cli).planificar("túmbate")
        self.assertEqual(p.modo, "reglas(llm-fallo)")
        self.assertEqual([a.comando for a in p.acciones], ["tumbarse"])

    def test_el_planificador_no_tiene_acceso_al_robot(self):
        # estructural: ni el cliente ni el planificador reciben un adaptador
        import inspect
        self.assertNotIn("adaptador", inspect.signature(PlanificadorLLM.__init__).parameters)
        self.assertNotIn("adaptador", inspect.signature(ClienteLLM.__init__).parameters)


if __name__ == "__main__":
    unittest.main()
