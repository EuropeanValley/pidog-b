# IA local (planificador de órdenes) — paquete mínimo

Texto de la orden -> RAG de comandos (TF-IDF, sin embeddings) -> reglas y/o LLM local (Ollama) -> **plan propuesto**.
La IA solo PROPONE: el validador y la regla de seguridad deciden qué llega al robot.

- `robot_voz/planner.py` planificadores: reglas, LLM (Ollama / API compatible) e híbrido
- `robot_voz/rag.py`, `texto.py` recuperador de comandos y normalización en español
- `datos/catalogo.json` catálogo de comandos; `datos/frases_*.json` frases de evaluación
- `robot_voz/validador.py`, `estado.py`, `seguridad.py` (la puerta determinista; los tests del LLM la usan)
- `evaluar.py`, `medir.py`, `LLM_INSTALAR.md`

Probar: `python3 -m unittest discover -s tests -t .`   ·   `python3 evaluar.py datos/frases_dev.json`
Con LLM: `python3 evaluar.py datos/frases_llm.json --llm qwen2.5:1.5b` (necesita Ollama; sin probar aquí).
No incluye voz (Vosk), robot, cámara ni panel.
