"""Cámara cuando el sensor hacia abajo no da NINGUNA lectura válida (comprobación de suelo), en SueloPidog, en el
Ejecutor del asistente (camino real: AdaptadorPidog + SueloPidog + Vision real + Panel) y en la patrulla."""
import json
import unittest
from unittest import mock

import robot_voz.suelo as su
from robot_voz.ejecutor import AdaptadorPidog, Ejecutor
from robot_voz.estado import Estado
from robot_voz.planner import Accion, Plan
from robot_voz.rag import cargar_catalogo
from robot_voz.suelo import MEDIDA_SUELO, SueloPidog, contar_lecturas_suelo
from robot_voz.vision import Vision, Veredicto, con_medida, texto_medida
from tests.test_suelo import PerroFalso, ronda, secuencia, suelo_de

CAT = cargar_catalogo()
SIN_ECO = lambda: -1                                    # noqa: E731  lectura inválida del sensor


class Camara:
    """Camara falsa de robot_voz.vision.Vision."""

    def capturar_jpeg(self):
        return b"jpeg"


class ClienteFalso:
    """Cliente de visión falso: apunta los prompts y responde con la escena pedida."""

    def __init__(self, escena="clear"):
        self.escena, self.prompts = escena, []

    def pedir(self, jpeg, prompt=None, esquema=None, timeout=None):
        self.prompts.append(prompt)
        return json.dumps({"scene": self.escena})


class VisionFalsa:
    def __init__(self, clase="suelo_libre", excepcion=None):
        self.clase, self.excepcion, self.medidas = clase, excepcion, []

    def mirar(self, medida=""):
        self.medidas.append(medida)
        if self.excepcion:
            raise self.excepcion
        return Veredicto(self.clase, 0.5, "")


class PanelFalso:
    def __init__(self):
        self.externo = []

    def local_ai(self, *a, **k): ...

    def external_ai(self, resultado, estado, **extra):
        self.externo.append((resultado, estado, extra))


class Camaras:
    """Función cámara para SueloPidog: apunta cómo estaba el robot cuando se la llamó."""

    def __init__(self, perro, permite=True, excepcion=None):
        self.perro, self.permite, self.excepcion, self.estados = perro, permite, excepcion, []

    def __call__(self):
        self.estados.append((self.perro.pitch, ("accion", "stand", None) in self.perro.llamadas))
        if self.excepcion:
            raise self.excepcion
        return self.permite, "libre" if self.permite else "no confirma"


class TestVotos(unittest.TestCase):
    def cuenta(self, lecturas):
        perro = PerroFalso(secuencia(lecturas))
        perro.pitch = -41                               # con la cabeza hacia abajo es cuando lee la secuencia
        return contar_lecturas_suelo(perro, dormir=lambda s: None, imprimir=lambda *a, **k: None, detalle=False)

    def test_sigue_desempaquetandose_en_dos_y_cuenta_las_validas(self):
        v = self.cuenta([30.0] * 5 + [10.0] * 3 + [20.0] * 2 + [-1] * 3 + [None] * 2)
        peligro, suelo = v
        self.assertEqual((peligro, suelo, v.validas), (5 + 5, 3, 10))        # 5 >20, 3 <20, 2 =20; 5 inválidas

    def test_ninguna_valida(self):
        for invalido in (-1, 0, None, float("inf"), float("nan")):
            self.assertEqual(self.cuenta([invalido] * 15).validas, 0, invalido)

    def test_todas_validas_aunque_sean_exactamente_20(self):
        self.assertEqual(self.cuenta([20.0] * 15).validas, 15)


