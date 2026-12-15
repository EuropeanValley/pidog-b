#!/usr/bin/env python3
"""
Robot dashboard (Plotly Dash) + REST API in a single process.

Install:
    pip install dash flask

Run:
    python robot_dashboard.py
    -> Dashboard: http://<raspberry-ip>:8050/
    -> API:       http://<raspberry-ip>:8050/api/...

API endpoints
-------------
POST /api/local_ai        {"voice command": "...", "status": "...", "command": "..."}
GET  /api/local_ai        latest entry + history

POST /api/external_ai     {"result": "...", "status": "..."}
GET  /api/external_ai     latest entry + history

POST /api/mission_status  {"status": "..."}
GET  /api/mission_status  current robot/mission status

GET  /api/temperature     Raspberry Pi core temperature (read locally)
GET  /api/battery         Battery voltage / level (Robot HAT ADC A4, read locally)

POST /api/stop            Stop the patrol and lie down (repose state)
POST /api/start_mission   Launch patrol_caidafinal.py
GET  /api/ping            Heartbeat for API clients (any request resets the watchdog)

Safety watchdog: if the API receives no request at all (no dashboard open, no
client) for WATCHDOG_TIMEOUT_S seconds, the robot goes to the repose state.

Examples:
    curl -X POST localhost:8050/api/local_ai -H "Content-Type: application/json" \
         -d '{"voice command": "go forward", "status": "ok", "command": "MOVE_FWD"}'
    curl -X POST localhost:8050/api/external_ai -H "Content-Type: application/json" \
         -d '{"result": "object: cup", "status": "done"}'
    curl -X POST localhost:8050/api/mission_status -H "Content-Type: application/json" \
         -d '{"status": "running"}'
    curl localhost:8050/api/temperature
"""

import atexit
import os
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from datetime import datetime

from dash import Dash, Input, Output, ctx, dcc, html
from flask import Flask, jsonify, request
import plotly.graph_objects as go

# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------
HOST = "0.0.0.0"
PORT = 8050
REFRESH_MS = 1000            # dashboard refresh interval
TEMP_SAMPLE_SECONDS = 1.0    # how often the CPU temperature is sampled
HISTORY_LEN = 120            # temperature points kept (~2 min at 1 Hz)
LOG_LEN = 50                 # entries kept for each AI log
ACTION_LOG_LEN = 200         # entries kept for the controls / mission logs
TEMP_WARN = 70.0             # °C
TEMP_CRIT = 80.0             # °C (Raspberry Pi starts throttling at ~80 °C)

# Battery (SunFounder Robot HAT: 2S Li-ion pack, ADC channel A4 through a
# 20K/10K voltage divider -> Vbat = V(A4) * 3)
BATTERY_SAMPLE_SECONDS = 2.0
BATTERY_DIVIDER = 3.0
BATTERY_EMPTY_V = 6.0        # Robot HAT power input range is 6.0 V - 8.4 V
BATTERY_FULL_V = 8.4
BATTERY_LED2_V = 7.6         # HAT indicator: 2 LEDs above this voltage
BATTERY_LED1_V = 7.15        # HAT indicator: 1 LED above this, none below

# Robot control
PATROL_SCRIPT = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "..",
    "mission",
    "patrol_caidafinal.py",
)
REST_TIMEOUT_S = 30          # max time allowed for the lie-down helper
WATCHDOG_ENABLED = True      # go to repose state when the API goes silent
WATCHDOG_TIMEOUT_S = 2.0     # seconds without any API/dashboard request (reto: <=2 s)
WATCHDOG_POLL_S = 0.2        # how often the watchdog checks for silence

# --------------------------------------------------------------------------
# Shared state (thread-safe)
# --------------------------------------------------------------------------
_lock = threading.Lock()

state = {
    "local_ai": deque(maxlen=LOG_LEN),
    "external_ai": deque(maxlen=LOG_LEN),
    "mission_status": {"status": "unknown", "updated": None},
    "mission_log": deque(maxlen=ACTION_LOG_LEN),   # every status change
    "control_log": deque(maxlen=ACTION_LOG_LEN),   # every button / API / watchdog action
    "temperature": {"current": None, "history": deque(maxlen=HISTORY_LEN)},
    "battery": {"voltage": None, "history": deque(maxlen=HISTORY_LEN)},
}


