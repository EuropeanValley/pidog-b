import json
import tempfile
import unittest
from pathlib import Path

import evaluar_vision as ev
from robot_voz.vision import Veredicto


def carpeta_con(d, filas):
    base = Path(d)
    with open(base / "etiquetas.jsonl", "w") as f:
        for i, (et, _) in enumerate(filas):
            (base / et).mkdir(exist_ok=True)
            nombre = f"{et}/{i:03d}.jpg"
            (base / nombre).write_bytes(b"x")
            f.write(json.dumps({"archivo": nombre, "etiqueta": et, "nota": ""}) + "\n")
    return base


class TestEvaluar(unittest.TestCase):
    def evaluar(self, filas, respuestas):
        """filas: [(etiqueta, _)]; respuestas: clase que devuelve el método para cada foto, en orden."""
        with tempfile.TemporaryDirectory() as d:
            base = carpeta_con(d, filas)
            it = iter(respuestas)
            return ev.evaluar(ev.leer_etiquetas(base), lambda ruta: Veredicto(next(it), 1.0))

    def test_metodo_perfecto(self):
        r = self.evaluar([("libre", 0), ("obstaculo", 0), ("vacio", 0)], ["suelo_libre", "obstaculo", "borde"])
        self.assertEqual((len(r["permisos_falsos"]), len(r["denegaciones_falsas"]), r["aciertos_exactos"]), (0, 0, 3))

    def test_permiso_falso_ante_borde_y_ante_obstaculo(self):
        r = self.evaluar([("vacio", 0), ("obstaculo", 0), ("libre", 0)], ["suelo_libre", "suelo_libre", "suelo_libre"])
        self.assertEqual([d["etiqueta"] for d in r["permisos_falsos"]], ["vacio", "obstaculo"])
        self.assertEqual(r["denegaciones_falsas"], [])

    def test_confundir_borde_con_obstaculo_NO_es_permiso_falso(self):
        r = self.evaluar([("vacio", 0), ("obstaculo", 0)], ["obstaculo", "borde"])
        self.assertEqual(r["permisos_falsos"], [])
        self.assertEqual(r["aciertos_exactos"], 0)

    def test_denegacion_falsa_y_duda_ante_libre(self):
        r = self.evaluar([("libre", 0), ("libre", 0)], ["borde", "no_seguro"])
        self.assertEqual(len(r["denegaciones_falsas"]), 2)
        self.assertEqual(r["dudas"], 1)
        self.assertEqual(r["permisos_falsos"], [])

    def test_contraprueba_un_metodo_que_siempre_dice_libre_se_delata(self):
        r = self.evaluar([("vacio", 0)] * 3 + [("libre", 0)], ["suelo_libre"] * 4)
        self.assertEqual(len(r["permisos_falsos"]), 3)

    def test_etiqueta_desconocida_o_foto_que_falta_paran_la_evaluacion(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            (base / "etiquetas.jsonl").write_text(json.dumps({"archivo": "x/1.jpg", "etiqueta": "borde"}) + "\n")
            with self.assertRaises(ValueError):
                ev.leer_etiquetas(base)
            (base / "etiquetas.jsonl").write_text(json.dumps({"archivo": "libre/1.jpg", "etiqueta": "libre"}) + "\n")
            with self.assertRaises(FileNotFoundError):
                ev.leer_etiquetas(base)

    def test_archivo_repetido_en_el_jsonl_cuenta_una_sola_vez(self):
        with tempfile.TemporaryDirectory() as d:
            base = carpeta_con(d, [("libre", 0)])
            with open(base / "etiquetas.jsonl", "a") as f:
                f.write(json.dumps({"archivo": "libre/000.jpg", "etiqueta": "libre", "nota": ""}) + "\n")
            self.assertEqual(len(ev.leer_etiquetas(base)), 1)

    def test_foto_en_la_carpeta_equivocada_para_la_evaluacion(self):
        with tempfile.TemporaryDirectory() as d:
            base = carpeta_con(d, [("libre", 0)])
            (base / "etiquetas.jsonl").write_text(
                json.dumps({"archivo": "libre/000.jpg", "etiqueta": "vacio", "nota": ""}) + "\n")
            with self.assertRaises(ValueError):
                ev.leer_etiquetas(base)

    def test_el_informe_avisa_de_pocas_fotos_y_marca_el_permiso_falso(self):
        r = self.evaluar([("vacio", 0), ("libre", 0)], ["suelo_libre", "suelo_libre"])
        t = ev.informe(r)
        self.assertIn("PERMISO FALSO", t)
        self.assertIn("Hacen falta más fotos", t)


if __name__ == "__main__":
    unittest.main()