class TestSueloPidogConCamara(unittest.TestCase):
    def comprobar(self, lecturas, camara, **kw):
        perro = PerroFalso(secuencia(lecturas))
        if camara is not None:
            camara = camara(perro)
        return perro, camara, suelo_de(perro).comprobar(camara=camara, **kw)

    def test_sin_ninguna_lectura_valida_decide_la_camara_y_si_dice_libre_es_seguro(self):
        perro, cam, r = self.comprobar([-1] * 15, lambda p: Camaras(p, True))
        self.assertTrue(r.seguro)
        self.assertEqual(len(cam.estados), 1)
        self.assertEqual(r.rondas, 1)
        self.assertIn("sin eco al mirar abajo; cámara: libre", r.motivo)

    def test_la_camara_se_consulta_de_pie_y_con_la_cabeza_al_frente(self):
        perro, cam, r = self.comprobar([-1] * 15, lambda p: Camaras(p, True))
        self.assertEqual(cam.estados, [(0, True)])          # pitch 0 (no -41) y ya se había puesto de pie
        self.assertEqual(perro.llamadas.count(("accion", "stand", None)), 1)      # sin levantarse dos veces

    def test_la_camara_dice_que_no_no_es_seguro(self):
        perro, cam, r = self.comprobar([-1] * 15, lambda p: Camaras(p, False))
        self.assertFalse(r.seguro)
        self.assertEqual(len(cam.estados), 1)
        self.assertEqual(r.rondas, 1)                       # no se repiten rondas: decide la cámara
        self.assertEqual(perro.pitch, 0)

    def test_la_camara_lanza_no_es_seguro_y_no_lanza(self):
        perro, cam, r = self.comprobar([-1] * 15, lambda p: Camaras(p, True, excepcion=RuntimeError("x")))
        self.assertFalse(r.seguro)
        self.assertIn("error: RuntimeError", r.motivo)

    def test_sin_camara_el_comportamiento_es_el_de_siempre(self):
        perro, _, r = self.comprobar([-1] * 15, None)
        self.assertFalse(r.seguro)
        self.assertEqual((r.rondas, r.peligro, r.suelo), (3, 15, 0))

    def test_con_alguna_lectura_valida_la_camara_ni_se_consulta_y_manda_la_mayoria(self):
        # 1 válida (<20) y 14 inválidas: peligro 14 > suelo 1 -> no seguro, y SIN cámara
        perro, cam, r = self.comprobar(([10.0] + [-1] * 14) * 5, lambda p: Camaras(p, True))
        self.assertEqual(cam.estados, [])
        self.assertFalse(r.seguro)
        self.assertEqual(r.rondas, 3)

    def test_con_mayoria_de_suelo_valido_es_seguro_sin_camara(self):
        perro, cam, r = self.comprobar([10.0] * 14 + [-1], lambda p: Camaras(p, False))
        self.assertEqual(cam.estados, [])
        self.assertTrue(r.seguro)

    def test_si_la_ronda_2_se_queda_sin_eco_decide_la_camara_en_esa_ronda(self):
        perro, cam, r = self.comprobar(ronda(9, 6) + [-1] * 15, lambda p: Camaras(p, True))
        self.assertEqual(len(cam.estados), 1)
        self.assertEqual((r.seguro, r.rondas), (True, 2))

    def test_si_se_cancela_no_se_consulta_la_camara(self):
        perro, cam, r = self.comprobar([-1] * 15, lambda p: Camaras(p, True), cancelado=lambda: True)
        self.assertEqual(cam.estados, [])
        self.assertFalse(r.seguro)
        self.assertEqual(r.motivo, "cancelado")

    def test_un_permiso_que_no_es_un_booleano_verdadero_no_se_cuela(self):
        for falso in (False, 0, None, ""):
            perro, cam, r = self.comprobar([-1] * 15, lambda p, f=falso: Camaras(p, f))
            self.assertFalse(r.seguro, repr(falso))


def ejecutor(perro, vision, panel=None, eco_frontal=100.0, enviar_medida=True, **kw):
    est = Estado(obstacle_cm=eco_frontal, postura="de_pie")
    return Ejecutor(CAT, AdaptadorPidog(perro, dormir=lambda s: None), lambda: est, vision=vision, panel=panel,
                    enviar_medida=enviar_medida, suelo=suelo_de(perro), **kw)


def avanzar(ej, pasos=2):
    return ej.ejecutar(Plan("a", acciones=[Accion("avanzar", {"pasos": pasos})]))


def pasos_dados(perro):
    return len([l for l in perro.llamadas if l[0] == "accion" and l[1] == "forward"])


