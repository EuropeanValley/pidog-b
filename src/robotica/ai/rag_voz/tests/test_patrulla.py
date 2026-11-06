"""patrulla.py (el script del compañero + guardia) con un Pidog SIMULADO. No prueba el robot real."""
import sys
import types
import unittest
from types import SimpleNamespace
from unittest import mock

# pidog solo existe en la Pi: se simula ANTES de importar patrulla
_pidog = types.ModuleType("pidog")
_pidog.Pidog = object
_preset = types.ModuleType("pidog.preset_actions")
_preset.bark = lambda *a, **k: None
sys.modules.setdefault("pidog", _pidog)
sys.modules.setdefault("pidog.preset_actions", _preset)

import patrulla as pt  # noqa: E402
from robot_voz.ejecutor import AdaptadorPidog  # noqa: E402
from robot_voz.guardia import PatrullaBloqueada  # noqa: E402
from robot_voz.rag import cargar_catalogo  # noqa: E402
from robot_voz.vision import Veredicto  # noqa: E402

CAT = cargar_catalogo()


class Reloj:
    """Tiempo simulado: dormir() lo avanza. Si algo espera de más, falla en vez de colgar el test."""

    def __init__(self):
        self.t = 0.0

    def dormir(self, s):
        self.t += s
        if self.t > 500:
            raise AssertionError("espera sin fin: el límite de tiempo no funcionó")

    def reloj(self):
        return self.t


def secuencia(valores):
    """Devuelve los valores en orden y repite el último para siempre."""
    it = iter(valores)
    ultimo = [valores[-1]]

    def f():
        try:
            ultimo[0] = next(it)
        except StopIteration:
            pass
        return ultimo[0]
    return f


class PerroFalso:
    """Pidog simulado. Con la cabeza a -41° (comprobación de suelo) lee `suelo`; si no, lee `frente`."""

    def __init__(self, frente, suelo=lambda: 10.0, pasos_en_curso=0):
        self.frente, self.suelo, self.llamadas = frente, suelo, []
        self.pitch = 0
        self.head_current_angles = [0, 0, 0]
        self.actions_dict = SimpleNamespace(barycenter=0)
        self.rgb_strip = SimpleNamespace(set_mode=lambda *a, **k: self.llamadas.append(("led",)))
        self._pasos, self._head_calls = pasos_en_curso, 0

    def read_distance(self):
        return self.suelo() if self.pitch == -41 else self.frente()

    def head_move(self, ang, **kw):
        self.pitch = ang[0][2]
        self.llamadas.append(("head_move", ang))

    def do_action(self, nombre, **kw):
        self.llamadas.append(("do_action", nombre))

    def is_head_done(self):
        return True

    def is_legs_done(self):
        self._pasos -= 1
        return self._pasos <= 0

    def body_stop(self):
        self.llamadas.append(("body_stop",))

    def tail_stop(self):
        self.llamadas.append(("tail_stop",))

    def tail_move(self, *a, **k): ...
    def legs_move(self, *a, **k): ...
    def wait_all_done(self): ...
    def wait_legs_done(self): ...
    def wait_head_done(self): ...
    def legs_angle_calculation(self, x): return x
    def close(self): self.llamadas.append(("close",))

    def pasos_dados(self):
        return sum(1 for l in self.llamadas if l == ("do_action", "forward"))


class VisionFalsa:
    def __init__(self, clase="suelo_libre", motivo="", excepcion=None):
        self.clase, self.motivo, self.excepcion, self.llamadas = clase, motivo, excepcion, 0

    def mirar(self, medida=""):
        self.llamadas += 1
        if self.excepcion:
            raise self.excepcion
        return Veredicto(self.clase, 0.5, self.motivo)


class EstadosFalsos:
    def __init__(self):
        self.vistos = []

    def cambiar(self, nuevo):
        if not self.vistos or self.vistos[-1] != nuevo:
            self.vistos.append(nuevo)

    def cerrar(self):
        self.vistos.append("<cerrado>")


class Base(unittest.TestCase):
    def setUp(self):
        self.reloj = Reloj()
        for p in (mock.patch.object(pt, "sleep", self.reloj.dormir), mock.patch("builtins.print")):
            p.start()
            self.addCleanup(p.stop)
        self.estados = EstadosFalsos()
        self.barrido = pt.Barrido()

    def correr(self, perro, vision=None, ciclos=1):
        adp = AdaptadorPidog(perro, dormir=self.reloj.dormir, reloj=self.reloj.reloj)
        guardia = pt.crear_guardia(adp, vision, None, CAT, reloj=self.reloj.reloj, dormir=self.reloj.dormir)
        pt.patrullar(perro, "S", "A", self.barrido, self.estados, guardia, max_ciclos=ciclos)