def now_str():
    return datetime.now().strftime("%H:%M:%S")


# --------------------------------------------------------------------------
# Raspberry Pi temperature
# --------------------------------------------------------------------------
def read_cpu_temperature():
    """Return the SoC/core temperature in °C, or None if unavailable.

    1) /sys/class/thermal/thermal_zone0/temp  (works on all Pi OS versions)
    2) `vcgencmd measure_temp`                (Raspberry Pi firmware tool)
    """
    # Method 1: sysfs (value in millidegrees Celsius)
    try:
        with open("/sys/class/thermal/thermal_zone0/temp", "r") as f:
            return round(int(f.read().strip()) / 1000.0, 1)
    except (OSError, ValueError):
        pass

    # Method 2: vcgencmd -> "temp=48.3'C"
    try:
        out = subprocess.check_output(
            ["vcgencmd", "measure_temp"], stderr=subprocess.DEVNULL, timeout=2
        ).decode()
        return round(float(out.split("=")[1].split("'")[0]), 1)
    except (OSError, subprocess.SubprocessError, IndexError, ValueError):
        pass

    return None


def temperature_worker():
    """Background thread that keeps sampling the temperature."""
    while True:
        temp = read_cpu_temperature()
        with _lock:
            state["temperature"]["current"] = temp
            if temp is not None:
                state["temperature"]["history"].append((now_str(), temp))
        time.sleep(TEMP_SAMPLE_SECONDS)


# --------------------------------------------------------------------------
# Battery (Robot HAT, ADC channel A4)
# --------------------------------------------------------------------------
_adc_a4 = None  # created lazily, only used from the battery thread


def read_battery_voltage():
    """Return the battery voltage in volts, or None if unavailable.

    Reads ADC channel A4 of the Robot HAT directly (Vbat = V(A4) * 3).
    Reading the ADC directly is deliberate: robot_hat.utils/device
    get_battery_voltage() fails in some library versions, so it is only
    used as a fallback.
    """
    global _adc_a4

    # Method 1: ADC("A4") directly
    try:
        if _adc_a4 is None:
            from robot_hat import ADC
            _adc_a4 = ADC("A4")
        return round(_adc_a4.read_voltage() * BATTERY_DIVIDER, 2)
    except Exception:
        _adc_a4 = None  # retry from scratch next time

    # Method 2: library helper (location differs between robot_hat versions)
    for modname in ("robot_hat.utils", "robot_hat.device"):
        try:
            module = __import__(modname, fromlist=["get_battery_voltage"])
            return round(float(module.get_battery_voltage()), 2)
        except Exception:
            continue

    return None


def battery_percent(voltage):
    """Rough charge estimate (0-100 %) from the pack voltage. Linear, so only
    a reference, like the LED indicator on the HAT."""
    if voltage is None:
        return None
    pct = (voltage - BATTERY_EMPTY_V) / (BATTERY_FULL_V - BATTERY_EMPTY_V) * 100
    return round(max(0.0, min(100.0, pct)))


def battery_level(voltage):
    """Same levels as the HAT's two indicator LEDs."""
    if voltage is None:
        return "unknown"
    if voltage > BATTERY_LED2_V:
        return "good"      # 2 LEDs on
    if voltage > BATTERY_LED1_V:
        return "medium"    # 1 LED on
    return "low"           # both LEDs off


def battery_worker():
    """Background thread that keeps sampling the battery voltage."""
    while True:
        volts = read_battery_voltage()
        with _lock:
            state["battery"]["voltage"] = volts
            if volts is not None:
                state["battery"]["history"].append((now_str(), volts))
        time.sleep(BATTERY_SAMPLE_SECONDS)