class TestEjecutorCaminoReal(unittest.TestCase):
    """Ejecutor + AdaptadorPidog + SueloPidog + Vision REAL (cámara y cliente falsos) + panel."""

    def montar(self, escena="clear", frente=lambda: 100.0, **kw):
        perro = PerroFalso(SIN_ECO, frente=frente)
        cliente = ClienteFalso(escena)
        vision = Vision(Camara(), cliente, limite_s=6.0)
        panel = PanelFalso()
        return perro, cliente, panel, ejecutor(perro, vision, panel, **kw)

    def test_suelo_sin_eco_y_cama_ve_suelo_libre_anda_los_pasos_pedidos(self):
        perro, cliente, panel, ej = self.montar("clear")
        res = avanzar(ej, 2)
        self.assertIsNone(res["rechazo"])
        self.assertEqual(pasos_dados(perro), 2)
        self.assertEqual(len(cliente.prompts), 2)                  # una consulta por cada paso (suelo sin eco)

    def test_la_consulta_lleva_el_texto_de_que_no_hubo_eco_hacia_abajo(self):
        perro, cliente, panel, ej = self.montar("clear")
        avanzar(ej, 1)
        self.assertEqual(cliente.prompts[0], con_medida(cliente.prompts[0].split("\n", 1)[1], MEDIDA_SUELO))
        self.assertIn("pointing down at the floor", cliente.prompts[0])
        self.assertLessEqual(len(MEDIDA_SUELO), 80)                 # con_medida recorta a 80: no se pierde nada

    def test_el_panel_recibe_pensando_y_el_resultado_marcados_como_del_suelo(self):
        perro, cliente, panel, ej = self.montar("clear")
        avanzar(ej, 1)
        self.assertEqual([(r, s) for r, s, _ in panel.externo], [("", "pensando"), ("libre", "completado")])
        self.assertTrue(all(extra.get("origen") == "suelo" for _, _, extra in panel.externo))

    def test_cada_veredicto_no_libre_deniega_sin_dar_ni_un_paso(self):
        for escena in ("obstacle", "drop_edge", "unsure"):
            perro, cliente, panel, ej = self.montar(escena)
            res = avanzar(ej, 3)
            self.assertEqual(pasos_dados(perro), 0, escena)
            self.assertIn("suelo (sin eco al mirar abajo; cámara:", res["rechazo"], escena)
            self.assertIn("tras 0 de 3 pasos", res["rechazo"], escena)
        self.assertEqual(panel.externo[-1][:2], ("no_seguro", "completado"))

    def test_cliente_roto_o_lento_deniega_y_se_informa_como_error(self):
        perro = PerroFalso(SIN_ECO)

        class Roto(ClienteFalso):
            def pedir(self, *a, **k):
                raise OSError("sin red")
        panel = PanelFalso()
        ej = ejecutor(perro, Vision(Camara(), Roto(), 6.0), panel)
        res = avanzar(ej, 2)
        self.assertEqual(pasos_dados(perro), 0)
        self.assertIn("modelo:", res["rechazo"])
        self.assertEqual(panel.externo[-1][1], "error")

    def test_camara_que_lanza_deniega(self):
        perro = PerroFalso(SIN_ECO)
        ej = ejecutor(perro, VisionFalsa(excepcion=RuntimeError("x")), PanelFalso())
        res = avanzar(ej, 1)
        self.assertEqual(pasos_dados(perro), 0)
        self.assertIn("error: RuntimeError", res["rechazo"])

    def test_con_lecturas_validas_hacia_abajo_la_camara_no_se_consulta(self):
        perro = PerroFalso(secuencia(ronda(0, 15) * 4))
        vision = VisionFalsa()
        res = avanzar(ejecutor(perro, vision, PanelFalso()), 2)
        self.assertEqual(vision.medidas, [])
        self.assertIsNone(res["rechazo"])
        self.assertEqual(pasos_dados(perro), 2)

    def test_sin_vision_el_suelo_sin_eco_sigue_denegando(self):
        perro = PerroFalso(SIN_ECO)
        res = avanzar(ejecutor(perro, None), 2)
        self.assertEqual(pasos_dados(perro), 0)
        self.assertIn("peligro=15 contra suelo=0 tras 3 rondas", res["rechazo"])

    def test_sin_eco_delante_Y_sin_eco_abajo_se_consulta_dos_veces_con_dos_textos(self):
        vision = VisionFalsa()
        perro = PerroFalso(SIN_ECO, frente=SIN_ECO)
        res = avanzar(ejecutor(perro, vision, PanelFalso(), eco_frontal=None), 1)
        self.assertEqual(vision.medidas, [texto_medida(None), MEDIDA_SUELO])
        self.assertEqual(pasos_dados(perro), 1, res)

    def test_enviar_medida_no_manda_el_texto_tambien_en_el_suelo(self):
        vision = VisionFalsa()
        avanzar(ejecutor(PerroFalso(SIN_ECO), vision, PanelFalso(), enviar_medida=False), 1)
        self.assertEqual(vision.medidas, [""])

    def test_solo_avanzar_mira_el_suelo_con_o_sin_camara(self):
        for comando in ("retroceder", "sentarse", "mover_cola"):
            vision = VisionFalsa()
            ej = ejecutor(PerroFalso(SIN_ECO), vision, PanelFalso())
            res = ej.ejecutar(Plan("a", acciones=[Accion(comando, {})]))
            self.assertIsNone(res["rechazo"], comando)
            self.assertEqual(vision.medidas, [], comando)

    def test_parar_mientras_se_consulta_la_camara_impide_el_paso(self):
        perro = PerroFalso(SIN_ECO)
        caja = {}

        class Vparada(VisionFalsa):
            def mirar(self, medida=""):
                caja["ej"].parar()
                return Veredicto("suelo_libre", 0.1, "")
        ej = ejecutor(perro, Vparada(), PanelFalso())
        caja["ej"] = ej
        res = avanzar(ej, 2)
        self.assertEqual(pasos_dados(perro), 0)
        self.assertEqual(res["rechazo"], "interrumpido por parada")


