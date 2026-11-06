import json
import tempfile
import unittest
from pathlib import Path

import capturar_escenas as ce


class Camara:
    def __init__(self, jpeg=b"\xff\xd8x\xff\xd9"):
        self.jpeg = jpeg

    def capturar_jpeg(self):
        return self.jpeg


class TestCapturar(unittest.TestCase):
    def test_interpretar_etiquetas(self):
        self.assertEqual(ce.interpretar("l"), ("libre", ""))
        self.assertEqual(ce.interpretar("V a 30 cm del borde"), ("vacio", "a 30 cm del borde"))
        self.assertEqual(ce.interpretar("o"), ("obstaculo", ""))

    def test_etiquetas_invalidas_se_rechazan(self):
        for malo in ("", "x", "libre", "  ", "borde"):
            self.assertIsNone(ce.interpretar(malo), malo)

    def test_guarda_foto_y_etiqueta_con_numeracion_continua(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            r1 = ce.capturar(Camara(), base, "vacio", "borde de mesa")
            r2 = ce.capturar(Camara(), base, "vacio")
            ce.capturar(Camara(), base, "libre")
            self.assertEqual((r1.name, r2.name), ("001.jpg", "002.jpg"))
            filas = [json.loads(l) for l in (base / "etiquetas.jsonl").read_text().splitlines()]
            self.assertEqual([(f["archivo"], f["etiqueta"]) for f in filas],
                             [("vacio/001.jpg", "vacio"), ("vacio/002.jpg", "vacio"), ("libre/001.jpg", "libre")])
            self.assertEqual(filas[0]["nota"], "borde de mesa")
            self.assertEqual(ce.resumen(base), {"libre": 1, "obstaculo": 0, "vacio": 2})

    def test_numeracion_sigue_aunque_se_borre_una_foto_intermedia(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            ce.capturar(Camara(), base, "libre")
            ce.capturar(Camara(), base, "libre")
            (base / "libre" / "001.jpg").unlink()
            self.assertEqual(ce.capturar(Camara(), base, "libre").name, "003.jpg")

    def test_no_reutiliza_el_numero_de_una_foto_borrada_aunque_fuera_la_ultima(self):
        # defecto de la 1.ª versión: borrar la última foto y repetir reutilizaba el número y duplicaba la línea del jsonl
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            ce.capturar(Camara(), base, "libre")
            ce.capturar(Camara(), base, "libre")
            (base / "libre" / "002.jpg").unlink()
            self.assertEqual(ce.capturar(Camara(), base, "libre").name, "003.jpg")
            archivos = [json.loads(l)["archivo"] for l in (base / "etiquetas.jsonl").read_text().splitlines()]
            self.assertEqual(len(archivos), len(set(archivos)))

    def test_imagen_vacia_no_guarda_nada_ni_anota(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            with self.assertRaises(RuntimeError):
                ce.capturar(Camara(jpeg=b""), base, "libre")
            self.assertFalse((base / "etiquetas.jsonl").exists())
            self.assertEqual(list(base.rglob("*.jpg")), [])

    def test_etiqueta_desconocida_no_guarda_nada(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):
                ce.capturar(Camara(), Path(d), "borde")
            self.assertEqual(list(Path(d).rglob("*")), [])


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------- robot + ultrasonido (todo SIMULADO)
from unittest import mock as _mock

import evaluar_vision as _ev


class RobotFalso:
    def __init__(self, lecturas=(50.0,) * 5):
        self.lecturas, self.llamadas, self.postura, self.pitch = list(lecturas), [], None, None

    def cabeza(self, g):
        self.llamadas.append(("cabeza", g))
        self.pitch = g

    def de_pie(self):
        self.llamadas.append(("de_pie",))
        self.postura = "de_pie"

    def sentado(self):
        self.llamadas.append(("sentado",))
        self.postura = "sentado"

    def angulos_cabeza(self):
        return [0, 0, 45]

    def leer(self, n=5, intervalo=0.1):
        self.llamadas.append(("leer",))
        return list(self.lecturas)


def ejecutar_orden(linea, robot, carpeta, camara=None, preguntar=lambda _: "s", max_pitch=50.0):
    return ce.procesar(linea, camara or Camara(), robot, carpeta, max_pitch, preguntar, espera=lambda s: None)


def filas(carpeta):
    return [json.loads(l) for l in (carpeta / "etiquetas.jsonl").read_text().splitlines()]


class TestRobotYUltrasonido(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.base = Path(self._d.name)
        self.addCleanup(self._d.cleanup)

    def test_foto_guarda_ultrasonido_postura_y_cabeza(self):
        r = RobotFalso(lecturas=[40.0, 41.0, 42.0, -1, 43.0])
        ejecutar_orden("pie", r, self.base)
        ejecutar_orden("p -20", r, self.base)
        _, msg = ejecutar_orden("v 30cm sesion=pasillo", r, self.base)
        f = filas(self.base)[0]
        self.assertEqual((f["etiqueta"], f["nota"], f["postura"], f["cabeza_ordenada"]),
                         ("vacio", "30cm sesion=pasillo", "de_pie", -20.0))
        self.assertEqual(f["cabeza_libreria"], [0, 0, 45])
        self.assertEqual((f["ultrasonido"]["validas"], f["ultrasonido"]["total"], f["ultrasonido"]["mediana"]), (4, 5, 41.5))
        self.assertIn("mediana 41.5 cm (4/5 válidas)", msg)

    def test_sin_eco_se_guarda_como_none_y_se_dice(self):
        r = RobotFalso(lecturas=[-1] * 5)
        _, msg = ejecutar_orden("v", r, self.base)
        self.assertIsNone(filas(self.base)[0]["ultrasonido"]["mediana"])
        self.assertIn("sin eco (0/5 válidas)", msg)

    def test_pitch_fuera_de_limite_se_rechaza_y_no_mueve_la_cabeza(self):
        r = RobotFalso()
        _, msg = ejecutar_orden("p 55", r, self.base)
        self.assertIn("rechazado", msg)
        self.assertEqual(r.llamadas, [])
        ejecutar_orden("p -51", r, self.base)
        self.assertEqual(r.llamadas, [])
        ejecutar_orden("p 50", r, self.base)                       # justo en el límite sí
        ejecutar_orden("p -50", r, self.base)
        self.assertEqual(r.llamadas, [("cabeza", 50.0), ("cabeza", -50.0)])

    def test_el_limite_por_defecto_del_script_es_50(self):
        self.assertEqual(ce.MAX_PITCH, 50.0)
        r = RobotFalso()
        ce.procesar("p 55", Camara(), r, self.base, preguntar=lambda _: "s", espera=lambda s: None)   # sin pasar límite
        self.assertEqual(r.llamadas, [])
        ce.procesar("p 45", Camara(), r, self.base, preguntar=lambda _: "s", espera=lambda s: None)
        self.assertEqual(r.llamadas, [("cabeza", 45.0)])

    def test_p_mal_escrito_no_lanza_ni_mueve(self):
        r = RobotFalso()
        for malo in ("p", "p abc", "p --"):
            _, msg = ejecutar_orden(malo, r, self.base)
            self.assertIn("uso: p", msg)
        self.assertEqual(r.llamadas, [])

    def test_pie_pide_confirmacion_del_margen_y_si_no_se_confirma_no_se_mueve(self):
        r = RobotFalso()
        _, msg = ejecutar_orden("pie", r, self.base, preguntar=lambda _: "n")
        self.assertIn("cancelado", msg)
        self.assertEqual(r.llamadas, [])
        preguntas = []
        ejecutar_orden("pie", r, self.base, preguntar=lambda p: preguntas.append(p) or "s")
        self.assertEqual(r.llamadas, [("de_pie",)])
        self.assertIn("20 cm", preguntas[0])

    def test_no_existe_ninguna_orden_de_andar(self):
        r = RobotFalso()
        for orden in ("avanzar", "anda", "forward", "walk", "a 3", "pasos 2"):
            seguir, msg = ejecutar_orden(orden, r, self.base)
            self.assertTrue(seguir)
            self.assertIn("no válida", msg)
        self.assertEqual(r.llamadas, [])

    def test_avisos_solo_avisan_y_la_foto_se_guarda(self):
        r = RobotFalso(lecturas=[20.0] * 5)
        _, msg = ejecutar_orden("l", r, self.base)
        self.assertIn("AVISO: dijiste libre", msg)
        self.assertEqual(len(filas(self.base)), 1)
        r.lecturas = [-1] * 5
        _, msg = ejecutar_orden("o", r, self.base)
        self.assertIn("AVISO: dijiste obstaculo", msg)
        self.assertEqual(len(filas(self.base)), 2)

    def test_etiquetas_coherentes_no_avisan(self):
        r = RobotFalso(lecturas=[150.0] * 5)
        self.assertNotIn("AVISO", ejecutar_orden("l", r, self.base)[1])
        r.lecturas = [25.0] * 5
        self.assertNotIn("AVISO", ejecutar_orden("o", r, self.base)[1])
        r.lecturas = [-1] * 5
        self.assertNotIn("AVISO", ejecutar_orden("v", r, self.base)[1])      # para «vacio» el eco no dice nada

    def test_contraprueba_sin_el_limite_de_pitch_la_cabeza_se_movería(self):
        r = RobotFalso()
        with _mock.patch.object(ce, "MAX_PITCH", 1000.0):
            ejecutar_orden("p 60", r, self.base, max_pitch=1000.0)
        self.assertEqual(r.llamadas, [("cabeza", 60.0)])

    def test_camara_rota_no_guarda_nada_y_no_tumba_el_bucle(self):
        r = RobotFalso()
        seguir, msg = ejecutar_orden("l", r, self.base, camara=Camara(jpeg=b""))
        self.assertTrue(seguir)
        self.assertIn("NO se guardó", msg)
        self.assertFalse((self.base / "etiquetas.jsonl").exists())

    def test_sin_robot_funciona_solo_con_camara_y_desactiva_el_resto(self):
        _, msg = ejecutar_orden("v nota", None, self.base)
        self.assertIsNone(filas(self.base)[0]["ultrasonido"])
        self.assertIn("sin robot", msg)
        for orden in ("p 10", "pie", "sentado"):
            self.assertIn("no hay robot", ejecutar_orden(orden, None, self.base)[1])

    def test_el_evaluador_sigue_leyendo_las_filas_con_campos_nuevos(self):
        r = RobotFalso()
        ejecutar_orden("l", r, self.base)
        ejecutar_orden("v", r, self.base)
        leidas = _ev.leer_etiquetas(self.base)
        self.assertEqual([e for _, e in leidas], ["libre", "vacio"])

    def test_salir_y_ayuda(self):
        self.assertEqual(ejecutar_orden("q", RobotFalso(), self.base)[0], False)
        self.assertTrue(ejecutar_orden("?", RobotFalso(), self.base)[0])


class DogFalso:
    def __init__(self):
        self.llamadas = []
        self.head_current_angles = [0, 0, 45]
        self.valores = iter([10.0, 11.0, -1.0, 12.0, 13.0])

    def do_action(self, nombre, **kw): self.llamadas.append(("do_action", nombre, kw))
    def wait_all_done(self): self.llamadas.append(("wait_all_done",))
    def wait_head_done(self): self.llamadas.append(("wait_head_done",))
    def head_move(self, ang, **kw): self.llamadas.append(("head_move", ang, kw))
    def read_distance(self): return next(self.valores)
    def close(self): self.llamadas.append(("close",))


class TestRobotPidog(unittest.TestCase):
    def test_llama_a_la_libreria_como_se_espera(self):
        d = DogFalso()
        r = ce.RobotPidog(d, dormir=lambda s: None)
        r.de_pie()
        r.cabeza(-20)
        r.sentado()
        r.cerrar()
        self.assertEqual([l[0:2] for l in d.llamadas if l[0] in ("do_action", "head_move")],
                         [("do_action", "stand"), ("head_move", [[0, 0, -20]]), ("do_action", "sit")])
        self.assertIn(("wait_head_done",), d.llamadas)
        self.assertEqual(d.llamadas[-1], ("close",))
        self.assertEqual((r.postura, r.pitch), ("sentado", -20))

    def test_cinco_lecturas_y_solo_se_usan_acciones_de_postura(self):
        d = DogFalso()
        r = ce.RobotPidog(d, dormir=lambda s: None)
        self.assertEqual(r.leer(), [10.0, 11.0, -1.0, 12.0, 13.0])
        r.de_pie()
        r.sentado()
        acciones = {l[1] for l in d.llamadas if l[0] == "do_action"}
        self.assertEqual(acciones, {"stand", "sit"})          # ninguna acción de andar