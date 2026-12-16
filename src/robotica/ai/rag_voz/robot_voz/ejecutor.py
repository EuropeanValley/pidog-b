"""Ejecutor: aplica los pasos validados sobre un adaptador (robot real o simulado).

Antes de CADA paso de movimiento vuelve a leer el estado y a aplicar la regla de seguridad
(el obstáculo puede aparecer entre un paso y el siguiente).
"""
from __future__ import annotations

import statistics
import threading
import time
from typing import Callable, Protocol

from .estado import Estado
from .panel import veredicto_a_panel
from .planner import Accion, Plan
from .rag import Ficha
from .suelo import MEDIDA_SUELO
from .validador import Paso, movimiento_permitido, validar
from .vision import texto_medida


class Adaptador(Protocol):
    def hacer(self, accion: str, pasos: int, velocidad: int) -> None: ...
    def esperar(self) -> None: ...
    def parar(self) -> None: ...
    def leer_obstaculo_cm(self) -> float | None: ...
    # opcional: def senal(self, tipo: str) -> None   ('peligro' | 'avance'); el Ejecutor la usa si existe


class AdaptadorSim:
    """Robot simulado para pruebas: anota qué se le pidió, con una duración opcional por acción."""

    def __init__(self, duracion_s: float = 0.0, obstaculo_cm: float | None = 100.0):
        self.llamadas: list[tuple] = []
        self.duracion_s, self.obstaculo_cm = duracion_s, obstaculo_cm
        self._parar = threading.Event()

    def hacer(self, accion, pasos, velocidad):
        self.llamadas.append(("hacer", accion, pasos, velocidad))
        self._parar.clear()
        self._fin = time.monotonic() + self.duracion_s

    def esperar(self):
        while time.monotonic() < getattr(self, "_fin", 0) and not self._parar.is_set():
            time.sleep(0.005)

    def parar(self):
        self.llamadas.append(("parar",))
        self._parar.set()

    def leer_obstaculo_cm(self):
        return self.obstaculo_cm

    def senal(self, tipo):
        self.llamadas.append(("senal", tipo))


class AdaptadorPidog:
    """Adaptador sobre pidog.Pidog (SIN probar en el robot real todavía)."""

    def __init__(self, dog, acciones_propias: dict | None = None, dormir=time.sleep, reloj=time.monotonic):
        """acciones_propias: {'forward': fn(dog, pasos, velocidad)} para sustituir una acción de la librería
        por la tuya (p. ej. la marcha pausada de marcha_pausada.py). dormir/reloj: solo se cambian en los tests."""
        self.dog = dog
        self.propias = acciones_propias or {}
        self._dormir, self._reloj = dormir, reloj

    def hacer(self, accion, pasos, velocidad):
        if accion in self.propias:
            self.propias[accion](self.dog, pasos, velocidad)
        else:
            self.dog.do_action(accion, step_count=pasos, speed=velocidad)

    def esperar(self):
        self.dog.wait_all_done()

    def parar(self):
        self.dog.body_stop()

    def senal(self, tipo: str) -> None:
        """Luces/ladrido de la patrulla, copiados de examples/3_patrol.py (SIN probar en el robot real)."""
        d = self.dog
        if tipo == "avance":
            d.rgb_strip.set_mode('breath', 'white', bps=0.5)
        elif tipo == "peligro":
            from pidog.preset_actions import bark
            head_yaw = d.head_current_angles[0]
            d.rgb_strip.set_mode('bark', 'red', bps=2)
            d.tail_move([[0]], speed=80)
            d.legs_move([d.legs_angle_calculation([[0, 80], [0, 80], [30, 75], [30, 75]])], speed=70)
            d.wait_all_done()
            time.sleep(0.5)
            bark(d, [head_yaw, 0, 0])

    def leer_obstaculo_cm(self, lecturas: int = 3, intervalo_s: float = 0.1, max_s: float = 1.0):
        """Mediana de `lecturas` lecturas VÁLIDAS (>0), como pide la arquitectura (mediana de 3).

        Una lectura de 0 o negativa es «sin dato» (p. ej. el sensor aún no ha medido). Se reintenta hasta
        `max_s`; si no se consiguen las lecturas válidas, devuelve None y el movimiento se deniega.
        """
        validas, fin = [], self._reloj() + max_s
        while len(validas) < lecturas and self._reloj() < fin:
            d = self.dog.read_distance()
            if d and d > 0:
                validas.append(d)
            if len(validas) < lecturas:
                self._dormir(intervalo_s)
        return statistics.median(validas) if len(validas) >= lecturas else None

    def esperar_sensor(self, max_s: float = 3.0) -> float | None:
        """Al arrancar: espera a que el sensor dé su primera lectura válida."""
        fin = time.monotonic() + max_s
        while time.monotonic() < fin:
            d = self.leer_obstaculo_cm(max_s=0.5)
            if d is not None:
                return d
        return None


