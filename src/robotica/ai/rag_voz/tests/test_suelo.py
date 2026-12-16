"""Comprobación de suelo común (robot_voz/suelo.py) y su uso por el Ejecutor antes de cada paso de `avanzar`."""
import unittest
from types import SimpleNamespace

import robot_voz.suelo as su
from robot_voz.ejecutor import AdaptadorPidog, AdaptadorSim, Ejecutor
from robot_voz.estado import Estado
from robot_voz.planner import Accion, Plan
from robot_voz.rag import cargar_catalogo
from robot_voz.registro import estado_final
from robot_voz.suelo import ResultadoSuelo, SueloPidog

CAT = cargar_catalogo()


def secuencia(valores):
    it = iter(valores)
    ultimo = [valores[-1]]

    def f():
        try:
            ultimo[0] = next(it)
        except StopIteration:
            pass
        return ultimo[0]
    return f


def ronda(peligro, suelo):
    return [30.0] * peligro + [10.0] * suelo        # >20 peligro, <20 suelo


class PerroFalso:
    """Con la cabeza a -41° lee `suelo`; si no, `frente`."""

    def __init__(self, suelo, frente=lambda: 100.0, roto=False):
        self.suelo, self.frente, self.roto = suelo, frente, roto
        self.llamadas, self.pitch = [], 0
        self.actions_dict = SimpleNamespace(barycenter=0)

    def read_distance(self):
        if self.roto:
            raise OSError("sensor")
        return self.suelo() if self.pitch == -41 else self.frente()

    def head_move(self, ang, **kw):
        self.pitch = ang[0][2]
        self.llamadas.append(("head", ang[0][2]))

    def do_action(self, nombre, **kw):
        self.llamadas.append(("accion", nombre, kw.get("step_count")))

    def body_stop(self): self.llamadas.append(("body_stop",))
    def legs_move(self, *a, **k): self.llamadas.append(("legs",))
    def legs_angle_calculation(self, x): return x
    def wait_all_done(self): ...
    def wait_legs_done(self): ...
    def wait_head_done(self): ...


def suelo_de(perro):
    return SueloPidog(perro, dormir=lambda s: None, imprimir=lambda *a, **k: None)


class TestSueloPidog(unittest.TestCase):
    def test_la_mayoria_decide_4_de_15_en_peligro_es_seguro(self):
        r = suelo_de(PerroFalso(secuencia(ronda(4, 11)))).comprobar()
        self.assertEqual((r.seguro, r.peligro, r.suelo, r.rondas), (True, 4, 11, 1))

    def test_mayoria_de_peligro_se_repite_3_rondas_y_no_es_seguro(self):
        r = suelo_de(PerroFalso(secuencia(ronda(9, 6) * 5))).comprobar()
        self.assertEqual((r.seguro, r.peligro, r.suelo, r.rondas), (False, 9, 6, 3))

    def test_alerta_que_se_resuelve_en_la_ronda_2_es_seguro(self):
        r = suelo_de(PerroFalso(secuencia(ronda(9, 6) + ronda(0, 15)))).comprobar()
        self.assertEqual((r.seguro, r.rondas), (True, 2))

    def test_lecturas_invalidas_son_peligro(self):
        for invalido in (-1, 0, None, float("inf"), float("nan")):
            r = suelo_de(PerroFalso(lambda v=invalido: v)).comprobar()
            self.assertFalse(r.seguro, invalido)
            self.assertEqual(r.peligro, 15, invalido)

    def test_empate_cuenta_como_seguro_igual_que_el_script_original(self):
        """Caracterización del original (`peligro <= suelo`): 15 lecturas EXACTAMENTE a 20 cm no son peligro."""
        r = suelo_de(PerroFalso(lambda: 20.0)).comprobar()
        self.assertEqual((r.seguro, r.peligro, r.suelo), (True, 0, 0))

    def test_siempre_deja_al_robot_de_pie_con_la_cabeza_al_frente(self):
        for lecturas in (ronda(0, 15), ronda(15, 0) * 5):
            p = PerroFalso(secuencia(lecturas))
            suelo_de(p).comprobar()
            self.assertEqual(p.llamadas[-1][0:2], ("head", 0))
            self.assertIn(("accion", "stand", None), p.llamadas)
            self.assertEqual(p.pitch, 0)

    def test_si_el_sensor_falla_no_lanza_no_es_seguro_y_recupera_la_postura(self):
        p = PerroFalso(lambda: 10.0, roto=True)
        r = suelo_de(p).comprobar()
        self.assertFalse(r.seguro)
        self.assertIn("error: OSError", r.motivo)
        self.assertEqual(p.pitch, 0)

    def test_cancelar_corta_y_no_es_seguro(self):
        p = PerroFalso(secuencia(ronda(0, 15)))
        n = [0]

        def cancelado():
            n[0] += 1
            return n[0] > 3
        r = suelo_de(p).comprobar(cancelado)
        self.assertFalse(r.seguro)
        self.assertEqual(r.motivo, "cancelado")
        self.assertEqual(p.pitch, 0)

    def test_patrulla_y_ejecutor_comparten_la_misma_funcion(self):
        import tests.test_patrulla as tp
        self.assertIs(tp.pt.contar_lecturas_suelo, su.contar_lecturas_suelo)
        self.assertIs(tp.pt.calcular_posturas, su.calcular_posturas)


