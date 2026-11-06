# Formato del log (`--log`, por defecto `asistente_log.jsonl`)

Un JSON por línea, en el orden en que ocurre. Pensado para seguirlo en tiempo real desde un panel (`tail -f`).
Hay dos tipos de línea, según `evento`.

## `"evento": "estado"` — cambio de estado
| campo | significado |
| --- | --- |
| `seq` | contador desde 1 que sube de uno en uno al arrancar el asistente. **Ordena por `seq`, no por `hora`**: el reloj de la Pi se ha descuadrado al reiniciar |
| `hora` | `AAAA-MM-DD HH:MM:SS` según el reloj de la Pi (puede estar mal) |
| `estado` | `escuchando`, `procesando`, `ejecutando` |
| `texto` | lo que oyó el micrófono (en `procesando` y `ejecutando`) |
| `comandos` | ids de los comandos que va a ejecutar (solo en `ejecutando`) |

## `"evento": "orden"` — una orden ya resuelta
Además de `seq` y `hora`:
| campo | significado |
| --- | --- |
| `estado` | `completado`, `interrumpido` (cortada por «para»), `rechazado` (entendida, pero el validador o la seguridad la rechazaron), `sin_orden` (no se entendió o no es una orden), `parada` |
| `texto` | lo que oyó el micrófono |
| `comandos` | ids de los comandos propuestos (`[]` si ninguno) |
| `modo` | `reglas`, `llm`, `reglas(llm-fallo)` o `parada` |
| `fuentes`, `acciones` | fichas recuperadas y acciones con parámetros |
| `latencia_planificacion_s` | lo que tardó en decidir |
| `resultado` | `{"ejecutadas": [...], "rechazo": null | "motivo"}` |

## `"evento": "aclaracion"` — pregunta ante una orden ambigua (solo archivo local, no va al panel)
Además de `seq` y `hora`. No lleva `texto` a propósito: `ultimo_estado` no debe tomarla por la última frase oída.
| campo | significado |
| --- | --- |
| `estado` | `pregunta` (se preguntó), `resuelta` (la respuesta eligió una opción), `cancelada` (no eligió ninguna, o llevaba una negación), `caducada` (llegó pasado `--aclaracion-s`; esa frase se trata como una orden nueva) |
| `orden` | la frase original ambigua |
| `pregunta` | el texto preguntado (solo en `pregunta`) |
| `respuesta` | la frase con que se respondió (en `resuelta`, `cancelada` y `caducada`) |

Una orden resuelta aparece después como un evento `orden` normal, con `texto` = `<orden> (respuesta: <respuesta>)`.

## Secuencia típica
`escuchando` → `procesando` → `ejecutando` → (`orden`: `completado`) → `escuchando`.
Una frase que no es una orden salta `ejecutando`. «Para» no pasa por `procesando`.

## Un solo archivo, se sobrescribe
Al alcanzar `--log-max-kb` (512 por defecto) la siguiente línea **sobrescribe** el archivo y empieza de cero: no hay
copia. Se pierde todo lo anterior (decisión del equipo; `0` = sin límite). Un panel que siga el archivo debe reabrirlo
si su tamaño baja.

## Para el panel: solo la última frase
`robot_voz.registro.ultimo_estado(ruta)` lee el final del archivo y devuelve:

```json
{"estado": "escuchando", "texto": "siéntate", "comandos": ["sentarse"], "resultado": "completado", "seq": 5, "hora": "..."}
```

- `estado`: el estado actual (`escuchando`, `procesando`, `ejecutando`).
- `texto` / `comandos`: la última frase oída y sus comandos.
- `resultado`: cómo acabó esa frase (`completado`, `interrumpido`, `rechazado`, `sin_orden`, `parada`), o `null` si todavía no ha acabado.
- Devuelve `None` si el archivo no existe o está vacío. Ignora una última línea a medio escribir.
