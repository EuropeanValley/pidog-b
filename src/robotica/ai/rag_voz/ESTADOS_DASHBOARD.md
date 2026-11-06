# Valores que el robot envía al dashboard

Para ZiHao / quien haga el dashboard. Generado a partir del código (un test comprueba que esta lista y el código
coinciden). Las claves JSON y los nombres exactos están por confirmar con el panel real.

## `POST /api/local_ai`  —  `{"voice command": ..., "status": ..., "command": ...}`
El asistente de voz (Vosk + planificador). Un envío por cada cambio de estado de una orden.

| `status` | Cuándo | `voice command` | `command` |
|---|---|---|---|
| `pensando` | oyó la frase y está planificando | la frase | vacío |
| `ejecutando` | el plan se aceptó y el robot lo hace | la frase | comandos, separados por coma (p. ej. `levantarse, avanzar`) |
| `completado` | terminó bien | la frase | comandos ejecutados |
| `denegado` | entendió la orden pero el validador o la seguridad la rechazó | la frase | comando + `- denegado: <motivo>` |
| `error` | falló el robot al ejecutar (excepción) | la frase | comando + `- error: <detalle>` |
| `interrumpido` | se cortó con «para» a mitad | la frase | comandos |
| `parada` | la orden fue «para» | la frase | vacío |
| `sin_orden` | no se entendió o no era una orden | la frase | vacío |

**Órdenes ambiguas («gira»: ¿izquierda o derecha?).** El asistente pregunta en pantalla y **la pregunta no se envía al
panel**. «gira» llega como `sin_orden` (igual que antes de existir la pregunta). Si el usuario responde eligiendo una
opción, la orden resuelta llega como cualquier otra (`pensando`, `ejecutando`, `completado` o `denegado`) con la frase
`gira (respuesta: izquierda)`. Si la respuesta no elige una opción, no se envía nada. No se usa ningún valor de `status` nuevo.

## `POST /api/external_ai`  —  `{"result": ..., "status": ...}`
Consulta a la cámara + modelo de visión (portátil). Solo ocurre cuando el ultrasonido no da eco.

| `status` | `result` |
|---|---|
| `pensando` | vacío (consulta lanzada) |
| `completado` | `libre` · `obstaculo` · `vacio` · `no_seguro` (duda, respuesta no válida o demasiado lenta) |
| `error` | `error: <motivo>` (cámara o modelo caídos) |

`external_ai` se envía también cuando la cámara se consulta porque el sensor hacia abajo no dio ninguna lectura (mismos valores).
La latencia de cada consulta y el texto de la medida van solo al log del robot (`panel_log.jsonl`), no al panel.

## `POST /api/mission_status`  —  `{"status": ...}`  (patrulla del compañero)
`iniciando` · `mirando_suelo` · `patrullando` · `alerta_suelo` · `obstaculo_frontal` · `bloqueado` (NUEVO: la patrulla
terminó porque no se puede avanzar con seguridad) · `finalizado` · `error`.

## Dudas abiertas
- ¿El panel admite todos estos valores, en especial `bloqueado`, `denegado`, `sin_orden` y `no_seguro`?
- El asistente de voz NO envía nada a `mission_status`; la patrulla NO envía nada a `local_ai`.
