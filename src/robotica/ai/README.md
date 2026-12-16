# Órdenes por voz para PiDog con RAG local

Estado: **prototipo probado sin robot** (49 pruebas automáticas). No se ha ejecutado en la Raspberry Pi,
ni con micrófono, ni con un LLM real. Ver «Qué está verificado y qué no».

## Cómo funciona

```
micrófono -> Vosk (STT local) -> texto
   |-- ¿palabra de parada? ----------------------------> PARAR (sin RAG ni LLM, también con parciales)
   v
RAG: recupera las fichas del catálogo más parecidas (datos/catalogo.json)
   v
planificador:  reglas (sin LLM)  |  LLM local con JSON restringido a los ids recuperados
   v   propuesta: [{comando, pasos, velocidad}, ...]   <- la IA solo PROPONE
validador (código determinista): catálogo, tipos, rangos, postura, regla de seguridad
   v
ejecutor -> adaptador -> Pidog.do_action(...)    (re-comprueba obstáculo antes de cada paso)
```

- **El LLM nunca llega al robot.** Ni el cliente ni el planificador reciben el adaptador (hay un test).
- **Lo que no esté en el catálogo no existe**: un comando inventado por el modelo se rechaza.
- Una propuesta con cualquier fallo se rechaza entera (no se ejecuta «la mitad»).
- Antes de andar, si no está de pie, el validador añade `levantarse`. Tras una parada la postura pasa a
  «desconocida» y se vuelve a levantar.
- Cada orden queda en `asistente_log.jsonl` con texto, modo, **fuentes** (fichas usadas), acciones y resultado.

## Órdenes ambiguas: el asistente pregunta

Si las reglas dudan entre **dos comandos** («gira»: ¿izquierda o derecha? «ve»: ¿avanzar o retroceder?), no se rechaza:
se pregunta en pantalla («¿girar izquierda o girar derecha?») y la **frase siguiente** es la respuesta.

- Solo preguntan las reglas. El LLM solo se consulta cuando las reglas no encuentran ningún comando; si tampoco lo ve
  claro, se rechaza (no se pregunta).
- **Una sola pregunta por orden.** Si la respuesta no elige una opción, o lleva una negación («no a la izquierda»),
  la orden se cancela y no se ejecuta nada. «Para» también la cancela.
- La respuesta no ejecuta nada por sí sola: se vuelve a planificar la frase original con esa elección y pasa por el
  validador y la seguridad como cualquier otra orden.
- No se pregunta cuando la ambigüedad es otra cosa («gira la cabeza a la izquierda», parámetro no entendido).
- `--aclaracion-s N`: segundos que vale la respuesta (15 por defecto). `0` desactiva la pregunta y se rechaza como antes.
- Al panel no se envía la pregunta (ver `ESTADOS_DASHBOARD.md`); en el log local queda como `evento: aclaracion`.

## Catálogo (16 comandos)

parar, levantarse, sentarse, tumbarse, tumbarse con patas adelante, avanzar, retroceder, girar izquierda/derecha,
trotar, estirarse, flexiones, dormir, negar/ladear cabeza, mover cola. Cada ficha cita su fuente (la lista de acciones
de `examples/2_function_demonstration.py`). Límites: avanzar/retroceder/girar 1-10 pasos y velocidad 30-90; trotar 1-6 y 30-80.
`dormir` y `flexiones` tienen una postura previa **deducida**, no confirmada en el robot (campo `nota`).

## Uso

```bash
python3 asistente.py --sim --texto                     # sin robot, escribes las órdenes
python3 asistente.py --texto                           # robot real, escribes
python3 asistente.py --voz --modelo-voz ~/vosk-es --palabra-clave doggo
python3 asistente.py --voz --modelo-voz ~/vosk-es --llm qwen2.5:3b --palabra-clave doggo
python3 -m unittest discover -s tests -t .             # pruebas
python3 evaluar.py datos/frases_dev.json               # exactitud del modo reglas
python3 medir.py --llm qwen2.5:3b                      # latencia + filas para docs/ia.md
```

En la Pi: `pip install vosk` (`--break-system-packages`), un modelo Vosk español pequeño y, para el modo LLM,
Ollama con un modelo. **Descárgalos con Internet y luego desconéctalo**: en la prueba, todo debe correr sin red.
Con `--palabra-clave doggo` solo se atiende lo que empiece por «doggo»; **«para» funciona siempre** (recomendado:
si no, las conversaciones de alrededor pueden activar órdenes).

