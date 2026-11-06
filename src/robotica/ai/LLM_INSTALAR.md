# Modo LLM en la Raspberry Pi 5 (16 GB)

Estado: el código del modo LLM está probado SOLO contra un servidor falso. Nada de esto se ha ejecutado
todavía con un modelo real ni en la Pi. Las cifras de memoria y tiempo las tienes que medir tú.

## 1. Comprobar la Pi
```
uname -m        # debe decir aarch64
free -h         # memoria libre
```

## 2. Instalar Ollama (necesita Internet esta vez)
Comando oficial (documentación de Ollama para Linux, https://docs.ollama.com/linux.md):
```
curl -fsSL https://ollama.com/install.sh | sh
ollama -v
sudo systemctl status ollama     # debe estar "active (running)"
```
Para la salida JSON restringida hace falta una versión reciente de Ollama; si `ollama -v` es muy antigua, actualiza.

## 3. Descargar un modelo (Internet, una sola vez)
```
ollama pull qwen2.5:1.5b
ollama pull qwen2.5:3b      # opcional, para comparar
```
LICENCIA: según la página de Ollama, qwen2.5:3b va con la «Qwen Research License», NO con Apache 2.0, y esa página
dice que Apache 2.0 cubre todos los tamaños menos 3B y 72B (o sea, 1.5B sería Apache 2.0; no he leído la ficha del 1.5B,
verifícalo). Si el proyecto tiene uso comercial, lee la licencia antes de elegir el 3B.
El 3B pesa 1,9 GB según Ollama. El peso del 1.5B no lo he comprobado.

## 4. Medir, SIN robot y sin tocar nada más
Desde `~/model/rag_voz`:
```
python3 evaluar.py datos/frases_llm.json --comparar qwen2.5:1.5b
python3 evaluar.py datos/frases_llm.json --comparar qwen2.5:3b
```
Verás reglas y LLM lado a lado: aciertos, latencia mediana/máxima y los fallos uno por uno.
- Las etiquetas de `frases_llm.json` las escribí yo; si alguna te parece mal, dímelo.
- Las 4 últimas frases son ruido real que Vosk transcribió («daniela», «bueno de mentiras»…): el resultado correcto es
  NO hacer nada. Un LLM que convierte ruido en una orden es peor que las reglas, mira esas líneas primero.
- «caídas a reglas» debe ser 0. Si no, el LLM falló y los aciertos no son suyos.

## 5. Memoria y desconexión
```
ollama ps        # tamaño del modelo cargado
free -h          # con el modelo cargado
```
Después desconecta Internet y repite el paso 4: debe dar lo mismo (el reto exige funcionar offline).

## 6. Usarlo en el asistente
```
python3 asistente.py --sim --voz --modelo-voz ~/model/vosk-es --llm qwen2.5:1.5b
```
Al arrancar carga el modelo (puede tardar) y muestra `LLM listo en X s`. Cada orden muestra `[llm, N ms, ...]`;
si ves `reglas(llm-fallo)`, el LLM no respondió y se usaron las reglas.
Cuando funcione en simulación, quita `--sim` para el robot real.

## Qué NO cambia con el LLM
- «para»/«detente»… se detecta antes y nunca pasa por el LLM.
- El LLM solo propone: el validador (catálogo, rangos, postura, obstáculo) decide siempre.
- El modelo se queda cargado 30 min tras la última orden (`keep_alive`); la primera orden tras ese tiempo puede ser lenta.

## Criterio para quedarte con el LLM (decídelo con los números del paso 4)
Que acierte más que las reglas en las frases libres, que no invente órdenes con el ruido, y que la latencia sea aceptable
para dar órdenes por voz. Pega las líneas en docs/ia.md con la fecha y el modelo.
