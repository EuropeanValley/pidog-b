"""Cliente del panel, contra un servidor HTTP REAL en 127.0.0.1 (camino de producción: urllib, hilo, JSON, log)."""
import json
import socket
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from robot_voz import panel as pm
from robot_voz.panel import Panel, PanelNulo


class Servidor:
    """Panel falso: guarda lo que recibe. `retraso_s` lo hace lento; `codigo` cambia la respuesta."""

    def __init__(self, retraso_s=0.0, codigo=200, cuerpo=b"{}"):
        self.recibido, self.retraso_s, self.codigo, self.cuerpo = [], retraso_s, codigo, cuerpo
        self.llegada = threading.Event()
        srv = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                largo = int(self.headers.get("Content-Length", 0))
                cuerpo = self.rfile.read(largo)
                srv.recibido.append((self.path, self.headers.get("Content-Type"), json.loads(cuerpo)))
                srv.llegada.set()
                time.sleep(srv.retraso_s)
                try:
                    self.send_response(srv.codigo)
                    self.send_header("Content-Length", str(len(srv.cuerpo)))
                    self.end_headers()
                    self.wfile.write(srv.cuerpo)
                except OSError:
                    pass

            def log_message(self, *a):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def cerrar(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def puerto_cerrado() -> str:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return f"http://127.0.0.1:{p}"


def esperar(cond, max_s=3.0):
    t = time.monotonic()
    while time.monotonic() - t < max_s:
        if cond():
            return True
        time.sleep(0.01)
    return False


class Base(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.log = str(Path(self._d.name) / "panel_log.jsonl")
        self.addCleanup(self._d.cleanup)

    def filas(self):
        return [json.loads(l) for l in Path(self.log).read_text().splitlines()]

    def nuevo(self, url, **kw):
        p = Panel(url, ruta_log=self.log, **kw)
        self.addCleanup(p.cerrar, 0.3)
        return p


class TestFormato(Base):
    def test_local_ai_ruta_cabecera_y_claves_exactas(self):
        s = Servidor()
        self.addCleanup(s.cerrar)
        p = self.nuevo(s.url)
        p.local_ai("anda dos pasos", "ejecutando", "avanzar")
        self.assertTrue(esperar(lambda: s.recibido))
        ruta, ctype, cuerpo = s.recibido[0]
        self.assertEqual(ruta, "/api/local_ai")
        self.assertEqual(ctype, "application/json")
        self.assertEqual(cuerpo, {"voice command": "anda dos pasos", "status": "ejecutando", "command": "avanzar"})

    def test_external_ai_solo_lleva_result_y_status(self):
        s = Servidor()
        self.addCleanup(s.cerrar)
        p = self.nuevo(s.url)
        p.external_ai("libre", "completado", latencia_s=1.2, medida="sin eco")     # extra: solo al log
        self.assertTrue(esperar(lambda: s.recibido))
        self.assertEqual(s.recibido[0][0], "/api/external_ai")
        self.assertEqual(s.recibido[0][2], {"result": "libre", "status": "completado"})
        self.assertTrue(esperar(lambda: Path(self.log).exists()))
        fila = self.filas()[0]
        self.assertEqual((fila["latencia_s"], fila["medida"]), (1.2, "sin eco"))      # sí quedan en el log

    def test_none_y_tipos_raros_no_rompen_y_se_envian_como_texto(self):
        s = Servidor()
        self.addCleanup(s.cerrar)
        p = self.nuevo(s.url)
        p.local_ai(None, 5, None)
        self.assertTrue(esperar(lambda: s.recibido))
        self.assertEqual(s.recibido[0][2], {"voice command": "", "status": "5", "command": ""})

    def test_orden_de_envio_se_conserva(self):
        s = Servidor()
        self.addCleanup(s.cerrar)
        p = self.nuevo(s.url)
        for i in range(8):
            p.local_ai(f"o{i}", "pensando")
        self.assertTrue(esperar(lambda: len(s.recibido) == 8))
        self.assertEqual([c["voice command"] for _, _, c in s.recibido], [f"o{i}" for i in range(8)])


class TestLog(Base):
    def test_el_log_guarda_endpoint_enviado_http_y_duracion(self):
        s = Servidor(retraso_s=0.05)
        self.addCleanup(s.cerrar)
        p = self.nuevo(s.url)
        p.local_ai("hola", "pensando")
        self.assertTrue(esperar(lambda: Path(self.log).exists() and self.filas()))
        f = self.filas()[0]
        self.assertEqual((f["endpoint"], f["http"], f["error"]), ("/api/local_ai", 200, None))
        self.assertEqual(f["enviado"]["voice command"], "hola")
        self.assertGreaterEqual(f["duracion_s"], 0.04)
        self.assertEqual(p.enviados, 1)


class TestNoBloqueaNiLanza(Base):
    def test_panel_caido_no_lanza_y_el_error_queda_en_el_log(self):
        p = self.nuevo(puerto_cerrado())
        t = time.monotonic()
        p.local_ai("x", "pensando")
        self.assertLess(time.monotonic() - t, 0.1)
        self.assertTrue(esperar(lambda: Path(self.log).exists() and self.filas()))
        f = self.filas()[0]
        self.assertIsNone(f["http"])
        self.assertIn("URLError", f["error"])
        self.assertEqual(p.fallidos, 1)

    def test_panel_lento_no_bloquea_al_que_llama_y_el_timeout_se_registra(self):
        s = Servidor(retraso_s=1.5)
        self.addCleanup(s.cerrar)
        p = self.nuevo(s.url, timeout_s=0.3)
        t = time.monotonic()
        for _ in range(5):
            p.local_ai("x", "pensando")
        self.assertLess(time.monotonic() - t, 0.1, "las llamadas deben volver al instante aunque el panel esté colgado")
        self.assertTrue(esperar(lambda: Path(self.log).exists() and self.filas(), 3))
        f = self.filas()[0]
        self.assertIsNone(f["http"])
        self.assertIn("timed out", f["error"].lower())
        self.assertLess(f["duracion_s"], 1.0)         # cortó por el timeout, no esperó a los 1,5 s del servidor

    def test_respuesta_500_se_registra_y_cuenta_como_fallo(self):
        s = Servidor(codigo=500)
        self.addCleanup(s.cerrar)
        p = self.nuevo(s.url)
        p.external_ai("libre", "completado")
        self.assertTrue(esperar(lambda: Path(self.log).exists() and self.filas()))
        f = self.filas()[0]
        self.assertEqual((f["http"], p.enviados, p.fallidos), (500, 0, 1))

    def test_cola_llena_descarta_y_cuenta_sin_bloquear(self):
        s = Servidor(retraso_s=1.5)
        self.addCleanup(s.cerrar)
        p = self.nuevo(s.url, timeout_s=0.3, max_cola=2)
        t = time.monotonic()
        for i in range(50):
            p.local_ai(f"o{i}", "pensando")
        self.assertLess(time.monotonic() - t, 0.2)
        self.assertGreaterEqual(p.descartados, 40)

    def test_cerrar_no_se_cuelga_con_el_panel_colgado(self):
        s = Servidor(retraso_s=3.0)
        self.addCleanup(s.cerrar)
        p = Panel(s.url, timeout_s=0.3, ruta_log=self.log)
        for _ in range(20):
            p.local_ai("x", "pensando")
        t = time.monotonic()
        p.cerrar(espera_s=0.5)
        self.assertLess(time.monotonic() - t, 1.5)

    def test_cerrar_envia_lo_pendiente_si_el_panel_responde(self):
        s = Servidor(retraso_s=0.02)
        self.addCleanup(s.cerrar)
        p = Panel(s.url, ruta_log=self.log)
        for i in range(10):
            p.local_ai(f"o{i}", "pensando")
        p.cerrar(espera_s=3.0)
        self.assertEqual(len(s.recibido), 10)

    def test_fallo_al_escribir_el_log_no_rompe_nada(self):
        s = Servidor()
        self.addCleanup(s.cerrar)
        p = Panel(s.url, ruta_log="/no_existe_esta_carpeta/x.jsonl")
        self.addCleanup(p.cerrar, 0.3)
        p.local_ai("x", "pensando")
        self.assertTrue(esperar(lambda: s.recibido))
        self.assertTrue(esperar(lambda: p.fallos_log == 1))


class TestTraducciones(unittest.TestCase):
    def test_clases_del_modelo_a_las_del_panel(self):
        self.assertEqual([pm.clase_para_panel(c) for c in ("suelo_libre", "obstaculo", "borde", "no_seguro")],
                         ["libre", "obstaculo", "vacio", "no_seguro"])

    def test_una_clase_desconocida_nunca_se_manda_como_libre(self):
        for rara in ("", "libre", "SUELO_LIBRE", "xyz", None):
            self.assertEqual(pm.clase_para_panel(rara), "no_seguro", rara)

    def test_estados_del_registro_a_los_del_panel(self):
        self.assertEqual(pm.estado_para_panel("procesando"), "pensando")
        self.assertEqual(pm.estado_para_panel("rechazado"), "denegado")
        self.assertEqual(pm.estado_para_panel("ejecutando"), "ejecutando")
        self.assertEqual(pm.estado_para_panel("completado"), "completado")

    def test_panel_nulo_no_hace_nada_y_no_lanza(self):
        p = PanelNulo()
        p.local_ai("a", "b", "c")
        p.external_ai("a", "b", x=1)
        p.cerrar()


if __name__ == "__main__":
    unittest.main()