## Presupuesto de memoria (16 GB) — cifras APROXIMADAS, verifícalas

| Componente | Tamaño | Fuente |
|---|---|---|
| Este código + catálogo + recuperador | **22 MB de RSS** | medido aquí (no en la Pi) |
| Vosk, modelo español pequeño | ≈ 50 MB | creo que es aproximado; comprobar al descargar |
| LLM 1.5B cuantizado a 4 bits | ≈ 1-1,5 GB | creo que es aproximado; `ollama list` / `free -m` |
| LLM 3B cuantizado a 4 bits | ≈ 2-2,5 GB | ídem |
| LLM 7B cuantizado a 4 bits | ≈ 4-5 GB | ídem |

Si «16 GB» es la RAM de la Pi, cualquiera de estos cabe: el límite real es la **latencia**, no la memoria
(no sé cuántos tokens por segundo da tu Pi: mídelo con `medir.py`). La salida es corta (~30 tokens).
Si «16 GB» es la tarjeta SD, caben igualmente (varios GB en total). **Comprueba la licencia** del modelo que elijas
(`ia.md` la pide; no todos los tamaños de una misma familia tienen la misma licencia).

## Qué está verificado y qué no

**Verificado ejecutando (sin robot, sin modelos):**
- Recuperación y modo reglas: 31/31 en el conjunto de desarrollo; 42/42 en un conjunto ya usado para corregir;
  38/39 en un conjunto reservado. **Ojo:** los fallos de esos conjuntos me hicieron corregir el código (conector «y»,
  parámetros, raíces de palabras, «cincuenta pasos»), así que **ninguno es ya una medida limpia**. Hace falta un
  conjunto nuevo con frases de verdad (transcripciones de Vosk, voces distintas).
- Ninguna frase que no sea una orden produce movimiento (en los 3 conjuntos; 0 falsos positivos).
- Validador: comando inventado, tipos/rangos erróneos, demasiadas acciones, obstáculo ≤ mínimo, lectura
  ausente, parada de emergencia, sin enlace → todo rechazado; con contraprueba (sin la regla, el robot avanza).
- Parada: interrumpe una acción en curso; tras parar hay que volver a levantarse.
- Cliente LLM contra un servidor **falso**: JSON roto, timeout, servidor caído → cae a reglas; comando alucinado o
  parámetros peligrosos → rechazados por el validador; la petición va restringida a los ids recuperados.

**Sin verificar (no pude desde aquí):**
- Todo en la Raspberry Pi y con el robot: `AdaptadorPidog` solo está probado contra un perro de mentira.
- Vosk y el micrófono (`voz.py`), incluida la calidad del reconocimiento en español con ruido.
- Un LLM real: formato exacto de la API de Ollama/llama.cpp (escrito de memoria), calidad, latencia y memoria.
- Que la regla de seguridad use el mismo `minimum_obstacle_cm` que el resto del equipo (aquí 25 cm es un ejemplo).
- Que `read_distance()` devuelva `-1` o `0` cuando falla (lo trato como lectura inválida; no lo comprobé).

## Limitaciones conocidas

- Dos órdenes seguidas **sin conector** («levántate camina dos pasos») → no actúa (falla en el lado seguro). Con «y»,
  «luego» o una pausa con coma funciona; el modo LLM debería manejarlo mejor (sin probar).
- «para» solo cuenta al principio de la frase (también es preposición); el resto de palabras de parada, en cualquier sitio.
- `body_stop()` vacía el buffer de la librería. Si sustituyes `forward` por tu `marcha_pausada.py`
  (`AdaptadorPidog(dog, {"forward": ...})`), esa marcha es un bucle propio y **no se interrumpe sola**: habría que
  comprobar una bandera en su bucle.
- Números en palabras solo hasta diez (más doce, veinte, cien). Un número que no entiende («cincuenta») → no actúa.

## Encaje con el reto (decisión del equipo, no mía)

- El reto pide un modelo local que produzca `OK`/`INCIDENCIA` tras la inspección. **Este asistente no hace eso**: traduce
  órdenes de voz a acciones. Hay que acordar con el equipo (y, si hace falta, con el docente) si cuenta como «IA local»
  o si es una ampliación (el reto lista micrófono y LLM local como ampliaciones).
- El modo reglas **no es un LLM**: el reto dice que una regla fija no acredita la IA local. Para «LLM + RAG local» hay que
  usar `--llm` y medir latencia sin Internet (`medir.py`, tabla de `docs/ia.md`).
