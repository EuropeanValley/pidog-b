#!/usr/bin/env python3
"""Asistente de órdenes para PiDog. Ejemplos:

  python3 asistente.py --sim --texto                      # escribes órdenes; robot simulado
  python3 asistente.py --texto                            # escribes órdenes; robot REAL
  python3 asistente.py --voz --modelo-voz ~/vosk-es       # por voz; robot REAL
  python3 asistente.py --voz --modelo-voz ~/vosk-es --llm qwen2.5:3b --palabra-clave doggo

Con --llm usa un modelo local (Ollama en 127.0.0.1); si falla, cae al modo reglas.
Una orden ambigua entre dos comandos («gira») se PREGUNTA en pantalla; la frase siguiente es la respuesta (--aclaracion-s).
"""
import argparse
import json
import sys
import threading
import time

from robot_voz.aclaracion import Aclaracion
from robot_voz.leds import Leds
from robot_voz.panel import Panel, PanelNulo, enlace_registro
from robot_voz.registro import Registro
from robot_voz.ejecutor import AdaptadorPidog, AdaptadorSim, Ejecutor
from robot_voz.estado import Estado
from robot_voz.planner import ClienteLLM, Plan, PlanificadorHibrido, PlanificadorLLM, PlanificadorReglas, es_parada
from robot_voz.rag import Recuperador, cargar_catalogo
from robot_voz.suelo import SueloPidog
from robot_voz.texto import palabras
from robot_voz.vision import CamaraPicamera2, ClienteVision, ClienteVisionAnthropic, construir_vision