class SueloFalso:
    def __init__(self, resultados, registro=None, al_comprobar=None):
        self.resultados, self.n, self.registro, self.al_comprobar = list(resultados), 0, registro, al_comprobar

    def comprobar(self, cancelado=None):
        self.n += 1
        if self.registro is not None:
            self.registro.append("suelo")
        if self.al_comprobar:
            self.al_comprobar()
        return self.resultados.pop(0) if self.resultados else ResultadoSuelo(True, 0, 15, 1, "ok")


SEGURO = ResultadoSuelo(True, 0, 15, 1, "peligro=0, suelo=15")
PELIGRO = ResultadoSuelo(False, 15, 0, 3, "peligro=15 contra suelo=0 tras 3 rondas")


class Registrador(AdaptadorSim):
    def __init__(self, registro, **kw):
        super().__init__(**kw)
        self.registro = registro

    def hacer(self, accion, pasos, velocidad):
        self.registro.append(f"hacer({accion},{pasos})")
        super().hacer(accion, pasos, velocidad)


def ejecutor(suelo, obstaculo=100.0, adp=None, registro=None):
    est = Estado(obstacle_cm=obstaculo, postura="de_pie")
    adp = adp or Registrador(registro if registro is not None else [], obstaculo_cm=obstaculo)
    return Ejecutor(CAT, adp, lambda: est, suelo=suelo), adp


def avanzar(ej, pasos=3, comando="avanzar"):
    return ej.ejecutar(Plan("a", acciones=[Accion(comando, {"pasos": pasos} if comando == "avanzar" else {})]))