# --------------------------------------------------------------------------
# Robot control: patrol mission, repose state, API watchdog
# --------------------------------------------------------------------------
# The patrol runs as a separate process (so it can be stopped cleanly) and the
# lie-down is done by a short helper process too: only one process at a time
# should own the servos, so the patrol is always stopped *before* the helper
# starts.
REST_HELPER_CODE = (
    "from pidog import Pidog\n"
    "d = Pidog()\n"
    "try:\n"
    "    d.stop_and_lie()\n"
    "    d.wait_all_done()\n"
    "finally:\n"
    "    d.close()\n"
)

_robot_lock = threading.Lock()   # one robot action at a time
_patrol_proc = None
_robot_state = "unknown"         # "unknown" | "patrol" | "rest"
_last_activity = None            # monotonic time of the last HTTP request


def set_mission(status):
    with _lock:
        state["mission_status"] = {"status": status, "updated": now_str()}
        state["mission_log"].append({"time": now_str(), "status": status})


def log_control(message, ok=None):
    """Append a line to the Controls log (ok: True=green, False=red, None=neutral)."""
    with _lock:
        state["control_log"].append({"time": now_str(), "message": message, "ok": ok})
    print(f"[control] {message}", flush=True)


def _terminate_patrol(proc):
    """Stop the patrol gracefully: SIGINT first (PiDog scripts catch it and
    run my_dog.close()), then SIGTERM, then SIGKILL."""
    for sig, wait in ((signal.SIGINT, 6), (signal.SIGTERM, 3), (signal.SIGKILL, 2)):
        if proc.poll() is not None:
            return
        try:
            os.killpg(proc.pid, sig)  # started with start_new_session=True
        except ProcessLookupError:
            return
        try:
            proc.wait(timeout=wait)
            return
        except subprocess.TimeoutExpired:
            continue


def _monitor_patrol(proc):
    global _patrol_proc, _robot_state
    rc = proc.wait()
    if _patrol_proc is proc:  # ended by itself, not through stop_to_rest()
        _patrol_proc = None
        if rc == 0:
            _robot_state = "rest"  # the script closes Pidog -> lies down
            set_mission("finished")
            log_control("Patrol finished by itself", True)
        else:
            _robot_state = "unknown"
            set_mission(f"error (exit {rc})")
            log_control(f"Patrol crashed (exit code {rc})", False)


def _start_patrol():
    """Launch patrol_caidafinal.py. Returns (ok, message)."""
    global _patrol_proc, _robot_state
    if not _robot_lock.acquire(blocking=False):
        return False, "Another robot action is in progress"
    try:
        if _patrol_proc is not None and _patrol_proc.poll() is None:
            return False, "Patrol is already running"
        if not os.path.isfile(PATROL_SCRIPT):
            set_mission("error")
            return False, f"Script not found: {PATROL_SCRIPT}"
        proc = subprocess.Popen(
            [sys.executable, PATROL_SCRIPT],
            cwd=os.path.dirname(PATROL_SCRIPT),
            start_new_session=True,
        )
        _patrol_proc = proc
        _robot_state = "patrol"
        set_mission("running")
        threading.Thread(target=_monitor_patrol, args=(proc,), daemon=True).start()
        return True, "Patrol started"
    except OSError as e:
        set_mission("error")
        return False, f"Could not start patrol: {e}"
    finally:
        _robot_lock.release()


def _stop_to_rest(reason="manual"):
    """Stop any running patrol and make PiDog lie down. Returns (ok, message).
    Blocks for a few seconds: call it from a thread."""
    global _patrol_proc, _robot_state
    if not _robot_lock.acquire(blocking=False):
        return False, "Another robot action is in progress"
    try:
        print(f"[robot] going to repose state ({reason})", flush=True)
        set_mission("stopping")

        proc, _patrol_proc = _patrol_proc, None  # so the monitor stays silent
        if proc is not None:
            _terminate_patrol(proc)

        try:
            subprocess.run(
                [sys.executable, "-c", REST_HELPER_CODE],
                timeout=REST_TIMEOUT_S, check=True, capture_output=True,
            )
        except subprocess.CalledProcessError as e:
            tail = (e.stderr or b"").decode(errors="replace").strip().splitlines()[-1:]
            _robot_state = "unknown"
            set_mission("error")
            return False, "Could not lie down: " + (tail[0] if tail else f"exit {e.returncode}")
        except (OSError, subprocess.TimeoutExpired) as e:
            _robot_state = "unknown"
            set_mission("error")
            return False, f"Could not lie down: {e}"

        _robot_state = "rest"
        set_mission("rest")
        return True, "Robot is in repose state"
    finally:
        _robot_lock.release()


