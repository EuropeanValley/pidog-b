# Panel, medida en la consulta de visión y patrulla con guardia

Estado: **aplicado y verificado SOLO en simulación** (260+ tests, con servidores HTTP falsos y un Pidog falso, y con
pruebas de mutación). **Sin probar** contra el panel real ni en el robot real.

## Uso
```
# Asistente de voz/texto con panel, cámara (modelo de visión en el portátil) y comprobación de suelo al andar
python asistente.py --texto --panel http://IP_PANEL:8050 \
    --vision qwen2.5vl:7b --vision-url http://IP_PORTATIL:11434 --vision-metodo tres_preguntas
#   --suelo no   desactiva la comprobación de suelo (por defecto, con robot real, está activada)

# Patrulla del compañero con la guardia de seguridad
python patrulla.py --vision qwen2.5vl:7b --vision-url http://IP_PORTATIL:11434 --panel http://IP_PANEL:8050

# Evaluar si el texto con la medida ayuda al modelo (en el portátil, con las fotos de escenas_dev)
python evaluar_vision.py qwen2.5vl:7b --metodo tres_preguntas --medida ninguna
python evaluar_vision.py qwen2.5vl:7b --metodo tres_preguntas --medida produccion
python evaluar_vision.py qwen2.5vl:7b --metodo tres_preguntas --medida real
```

## Lo que se envía al panel (claves por confirmar con ZiHao)
| Endpoint | Cuerpo |
|---|---|
| `POST /api/local_ai` | `{"voice command": texto, "status": ..., "command": ...}` |
| `POST /api/external_ai` | `{"result": ..., "status": ...}` |

`local_ai` status: `pensando` (command vacío) · `ejecutando` (command = comando) · `completado` · `denegado`
(command = comando + motivo) · `error` · además `interrumpido`, `parada`, `sin_orden` tal como salen del registro.
`escuchando` no se envía.
`external_ai`: `pensando` (result vacío) → `completado` con result `libre` | `obstaculo` | `vacio` | `no_seguro`;
fallo técnico (cámara o modelo caídos) → status `error`, result `error: <motivo>`.
Cada envío queda en `panel_log.jsonl` con respuesta HTTP o error y duración; las consultas a la cámara guardan además
su latencia y el texto de la medida (solo en el log, no se envía al panel).

El panel SOLO informa: no hay ningún camino de la respuesta del panel al robot (hay test).

## Decisiones tomadas (D, 2026-12-03)
- La «API externa» es el modelo de visión en el portátil de D.
- `no_seguro` se envía sin posibilidades.
- Suelo por mayoría (como el script original). Patrulla = la del compañero.
- El enlace con el panel/parada se gestiona fuera: la patrulla pasa `network_connected=True`
  (la parte de red de la regla de seguridad queda INACTIVA en la patrulla).
- La decisión de moverse sigue siendo del validador/regla de seguridad, no del LLM (pendiente de hablar con el equipo si
  el reto exige otra cosa).

## Valores de partida (propuesta mía, SIN medir en el robot; constantes al principio de patrulla.py)
10 s de espera ante un obstáculo · 3 rondas de alerta de suelo · 2 denegaciones seguidas de la cámara ·
3 lecturas inválidas seguidas = eco perdido durante un paso · obstáculo mínimo 15 cm (el de la patrulla del equipo).
Estado nuevo `bloqueado` (la patrulla acaba porque no se puede avanzar): confirmar que el panel lo admite.

## Defectos encontrados y corregidos en este trabajo
- **Mío, anterior:** si el ejecutor lanzaba una excepción, `resultado` quedaba en `None` y el hilo que cierra la orden
  moría: no se registraba la orden, el estado se quedaba en «ejecutando» y los LEDs no volvían. Ahora el resultado es
  `error: ...` y se informa al panel como `error`.
- **Del script original:** `_file_`/`_init_`/`_name_` con un solo guion bajo; lectura -1 tratada como paso libre
  (comprobado ejecutando el original: da `forward`); esperas sin límite.

## Comprobación de suelo al andar (nuevo, decidido por D)
Antes de CADA paso de `avanzar` el ejecutor baja el pecho, mira al suelo (cabeza a -41°), lee 15 distancias y decide por
mayoría, como la patrulla del compañero (`robot_voz/suelo.py`, lógica copiada tal cual; la patrulla usa el mismo módulo).
Un `avanzar` de N pasos se da de uno en uno; desde el segundo, además, se vuelve a medir el obstáculo (y la cámara si no
hay eco). Peligro → se para y se informa `denegado: avanzar: suelo (...) tras k de N pasos`. SOLO `avanzar`: retroceder
y los giros no tienen sensor detrás y siguen como antes. Cada comprobación cuesta ~4-5 s (estimación, sin medir).
Esta comprobación NO está validada con datos: antes de fiarse de ella como única barrera contra caídas, hacer el
experimento acordado (acercarse a un borde real ~30 veces desde distintos ángulos; criterio: 0 fallos).

## Cámara cuando el suelo no da NINGUNA lectura (nuevo, decidido por D, 2026-12-03)
Motivo: en el robot real el sensor hacia abajo (-41°) dio 15 de 15 lecturas inválidas en dos pruebas seguidas, y con la
regla original «inválida = peligro» el robot nunca andaba.
- **Cuándo:** solo si una ronda de lecturas hacia abajo tiene **0 lecturas válidas** (`Votos.validas == 0`). Con alguna
  válida decide la mayoría como siempre; la cámara ni se consulta.
- **Cómo:** el robot se levanta, pone la cabeza **al frente** (la cámara NO mira al suelo de delante de las patas: es una
  vista distinta de la que importa; debilidad conocida) y se consulta la cámara con el texto
  `MEDIDA_SUELO` («no echo while pointing down at the floor ahead…»). Solo `suelo_libre` deja seguir; cualquier otra
  cosa, error o tiempo agotado = no se anda. No se repiten rondas: decide la cámara.
- **Dónde:** asistente (`Ejecutor.camara_suelo` → `SueloPidog.comprobar(camara=...)`, solo con `--vision`) y patrulla
  (`comprobar_suelo(..., camara=...)`; si no confirma, `PatrullaBloqueada` → estado `bloqueado`). Sin `--vision`, todo
  como antes (0 lecturas = peligro).
- **Panel:** `external_ai` con los mismos valores de siempre; la marca `origen: suelo` va solo al log local.
- **Coste:** +1 consulta a la cámara en cada paso con el suelo sin eco (la latencia no está medida con el robot).
- **Riesgo (sin validar):** esto afloja la única barrera contra bordes cuando el sensor falla, y el modelo no está
  validado contra bordes reales. Probar solo en suelo llano, sin bordes, con «para» a mano. Antes de fiarse en una mesa:
  ~30 acercamientos a un borde real con 0 fallos.

## Una sola consulta a la cámara
La medida (y la consulta a la cámara) hecha al validar se reutiliza para el PRIMER paso si tiene menos de 1 s y la
postura no ha cambiado. Sentado → dos consultas (tras levantarse la cámara ve otra cosa); de pie → una.

## Cosas que NO se han resuelto
- Con la cabeza barriendo ±35° en la patrulla, el eco y la foto no miran siempre al frente.
- Un eco válido NO descarta un borde (eco largo hacia un suelo lejano): la regla del equipo solo mira obstáculos
  cercanos. La comprobación de suelo del script del compañero es la única barrera contra eso.
- Si el modelo funciona bien: sin medir. Con 20 fotos, no hay datos que lo demuestren.
