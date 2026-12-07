import tkinter as tk
from tkinter import ttk

from insumos.pendientes import ESPERANDO_QA
from ui.portapapeles import copiar_reporte
from utils.reporte_soporte import (
    construir_reporte, contexto_de_soporte, fallos_de_historial, log_mas_reciente, secretos_de_soporte,
)
from utils.run_history import RunHistory


def open_history_dialog(parent: tk.Misc) -> None:
    """Ventana con el historial de intentos de venta, del más reciente al más antiguo."""
    BG = "#f5f5f5"

    dialog = tk.Toplevel(parent)
    dialog.title("Historial de ventas")
    dialog.configure(bg=BG)
    dialog.transient(parent)

    width, height = 980, 480
    parent.update_idletasks()
    x = parent.winfo_x() + (parent.winfo_width() - width) // 2
    y = parent.winfo_y() + (parent.winfo_height() - height) // 2
    dialog.geometry(f"{width}x{height}+{max(x, 0)}+{max(y, 0)}")

    registros = list(reversed(RunHistory.load()))
    ok = sum(1 for r in registros if r.get("estado") == "exitosa")
    qa = sum(1 for r in registros if r.get("estado") == ESPERANDO_QA)
    tk.Label(
        dialog, text=f"{len(registros)} intento(s) registrado(s) · {ok} exitoso(s) · "
                     f"{len(registros) - ok - qa} fallido(s)" + (f" · {qa} esperando QA" if qa else ""),
        font=("Segoe UI", 10), bg=BG, anchor="w"
    ).pack(fill="x", padx=16, pady=(12, 6))

    def construir() -> str:
        # Sin config de corrida a mano: se usa la última guardada (estrella, colaborador).
        try:
            from config.settings import Settings
            config = {"focus_id": Settings.ESTRELLA, "password": Settings.PASSWORD,
                      "numero_colaborador": Settings.NUMERO_COLABORADOR}
        except Exception:
            config = {}
        return construir_reporte(
            contexto_de_soporte(config), fallos_de_historial(RunHistory.load()),
            log_path=log_mas_reciente(), secretos=secretos_de_soporte(config),
        )

    copiar = tk.Button(
        dialog, text="📄 Copiar reporte de errores", font=("Segoe UI", 10, "bold"), relief="flat",
        bg="#e0e0e0", padx=12, pady=6, cursor="hand2",
        command=lambda: copiar_reporte(dialog, copiar, construir),
    )
    copiar.pack(side="bottom", pady=(0, 12))

    cols = ("fecha", "agencia", "metodo", "tipo", "seguro", "ronda", "estado", "detalle")
    frame = tk.Frame(dialog, bg=BG)
    frame.pack(fill="both", expand=True, padx=16, pady=(0, 12))

    tree = ttk.Treeview(frame, columns=cols, show="headings")
    for col, text, w in [
        ("fecha", "Fecha", 130), ("agencia", "Agencia", 100), ("metodo", "Método", 80),
        ("tipo", "Tipo", 45), ("seguro", "Seguro", 80), ("ronda", "Ronda", 50),
        ("estado", "Estado", 90), ("detalle", "Resultado", 380),
    ]:
        tree.heading(col, text=text)
        tree.column(col, width=w, anchor="w")
    tree.tag_configure("ok", foreground="#2e7d32")
    tree.tag_configure("fail", foreground="#c62828")
    tree.tag_configure("qa", foreground="#8d6e00")

    textos = {"exitosa": ("✔ Exitosa", "ok"), ESPERANDO_QA: ("⏸ Esperando QA", "qa")}
    for r in registros:
        texto, tag = textos.get(r.get("estado"), ("✖ Fallida", "fail"))
        tree.insert(
            "", "end",
            values=(
                r.get("fecha", ""), r.get("agencia", ""), r.get("metodo", ""),
                r.get("tipo", ""), r.get("seguro", ""), r.get("ronda", ""),
                texto, r.get("detalle", ""),
            ),
            tags=(tag,),
        )

    scroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=scroll.set)
    tree.pack(side="left", fill="both", expand=True)
    scroll.pack(side="right", fill="y")