def start_patrol(source="dashboard"):
    """Start the patrol and record request + outcome in the Controls log."""
    log_control(f"Start patrol requested ({source})")
    ok, msg = _start_patrol()
    log_control(msg, ok)
    return ok, msg


def stop_to_rest(reason="manual"):
    """Go to repose state and record request + outcome in the Controls log."""
    log_control(f"Stop / repose requested ({reason})")
    ok, msg = _stop_to_rest(reason)
    log_control(msg, ok)
    return ok, msg


def watchdog_worker():
    """If the API goes silent for WATCHDOG_TIMEOUT_S, lie the robot down.
    Armed after the first request, so starting the script alone never moves
    the robot. Does nothing while the robot is already known to be at rest."""
    fired_for = None  # _last_activity value that already triggered a stop
    while True:
        time.sleep(WATCHDOG_POLL_S)
        last = _last_activity
        if (not WATCHDOG_ENABLED or last is None or _robot_state == "rest"
                or last == fired_for or _robot_lock.locked()):
            continue
        idle = time.monotonic() - last
        if idle > WATCHDOG_TIMEOUT_S:
            fired_for = last  # once per silence; a new request re-arms it
            stop_to_rest(f"API disconnected: no requests for {idle:.1f} s")


@atexit.register
def _stop_patrol_on_exit():
    proc = _patrol_proc
    if proc is not None and proc.poll() is None:
        _terminate_patrol(proc)


# --------------------------------------------------------------------------
# API (Flask)
# --------------------------------------------------------------------------
server = Flask(__name__)


@server.before_request
def _mark_activity():
    """Every request (API client or dashboard browser) counts as 'connected'."""
    global _last_activity
    _last_activity = time.monotonic()


@server.route("/api/ping", methods=["GET"])
def api_ping():
    return jsonify(ok=True)


@server.route("/api/stop", methods=["POST"])
def api_stop():
    threading.Thread(target=stop_to_rest, args=("API request",), daemon=True).start()
    return jsonify(ok=True, message="Going to repose state"), 202


@server.route("/api/start_mission", methods=["POST"])
def api_start_mission():
    ok, msg = start_patrol("API request")
    return jsonify(ok=ok, message=msg), (201 if ok else 409)


def _json_body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return None
    return data


@server.route("/api/local_ai", methods=["GET", "POST"])
def api_local_ai():
    if request.method == "POST":
        data = _json_body()
        if data is None:
            return jsonify(error="Body must be a JSON object"), 400

        # accept "voice command" (as specified) or "voice_command"
        voice = data.get("voice command", data.get("voice_command"))
        status = data.get("status")
        command = data.get("command")
        if voice is None and status is None and command is None:
            return jsonify(
                error='Expected fields: "voice command", "status", "command"'
            ), 400

        entry = {
            "time": now_str(),
            "voice command": voice,
            "status": status,
            "command": command,
        }
        with _lock:
            state["local_ai"].append(entry)
        return jsonify(ok=True, received=entry), 201

    with _lock:
        history = list(state["local_ai"])
    return jsonify(latest=history[-1] if history else None, history=history)


@server.route("/api/external_ai", methods=["GET", "POST"])
def api_external_ai():
    if request.method == "POST":
        data = _json_body()
        if data is None:
            return jsonify(error="Body must be a JSON object"), 400

        result = data.get("result")
        status = data.get("status")
        if result is None and status is None:
            return jsonify(error='Expected fields: "result", "status"'), 400

        entry = {"time": now_str(), "result": result, "status": status}
        with _lock:
            state["external_ai"].append(entry)
        return jsonify(ok=True, received=entry), 201

    with _lock:
        history = list(state["external_ai"])
    return jsonify(latest=history[-1] if history else None, history=history)


