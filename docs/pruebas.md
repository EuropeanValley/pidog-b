# Plan y resultados de pruebas

**Criterio:** cada prueba debe ser repetible, indicar condiciones y registrar también fallos. Las métricas se miden en el robot real cuando corresponda.

| ID | Requisito | Procedimiento y condiciones | Umbral de éxito | Fecha / resultado (n/m) | Evidencia / Issue |
| --- | --- | --- | --- | --- | --- |
| P01 | Arranque y parada | *Start patrol* y *Stop / Repose* desde el panel; medir del clic a `finalizado` y a `rest`. | Patrulla arranca; tras *Stop* el robot queda tumbado. | Ensayo 1: 1/1. Proceso de misión parado en 1,4–2,4 s; robot tumbado a los ~6 s. | [Captura del panel](../media/evidencias/panel-ensayo1-0425.jpg), [log ensayo 1](../media/evidencias/logs/ensayo1-estados_patrulla.csv) |
| P02 | Sensor y actuador | Ultrasonido frontal durante la marcha y mirando al suelo; paso `forward` con barrido de cabeza. | Lecturas que provocan las transiciones esperadas. | 2/2 ensayos con transiciones por sensor (`obstaculo_frontal`, `alerta_suelo`). | Logs de los ensayos 1 y 2 |
| P03 | Misión autónoma | Patrulla de [`patrol_caidafinal.py`](../src/robotica/mission/patrol_caidafinal.py) sin teleoperación. | Avanza, para ante obstáculo, reanuda al retirarlo. | 2/2 paran y reanudan ante obstáculo. Sin giro ni puesto de inspección: misión completa 0/2. | Logs de los ensayos 1 y 2 |
| P04 | IA local | Órdenes de voz con Vosk + RAG + Qwen 2.5 (Ollama) en el robot; `evaluar.py` para las reglas. | Ejecutar órdenes válidas sin moverse con ruido. | 33 órdenes de voz reales: ninguna de ruido movió el robot; LLM con mediana de 13 s. Reglas: 38/39 (en PC). Sin Internet: pendiente. Decisión `OK`/`INCIDENCIA` por imagen: sin implementar. | [`ia.md`](ia.md), [`prueba_real.jsonl`](../src/robotica/ai/rag_voz/prueba_real.jsonl) |
| P05 | Panel y telemetría | Abrir el panel en la red local durante la patrulla. | Estado y hora visibles, refresco ≤1 s. | 1/1: estado, hora de la última actualización y temperatura visibles. Faltan distancia, conexión y resultados de IA. | [Captura del panel](../media/evidencias/panel-ensayo1-0425.jpg) |
| P06 | Pérdida de red | Cerrar el panel / cortar la red con la patrulla activa. | Estado seguro en ≤2 s. | Sin ensayar. Watchdog bajado de 15 s a 2 s el 15 dic; falta medirlo en el robot. | `POR_COMPLETAR` |
| P07 | API externa multimodal | Foto de la cámara + medida del ultrasonido a Qwen2.5-VL 7B (Ollama en el portátil) cuando el ultrasonido no da eco. | Dos solicitudes con imagen + texto; un error no mueve el robot. | 6 respuestas válidas (1,6–15,2 s); 6 errores (timeout de 6 s, conexión rechazada) → movimiento denegado y error en el panel. Falta el formato `observacion`/`riesgo`/`recomendacion` y HTTPS. | [`ia.md`](ia.md#api-externa-y-entrada-multimodal), [`panel_log.jsonl`](../src/robotica/ai/rag_voz/panel_log.jsonl) |
| P08 | Frecuencia de telemetría y parada remota | `REFRESH_MS = 1000`; *Stop* durante la patrulla. | ≤1 s entre actualizaciones; robot inmóvil. | Refresco configurado a 1 s; la gráfica de temperatura muestra muestras continuas 04:24:09–04:25:27. *Stop* remoto 1/1. | [Captura del panel](../media/evidencias/panel-ensayo1-0425.jpg) |

## Ensayos consecutivos

Logs generados por la patrulla (`estados_patrulla.csv`). **Reloj de la Pi desajustado:** las marcas dicen `2026-11-06`, pero el código que las genera se integró el 15 dic; la fecha real del ensayo está por confirmar por el equipo. Las horas sí sirven para medir duraciones.

| Fecha | Commit | Intento | Tiempo | Éxito | Distancia de parada | Intervenciones | Fallo observado |
| --- | --- | ---: | ---: | --- | ---: | ---: | --- |
| Reloj Pi 2026-11-06 04:25 (real por confirmar) | `589b093` | 1 | 16,1 s | Parcial: 1 paso, para y reanuda ante obstáculo | < 15 cm (umbral; no registrada) | 2 (retirar obstáculo, *Stop*) | Ninguno; termina por *Stop* del panel. |
| Reloj Pi 2026-11-06 05:01 (real por confirmar) | `589b093` | 2 | 96,7 s | Parcial: 5 pasos, para y reanuda ante obstáculo | < 15 cm (umbral; no registrada) | ≥1 (retirar obstáculo); causa de `finalizado` no registrada | 3 alertas de suelo, 52,1 s inmóvil en total (54 % del ensayo). |
| | | 3 | | | | | Pendiente. |

### Secuencias de estados

**Ensayo 1** ([CSV](../media/evidencias/logs/ensayo1-estados_patrulla.csv)), contrastado con el log del panel:

| Hora | Estado | Δ desde anterior |
| --- | --- | ---: |
| 04:25:05 | Panel: *Start patrol* → `running` | — |
| 04:25:05.279 | `iniciando` | — |
| 04:25:09.528 | `mirando_suelo` | 4,2 s |
| 04:25:15.750 | `patrullando` | 6,2 s |
| 04:25:16.591 | `obstaculo_frontal` | 0,84 s |
| 04:25:18.929 | `mirando_suelo` (obstáculo retirado) | 2,3 s |
| 04:25:20 | Panel: *Stop / Repose* → `stopping` | — |
| 04:25:21.372 | `finalizado` | 2,4 s |
| 04:25:26 | Panel: `rest`, «Robot is in repose state» | ~6 s desde *Stop* |

**Ensayo 2** ([CSV](../media/evidencias/logs/ensayo2-estados_patrulla.csv)):

| Hora | Estado | Δ desde anterior |
| --- | --- | ---: |
| 05:01:42.130 | `iniciando` | — |
| 05:01:46.427 | `mirando_suelo` | 4,3 s |
| 05:01:51.720 | `alerta_suelo` | 5,3 s |
| 05:02:14.748 | `patrullando` | 23,0 s |
| 05:02:16.630 | `mirando_suelo` | 1,9 s |
| 05:02:22.707 | `patrullando` | 6,1 s |
| 05:02:24.631 | `mirando_suelo` | 1,9 s |
| 05:02:30.859 | `patrullando` | 6,2 s |
| 05:02:32.435 | `mirando_suelo` | 1,6 s |
| 05:02:37.556 | `alerta_suelo` | 5,1 s |
| 05:02:47.656 | `patrullando` | 10,1 s |
| 05:02:49.608 | `mirando_suelo` | 2,0 s |
| 05:02:54.973 | `alerta_suelo` | 5,4 s |
| 05:03:13.925 | `patrullando` | 19,0 s |
| 05:03:14.690 | `obstaculo_frontal` | 0,77 s |
| 05:03:15.412 | `mirando_suelo` (obstáculo retirado) | 0,72 s |
| 05:03:18.840 | `finalizado` | 3,4 s |

### Comparación entre ensayos

| Métrica | Ensayo 1 | Ensayo 2 |
| --- | ---: | ---: |
| Arranque (`iniciando` → primer `mirando_suelo`) | 4,2 s | 4,3 s |
| Comprobación de suelo sin alerta (`mirando_suelo` → `patrullando`) | 6,2 s | 6,1–6,2 s |
| Comprobación de suelo hasta declarar alerta | — | 5,1–5,4 s |
| Duración de un paso (`patrullando` → `mirando_suelo`) | — | 1,6–2,0 s |
| Reacción a obstáculo durante el paso | 0,84 s | 0,77 s |
| Alertas de suelo / tiempo inmóvil por alerta | 0 / 0 s | 3 / 52,1 s |
| Avance efectivo | 1 paso en 16 s | 5 pasos en 97 s (≈ 1 paso cada 19 s) |

**Lectura:** los tiempos de arranque, comprobación de suelo y reacción al obstáculo son estables entre ensayos (diferencias < 0,1 s), así que el comportamiento es repetible. El cuello de botella es la comprobación de suelo antes de cada paso (unos 6 s por paso sin alerta) y las alertas de suelo, que en el ensayo 2 ocupan más de la mitad del tiempo. Para recorrer 0,8–1,2 m en el reto conviene medir el avance por paso y valorar si la comprobación de suelo se hace cada N pasos.

**Comparación H3 → H4:** H3 no registró ensayos de misión ([ficha H3](hitos/H3.md)), así que no hay línea base con las mismas métricas. Estos dos ensayos sirven de base para comparar los dos intentos del 17 dic.

Anotar iluminación, suelo, batería y posición de sensores cuando afecten el resultado. Comparar los ensayos de misión de H3 y H4 con las mismas métricas y explicar la mejora o el retroceso. *Condiciones de los ensayos 1 y 2:* no registradas (suelo, iluminación, batería); temperatura de CPU 63–70 °C en el ensayo 1 según el panel.