class TestAvanceConEco(Base):
    def test_eco_libre_da_un_paso(self):
        perro = PerroFalso(lambda: 100.0)
        self.correr(perro)
        self.assertEqual(perro.pasos_dados(), 1)
        self.assertIn(pt.ESTADO_MARCHA, self.estados.vistos)

    def test_obstaculo_cercano_no_avanza_y_acaba_bloqueado_a_los_10_s(self):
        perro = PerroFalso(lambda: 10.0)
        with self.assertRaises(PatrullaBloqueada) as cm:
            self.correr(perro)
        self.assertEqual(perro.pasos_dados(), 0)
        self.assertIn("10 s", str(cm.exception))
        self.assertGreaterEqual(self.reloj.t, 10.0)
        self.assertLess(self.reloj.t, 20.0)      # 10 s de espera + ~4,3 s de la comprobación de suelo previa
        self.assertIn(pt.ESTADO_OBSTACULO, self.estados.vistos)
        self.assertIn(("led",), perro.llamadas)                # sigue avisando con luces como el original

    def test_obstaculo_que_se_despeja_no_bloquea_y_se_avanza_en_el_ciclo_siguiente(self):
        perro = PerroFalso(secuencia([10.0] * 12 + [100.0]))
        self.correr(perro, ciclos=2)
        self.assertEqual(perro.pasos_dados(), 1)               # como el original: tras despejarse, se reinicia el ciclo

    def test_justo_en_el_umbral_se_deniega(self):
        perro = PerroFalso(lambda: 15.0)
        with self.assertRaises(PatrullaBloqueada):
            self.correr(perro)
        self.assertEqual(perro.pasos_dados(), 0)


class TestSinEco(Base):
    """El original trataba -1 como «paso libre». Ahora sin eco = denegar salvo que la cámara diga suelo libre."""

    def test_sin_eco_y_sin_camara_no_avanza(self):
        perro = PerroFalso(lambda: -1)
        with self.assertRaises(PatrullaBloqueada):
            self.correr(perro, vision=None)
        self.assertEqual(perro.pasos_dados(), 0)

    def test_sin_eco_y_camara_suelo_libre_avanza(self):
        v = VisionFalsa("suelo_libre")
        perro = PerroFalso(lambda: -1)
        self.correr(perro, vision=v)
        self.assertEqual(perro.pasos_dados(), 1)
        self.assertGreaterEqual(v.llamadas, 1)

    def test_camara_ve_borde_u_obstaculo_o_duda_no_avanza_y_acaba_en_2_denegaciones(self):
        for clase in ("borde", "obstaculo", "no_seguro"):
            self.setUp()
            v = VisionFalsa(clase)
            perro = PerroFalso(lambda: -1)
            with self.assertRaises(PatrullaBloqueada, msg=clase):
                self.correr(perro, vision=v)
            self.assertEqual(perro.pasos_dados(), 0, clase)
            self.assertEqual(v.llamadas, 2, clase)              # 2 denegaciones seguidas y se acaba

    def test_si_la_camara_falla_o_lanza_se_deniega(self):
        for v in (VisionFalsa(excepcion=RuntimeError("caída")),
                  VisionFalsa("no_seguro", "modelo: RuntimeError: caído"),
                  VisionFalsa("no_seguro", "demasiado lenta")):
            self.setUp()
            perro = PerroFalso(lambda: -1)
            with self.assertRaises(PatrullaBloqueada):
                self.correr(perro, vision=v)
            self.assertEqual(perro.pasos_dados(), 0)

    def test_con_eco_valido_la_camara_ni_se_consulta(self):
        v = VisionFalsa("borde")
        perro = PerroFalso(lambda: 100.0)
        self.correr(perro, vision=v)
        self.assertEqual((v.llamadas, perro.pasos_dados()), (0, 1))


class TestEcoPerdidoDuranteElPaso(Base):
    def lecturas(self):
        # 3 válidas para autorizar el paso, 3 inválidas durante el paso, y luego sin eco
        return secuencia([100.0, 100.0, 100.0, -1, -1, -1, -1])

    def test_se_para_se_vuelve_a_medir_y_si_la_camara_dice_libre_se_sigue(self):
        v = VisionFalsa("suelo_libre")
        perro = PerroFalso(self.lecturas(), pasos_en_curso=50)
        self.correr(perro, vision=v)
        self.assertEqual(perro.pasos_dados(), 1)
        self.assertGreaterEqual(v.llamadas, 1)
        self.assertEqual(perro.llamadas.count(("tail_stop",)), 1)

    def test_si_la_camara_no_confirma_acaba_bloqueada(self):
        v = VisionFalsa("borde")
        perro = PerroFalso(self.lecturas(), pasos_en_curso=50)
        with self.assertRaises(PatrullaBloqueada):
            self.correr(perro, vision=v)
        self.assertGreaterEqual(v.llamadas, 1)

    def test_sin_camara_y_sin_eco_acaba_bloqueada(self):
        perro = PerroFalso(self.lecturas(), pasos_en_curso=50)
        with self.assertRaises(PatrullaBloqueada):
            self.correr(perro, vision=None)

    def test_una_lectura_invalida_suelta_no_cuenta_como_eco_perdido(self):
        v = VisionFalsa("borde")
        perro = PerroFalso(secuencia([100.0, 100.0, 100.0, -1, 100.0, 100.0]), pasos_en_curso=5)
        self.correr(perro, vision=v)
        self.assertEqual((v.llamadas, perro.pasos_dados()), (0, 1))


