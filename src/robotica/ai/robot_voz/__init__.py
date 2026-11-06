"""Asistente de órdenes por voz para PiDog: STT -> RAG de comandos -> (LLM local) -> validador -> robot.

Regla de diseño (arquitectura del equipo): la IA solo PROPONE; nunca mueve motores.
Toda orden pasa por el validador y por la regla de seguridad antes de llegar al adaptador.
"""
