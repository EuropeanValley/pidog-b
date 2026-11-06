import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from robot_voz.registro import ESTADOS, Registro, anotar, estado_final, ultimo_estado

RAIZ = Path(__file__).resolve().parent.parent


def filas(ruta):
    return [json.loads(l) for l in Path(ruta).read_text(encoding="utf-8").splitlines()]


class TestRegistro(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory(); self.addCleanup(self.d.cleanup)
        self.log = os.path.join(self.d.name, "log.jsonl")

    def test_por_debajo_del_limite_no_sobrescribe_y_no_pierde_nada(self):
        for i in range(5):
            self.assertFalse(anotar(self.log, {"n": i}, max_bytes=10_000))
        self.assertEqual([f["n"] for f in filas(self.log)], [0, 1, 2, 3, 4])

    def test_al_alcanzar_el_limite_se_sobrescribe(self):
        sobrescrituras = [anotar(self.log, {"n": i, "relleno": "x" * 30}, max_bytes=500) for i in range(40)]
        self.assertTrue(any(sobrescrituras))
        n = [f["n"] for f in filas(self.log)]
        self.assertEqual(n[-1], 39)                            # lo último sigue ahí
        self.assertGreater(n[0], 0)                            # lo más antiguo ya no
        self.assertEqual(n, list(range(n[0], 40)))             # y lo que queda es continuo, sin huecos

    def test_no_se_crea_ninguna_copia(self):
        for i in range(300):
            anotar(self.log, {"n": i, "relleno": "x" * 30}, max_bytes=500)
        self.assertEqual(os.listdir(self.d.name), ["log.jsonl"])

    def test_el_tamano_queda_acotado(self):
        for i in range(2000):
            anotar(self.log, {"n": i, "relleno": "x" * 30}, max_bytes=2000)
            self.assertLess(os.path.getsize(self.log), 2000 + 120)

    def test_contraprueba_sin_limite_el_log_crece_sin_parar(self):
        for i in range(2000):
            anotar(self.log, {"n": i, "relleno": "x" * 30}, max_bytes=0)
        self.assertGreater(os.path.getsize(self.log), 2000 + 120)
        self.assertEqual(len(filas(self.log)), 2000)

    def test_archivo_inexistente_no_falla(self):
        self.assertFalse(anotar(self.log, {"n": 0}, max_bytes=100))

    def test_por_el_camino_real_el_asistente_sobrescribe(self):
        # con entrada por tubería el robot simulado está ocupado y descarta casi todas: bastan unas filas registradas
        entrada = "siéntate\nlevántate\nmueve la cola\nestírate\ntúmbate\nponte de pie\n" * 3
        out = subprocess.run([sys.executable, "asistente.py", "--sim", "--texto", "--log", self.log,
                              "--log-max-kb", "0.5"], input=entrada, capture_output=True, text=True,
                             cwd=RAIZ, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(os.listdir(self.d.name), ["log.jsonl"], "un solo archivo, sin copias")
        self.assertLess(os.path.getsize(self.log), 0.5 * 1024 + 450)
        self.assertEqual(filas(self.log)[-1]["estado"], "escuchando")      # lo más reciente se conserva

    def test_por_el_camino_real_sin_limite_conserva_todo(self):
        entrada = "siéntate\nlevántate\nmueve la cola\nestírate\ntúmbate\nponte de pie\n" * 3
        out = subprocess.run([sys.executable, "asistente.py", "--sim", "--texto", "--log", self.log,
                              "--log-max-kb", "0"], input=entrada, capture_output=True, text=True,
                             cwd=RAIZ, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(filas(self.log)[0]["seq"], 1)         # la primera línea sigue siendo la del arranque


def correr_cli(entrada, log, *extra):
    out = subprocess.run([sys.executable, "asistente.py", "--sim", "--texto", "--log", log, *extra], input=entrada,
                         capture_output=True, text=True, cwd=RAIZ, timeout=60)
    assert out.returncode == 0, out.stderr
    return filas(log)


class TestEventosParaElPanel(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory(); self.addCleanup(self.d.cleanup)
        self.log = os.path.join(self.d.name, "log.jsonl")

    def test_orden_normal_secuencia_de_estados(self):
        ev = correr_cli("siéntate\n", self.log)
        self.assertEqual([(e["evento"], e["estado"]) for e in ev],
                         [("estado", "escuchando"), ("estado", "procesando"), ("estado", "ejecutando"),
                          ("orden", "completado"), ("estado", "escuchando")])
        self.assertEqual(ev[1]["texto"], "siéntate")
        self.assertEqual(ev[2]["comandos"], ["sentarse"])
        orden = ev[3]
        self.assertEqual((orden["texto"], orden["comandos"]), ("siéntate", ["sentarse"]))
        self.assertEqual(orden["resultado"]["ejecutadas"], ["sentarse"])

    def test_seq_crece_de_uno_en_uno(self):
        ev = correr_cli("siéntate\n", self.log)
        self.assertEqual([e["seq"] for e in ev], list(range(1, len(ev) + 1)))

    def test_lo_que_no_es_una_orden_no_pasa_por_ejecutando(self):
        """Mitad negativa: sin comando no hay estado «ejecutando» y el final es sin_orden."""
        ev = correr_cli("cuéntame un chiste\n", self.log)
        self.assertNotIn("ejecutando", [e["estado"] for e in ev])
        self.assertEqual([e["estado"] for e in ev if e["evento"] == "orden"], ["sin_orden"])
        self.assertEqual([e["comandos"] for e in ev if e["evento"] == "orden"], [[]])

    def test_parada(self):
        ev = correr_cli("para\n", self.log)
        self.assertEqual([e["estado"] for e in ev if e["evento"] == "orden"], ["parada"])
        self.assertNotIn("procesando", [e["estado"] for e in ev])      # la parada no pasa por «procesando»

    def test_orden_rechazada_por_el_validador(self):
        ev = correr_cli("anda cincuenta pasos\n", self.log)
        self.assertEqual([e["estado"] for e in ev if e["evento"] == "orden"], ["sin_orden"])

    def test_estado_final_cada_caso(self):
        self.assertEqual(estado_final("parada", [], {"ejecutadas": ["parar"], "rechazo": None}), "parada")
        self.assertEqual(estado_final("reglas", ["avanzar"], {"ejecutadas": ["avanzar"], "rechazo": None}), "completado")
        self.assertEqual(estado_final("reglas", ["patrullar"], {"ejecutadas": ["patrullar(…)"],
                                                                "rechazo": "interrumpido por parada"}), "interrumpido")
        self.assertEqual(estado_final("reglas", ["avanzar"], {"ejecutadas": [], "rechazo": "avanzar: movimiento no "
                                                              "permitido por seguridad"}), "rechazado")
        self.assertEqual(estado_final("llm", [], {"ejecutadas": [], "rechazo": "sin comando claro"}), "sin_orden")

    def test_todos_los_estados_emitidos_son_los_documentados(self):
        ev = correr_cli("siéntate\n", self.log)
        self.assertTrue({e["estado"] for e in ev} <= set(ESTADOS))

    def test_estado_desconocido_no_se_puede_emitir(self):
        with self.assertRaises(AssertionError):
            Registro(self.log).estado("bailando")


class TestUltimoEstado(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory(); self.addCleanup(self.d.cleanup)
        self.log = os.path.join(self.d.name, "log.jsonl")

    def test_sin_archivo_o_vacio(self):
        self.assertIsNone(ultimo_estado(self.log))
        Path(self.log).write_text("")
        self.assertIsNone(ultimo_estado(self.log))

    def test_tras_una_orden_completada(self):
        correr_cli("siéntate\n", self.log)
        u = ultimo_estado(self.log)
        self.assertEqual((u["estado"], u["texto"], u["comandos"], u["resultado"]),
                         ("escuchando", "siéntate", ["sentarse"], "completado"))

    def test_mientras_procesa_aun_no_hay_resultado(self):
        r = Registro(self.log)
        r.estado("escuchando"); r.estado("procesando", "oye perro, siéntate")
        u = ultimo_estado(self.log)
        self.assertEqual((u["estado"], u["texto"], u["resultado"]), ("procesando", "oye perro, siéntate", None))

    def test_mientras_ejecuta(self):
        r = Registro(self.log)
        r.estado("procesando", "anda"); r.estado("ejecutando", "anda", ["avanzar"])
        u = ultimo_estado(self.log)
        self.assertEqual((u["estado"], u["comandos"], u["resultado"]), ("ejecutando", ["avanzar"], None))

    def test_frase_que_no_es_una_orden(self):
        correr_cli("cuéntame un chiste\n", self.log)
        u = ultimo_estado(self.log)
        self.assertEqual((u["texto"], u["comandos"], u["resultado"]), ("cuéntame un chiste", [], "sin_orden"))

    def test_solo_cuenta_la_ultima_frase(self):
        r = Registro(self.log)
        r.estado("procesando", "primera"); r.estado("escuchando"); r.estado("procesando", "segunda")
        self.assertEqual(ultimo_estado(self.log)["texto"], "segunda")

    def test_linea_a_medio_escribir_se_ignora(self):
        r = Registro(self.log)
        r.estado("procesando", "anda")
        with open(self.log, "a", encoding="utf-8") as f:
            f.write('{"seq": 99, "evento": "est')          # el asistente estaba escribiendo
        self.assertEqual(ultimo_estado(self.log)["texto"], "anda")

    def test_tras_sobrescribir_sigue_dando_lo_ultimo(self):
        r = Registro(self.log, max_bytes=400)
        for i in range(30):
            r.estado("procesando", f"frase {i}")
        self.assertEqual(ultimo_estado(self.log)["texto"], "frase 29")


if __name__ == "__main__":
    unittest.main()
