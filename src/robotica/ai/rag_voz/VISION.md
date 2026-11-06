# Segunda comprobación con cámara (SIN probar en el robot)

Cuándo se usa: **solo** si el ultrasonido no da lectura («sin eco») y la orden es un movimiento.
Si hay lectura válida, manda el ultrasonido y la cámara ni se consulta. Solo `suelo_libre` permite andar;
borde, obstáculo, duda, error, imagen vacía o respuesta más lenta que `--vision-limite-s` = DENEGAR.

Estado: el código y los tests (con servidores y cámaras falsos) están hechos. **No** está probado que
`picamera2` funcione en tu Pi, ni que el modelo distinga un borde de mesa de un suelo libre, ni la latencia real.

## Preparar la Pi
    python3 -c "import picamera2"          # si falla: sudo apt install -y python3-picamera2 (y venv con --system-site-packages)
    ollama pull moondream                  # modelo de visión pequeño; es una PRUEBA, hay que medir si sirve

## Probar primero la cámara y el modelo (sin mover el robot)
    python3 probar_camara.py moondream 5   # guarda foto_1.jpg... y mide la latencia; mira las fotos
Repite con (robot sujeto con la mano): suelo libre / una caja delante / borde de la mesa. Apunta qué contesta cada vez.

## Usarlo en el asistente
    python3 asistente.py --voz --modelo-voz ~/model/vosk-es --llm qwen2.5:1.5b --vision moondream --log prueba_real.jsonl
Opciones: `--vision-limite-s 6` (segundos máximos de la respuesta).
Si Ollama debe tener dos modelos en memoria (el de órdenes y el de visión), comprueba la RAM con `ollama ps`.
