# IA local y modelo externo: diseño y evaluación

**Ruta elegida:** `LLM + RAG` local (órdenes de voz/texto con **Qwen 2.5**) y modelo de visión externo **Qwen2.5-VL** · **Fecha de decisión:** 2026-12-03 (PR #13, #19)

El sistema usa dos modelos de la familia Qwen 2.5, ambos servidos por **Ollama**:

| Papel | Modelo | Dónde corre | Qué recibe | Qué devuelve |
| --- | --- | --- | --- | --- |
| IA local (órdenes) | Qwen 2.5 (`qwen2.5:1.5b`, opción `qwen2.5:3b`) | Ollama local (`http://127.0.0.1:11434`) | Frase transcrita por Vosk + fichas del catálogo recuperadas por RAG | Plan JSON restringido a los comandos recuperados |
| IA externa (visión) | Qwen2.5-VL 7B (`qwen2.5vl:7b`) | Ollama en el portátil del equipo, por HTTP en la red local (`--vision-url http://IP_PORTATIL:11434`) | **Imagen de la cámara + texto con la medida del ultrasonido** | Clase `libre` / `obstaculo` / `vacio` (borde) / `no_seguro` |

Código: [`src/robotica/ai/rag_voz/`](../src/robotica/ai/rag_voz/) ([README](../src/robotica/ai/rag_voz/README.md), [visión](../src/robotica/ai/rag_voz/VISION.md), [panel y patrulla](../src/robotica/ai/rag_voz/PANEL_Y_PATRULLA.md)).

## Función en la misión

- **IA local:** micrófono → Vosk (STT local, modelo en [`vosk-es/`](../src/robotica/ai/vosk-es/)) → RAG TF-IDF sobre el catálogo de 16 comandos → reglas o Qwen 2.5 → **plan propuesto** → validador determinista y regla de seguridad → `Pidog.do_action`. El LLM solo propone y nunca recibe el adaptador del robot; «para» se detecta antes y no pasa por el LLM. Cada orden se envía al panel (`POST /api/local_ai`).
- **IA externa:** cuando el ultrasonido no da eco al mirar al suelo antes de un paso, el robot toma una foto y pregunta a Qwen2.5-VL si el camino está libre. Solo `libre` permite andar; cualquier otra clase, error o respuesta fuera de plazo **deniega** el movimiento. El resultado se muestra en el panel (`POST /api/external_ai`).

## Modelo y datos

- Nombre, versión, licencia y procedencia: Qwen 2.5 y Qwen2.5-VL (Alibaba Qwen), descargados con `ollama pull`. Según Ollama, Qwen 2.5 es Apache 2.0 salvo los tamaños 3B y 72B (Qwen Research License); la licencia de `qwen2.5vl:7b` está **por verificar** en su ficha.
- Modelo, pesos y corpus almacenados en: pesos en el almacén de Ollama de cada equipo (fuera del repositorio); catálogo en [`rag_voz/datos/catalogo.json`](../src/robotica/ai/rag_voz/datos/catalogo.json); modelo Vosk en `src/robotica/ai/vosk-es/`.
- Datos de ajuste y de **prueba separada**: órdenes, `frases_dev.json` (31) para ajuste, `frases_test.json` (39) reservado y `frases_llm.json` (18, 4 de ellas ruido real de Vosk). Visión: `escenas/` para ajuste y [`escenas_prueba/`](../src/robotica/ai/rag_voz/escenas_prueba/) (10 fotos de la cámara del robot: `libre`, `obstaculo`, `vacio`), tomadas por el equipo sin personas.
- RAG: documentos = fichas del catálogo, cada una con su fuente (`examples/2_function_demonstration.py` de SunFounder); recuperación TF-IDF sin embeddings; el LLM solo puede elegir entre los ids recuperados.
- Visión: método `tres_preguntas` (tres preguntas sí/no: objeto delante, borde visible, el suelo continúa) porque con una sola pregunta `qwen2.5vl:7b` contestaba «clear» a todo.

## Medidas

Los logs son del robot real. Las horas son las del reloj de la Pi, que estaba desajustado (marca `2026-11-06`).

| Fecha (reloj Pi) | Versión | Caso | Salida esperada | Salida observada | Latencia | Estado del robot |
| --- | --- | --- | --- | --- | --- | --- |
| 2026-12-15 (PC) | reglas | `frases_dev.json` (31) | 31 planes correctos | 31/31 (100 %) | mediana 1 ms | Sin robot |
| 2026-12-15 (PC) | reglas | `frases_test.json` (39) | 39 planes correctos | 38/39 (97 %) | mediana 1 ms | Sin robot |
| 06 03:19–03:23 | Qwen 2.5 por Ollama | 33 órdenes de voz reales ([`prueba_real.jsonl`](../src/robotica/ai/rag_voz/prueba_real.jsonl)) | Ejecutar órdenes válidas, ignorar ruido | 17 en modo LLM; el LLM se consultó 3 veces (el resto lo filtró la compuerta del RAG); ninguna frase de ruido produjo movimiento (3 que empezaban por «para» provocaron una parada, que es lo seguro) | LLM: mediana 13,0 s, máx 15,4 s | Robot real |
| 06 00:47–05:16 | reglas + LLM | 289 órdenes ([`asistente_log.jsonl`](../src/robotica/ai/rag_voz/asistente_log.jsonl)) | — | 268 reglas, 19 paradas, 2 LLM | reglas ≈ 1 ms | Robot real |

**Pendiente:** registrar dos casos con la Pi **sin Internet**, anotando el modelo exacto (`ollama ps`) y su latencia.

## Límites y reserva

- Orden ambigua: el asistente pregunta una vez; si no queda claro, no se ejecuta nada.
- LLM caído, JSON roto o timeout: se usan las reglas. Comando inventado: el validador lo rechaza.
- Latencia: el LLM tarda unos 13 s por orden en la Pi, demasiado para órdenes frecuentes. Por eso la compuerta del RAG evita consultarlo cuando ninguna palabra se parece a un comando.
- Comprobación sin Internet: **pendiente de registrar** (Vosk y Ollama no necesitan red una vez descargados).

## API externa y entrada multimodal

- Proveedor/modelo externo y función: **Qwen2.5-VL 7B** (`qwen2.5vl:7b`) en Ollama, en el portátil del equipo, por HTTP (`/api/chat`) en la red local. Comprueba con la cámara si el camino está libre cuando el ultrasonido no da eco. Decisión del equipo (D, 2026-12-03): este modelo es la «API externa». Hay una alternativa en la nube preparada (`--vision-backend anthropic`), sin probar.
- Origen de la imagen: cámara del PiDog (`picamera2`), capturada en el momento de la consulta, con la cabeza mirando al suelo delante del robot. Con ese encuadre es difícil que salgan personas.
- Consulta textual y medida real: se antepone al prompt la lectura del ultrasonido de ese momento (`dog.read_distance()`), por ejemplo «no echo while pointing down at the floor ahead (no valid reading)», o la distancia en cm si la hay. La medida y la latencia quedan en `panel_log.jsonl`.
- Campos de la respuesta: clase (`libre`, `obstaculo`, `vacio`, `no_seguro`) y `status` (`completado` / `error`). **No** devuelve todavía los campos `observacion`, `riesgo` (`OK`/`INCIDENCIA`) y `recomendacion` que pide el reto.
- Timeout y respuesta segura: plazo `--vision-limite-s` (6 s por defecto). Una respuesta más lenta se descarta. Ante cualquier error, la clase es `no_seguro`, el movimiento se deniega y el panel muestra `error: <motivo>`. Sin reintentos.
- Credencial: Ollama en la red local no necesita clave. La opción en la nube lee `ANTHROPIC_API_KEY` de una variable de entorno, fuera del repositorio.

Consultas reales registradas en [`panel_log.jsonl`](../src/robotica/ai/rag_voz/panel_log.jsonl) (envíos al panel: 249, todos con HTTP 2xx):

| Hora (reloj Pi) | Caso | Imagen | Texto y distancia enviada | Modelo | Respuesta | Latencia | Error / contraste con IA local |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 04:45:10 | Suelo antes de un paso | Cámara, no guardada | «no echo while pointing down…» | Qwen2.5-VL (Ollama portátil) | `libre` | 1,7 s | Paso permitido |
| 04:51:05 | Suelo antes de un paso | Cámara, no guardada | «no echo while pointing down…» | Qwen2.5-VL | `vacio` | 1,6 s | Paso denegado |
| 05:13:06 | Sin eco | Cámara, no guardada | «no echo (no valid reading)» | Qwen2.5-VL | `no_seguro` | 14,1 s | Paso denegado |
| 05:14:16 | Sin eco | Cámara, no guardada | «no echo (no valid reading)» | Qwen2.5-VL | `libre` | 13,8 s | Paso permitido |
| 05:14:35 | Suelo antes de un paso | Cámara, no guardada | «no echo while pointing down…» | Qwen2.5-VL | `libre` | 14,0 s | Paso permitido |
| 05:14:53 | Sin eco | Cámara, no guardada | «no echo (no valid reading)» | Qwen2.5-VL | `vacio` | 15,2 s | Paso denegado |
| 06:44:53, 06:49:07 | Modelo sin responder | — | «no echo while pointing down…» | — | `error: timed out` | 6,0 s | Denegado; el panel muestra el error |
| 05:10:13–05:10:48 (4) | Portátil apagado | — | «no echo (no valid reading)» | — | `error: Connection refused` | < 0,1 s | Denegado; el panel muestra el error |

**Evaluación offline de visión** ([`resultado_vision.json`](../src/robotica/ai/rag_voz/resultado_vision.json), 20 fotos, 6 libres y 14 no libres; el fichero no registra el modelo): 0 permisos falsos (nunca dejó andar hacia un borde u obstáculo), 6 denegaciones falsas (todas las fotos `libre` clasificadas como `borde`), 8/20 aciertos exactos, latencia mediana 30 s. Es seguro pero muy conservador.

**Diferencias con el reto que faltan por cerrar:** el reto pide HTTPS, una consulta por imagen en el puesto de inspección y una respuesta con `observacion`/`riesgo`/`recomendacion`. Ahora la consulta va por HTTP en la red local, se hace antes de los pasos y devuelve una clase. El log tampoco guarda el nombre del modelo ni una referencia de la imagen: conviene añadirlos.

La salida del modelo externo sirve como **informe**, no como orden directa a actuadores: solo puede **denegar** un paso, nunca ordenar movimiento (hay test de que el panel no tiene camino al robot). Guardar solo metadatos y muestras que no incluyan datos personales ni secretos.