def quitar_palabra_clave(texto: str, clave: str | None) -> str | None:
    """Con palabra clave, solo se atiende lo que empieza por ella. Devuelve el resto o None."""
    if not clave:
        return texto
    p = palabras(texto)
    if p and p[0] == clave.lower():
        return " ".join(p[1:])
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sim", action="store_true", help="robot simulado (no toca el hardware)")
    ap.add_argument("--texto", action="store_true", help="órdenes escritas por teclado")
    ap.add_argument("--voz", action="store_true", help="órdenes por micrófono (Vosk)")
    ap.add_argument("--modelo-voz", help="carpeta del modelo Vosk en español")
    ap.add_argument("--palabra-clave", help="solo atiende frases que empiecen por esta palabra (la parada funciona siempre)")
    ap.add_argument("--llm", help="nombre del modelo local en Ollama (p. ej. qwen2.5:3b); sin esto, modo reglas")
    ap.add_argument("--llm-modo", default="hibrido", choices=["hibrido", "solo"],
                    help="hibrido: reglas primero y LLM solo si no entienden (por defecto); solo: todo pasa por el LLM")
    ap.add_argument("--llm-url", default="http://127.0.0.1:11434")
    ap.add_argument("--llm-backend", default="ollama", choices=["ollama", "openai"])
    ap.add_argument("--vision", help="modelo de visión local en Ollama (p. ej. moondream): si el ultrasonido no da eco, "
                                     "mira con la cámara; solo «suelo libre» permite andar. Solo con robot real")
    ap.add_argument("--vision-backend", default="ollama", choices=["ollama", "anthropic"],
                    help="ollama: modelo local; anthropic: API en la nube (clave en ANTHROPIC_API_KEY; la imagen SALE de la Pi)")
    ap.add_argument("--vision-url", help="Ollama de visión en OTRO equipo, p. ej. http://192.168.1.50:11434 "
                                         "(por defecto, el mismo que --llm-url)")
    ap.add_argument("--vision-metodo", default="una_pregunta", choices=["una_pregunta", "tres_preguntas"],
                    help="tres_preguntas: tres preguntas sí/no + regla fija (solo Ollama; triplica las consultas)")
    ap.add_argument("--vision-medida", default="si", choices=["si", "no"],
                    help="si (reto): el texto de la consulta incluye lo que midió el ultrasonido (sin eco)")
    ap.add_argument("--vision-limite-s", type=float, default=6.0,
                    help="segundos máximos para la respuesta de la cámara; si tarda más, se deniega")
    ap.add_argument("--suelo", default="si", choices=["si", "no"],
                    help="si: antes de CADA paso de «avanzar» comprueba el suelo (borde) con el ultrasonido hacia abajo, "
                         "como la patrulla del equipo. Solo con robot real")
    ap.add_argument("--panel", help="URL base del panel del reto, p. ej. http://10.150.9.45:8050 : envía local_ai y "
                                    "external_ai (solo informa; nunca controla el robot). Sin esto no se envía nada")
    ap.add_argument("--panel-log", default="panel_log.jsonl", help="cada envío al panel, con respuesta y tiempo")
    ap.add_argument("--panel-timeout-s", type=float, default=2.0)
    ap.add_argument("--aclaracion-s", type=float, default=15.0,
                    help="ante una orden ambigua entre dos comandos («gira») pregunta cuál, y espera la respuesta este "
                         "tiempo; 0 = no preguntar (se rechaza). Una sola pregunta por orden; sin LLM")
    ap.add_argument("--obstaculo-min", type=float, default=25.0, help="cm; valor de ejemplo, lo fija el equipo")
    ap.add_argument("--log", default="asistente_log.jsonl")
    ap.add_argument("--log-max-kb", type=float, default=512.0,
                    help="al alcanzar este tamaño el log se SOBRESCRIBE y empieza de cero, sin copia (0 = sin límite)")
    a = ap.parse_args()
    if a.texto == a.voz:
        ap.error("elige exactamente uno: --texto o --voz")
    if a.vision_metodo == "tres_preguntas" and a.vision_backend != "ollama":
        ap.error("--vision-metodo tres_preguntas solo funciona con --vision-backend ollama")
    if a.vision and a.sim:
        ap.error("--vision necesita el robot real (no hay cámara en --sim)")

    catalogo = cargar_catalogo()
    rec = Recuperador(catalogo)
    reglas = PlanificadorReglas(rec)
    planificador = reglas
    if a.llm:
        cliente = ClienteLLM(a.llm_url, a.llm, a.llm_backend)
        try:
            print(f"Cargando {a.llm} en memoria (la primera vez puede tardar)...")
            print(f"  LLM listo en {cliente.calentar():.1f} s")
        except Exception as e:
            print(f"AVISO: el LLM no responde ({type(e).__name__}: {e}). Cada orden intentará el LLM y, si falla, usará reglas.")
        llm = PlanificadorLLM(rec, cliente, respaldo=reglas)
        planificador = llm if a.llm_modo == "solo" else PlanificadorHibrido(reglas, llm)

    dog = None
    if a.sim:
        adp = AdaptadorSim(duracion_s=0.3)
    else:
        from pidog import Pidog
        dog = Pidog()
        adp = AdaptadorPidog(dog)
    vision = None
    if a.vision:
        try:
            camara = CamaraPicamera2()

            def cliente_vision(timeout):
                if a.vision_backend == "anthropic":
                    return ClienteVisionAnthropic(a.vision, timeout=timeout)
                return ClienteVision(a.vision_url or a.llm_url, a.vision, timeout=timeout)
            vision = construir_vision(a.vision_metodo, camara, cliente_vision(a.vision_limite_s), a.vision_limite_s)
            print(f"Probando el modelo de visión {a.vision} ({a.vision_backend}); si es local, la primera vez tarda...")
            v = construir_vision(a.vision_metodo, camara, cliente_vision(180.0), 180.0).mirar()
            print(f"  prueba con la cámara: {v}")
            if v.clase == "no_seguro" and v.motivo:
                print("  AVISO: la prueba falló; sin eco del ultrasonido se denegará el movimiento.")
        except Exception as e:
            print(f"AVISO: la visión no está disponible ({type(e).__name__}: {e}). "
                  "Sin eco del ultrasonido se denegará el movimiento.")
            vision = None
    if dog is not None:
        d0 = adp.esperar_sensor()
        print(f"Sensor de distancia: {d0} cm" if d0 else
              "AVISO: el sensor de distancia no da lectura válida; " +
              ("se consultará la cámara para cada movimiento." if vision else "no se permitirá andar."))
    estado = Estado(obstacle_cm=adp.leer_obstaculo_cm(), minimum_obstacle_cm=a.obstaculo_min)
    panel = (Panel(a.panel, timeout_s=a.panel_timeout_s, ruta_log=a.panel_log, log_max_bytes=int(a.log_max_kb * 1024))
             if a.panel else PanelNulo())
    ejecutor = Ejecutor(catalogo, adp, lambda: estado, vision=vision, panel=panel,
                        enviar_medida=a.vision_medida == "si",
                        suelo=SueloPidog(dog) if (dog is not None and a.suelo == "si") else None)
    leds = Leds(dog.rgb_strip if dog is not None else None)

    registro = Registro(a.log, int(a.log_max_kb * 1024), observador=enlace_registro(panel))
    aclaracion = Aclaracion(catalogo, vigencia_s=a.aclaracion_s)

    def atender(texto: str):
        if es_parada(texto):                                    # prioridad absoluta, sin RAG ni LLM
            aclaracion.cancelar()
            ejecutor.parar()
            threading.Thread(target=leds.escuchando, kwargs={"respetar_minimo": False}, daemon=True).start()
            print("PARADA")
            registro.orden(texto, Plan(texto, modo="parada"), {"ejecutadas": ["parar"], "rechazo": None})
            registro.estado("escuchando")
            return
        if ejecutor.ocupado():
            print("(ocupado: solo atiendo 'para' hasta terminar)")
            return
        plan = None
        if aclaracion.hay_pendiente():                          # esta frase es la respuesta a la pregunta
            veredicto, plan, original = aclaracion.responder(texto, reglas)
            registro.aclaracion(veredicto, orden=original, respuesta=texto)
            if veredicto == "cancelada":
                print(f"Orden «{original}» cancelada: «{texto}» no elige una de las opciones. Repite la orden si la quieres.")
                return
            if veredicto == "resuelta":
                texto = f"{original} (respuesta: {texto})"
            else:                                                # caducada: la pregunta ya no vale, esta frase es una orden nueva
                plan = None
        leds.procesando()
        registro.estado("procesando", texto)
        if plan is None:
            plan = planificador.planificar(texto)
        print(f"[{plan.modo}, {plan.latencia_s * 1000:.0f} ms, obstáculo={estado.obstacle_cm}] fuentes: {plan.fuentes[:3]} -> "
              f"{[(x.comando, x.params) for x in plan.acciones] or plan.motivo}")
        pregunta = aclaracion.preguntar(plan)
        if pregunta:                                            # orden ambigua: no se ejecuta nada; se pregunta (solo en pantalla)
            print(pregunta)
            registro.orden(texto, plan, {"ejecutadas": [], "rechazo": plan.motivo})     # el panel ve lo mismo que antes: sin_orden
            registro.aclaracion("pregunta", orden=texto, pregunta=pregunta)
            registro.estado("escuchando")
            leds.escuchando()
            return
        if plan.acciones:
            registro.estado("ejecutando", texto, [x.comando for x in plan.acciones])
        hilo = ejecutor.ejecutar_async(plan)

        def _fin():            # el bucle principal sigue escuchando 'para' mientras el robot actúa
            hilo.join()
            print("resultado:", ejecutor.resultado)
            registro.orden(texto, plan, ejecutor.resultado)     # primero el registro; el LED puede esperar 0,5 s
            registro.estado("escuchando")
            leds.escuchando()
        threading.Thread(target=_fin, daemon=True).start()

    registro.estado("escuchando")
    try:
        if a.texto:
            print("Escribe una orden (Ctrl+D para salir):")
            for linea in sys.stdin:
                t = quitar_palabra_clave(linea.strip(), a.palabra_clave) if not es_parada(linea) else linea.strip()
                if t:
                    atender(t)
                    time.sleep(0.05)
            while ejecutor.ocupado():          # con entrada por tubería, esperar a que acabe lo pendiente
                time.sleep(0.05)
            time.sleep(0.1)
        else:
            from robot_voz.voz import escuchar
            if not a.modelo_voz:
                ap.error("--voz necesita --modelo-voz")
            leds.escuchando(respetar_minimo=False)
            print("Escuchando... (Ctrl+C para salir)")
            parado_parcial = False
            for tipo, texto in escuchar(a.modelo_voz):
                if tipo == "parcial":
                    if es_parada(texto) and not parado_parcial:   # parar sin esperar a que termine la frase
                        parado_parcial = True
                        ejecutor.parar()
                        print("PARADA (parcial)")
                    continue
                parado_parcial = False
                print(f"oído: «{texto}»")
                t = texto if es_parada(texto) else quitar_palabra_clave(texto, a.palabra_clave)
                if t:
                    atender(t)
    except KeyboardInterrupt:
        print()
    finally:
        ejecutor.parar()
        panel.cerrar()
        if vision is not None:
            vision.camara.cerrar()
        if dog is not None:
            dog.close()


if __name__ == "__main__":
    main()