class TestSuelo(Base):
    def suelo(self, peligro, suelo, rondas=1):
        ronda = [30.0] * peligro + [10.0] * suelo      # >20 = peligro; <20 = suelo
        return secuencia(ronda * rondas)

    def test_la_mayoria_decide_4_de_15_en_peligro_no_frena(self):
        perro = PerroFalso(lambda: 100.0, suelo=self.suelo(4, 11))
        self.correr(perro)
        self.assertEqual(perro.pasos_dados(), 1)
        self.assertNotIn(pt.ESTADO_ALERTA_SUELO, self.estados.vistos)

    def test_mayoria_de_peligro_da_alerta_y_se_queda_quieto(self):
        perro = PerroFalso(lambda: 100.0, suelo=self.suelo(9, 6, rondas=5))
        with self.assertRaises(PatrullaBloqueada) as cm:
            self.correr(perro)
        self.assertIn(pt.ESTADO_ALERTA_SUELO, self.estados.vistos)
        self.assertEqual(perro.pasos_dados(), 0)
        self.assertIn("3 rondas", str(cm.exception))

    def test_alerta_que_se_resuelve_antes_del_limite_continua(self):
        lecturas = [30.0] * 9 + [10.0] * 6 + [10.0] * 15           # ronda 1 peligro, ronda 2 suelo
        perro = PerroFalso(lambda: 100.0, suelo=secuencia(lecturas))
        self.correr(perro)
        self.assertEqual(perro.pasos_dados(), 1)
        self.assertIn(pt.ESTADO_ALERTA_SUELO, self.estados.vistos)

    def test_lecturas_invalidas_cuentan_como_peligro(self):
        perro = PerroFalso(lambda: 100.0, suelo=lambda: -1)
        with self.assertRaises(PatrullaBloqueada):
            self.correr(perro)
        self.assertEqual(perro.pasos_dados(), 0)


class TestMain(unittest.TestCase):
    """main() entero, con Pidog y registro de estados simulados: estado final y cierre del robot."""

    def lanzar(self, perro):
        self.estados = EstadosFalsos()
        reloj = Reloj()
        with mock.patch.object(pt, "Pidog", lambda: perro), mock.patch.object(pt, "RegistroEstados", lambda: self.estados), \
                mock.patch.object(pt, "sleep", reloj.dormir), mock.patch("builtins.print"):
            return pt.main([])

    def test_bloqueo_termina_en_bloqueado_y_cierra_el_robot(self):
        perro = PerroFalso(lambda: 100.0, suelo=lambda: -1)         # suelo siempre inválido
        self.lanzar(perro)
        self.assertEqual(self.estados.vistos[-2:], [pt.ESTADO_BLOQUEADO, "<cerrado>"])
        self.assertIn(("close",), perro.llamadas)

    def test_ctrl_c_termina_en_finalizado(self):
        perro = PerroFalso(lambda: 100.0)
        perro.head_move = mock.Mock(side_effect=[None, None, KeyboardInterrupt])
        self.lanzar(perro)
        self.assertEqual(self.estados.vistos[-2:], [pt.ESTADO_FIN, "<cerrado>"])
        self.assertIn(("close",), perro.llamadas)

    def test_error_inesperado_termina_en_error_y_se_propaga(self):
        perro = PerroFalso(lambda: 100.0)
        perro.head_move = mock.Mock(side_effect=[None, None, OSError("servo")])
        with self.assertRaises(OSError):
            self.lanzar(perro)
        self.assertEqual(self.estados.vistos[-2:], [pt.ESTADO_ERROR, "<cerrado>"])
        self.assertIn(("close",), perro.llamadas)

    def test_sin_vision_la_opcion_vision_no_se_usa(self):
        self.assertIsNone(pt.leer_argumentos([]).vision)
        self.assertEqual(pt.leer_argumentos(["--vision", "m", "--panel", "http://x:1"]).panel, "http://x:1")


if __name__ == "__main__":
    unittest.main()