@server.route("/api/mission_status", methods=["GET", "POST"])
def api_mission_status():
    if request.method == "POST":
        data = _json_body()
        if data is None or "status" not in data:
            return jsonify(error='Expected field: "status"'), 400
        set_mission(str(data["status"]))
        with _lock:
            current = dict(state["mission_status"])
        return jsonify(ok=True, **current), 201

    with _lock:
        current = dict(state["mission_status"])
    return jsonify(**current)


@server.route("/api/temperature", methods=["GET"])
def api_temperature():
    with _lock:
        current = state["temperature"]["current"]
        history = [{"time": t, "temp": v} for t, v in state["temperature"]["history"]]
    return jsonify(temperature_c=current, unit="C", history=history)


@server.route("/api/battery", methods=["GET"])
def api_battery():
    with _lock:
        volts = state["battery"]["voltage"]
        history = [{"time": t, "voltage": v} for t, v in state["battery"]["history"]]
    return jsonify(
        voltage_v=volts,
        percent=battery_percent(volts),
        level=battery_level(volts),
        history=history,
    )


# --------------------------------------------------------------------------
# Dashboard (Dash, served by the same Flask server)
# --------------------------------------------------------------------------
app = Dash(__name__, server=server, title="Robot Dashboard")

CARD = {
    "background": "#1e2530",
    "borderRadius": "10px",
    "padding": "14px",
    "boxShadow": "0 2px 6px rgba(0,0,0,.4)",
}
BTN = {"flex": 1, "padding": "14px 10px", "border": "none", "borderRadius": "8px",
       "color": "#fff", "fontWeight": 700, "fontSize": "1em", "cursor": "pointer"}
LOG_BOX = {"marginTop": "10px", "maxHeight": "180px", "overflowY": "auto",
           "fontFamily": "monospace", "fontSize": "0.8em", "background": "#12161d",
           "borderRadius": "6px", "padding": "6px 8px"}
TH = {"textAlign": "left", "padding": "4px 8px", "borderBottom": "1px solid #445"}
TD = {"padding": "4px 8px", "borderBottom": "1px solid #2c3442"}

STATUS_COLORS = {
    "running": "#2ecc71", "ok": "#2ecc71", "done": "#2ecc71", "success": "#2ecc71",
    "idle": "#3498db", "waiting": "#3498db", "rest": "#3498db",
    "finished": "#2ecc71",
    "paused": "#f1c40f", "warning": "#f1c40f", "stopping": "#f1c40f",
    "error": "#e74c3c", "failed": "#e74c3c", "aborted": "#e74c3c",
}

app.layout = html.Div(
    style={"background": "#12161d", "color": "#e8eaed", "minHeight": "100vh",
           "padding": "16px", "fontFamily": "Segoe UI, Roboto, sans-serif"},
    children=[
        html.H2("Robot Dashboard", style={"marginTop": 0}),
        dcc.Interval(id="tick", interval=REFRESH_MS, n_intervals=0),
        html.Div(
            style={"display": "grid", "gap": "16px",
                   "gridTemplateColumns": "repeat(auto-fit, minmax(420px, 1fr))"},
            children=[
                html.Div(style=CARD, children=[
                    html.H4("Controls", style={"marginTop": 0}),
                    html.Div(style={"display": "flex", "gap": "12px"}, children=[
                        html.Button("Stop / Repose", id="btn-rest", n_clicks=0,
                                    style={**BTN, "background": "#c0392b"}),
                        html.Button("Start patrol", id="btn-patrol", n_clicks=0,
                                    style={**BTN, "background": "#27ae60"}),
                    ]),
                    html.Div(id="btn-sink", style={"display": "none"}),
                    html.Div(id="control-log", style=LOG_BOX),
                ]),
                html.Div(style=CARD, children=[
                    html.H4("Mission status", style={"marginTop": 0}),
                    html.Div(id="mission-box"),
                    html.Div(id="mission-log", style=LOG_BOX),
                ]),
                html.Div(style=CARD, children=[
                    html.H4("Raspberry core temperature", style={"marginTop": 0}),
                    dcc.Graph(id="temp-gauge", style={"height": "220px"},
                              config={"displayModeBar": False}),
                    dcc.Graph(id="temp-history", style={"height": "200px"},
                              config={"displayModeBar": False}),
                ]),
                html.Div(style=CARD, children=[
                    html.H4("Battery", style={"marginTop": 0}),
                    dcc.Graph(id="battery-gauge", style={"height": "220px"},
                              config={"displayModeBar": False}),
                    dcc.Graph(id="battery-history", style={"height": "200px"},
                              config={"displayModeBar": False}),
                    html.Div(id="battery-info",
                             style={"opacity": 0.8, "fontSize": "0.9em"}),
                ]),
                html.Div(style=CARD, children=[
                    html.H4("Local AI", style={"marginTop": 0}),
                    html.Div(id="local-ai-box"),
                ]),
                html.Div(style=CARD, children=[
                    html.H4("External AI", style={"marginTop": 0}),
                    html.Div(id="external-ai-box"),
                ]),
            ],
        ),
    ],
)