class TestEjecutorConSuelo(unittest.TestCase):
    def test_un_avanzar_de_3_pasos_se_da_de_uno_en_uno_con_el_suelo_antes_de_cada_uno(self):
        reg = []
        ej, adp = ejecutor(SueloFalso([], reg), registro=reg)
        res = avanzar(ej, 3)
        self.assertEqual(reg, ["suelo", "hacer(forward,1)"] * 3)
        self.assertEqual(res, {"ejecutadas": ["avanzar"], "rechazo": None})

    def test_peligro_en_el_primer_paso_no_mueve_el_robot(self):
        reg = []
        ej, adp = ejecutor(SueloFalso([PELIGRO], reg), registro=reg)
        res = avanzar(ej, 3)
        self.assertEqual([x for x in reg if x.startswith("hacer")], [])
        self.assertEqual(res["ejecutadas"], [])
        self.assertIn("avanzar: suelo (", res["rechazo"])
        self.assertIn("tras 0 de 3 pasos", res["rechazo"])
        self.assertIn(("parar",), adp.llamadas)

    def test_peligro_en_el_segundo_paso_corta_y_dice_cuantos_se_dieron(self):
        reg = []
        ej, adp = ejecutor(SueloFalso([SEGURO, PELIGRO], reg), registro=reg)
        res = avanzar(ej, 3)
        self.assertEqual([x for x in reg if x.startswith("hacer")], ["hacer(forward,1)"])
        self.assertEqual(res["ejecutadas"], ["avanzar(1/3)"])
        self.assertIn("tras 1 de 3 pasos", res["rechazo"])

    def test_se_informa_como_rechazado(self):
        ej, _ = ejecutor(SueloFalso([PELIGRO]))
        res = avanzar(ej, 2)
        self.assertEqual(estado_final("reglas", ["avanzar"], res), "rechazado")

    def test_solo_avanzar_mira_el_suelo(self):
        for comando in ("retroceder", "sentarse", "mover_cola", "levantarse"):
            reg = []
            suelo = SueloFalso([PELIGRO] * 5, reg)
            ej, _ = ejecutor(suelo, registro=reg)
            res = avanzar(ej, comando=comando)
            self.assertEqual(suelo.n, 0, comando)
            self.assertIsNone(res["rechazo"], comando)

    def test_sin_suelo_todo_sigue_como_antes_una_sola_llamada(self):
        reg = []
        ej, _ = ejecutor(None, registro=reg)
        avanzar(ej, 3)
        self.assertEqual(reg, ["hacer(forward,3)"])

    def test_desde_el_segundo_paso_vuelve_a_medir_el_obstaculo(self):
        lecturas = iter([100.0, 100.0, 10.0, 10.0])        # validar, paso 2, paso 3

        class Adp(Registrador):
            def leer_obstaculo_cm(self):
                return next(lecturas, 10.0)
        reg = []
        est = Estado(obstacle_cm=100.0, postura="de_pie")
        ej = Ejecutor(CAT, Adp(reg), lambda: est, suelo=SueloFalso([], reg))
        res = avanzar(ej, 3)
        self.assertEqual([x for x in reg if x.startswith("hacer")], ["hacer(forward,1)", "hacer(forward,1)"])
        self.assertIn("seguridad", res["rechazo"])
        self.assertIn("tras 2 de 3 pasos", res["rechazo"])
        self.assertEqual(res["ejecutadas"], ["avanzar(2/3)"])

    def test_parar_durante_la_comprobacion_impide_el_paso(self):
        reg = []
        caja = {}
        suelo = SueloFalso([], reg, al_comprobar=lambda: caja["ej"].parar())     # «para» mientras mira el suelo
        ej, adp = ejecutor(suelo, registro=reg)
        caja["ej"] = ej
        res = avanzar(ej, 3)
        self.assertEqual([x for x in reg if x.startswith("hacer")], [])
        self.assertEqual(res["rechazo"], "interrumpido por parada")

    def test_camino_real_con_adaptador_pidog_y_suelo_pidog(self):
        """Ejecutor + AdaptadorPidog + SueloPidog sobre un Pidog simulado: 2 pasos de 1, cada uno tras mirar el suelo."""
        perro = PerroFalso(secuencia(ronda(0, 15) * 4))
        est = Estado(obstacle_cm=None, postura="de_pie")
        adp = AdaptadorPidog(perro, dormir=lambda s: None)
        ej = Ejecutor(CAT, adp, lambda: est, suelo=suelo_de(perro))
        est.obstacle_cm = 100.0
        res = ej.ejecutar(Plan("a", acciones=[Accion("avanzar", {"pasos": 2})]))
        self.assertEqual(res["rechazo"], None)
        pasos = [l for l in perro.llamadas if l[0] == "accion" and l[1] == "forward"]
        self.assertEqual([l[2] for l in pasos], [1, 1])
        # y antes de cada paso se bajó la cabeza a -41
        cabezas = [l[1] for l in perro.llamadas if l[0] == "head"]
        self.assertEqual(cabezas.count(-41), 2)

    def test_camino_real_borde_delante_no_da_ni_un_paso(self):
        perro = PerroFalso(secuencia(ronda(15, 0) * 6))          # el suelo «no aparece»: peligro en todas las rondas
        est = Estado(obstacle_cm=100.0, postura="de_pie")
        ej = Ejecutor(CAT, AdaptadorPidog(perro, dormir=lambda s: None), lambda: est, suelo=suelo_de(perro))
        res = ej.ejecutar(Plan("a", acciones=[Accion("avanzar", {"pasos": 3})]))
        self.assertEqual([l for l in perro.llamadas if l[0] == "accion" and l[1] == "forward"], [])
        self.assertIn("suelo", res["rechazo"])


if __name__ == "__main__":
    unittest.main()
