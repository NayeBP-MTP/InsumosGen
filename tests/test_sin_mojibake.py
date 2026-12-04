"""Evita que vuelvan los textos "doble codificados" (p. ej. "quedÃ³" en vez de "quedó").

Pasa cuando un archivo UTF-8 se reabre como cp1252 y se guarda de nuevo: cada tilde/ñ
se vuelve dos caracteres, siendo el primero Ã o Â, que no son letras del español.
"""
import re
import subprocess
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
PATRON = re.compile("[ÃÂ][\u0080-¿ŒœŠšŸŽžƒˆ˜–—‘-„†-•…‰‹›€™]")
EXTENSIONES = {".py", ".md", ".sql", ".json", ".txt", ".yml", ".yaml"}


def _archivos_versionados():
    salida = subprocess.run(
        ["git", "ls-files"], cwd=RAIZ, capture_output=True, text=True, encoding="utf-8"
    ).stdout.splitlines()
    return [RAIZ / f for f in salida if Path(f).suffix in EXTENSIONES and (RAIZ / f).exists()]


def test_ningun_archivo_tiene_texto_doble_codificado():
    # Se excluyen documentos de referencia ajenos (transcripciones, esquemas) y este archivo.
    ignorar = ("InsumosGen/schema", ".claude/skills", "tests/test_sin_mojibake.py")
    culpables = []
    for ruta in _archivos_versionados():
        rel = ruta.relative_to(RAIZ).as_posix()
        if rel.startswith(ignorar):
            continue
        try:
            texto = ruta.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for n, linea in enumerate(texto.splitlines(), 1):
            if PATRON.search(linea):
                culpables.append(f"{rel}:{n}: {linea.strip()[:80]}")
    assert not culpables, "Texto doble codificado (mojibake):\n" + "\n".join(culpables[:20])
