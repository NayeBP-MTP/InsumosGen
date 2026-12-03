import tkinter as tk
from tkinter import messagebox, ttk

from utils.catalog_db import CatalogDB


def open_agencias_dialog(parent: tk.Misc) -> bool:
    """
    Diálogo modal "Agencias": lista las agencias del catálogo local y permite agregar una, editar
    la etiqueta/estrella/contraseña/sección de una existente y desactivarla o reactivarla. Las
    contraseñas son de UAT y se guardan en el catálogo local (no se comparten entre equipos).
    Devuelve True si cambió algo (para que la ventana principal recargue sus listas).
    """
    BG = "#f5f5f5"
    ACCENT = "#1565C0"
    FONT_LABEL = ("Segoe UI", 10)
    FONT_TITLE = ("Segoe UI", 12, "bold")
    FONT_BTN = ("Segoe UI", 10, "bold")

    cambio = {"ok": False}
    estado = {"original": None}  # clave `agencia` de la fila en edición; None = agencia nueva

    dialog = tk.Toplevel(parent)
    dialog.title("Agencias")
    dialog.configure(bg=BG)
    dialog.transient(parent)
    dialog.grab_set()

    tk.Label(dialog, text="Agencias y estrellas", font=FONT_TITLE, bg=BG).pack(pady=(14, 2))
    tk.Label(
        dialog,
        text="Cada agencia lleva la estrella con la que se entra al portal. Se guardan en este equipo "
             "(catálogo local) y no se comparten con otras personas.",
        font=("Segoe UI", 9), bg=BG, fg="#555555", wraplength=560, justify="center",
    ).pack(padx=20, pady=(0, 8))

    # ── Lista ──
    zona = tk.Frame(dialog, bg=BG)
    zona.pack(fill="both", expand=True, padx=20)
    columnas = ("label", "agencia", "estrella", "seccion", "estado")
    tabla = ttk.Treeview(zona, columns=columnas, show="headings", height=9, selectmode="browse")
    for col, titulo, ancho in (("label", "Etiqueta", 150), ("agencia", "Agencia", 120),
                               ("estrella", "Estrella", 120), ("seccion", "Sección", 60),
                               ("estado", "Estado", 90)):
        tabla.heading(col, text=titulo)
        tabla.column(col, width=ancho, anchor="w")
    barra = ttk.Scrollbar(zona, orient="vertical", command=tabla.yview)
    tabla.configure(yscrollcommand=barra.set)
    tabla.pack(side="left", fill="both", expand=True)
    barra.pack(side="right", fill="y")
    tabla.tag_configure("inactiva", foreground="#999999")

    # ── Formulario ──
    form = tk.LabelFrame(dialog, text=" Datos de la agencia ", font=FONT_LABEL, bg=BG, padx=12, pady=8)
    form.pack(fill="x", padx=20, pady=(10, 0))
    form.grid_columnconfigure(1, weight=1)

    label_var, agencia_var = tk.StringVar(), tk.StringVar()
    estrella_var, password_var, seccion_var = tk.StringVar(), tk.StringVar(), tk.StringVar()

    def _campo(fila, etiqueta, variable, **kw):
        tk.Label(form, text=etiqueta, font=FONT_LABEL, bg=BG, anchor="w").grid(row=fila, column=0, sticky="w", pady=2)
        entrada = tk.Entry(form, textvariable=variable, font=FONT_LABEL, **kw)
        entrada.grid(row=fila, column=1, sticky="ew", padx=(8, 0), pady=2)
        return entrada

    _campo(0, "Etiqueta:", label_var)
    agencia_entry = _campo(1, "Agencia:", agencia_var)
    _campo(2, "Estrella:", estrella_var)
    password_entry = _campo(3, "Contraseña:", password_var, show="•")
    _campo(4, "Sección:", seccion_var, width=6)

    mostrar_var = tk.BooleanVar(value=False)
    tk.Checkbutton(
        form, text="Mostrar contraseña", variable=mostrar_var, bg=BG, font=("Segoe UI", 9),
        command=lambda: password_entry.configure(show="" if mostrar_var.get() else "•"),
    ).grid(row=5, column=1, sticky="w", padx=(8, 0))

    mensaje = tk.Label(dialog, text="", font=("Segoe UI", 9), bg=BG, fg="#c62828", wraplength=560, justify="left")
    mensaje.pack(padx=20, pady=(6, 0), anchor="w")

    def _recargar(seleccionar: str = None):
        tabla.delete(*tabla.get_children())
        for ag in CatalogDB.get_agencias(incluir_inactivas=True):
            activa = bool(ag["activa"])
            tabla.insert(
                "", "end", iid=ag["agencia"],
                values=(ag["label"], ag["agencia"], ag["focus_id"], ag["seccion"] or "",
                        "Activa" if activa else "Desactivada"),
                tags=() if activa else ("inactiva",),
            )
        if seleccionar and tabla.exists(seleccionar):
            tabla.selection_set(seleccionar)
            tabla.see(seleccionar)

    def _limpiar():
        estado["original"] = None
        for v in (label_var, agencia_var, estrella_var, password_var, seccion_var):
            v.set("")
        agencia_entry.configure(state="normal")
        desactivar_btn.configure(text="Desactivar", state="disabled")
        mensaje.configure(text="")
        tabla.selection_remove(tabla.selection())

    def _al_seleccionar(_e=None):
        sel = tabla.selection()
        if not sel:
            return
        fila = next((a for a in CatalogDB.get_agencias(incluir_inactivas=True) if a["agencia"] == sel[0]), None)
        if not fila:
            return
        estado["original"] = fila["agencia"]
        label_var.set(fila["label"])
        agencia_var.set(fila["agencia"])
        estrella_var.set(fila["focus_id"])
        password_var.set(fila["password"])
        seccion_var.set(fila["seccion"] or "")
        # La clave de agencia no se edita: las agencias de fábrica se vuelven a sembrar por ella.
        agencia_entry.configure(state="disabled")
        desactivar_btn.configure(
            text="Desactivar" if fila["activa"] else "Reactivar", state="normal")
        mensaje.configure(text="")

    def _guardar():
        original = estado["original"]
        clave = original or agencia_var.get().strip()
        errores = CatalogDB.validar_agencia(
            label_var.get(), clave, estrella_var.get(), password_var.get(), seccion_var.get(),
            agencia_original=original,
        )
        if errores:
            mensaje.configure(text="\n".join(errores), fg="#c62828")
            return
        CatalogDB.guardar_agencia(
            label_var.get(), clave, estrella_var.get(), password_var.get(), seccion_var.get(),
            agencia_original=original,
        )
        cambio["ok"] = True
        _recargar(seleccionar=clave)
        _al_seleccionar()
        mensaje.configure(text="✔ Guardada.", fg="#2e7d32")

    def _alternar_activa():
        original = estado["original"]
        if not original:
            return
        fila = next((a for a in CatalogDB.get_agencias(incluir_inactivas=True) if a["agencia"] == original), None)
        if not fila:
            return
        activar = not fila["activa"]
        if not activar and not messagebox.askyesno(
            "Desactivar agencia",
            f"¿Desactivar '{fila['label']}'? Dejará de salir en las listas (puedes reactivarla después).",
            parent=dialog,
        ):
            return
        CatalogDB.set_agencia_activa(original, activar)
        cambio["ok"] = True
        _recargar(seleccionar=original)
        _al_seleccionar()

    tabla.bind("<<TreeviewSelect>>", _al_seleccionar)

    botones = tk.Frame(dialog, bg=BG, pady=10)
    botones.pack()
    tk.Button(
        botones, text="Guardar", font=FONT_BTN, bg=ACCENT, fg="white", activebackground="#0d47a1",
        activeforeground="white", relief="flat", padx=14, pady=6, cursor="hand2", command=_guardar,
    ).pack(side="left", padx=6)
    tk.Button(
        botones, text="Nueva", font=FONT_BTN, relief="flat", padx=14, pady=6, cursor="hand2", command=_limpiar,
    ).pack(side="left", padx=6)
    desactivar_btn = tk.Button(
        botones, text="Desactivar", font=FONT_BTN, relief="flat", padx=14, pady=6, cursor="hand2",
        state="disabled", command=_alternar_activa,
    )
    desactivar_btn.pack(side="left", padx=6)
    tk.Button(
        botones, text="Cerrar", font=FONT_BTN, relief="flat", padx=14, pady=6, cursor="hand2",
        command=dialog.destroy,
    ).pack(side="left", padx=6)

    _recargar()
    dialog.update_idletasks()
    x = parent.winfo_x() + (parent.winfo_width() - dialog.winfo_width()) // 2
    y = parent.winfo_y() + max((parent.winfo_height() - dialog.winfo_height()) // 2, 0)
    dialog.geometry(f"+{max(x, 0)}+{max(y, 0)}")
    dialog.wait_window()
    return cambio["ok"]
