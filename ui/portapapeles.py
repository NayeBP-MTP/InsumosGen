import tkinter as tk
from tkinter import messagebox
from typing import Callable

from utils.paths import app_data_dir


def copiar_reporte(parent: tk.Misc, boton: tk.Button, construir: Callable[[], str]) -> bool:
    """
    Arma el reporte de soporte y lo copia al portapapeles; el botón dice "✔ Copiado" un momento.
    Si el portapapeles falla (o el reporte no se pudo armar) lo guarda en `reporte_soporte.txt` de la
    carpeta de datos y avisa dónde quedó. Devuelve True si quedó en el portapapeles.
    """
    texto_boton = boton.cget("text")
    try:
        texto = construir()
    except Exception as exc:
        messagebox.showerror("Copiar reporte", f"No se pudo armar el reporte: {exc}", parent=parent)
        return False
    try:
        parent.clipboard_clear()
        parent.clipboard_append(texto)
        parent.update()  # fija el contenido en el portapapeles del sistema
    except tk.TclError:
        ruta = app_data_dir() / "reporte_soporte.txt"
        ruta.write_text(texto, encoding="utf-8")
        messagebox.showwarning(
            "Copiar reporte",
            f"No se pudo usar el portapapeles. El reporte quedó guardado en:\n{ruta}\n\nEnvía ese archivo.",
            parent=parent,
        )
        return False
    boton.config(text="✔ Copiado")
    parent.after(2500, lambda: boton.winfo_exists() and boton.config(text=texto_boton))
    return True