def _badge(text):
    color = STATUS_COLORS.get(str(text).lower(), "#7f8c8d")
    return html.Span(
        str(text).upper() if text is not None else "—",
        style={"background": color, "color": "#fff", "padding": "2px 10px",
               "borderRadius": "12px", "fontWeight": 600, "fontSize": "0.85em"},
    )


def _table(columns, rows):
    if not rows:
        return html.Div("No data yet…", style={"opacity": 0.6})
    header = html.Tr([html.Th(c.title(), style=TH) for c in columns])
    body = []
    for r in rows:
        cells = []
        for c in columns:
            v = r.get(c)
            cells.append(html.Td(_badge(v) if c == "status" else ("—" if v is None else str(v)),
                                 style=TD))
        body.append(html.Tr(cells))
    return html.Div(
        html.Table([html.Thead(header), html.Tbody(body)],
                   style={"width": "100%", "borderCollapse": "collapse", "fontSize": "0.9em"}),
        style={"maxHeight": "260px", "overflowY": "auto"},
    )


def _log_lines(rows, key):
    """Render log entries (newest first) as colored lines."""
    if not rows:
        return html.Div("No entries yet…", style={"opacity": 0.6})
    colors = {True: "#2ecc71", False: "#e74c3c"}
    return [
        html.Div([
            html.Span(f"{r['time']}  ", style={"opacity": 0.6}),
            html.Span(str(r[key]), style={"color": colors.get(r.get("ok"), "#e8eaed")}),
        ])
        for r in rows
    ]


@app.callback(
    Output("btn-sink", "children"),
    Input("btn-rest", "n_clicks"),
    Input("btn-patrol", "n_clicks"),
    prevent_initial_call=True,
)
def on_button(_rest, _patrol):
    # Results are written to the Controls log and shown by refresh()
    if ctx.triggered_id == "btn-rest":
        # Takes a few seconds: run in a thread, progress shows in Mission status
        threading.Thread(target=stop_to_rest, args=("dashboard button",),
                         daemon=True).start()
    elif ctx.triggered_id == "btn-patrol":
        start_patrol("dashboard button")
    return ""