# ---------------------------------------------------------------- patrulla
import tests.test_patrulla as tp  # noqa: E402  (simula pidog antes de importar patrulla)
from robot_voz.guardia import PatrullaBloqueada  # noqa: E402


class VisionPatrulla(tp.VisionFalsa):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.medidas = []

    def mirar(self, medida=""):
        self.medidas.append(medida)
        return super().mirar(medida)


class TestPatrulla(tp.Base):
    def test_sin_eco_abajo_y_camara_libre_da_el_paso(self):
        perro = tp.PerroFalso(lambda: 100.0, suelo=SIN_ECO)
        vision = VisionPatrulla("suelo_libre")
        self.correr(perro, vision)
        self.assertEqual(perro.pasos_dados(), 1)
        self.assertEqual(vision.medidas, [MEDIDA_SUELO])             # el frente tuvo eco: solo la del suelo

    def test_la_camara_mira_al_frente_y_de_pie(self):
        perro = tp.PerroFalso(lambda: 100.0, suelo=SIN_ECO)

        class V(VisionPatrulla):
            def mirar(s, medida=""):
                s.estado = (perro.pitch, ("do_action", "stand") in perro.llamadas)
                return super().mirar(medida)
        vision = V("suelo_libre")
        self.correr(perro, vision)
        self.assertEqual(vision.estado, (0, True))

    def test_la_camara_no_confirma_bloquea_sin_dar_pasos(self):
        for clase in ("obstaculo", "borde", "no_seguro"):
            perro = tp.PerroFalso(lambda: 100.0, suelo=SIN_ECO)
            vision = VisionPatrulla(clase)
            with self.assertRaises(PatrullaBloqueada) as cm:
                self.correr(perro, vision)
            self.assertEqual(perro.pasos_dados(), 0, clase)
            self.assertIn("la cámara no confirma suelo libre", str(cm.exception), clase)
            self.assertEqual(len(vision.medidas), 1, clase)

    def test_camara_que_lanza_bloquea(self):
        perro = tp.PerroFalso(lambda: 100.0, suelo=SIN_ECO)
        with self.assertRaises(PatrullaBloqueada):
            self.correr(perro, VisionPatrulla(excepcion=RuntimeError("x")))
        self.assertEqual(perro.pasos_dados(), 0)

    def test_con_alguna_lectura_valida_la_camara_no_se_consulta(self):
        perro = tp.PerroFalso(lambda: 100.0, suelo=secuencia(([10.0] + [-1] * 14) * 5))
        vision = VisionPatrulla("suelo_libre")
        with self.assertRaises(PatrullaBloqueada):                  # mayoría de peligro, como siempre
            self.correr(perro, vision)
        self.assertEqual(vision.medidas, [])

    def test_sin_vision_sigue_bloqueando(self):
        perro = tp.PerroFalso(lambda: 100.0, suelo=SIN_ECO)
        with self.assertRaises(PatrullaBloqueada):
            self.correr(perro, None)
        self.assertEqual(perro.pasos_dados(), 0)

    def test_tras_la_camara_el_barrido_vuelve_a_su_sitio(self):
        perro = tp.PerroFalso(lambda: 100.0, suelo=SIN_ECO)
        self.barrido.angulo = 20
        self.correr(perro, VisionPatrulla("suelo_libre"))
        cabezas = [l[1][0] for l in perro.llamadas if l[0] == "head_move"]
        self.assertIn([20, 0, 0], cabezas)                          # recuperar_postura_de_marcha


if __name__ == "__main__":
    unittest.main()
