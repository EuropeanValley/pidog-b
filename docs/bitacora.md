# Bitácora de taller

Una entrada breve al final de **cada sesión**. Enlazar Issue, PR, commit, log y fotos; evitar párrafos que solo digan «hemos trabajado».

| Fecha y sesión | Objetivo previsto | Hecho y evidencia | Prueba: esperado / observado | Bloqueo y decisión siguiente | Integrantes |
| --- | --- | --- | --- | --- | --- |
| 2026-11-08 · S1 | Revisar base del reto final, dejar misión y rol del equipo en la documentación y preparar trabajo de H1/H2. | Se confirmó la plataforma PiDog V2, se documentó la misión y se actualizó la parte mecánica del equipo. | Esperado: arquitectura y documentos mínimos. Observado: estructura base preparada y lista para continuar. | Faltan tareas de hardware, IA y IoT para cerrar H2-H4. | @foreverprogramming, @jorgee12-19 |
| 2026-12-15 (por confirmar) · ensayo previo al reto | Probar la patrulla con detección de caída y obstáculo, lanzada y parada desde el panel. | PR #15 (panel) y #16 (patrulla) en `main`. Dos ensayos con log de estados y captura del panel ([logs](../media/evidencias/logs/), [captura](../media/evidencias/panel-ensayo1-0425.jpg)). | Esperado: avanzar, parar ante obstáculo y reanudar. Observado: 2/2 paran (0,77–0,84 s desde el inicio del paso) y reanudan; 3 alertas de suelo en el ensayo 2; *Stop* tumba al robot en ~6 s. | Sin estado de inspección ni decisión `OK`/`INCIDENCIA`; la consulta a Qwen2.5-VL (externa) aún no sigue el formato del reto; watchdog bajado de 15 s a 2 s (sin ensayar); reloj de la Pi desajustado. Ver [H4](hitos/H4.md#pendiente-antes-del-reto). | `POR_COMPLETAR` |

## Incidencias relevantes

| Fecha | Incidencia | Efecto en el robot | Corrección / Issue | Validación posterior |
| --- | --- | --- | --- | --- |
| 2026-11-08 | Documentación base pendiente y varios placeholders del repositorio. | No afecta al robot todavía; solo a la trazabilidad del proyecto. | Se rellenan campos clave de misión y role del equipo. | Revisión de la documentación y continuidad con hardware/IA/IoT. |
| 2026-12-15 | Los logs de la patrulla marcan `2026-11-06` en ensayos hechos con código integrado el 15 dic. | Marcas temporales no fiables como fecha; las duraciones sí valen. | Sincronizar la hora de la Pi (NTP) antes del reto. | `POR_COMPLETAR` |
