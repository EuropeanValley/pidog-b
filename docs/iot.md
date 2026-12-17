# IoT e interfaz local en tiempo real

**Mínimo de H3/H4:** web adaptable a móvil o app que funcione en la red local del taller. Mientras el robot está activo, actualizar el panel **al menos cada segundo** y mostrar marca temporal de la última lectura. Una aplicación nativa no es necesaria.

- Protocolo y justificación: **HTTP** (API REST con Flask) y panel **Plotly Dash** servido por el mismo proceso en la Raspberry Pi. El navegador consulta el estado cada 1 s (`dcc.Interval`, `REFRESH_MS = 1000`); la patrulla publica cada cambio de estado con `POST /api/mission_status`. Se eligió HTTP por sencillez: no requiere broker (MQTT) y cualquier navegador del taller sirve de cliente. Código: [`robot_dashboard.py`](../src/robotica/iot/robot_dashboard.py).
- Diagrama de red, dirección local y puerto **sin secretos**: navegador (portátil/móvil) → Wi-Fi del taller → Raspberry Pi `http://<ip-de-la-pi>:8050/`. El servidor escucha en `0.0.0.0:8050`. La patrulla corre en la misma Pi y envía su estado a la IP local del panel (constante `API_ESTADOS`).
- Cliente: navegador en portátil/móvil, `http://<ip-de-la-pi>:8050/`. Diseño en rejilla `auto-fit` (tarjetas de 420 px mínimo); en un móvil estrecho las tarjetas se apilan, pero no se ha probado en móvil.

```
Navegador ──GET cada 1 s (Dash)──▶ Flask :8050 en la Pi ──lanza/termina──▶ patrol_caidafinal.py
          ◀── estado, logs, temp. ──                     ◀── POST /api/mission_status ──┘
```

| Mensaje / endpoint | Origen → destino | Datos y unidades | Frecuencia | Validación y error |
| --- | --- | --- | --- | --- |
| Estado de misión y enlace | Robot → interfaz | `POST /api/mission_status {"status"}`; el panel añade la hora (HH:MM:SS) | Por cambio de estado; panel refresca cada 1 s | JSON sin `status` → 400. La patrulla usa timeout de 2 s y sigue si falla el envío. Indicador de conexión: **no implementado**. |
| Distancia frontal | Robot → interfaz | — | — | **No implementado:** la distancia no se envía al panel. |
| IA local y API externa | Robot → interfaz | `POST /api/local_ai`, `POST /api/external_ai` | Por evento | El asistente (`asistente.py --panel`) envía la orden y su estado a `local_ai`, y la clase de Qwen2.5-VL o `error: <motivo>` a `external_ai`. 249 envíos registrados en `panel_log.jsonl`, todos con HTTP 2xx. |
| Temperatura y batería | Pi → interfaz | °C (sysfs), V (ADC A4 de la HAT) | 1 s / 2 s | `None` → el panel muestra `N/A`. |
| Inicio supervisado | Interfaz → robot | Botón *Start patrol* o `POST /api/start_mission` | Por evento | Rechaza si ya hay patrulla o otra acción en curso (409). Sin autenticación. |
| Parada | Interfaz → robot | Botón *Stop / Repose* o `POST /api/stop` | Por evento | SIGINT → SIGTERM → SIGKILL a la patrulla y `stop_and_lie()`. |

## Seguridad y fallo de red

- **Autorización de órdenes:** ninguna; cualquiera en la red local puede pulsar *Start* o *Stop*. Aceptable solo en la red del taller.
- **Límite de velocidad:** fijo en el código de la patrulla (`VELOCIDAD_MARCHA = 98`); la web no envía velocidades ni acciones libres.
- **Heartbeat/watchdog:** cualquier petición HTTP (el panel abierto pide cada 1 s) renueva la actividad. Si pasan `WATCHDOG_TIMEOUT_S = 2` s sin peticiones (comprobado cada 0,2 s), se termina la patrulla y el robot se tumba; se dispara una vez por desconexión y una nueva petición lo rearma. Antes del 15 dic estaba a 15 s. Tumbarse tarda ~6 s.
- **Prioridad de parada:** *Stop* se ejecuta en un hilo y termina la patrulla antes de tumbar al robot; solo una acción de robot a la vez (`_robot_lock`).

| Ensayo | Fecha y commit | Esperado | Observado (s) | Evidencia |
| --- | --- | --- | --- | --- |
| Frecuencia de telemetría | Ensayo 1, `589b093` | ≤1 s entre actualizaciones | Refresco configurado a 1 s; gráfica de temperatura continua entre 04:24:09 y 04:25:27. Intervalo no medido con cronómetro. | [Captura](../media/evidencias/panel-ensayo1-0425.jpg) |
| Orden `PARADA` | Ensayo 1, `589b093` | Robot inmóvil | Patrulla terminada 1,4–2,4 s tras *Stop*; robot tumbado ~6 s tras *Stop*. | [Captura](../media/evidencias/panel-ensayo1-0425.jpg), [log](../media/evidencias/logs/ensayo1-estados_patrulla.csv) |
| Pérdida de enlace | Sin ensayar | Estado seguro en ≤2 s | — (watchdog a 2 s desde el 15 dic, pendiente de ensayo) | — |
| API externa no responde | Sin ensayar | Panel indica error; decisión local intacta | — (sin cliente de API) | — |