class Ejecutor:
    SUELO_FICHAS = {"avanzar"}        # solo se mira el suelo de DELANTE: retroceder y giros no tienen sensor
    MEDIDA_VIGENTE_S = 1.0           # la medida de validar vale para el primer paso si tiene menos de esto
    PATRULLA_MAX_S = 60.0            # tope de una patrulla; se acaba aunque nadie diga «para»
    INTERVALO_PELIGRO_S = 0.2        # cada cuánto relee el sensor mientras espera a que se despeje
    # Valores de examples/3_patrol.py, pedidos explícitamente por el equipo. Solo valen DENTRO de la patrulla.
    PATRULLA_UMBRAL_CM = 15.0        # (el resto de comandos usan estado.minimum_obstacle_cm)
    PATRULLA_PARAMS = {"avanzar": {"pasos": 2, "velocidad": 98},     # se fuerza aquí aunque el catálogo cambie
                       "negar_cabeza": {"pasos": 1, "velocidad": 80},
                       "mover_cola": {"pasos": 5, "velocidad": 99}}

    def __init__(self, catalogo: dict[str, Ficha], adaptador: Adaptador, estado_fn: Callable[[], Estado],
                 vision=None, panel=None, enviar_medida: bool = True, suelo=None, reloj=time.monotonic):
        """vision: objeto con .mirar() -> Veredicto (robot_voz.vision.Vision). Solo se consulta si el ultrasonido no
        da lectura Y el paso es un movimiento; sin él, el comportamiento es el de siempre (sin eco = denegar)."""
        self.catalogo, self.adp, self.estado_fn, self.vision = catalogo, adaptador, estado_fn, vision
        self.suelo = suelo          # SueloPidog | None: comprobación de suelo antes de cada paso de SUELO_FICHAS
        self._reloj = reloj
        self._medida: tuple[float, bool] | None = None      # (cuándo, ¿con cámara?) de la medida hecha al validar
        self.enviar_medida = enviar_medida      # False: la consulta a la cámara va sin el texto del ultrasonido
        self.panel = panel          # robot_voz.panel.Panel | None: solo INFORMA de cada consulta a la cámara
        self._cancelar = threading.Event()
        self._hilo: threading.Thread | None = None

    # parada prioritaria: no pasa por el LLM ni por el validador de movimiento
    def parar(self) -> None:
        self._cancelar.set()
        self.adp.parar()
        self.estado_fn().postura = "desconocida"

    def ocupado(self) -> bool:
        return self._hilo is not None and self._hilo.is_alive()

    def _consultar_camara(self, medida: str, **solo_log) -> tuple[bool, str]:
        """Una consulta a la cámara + su aviso al panel (pensando -> resultado). Devuelve (permite, texto).
        Nunca lanza: un fallo es «no permite». `solo_log` va solo al log del panel."""
        self._panel_externo("", "pensando", **solo_log)
        try:
            v = self.vision.mirar(medida=medida if self.enviar_medida else "")
            resultado, st = veredicto_a_panel(v)
            self._panel_externo(resultado, st, latencia_s=round(v.latencia_s, 3), medida=medida, motivo=v.motivo,
                                **solo_log)
            return bool(v.permite), str(v)
        except Exception as e:                          # la cámara nunca debe poder permitir por un fallo
            self._panel_externo(f"error: {type(e).__name__}", "error", medida=medida, **solo_log)
            return False, f"error: {type(e).__name__}"

    def _medir(self, estado: Estado, movimiento: bool = True) -> None:
        """Lectura fresca del obstáculo; si no hay eco y el paso es un movimiento, consulta la cámara."""
        estado.obstacle_cm = self.adp.leer_obstaculo_cm()
        estado.vision_ok, estado.vision_motivo = False, ""
        if estado.obstacle_cm is None and movimiento and self.vision is not None and not self._cancelar.is_set():
            # aquí siempre «sin eco»: es el único caso en que se mira
            estado.vision_ok, estado.vision_motivo = self._consultar_camara(texto_medida(estado.obstacle_cm))

    def camara_suelo(self) -> tuple[bool, str]:
        """Para SueloPidog.comprobar(camara=...): el sensor hacia abajo no dio NINGUNA lectura válida. Solo
        «suelo libre» permite. Sin cámara o con la parada pulsada, no permite."""
        if self.vision is None or self._cancelar.is_set():
            return False, "sin cámara"
        return self._consultar_camara(MEDIDA_SUELO, origen="suelo")

    def medir(self, estado: Estado, movimiento: bool = True) -> None:
        """Lectura fresca + (si no hay eco y es un movimiento) consulta a la cámara. Rellena `estado`."""
        self._medir(estado, movimiento)

    def _panel_externo(self, resultado: str, status: str, **solo_log) -> None:
        if self.panel is not None:
            try:
                self.panel.external_ai(resultado, status, **solo_log)
            except Exception:                           # informar nunca puede romper ni cambiar la decisión
                pass

    def _es_movimiento(self, plan: Plan) -> bool:
        fichas = [self.catalogo[a.comando] for a in plan.acciones if a.comando in self.catalogo]
        return any(f.movimiento for f in fichas)

    def _ejecutar_pasos(self, pasos: list[Paso]) -> tuple[list[str], str | None]:
        """Ejecuta pasos ya validados. Devuelve (hechas, motivo_de_corte | None)."""
        hechas = []
        for i, paso in enumerate(pasos):
            if self._cancelar.is_set():
                return hechas, "interrumpido por parada"
            estado = self.estado_fn()
            if not self._medida_vigente(i, paso):
                self._medir(estado, paso.ficha.movimiento)
            if not movimiento_permitido(paso.ficha, estado):
                self.adp.parar()
                cam = f", cámara={estado.vision_motivo}" if estado.vision_motivo else ""
                return hechas, f"{paso.ficha.id}: seguridad (obstáculo={estado.obstacle_cm} cm{cam})"
            if paso.ficha.id == "patrullar":
                info = self._patrullar()
                hechas.append(f"patrullar({info})")
                if self._cancelar.is_set():
                    return hechas, "interrumpido por parada"
                continue
            p = paso.params
            if self.suelo is not None and paso.ficha.id in self.SUELO_FICHAS:
                corte = self._caminar_mirando_el_suelo(paso, estado, hechas)
                if corte:
                    return hechas, corte
                estado.postura = paso.ficha.pone_postura or estado.postura
                continue
            self.adp.hacer(paso.ficha.accion, p.get("pasos", 1), p.get("velocidad", 50))
            self.adp.esperar()
            if self._cancelar.is_set():
                return hechas, "interrumpido por parada"
            hechas.append(paso.ficha.id)
            estado.postura = paso.ficha.pone_postura or estado.postura
        return hechas, None

    def _medida_vigente(self, indice: int, paso: Paso) -> bool:
        """¿Vale la medida hecha al validar para ESTE paso? Solo para el primero (misma postura), con menos de
        MEDIDA_VIGENTE_S, y si entonces se consultó la cámara cuando este paso la necesitaría. Se gasta una vez."""
        medida, self._medida = self._medida, None
        if indice != 0 or medida is None:
            return False
        cuando, con_camara = medida
        return self._reloj() - cuando < self.MEDIDA_VIGENTE_S and (con_camara or not paso.ficha.movimiento)

    def _caminar_mirando_el_suelo(self, paso: Paso, estado: Estado, hechas: list[str]) -> str | None:
        """Un `avanzar` de N pasos se da de UNO en UNO; antes de cada uno se comprueba el suelo (y, desde el segundo,
        también el obstáculo y la cámara con una lectura fresca). Devuelve el motivo de corte o None."""
        p, n = paso.params, paso.params.get("pasos", 1)
        for k in range(n):
            if self._cancelar.is_set():
                return "interrumpido por parada"
            if k > 0:
                self._medir(estado, True)
                if not movimiento_permitido(paso.ficha, estado):
                    self.adp.parar()
                    cam = f", cámara={estado.vision_motivo}" if estado.vision_motivo else ""
                    self._cuenta(paso, hechas, k, n)
                    return f"{paso.ficha.id}: seguridad (obstáculo={estado.obstacle_cm} cm{cam}) tras {k} de {n} pasos"
            if self.vision is None:
                r = self.suelo.comprobar(self._cancelar.is_set)
            else:                                       # sin NINGUNA lectura válida hacia abajo decide la cámara
                r = self.suelo.comprobar(self._cancelar.is_set, camara=self.camara_suelo)
            if self._cancelar.is_set():
                self._cuenta(paso, hechas, k, n)
                return "interrumpido por parada"
            if not r.seguro:
                self.adp.parar()
                self._cuenta(paso, hechas, k, n)
                return f"{paso.ficha.id}: suelo ({r.motivo}) tras {k} de {n} pasos"
            self.adp.hacer(paso.ficha.accion, 1, p.get("velocidad", 50))
            self.adp.esperar()
        if self._cancelar.is_set():
            return "interrumpido por parada"
        hechas.append(paso.ficha.id)
        return None

    @staticmethod
    def _cuenta(paso: Paso, hechas: list[str], dados: int, total: int) -> None:
        if dados:
            hechas.append(f"{paso.ficha.id}({dados}/{total})")

    def _senal(self, tipo: str) -> None:
        f = getattr(self.adp, "senal", None)
        if f and not self._cancelar.is_set():
            f(tipo)

    def _patrullar(self) -> str:
        """Patrulla: avanza, mira y mueve la cola; si el obstáculo está cerca (o no hay lectura) se PARA y espera
        a que se despeje. Todo pasa por el validador y la regla de seguridad en cada ciclo.
        Termina con «para», al llegar a PATRULLA_MAX_S, o si el validador rechaza por otro motivo."""
        estado = self.estado_fn()
        umbral_previo = estado.minimum_obstacle_cm
        estado.minimum_obstacle_cm = self.PATRULLA_UMBRAL_CM
        try:
            return self._bucle_patrulla()
        finally:
            estado.minimum_obstacle_cm = umbral_previo

    def _bucle_patrulla(self) -> str:
        t_fin = time.monotonic() + self.PATRULLA_MAX_S
        ciclos = paradas = 0
        en_peligro = False
        motivo = "tiempo máximo"
        ciclo = Plan(texto="patrulla", acciones=[Accion("avanzar"), Accion("negar_cabeza"), Accion("mover_cola")])
        while time.monotonic() < t_fin:
            if self._cancelar.is_set():
                motivo = "parada"
                break
            estado = self.estado_fn()
            self._medir(estado)
            res = validar(ciclo, self.catalogo, estado)
            if res.rechazo and "seguridad" in res.rechazo:      # obstáculo cerca, sin lectura, etc.
                if not en_peligro:
                    en_peligro = True
                    paradas += 1
                    self.adp.parar()
                    self._senal("peligro")
                time.sleep(self.INTERVALO_PELIGRO_S)
                continue
            if res.rechazo:
                motivo = res.rechazo
                break
            en_peligro = False
            self._senal("avance")
            pasos = [Paso(p.ficha, {**p.params, **self.PATRULLA_PARAMS.get(p.ficha.id, {})}, p.automatico)
                     for p in res.pasos]
            _, corte = self._ejecutar_pasos(pasos)
            if corte and "seguridad" in corte:
                en_peligro = True
                paradas += 1
                self._senal("peligro")
                continue
            if corte:
                motivo = "parada"
                break
            ciclos += 1
        return f"{ciclos} ciclos, {paradas} paradas por obstáculo, fin: {motivo}"

    def ejecutar(self, plan: Plan) -> dict:
        estado = self.estado_fn()
        self._medir(estado, self._es_movimiento(plan))          # lectura fresca antes de validar
        res = validar(plan, self.catalogo, estado)
        if res.rechazo:
            return {"ejecutadas": [], "rechazo": res.rechazo}
        if [p.ficha.id for p in res.pasos] == ["parar"]:
            self.parar()
            return {"ejecutadas": ["parar"], "rechazo": None}
        self._cancelar.clear()
        self._medida = (self._reloj(), self._es_movimiento(plan))
        hechas, corte = self._ejecutar_pasos(res.pasos)
        return {"ejecutadas": hechas, "rechazo": corte}

    def ejecutar_async(self, plan: Plan) -> threading.Thread:
        """Ejecuta en un hilo para poder seguir escuchando la palabra de parada."""
        self.resultado = None

        def _run():
            try:
                self.resultado = self.ejecutar(plan)
            except Exception as e:                      # sin esto el resultado quedaba en None y nadie cerraba la orden
                try:
                    self.adp.parar()
                except Exception:
                    pass
                self.resultado = {"ejecutadas": [], "rechazo": f"error: {type(e).__name__}: {str(e)[:150]}"}
        self._hilo = threading.Thread(target=_run, daemon=True)
        self._hilo.start()
        return self._hilo
