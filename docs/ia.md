# IA local y modelo externo: diseño y evaluación

**Ruta elegida:** `LLM + RAG` (planificador de órdenes en texto) · **Fecha de decisión:** 2026-12-03 (PR #13)

> **Aviso para H4.** El reto pide que el modelo local decida `OK`/`INCIDENCIA` a partir de la **imagen y la distancia** del puesto de inspección. El componente actual interpreta **órdenes de texto/voz** y no usa la cámara, así que todavía no cubre esa función. Tampoco existe el cliente de la API externa. Ver [H4 · Pendiente](hitos/H4.md#pendiente-antes-del-reto).

## Función en la misión

Entrada real → inferencia → decisión/estado del robot: una orden en español (texto, o voz transcrita) → recuperación del comando más parecido del catálogo (TF-IDF) → reglas y, opcionalmente, LLM local vía Ollama → **plan propuesto** → validador determinista y regla de seguridad deciden si llega al robot. La IA solo propone; «para»/«detente» se detecta antes y nunca pasa por el LLM. Hoy este planificador **no está conectado** a la patrulla ni al panel.

## Modelo y datos

- Nombre, versión, licencia y procedencia del modelo: planificador por reglas + RAG TF-IDF propio ([`robot_voz/`](../src/robotica/ai/robot_voz/)). LLM opcional `qwen2.5:1.5b` por Ollama (Apache 2.0 según Ollama, sin verificar en su ficha); **no ejecutado aún con un modelo real** ([`LLM_INSTALAR.md`](../src/robotica/ai/LLM_INSTALAR.md)).
- Modelo, pesos y corpus almacenados en: catálogo de comandos [`datos/catalogo.json`](../src/robotica/ai/datos/catalogo.json); pesos del LLM en el almacén local de Ollama de la Pi (fuera del repositorio).
- Datos de ajuste y de **prueba separada**: `frases_dev.json` (31 frases, ajuste), `frases_test.json` (39 frases, prueba), `frases_llm.json` (18 frases libres, 4 de ellas ruido real de Vosk). Frases escritas por el equipo.
- Si es RAG: documentos = entradas del catálogo de comandos; recuperación TF-IDF sin embeddings; el validador comprueba catálogo, rangos, postura y obstáculo antes de aceptar una orden.
- Si es visión: no aplica (ruta no elegida). Para el reto haría falta un clasificador de imagen local `OK`/`INCIDENCIA`.

## Medidas

| Fecha | Versión | Caso | Salida esperada | Salida observada | Latencia | Estado del robot |
| --- | --- | --- | --- | --- | --- | --- |
| 2026-12-15 | `589b093`, reglas | `frases_dev.json` (31) | 31 planes correctos | 31/31 (100 %) | mediana 1 ms, máx 2 ms | Sin robot. **PC con Windows, no la Pi.** |
| 2026-12-15 | `589b093`, reglas | `frases_test.json` (39) | 39 planes correctos | 38/39 (97 %) | mediana 1 ms, máx 3 ms | Sin robot. **PC con Windows, no la Pi.** |
| 2026-12-15 | `589b093`, reglas | «levántate camina dos pasos y siéntate» | `levantarse, avanzar, sentarse` | Rechazada: «orden ambigua» (plan vacío) | — | Fallo seguro: no se ejecuta nada. |
| Pendiente | | Dos casos en la Pi sin Internet | | | | |

Comando: `cd src/robotica/ai && python3 evaluar.py datos/frases_test.json`.

## Límites y reserva

Ante una orden ambigua o no reconocida el planificador devuelve un plan vacío y el robot no se mueve (caso anterior). Si el LLM no responde, se usan las reglas («caídas a reglas» en el informe; 0 en las medidas). **Falta comprobar en la Pi con la red desconectada**: ejecutar `evaluar.py` en la Pi con el Wi-Fi apagado y registrar resultado y latencia.

## API externa y entrada multimodal

**Estado: sin implementar.** No hay en el repositorio cliente de API ni captura de cámara. Lo que sigue es lo que falta definir y registrar:

- Proveedor/modelo externo y función: `POR_COMPLETAR`. Debe aceptar **imagen + texto** en la misma solicitud; no es el modelo local evaluado arriba.
- Origen de la imagen: cámara del robot; cuándo se captura y cómo se evita incluir personas: `POR_COMPLETAR`.
- Consulta textual y medida real de distancia incluida (unidad y marca temporal): `POR_COMPLETAR`. La distancia debe salir de `dog.read_distance()` en el momento de la captura.
- Campos esperados de la respuesta: `observacion`, `riesgo` (`OK`/`INCIDENCIA`) y `recomendacion`.
- Timeout, reintentos, cuota y respuesta segura ante error: timeout 10 s (`config/robot.example.toml`); ante error, `POST /api/external_ai {"status": "API_NO_DISPONIBLE"}` y la decisión local se conserva.
- Dónde se guarda la credencial **fuera del repositorio**: variable de entorno `ROBOT_EXTERNAL_AI_API_KEY` en la Pi (nombre ya previsto en la configuración de ejemplo).

| Fecha | Caso | Imagen / hash o referencia | Texto y distancia enviada | Modelo | Respuesta resumida | Latencia | Error / contraste con IA local |
| --- | --- | --- | --- | --- | --- | --- | --- |
| | | | | | | | |

La salida de la API sirve como **informe**, no como orden directa a actuadores. Si discrepa de la decisión local, documentar el desacuerdo y mantener el robot detenido. Guardar solo metadatos y muestras que no incluyan datos personales ni secretos.