@app.callback(
    Output("mission-box", "children"),
    Output("temp-gauge", "figure"),
    Output("temp-history", "figure"),
    Output("battery-gauge", "figure"),
    Output("battery-history", "figure"),
    Output("battery-info", "children"),
    Output("local-ai-box", "children"),
    Output("external-ai-box", "children"),
    Output("mission-log", "children"),
    Output("control-log", "children"),
    Input("tick", "n_intervals"),
)
def refresh(_):
    with _lock:
        mission = dict(state["mission_status"])
        temp = state["temperature"]["current"]
        hist = list(state["temperature"]["history"])
        volts = state["battery"]["voltage"]
        bat_hist = list(state["battery"]["history"])
        local = list(state["local_ai"])[::-1]       # newest first
        external = list(state["external_ai"])[::-1]
        mission_log = list(state["mission_log"])[::-1]
        control_log = list(state["control_log"])[::-1]

    # Mission status
    mission_view = html.Div([
        html.Span(_badge(mission["status"]), style={"fontSize": "1.4em"}),
        html.Div(f"Last update: {mission['updated'] or '—'}",
                 style={"opacity": 0.6, "marginTop": "8px", "fontSize": "0.85em"}),
    ])

    # Temperature gauge
    gauge = go.Figure(go.Indicator(
        mode="gauge+number",
        value=temp if temp is not None else 0,
        number={"suffix": " °C" if temp is not None else " (N/A)"},
        gauge={
            "axis": {"range": [20, 100]},
            "bar": {"color": "#e8eaed"},
            "steps": [
                {"range": [20, TEMP_WARN], "color": "#2ecc71"},
                {"range": [TEMP_WARN, TEMP_CRIT], "color": "#f1c40f"},
                {"range": [TEMP_CRIT, 100], "color": "#e74c3c"},
            ],
        },
    ))
    gauge.update_layout(margin=dict(l=20, r=20, t=20, b=10),
                        paper_bgcolor="rgba(0,0,0,0)", font={"color": "#e8eaed"})

    # Temperature history
    line = go.Figure(go.Scatter(
        x=[h[0] for h in hist], y=[h[1] for h in hist],
        mode="lines", line={"color": "#e67e22", "width": 2},
    ))
    line.update_layout(
        margin=dict(l=40, r=10, t=10, b=30),
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font={"color": "#e8eaed"}, yaxis_title="°C",
        xaxis={"showgrid": False}, yaxis={"gridcolor": "#2c3442"},
    )

    # Battery gauge (voltage, with the HAT's LED thresholds as color zones)
    bat_gauge = go.Figure(go.Indicator(
        mode="gauge+number",
        value=volts if volts is not None else 0,
        number={"suffix": " V" if volts is not None else " (N/A)",
                "valueformat": ".2f"},
        gauge={
            "axis": {"range": [BATTERY_EMPTY_V, BATTERY_FULL_V]},
            "bar": {"color": "#e8eaed"},
            "steps": [
                {"range": [BATTERY_EMPTY_V, BATTERY_LED1_V], "color": "#e74c3c"},
                {"range": [BATTERY_LED1_V, BATTERY_LED2_V], "color": "#f1c40f"},
                {"range": [BATTERY_LED2_V, BATTERY_FULL_V], "color": "#2ecc71"},
            ],
        },
    ))
    bat_gauge.update_layout(margin=dict(l=20, r=20, t=20, b=10),
                            paper_bgcolor="rgba(0,0,0,0)", font={"color": "#e8eaed"})

    bat_line = go.Figure(go.Scatter(
        x=[h[0] for h in bat_hist], y=[h[1] for h in bat_hist],
        mode="lines", line={"color": "#3498db", "width": 2},
    ))
    bat_line.update_layout(
        margin=dict(l=40, r=10, t=10, b=30),
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font={"color": "#e8eaed"}, yaxis_title="V",
        xaxis={"showgrid": False}, yaxis={"gridcolor": "#2c3442"},
    )

    pct = battery_percent(volts)
    level = battery_level(volts)
    bat_info = html.Div([
        f"Estimated charge: {pct} %  " if pct is not None else "Estimated charge: —  ",
        _badge({"good": "ok", "medium": "warning", "low": "error"}.get(level, level)),
    ])

    local_view = _table(["time", "voice command", "status", "command"], local)
    external_view = _table(["time", "result", "status"], external)
    return (mission_view, gauge, line, bat_gauge, bat_line, bat_info,
            local_view, external_view,
            _log_lines(mission_log, "status"), _log_lines(control_log, "message"))


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------
if __name__ == "__main__":
    threading.Thread(target=temperature_worker, daemon=True).start()
    threading.Thread(target=battery_worker, daemon=True).start()
    threading.Thread(target=watchdog_worker, daemon=True).start()
    app.run(host=HOST, port=PORT, debug=False)
