import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent


class TestCLI(unittest.TestCase):
    def correr(self, entrada):
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "log.jsonl"
            out = subprocess.run([sys.executable, "asistente.py", "--sim", "--texto", "--log", str(log)],
                                 input=entrada, capture_output=True, text=True, cwd=RAIZ, timeout=30)
            todas = [json.loads(l) for l in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []
        self.eventos = todas
        return out, [f for f in todas if f.get("evento") == "orden"]

    def test_orden_normal_queda_registrada_con_fuentes(self):
        out, filas = self.correr("siéntate\n")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(filas[0]["resultado"]["ejecutadas"], ["sentarse"])
        self.assertEqual(filas[0]["fuentes"][0], "sentarse")

    def test_orden_sin_sentido_no_ejecuta_nada(self):
        out, filas = self.correr("cuéntame un chiste\n")
        self.assertEqual(filas[0]["resultado"]["ejecutadas"], [])
        self.assertIsNotNone(filas[0]["resultado"]["rechazo"])

    def test_parada(self):
        out, filas = self.correr("para\n")
        self.assertIn("PARADA", out.stdout)
        self.assertEqual(filas[0]["modo"], "parada")


if __name__ == "__main__":
    unittest.main()
