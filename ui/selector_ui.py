import base64
import json
import math
import re
import os
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from keyring.errors import KeyringError

from config.credentials import CredentialStore
from config.legacy_env import importar_env
from config.settings import Settings
from config.sucursales import SUCURSALES, get_sucursal_by_nombre
from services.connection_gate import HOSTS_ARRANQUE, HOSTS_BD, hosts_requeridos, hosts_sin_configurar, probar_hosts
from ui.agencias_ui import open_agencias_dialog
from ui.conexiones_ui import open_connections_dialog
from ui.history_ui import open_history_dialog
from ui.recetas_ui import etiquetas_recetas, receta_id_de_etiqueta
from utils import updater
from utils.catalog_db import CatalogDB
from utils.vpn_check import verificar_vpn
from utils.paths import app_data_dir, app_instalada
from utils import photo_quality
from utils.prereqs import faltantes as prerrequisitos_faltantes
from utils.procesos import python_ejecutable
from version import __version__


PROJECT_ROOT = Path(__file__).resolve().parents[1]
# Seam para pruebas: la calidad de la selfie se revisa con OpenCV y se cachea por archivo.
evaluar_selfie = photo_quality.evaluar_selfie_cacheada
RUN_CONFIG_PATH = app_data_dir() / "run_config.json"
ENV_LEGADO = Path(__file__).resolve().parents[1] / ".env"
INSUMOS = [
    ("OF", "Oferta (solo inserción en BD)"),
    ("VENTA", "Venta (CN / CF)"),
    ("REGISTRO", "Registrar Cliente"),  # "Creación de Cliente para Registro": venta + receta de insumo
    ("AGENCIA", "Nueva estructura de agencia"),
]
MODO_CREAR_NUEVO = "nuevo"
MODO_REUSAR = "reusar"
NIVELES_PRECIO = [
    ("", "Ninguno"),
    ("N1", "N1"),
    ("N2", "N2"),
    ("N3", "N3"),
    ("PP20", "PP20"),
    ("PP25", "PP25"),
]
INSUMO_PLACEHOLDER = "Selecciona una opción"
USER_SETTINGS_PATH = app_data_dir() / "user_settings.json"
DEFAULT_CELULAR = "5513096751"
DEFAULT_CORREO = "luis.andrade@mtpinternational.mx"
EMAIL_REGEX = re.compile(
    r"^[A-Za-z0-9]+([._%+-][A-Za-z0-9]+)*"       # parte local: sin puntos al borde ni dobles
    r"@([A-Za-z0-9]+(-[A-Za-z0-9]+)*\.)+[A-Za-z]{2,}$"  # dominio con TLD de 2+ letras
)


def correo_valido(correo: str) -> bool:
    """Checks básicos: sin espacios, un solo @, parte local/dominio bien formados y longitudes."""
    local, _, _dominio = correo.partition("@")
    return len(correo) <= 254 and len(local) <= 64 and bool(EMAIL_REGEX.match(correo))
NOMBRE_INE_REGEX = re.compile(r"^[A-ZÁÉÍÓÚÜÑ]+( [A-ZÁÉÍÓÚÜÑ]+)*$")
COLABORADOR_REGEX = re.compile(r"^[0-9]$")
CELULAR_REGEX = re.compile(r"^[0-9]{10}$")
AJUSTES_INCOMPLETOS_TEXTO = "Completa los ajustes de usuario para continuar"
ATRIBUCION = "Desarrollado por NayeBP-MTP"


class SelectorUI:

    def __init__(self, config_path: Path = None):
        # run.py pasa su propia ruta (por PID) para que dos ventanas de
        # `python run.py` corriendo a la vez no se pisen el config una a la otra.
        # Sin ella (uso directo/pruebas), se usa la ruta fija de siempre.
        self.config_path = config_path or RUN_CONFIG_PATH

        self.root = tk.Tk()
        self.root.title(f"InsumosGen v{__version__}: Configuración de ejecución")
        self.root.resizable(False, False)
        self._icon_img = self._make_snowflake_icon()
        self.root.iconphoto(True, self._icon_img)

        self.credenciales = CredentialStore()
        self.agencias = CatalogDB.get_agencias()
        self.metodos = CatalogDB.get_metodos_entrega()

        self.insumo_var = tk.StringVar()  # código: OF / VENTA
        self.insumo_label_var = tk.StringVar(value=INSUMO_PLACEHOLDER)

        # Oferta y Agencia: lista de filas independientes (ver _agregar_fila_oferta /
        # _agregar_fila_agencia). Venta: igual patrón — una lista de "lotes", cada uno
        # con su propia agencia/tipo(CF o CN)/método/seguro/cantidad (ver
        # _agregar_fila_venta), para poder combinar p. ej. 5 CN en Izcalli + 3 CF en
        # Tijuana en una sola corrida.
        self.ofertas_rows = []
        self.agencias_rows = []
        self.ventas_rows = []
        # "Registrar Cliente" reutiliza el panel de lotes de Venta, pero con su propia lista: cada lote
        # lleva una receta obligatoria y los lotes de un insumo no aparecen en el otro.
        self.registro_rows = []
        self._combos_cache = {}  # branch -> lista de combos DM/AM ya consultados
        self.tomar_capturas_var = tk.BooleanVar(value=False)
        self.navegador_var = tk.StringVar(value="visible")  # "visible" / "headless"

        self.user_settings = self._load_user_settings()
        self.celular_var = tk.StringVar(value=self.user_settings.get("celular", DEFAULT_CELULAR))
        self.correo_var = tk.StringVar(value=self.user_settings.get("correo", DEFAULT_CORREO))
        # Sin valor por defecto: el usuario debe capturarlos antes de poder operar.
        self.nombre_ine_var = tk.StringVar(value=self.user_settings.get("nombre_ine", ""))
        self.colaborador_var = tk.StringVar(value=self.user_settings.get("numero_colaborador", ""))
        # Avanzado: pedir el OTP de Legalario por send-code (con código) en vez de send-code-new.
        self.otp_redireccion_var = tk.BooleanVar(
            value=bool(self.user_settings.get("legalario_otp_redireccion", True)))

        self.confirmed = False

        self._build_ui()
        self._importar_env_legado()
        self._agregar_fila_oferta()
        self._agregar_fila_agencia()
        self._agregar_fila_venta("VENTA")
        self._agregar_fila_venta("REGISTRO")
        self._lock_window_size()
        self._actualizar_gate_ajustes()
        # Al volver a la ventana se reevalúa el gate: así se libera solo tras instalar Chrome o el driver.
        self.root.bind("<FocusIn>", self._al_enfocar)
        # Si falta algo obligatorio, abre las ventanas necesarias una tras otra (tras mostrar la ventana).
        self._dialogos_arranque = bool(self._pasos_de_arranque())
        if self._dialogos_arranque:
            self.root.after(300, self._primer_arranque)
        self.root.after(500, self._tras_actualizar)
        self._iniciar_comprobacion_arranque()

    def _al_enfocar(self, event):
        if event.widget is self.root:
            self._actualizar_gate_ajustes()

    def _prerrequisitos_pendientes(self) -> list:
        """Programas externos (Chrome, driver ODBC) que faltan en este equipo."""
        return prerrequisitos_faltantes()

    def _avisar_prerrequisitos(self):
        """Avisa de lo que falta instalar y ofrece abrir las páginas de descarga."""
        faltan = self._prerrequisitos_pendientes()
        if not faltan:
            return
        texto = ("Para usar InsumosGen necesitas instalar:\n\n"
                 + "\n\n".join(f"• {p.nombre}\n  {p.detalle}" for p in faltan)
                 + "\n\n¿Quieres abrir las páginas de descarga?")
        if messagebox.askyesno("Faltan programas por instalar", texto, parent=self.root):
            for p in faltan:
                webbrowser.open(p.url)

    def _conexiones_pendientes(self) -> list:
        """Hosts que toda corrida necesita y aún no están configurados (sin almacén seguro: todos)."""
        try:
            return hosts_sin_configurar(self.credenciales, HOSTS_ARRANQUE)
        except KeyringError:
            return list(HOSTS_ARRANQUE)

    def _pasos_de_arranque(self) -> list:
        """Ventanas que hay que abrir al iniciar, en este orden: 'prerrequisitos', 'conexiones' y 'ajustes'."""
        pasos = []
        if self._prerrequisitos_pendientes():
            pasos.append("prerrequisitos")
        if self._conexiones_pendientes():
            pasos.append("conexiones")
        if not self._ajustes_completos()[0]:
            pasos.append("ajustes")
        return pasos

    def _primer_arranque(self):
        """Abre, una tras otra, las ventanas de lo que falta; el gate de la pantalla principal sigue bloqueado hasta completarlo."""
        for paso in self._pasos_de_arranque():
            if paso == "prerrequisitos":
                self._avisar_prerrequisitos()
            elif paso == "conexiones":
                open_connections_dialog(
                    self.root, self.credenciales, hosts=HOSTS_ARRANQUE,
                    mensaje="Para empezar necesitas la conexión a la base de datos de Pesos_Offer (botDB y "
                            "Originacion), que toda ejecución usa. Captúrala y pruébala; las demás "
                            "conexiones se te piden cuando una ejecución las necesite.",
                )
            else:
                self._open_settings_dialog()
        self._dialogos_arranque = False
        self._actualizar_gate_ajustes()

    # --- Actualizaciones ---------------------------------------------------------------------------------

    def _iniciar_comprobacion_arranque(self):
        """Consulta GitHub en un hilo (una vez por arranque de la app); el aviso sale sin pisar otras ventanas."""
        self._resultado_arranque = None
        self._comprobacion_lista = False
        if not app_instalada():
            # Clon de desarrollo: la versión sale del repo y no hay nada que actualizar; ni se consulta GitHub.
            self._comprobacion_lista = True
            return

        def _trabajo():
            self._resultado_arranque = updater.comprobar_al_arrancar()
            self._comprobacion_lista = True

        threading.Thread(target=_trabajo, daemon=True).start()
        self.root.after(1000, self._esperar_comprobacion_arranque)

    def _esperar_comprobacion_arranque(self):
        if not self._comprobacion_lista or self._dialogos_arranque:
            self.root.after(500, self._esperar_comprobacion_arranque)
            return
        resultado = self._resultado_arranque
        if resultado and resultado.hay_nueva:
            self._ofrecer_actualizacion(resultado, self.root)

    def _tras_actualizar(self):
        """Si la app acaba de actualizarse (o la actualización falló y se restauró), lo avisa y limpia app.old."""
        resultado = updater.cerrar_actualizacion()
        if not resultado:
            return
        if resultado.get("ok"):
            messagebox.showinfo("InsumosGen", resultado.get("mensaje", "Actualización completada."), parent=self.root)
        else:
            messagebox.showwarning(
                "No se pudo actualizar",
                resultado.get("mensaje", "La actualización falló.") + "\n\nSigues con tu versión anterior. "
                "Puedes descargar el instalador nuevo desde " + updater.URL_RELEASES, parent=self.root)

    def _ofrecer_actualizacion(self, resultado, parent):
        """Muestra las notas de la versión nueva y, si el usuario acepta, la instala (o abre la descarga)."""
        notas = resultado.notas if len(resultado.notas) <= 700 else resultado.notas[:700].rstrip() + "…"
        cuerpo = (f"Hay una versión nueva de InsumosGen: {resultado.version_nueva} "
                  f"(tienes la {resultado.version_actual}).\n\n" + (notas + "\n\n" if notas else ""))
        if resultado.puede_actualizar_solo:
            if messagebox.askyesno(
                    "Actualización disponible",
                    cuerpo + "¿Actualizar ahora? La app se cerrará y volverá a abrirse sola.", parent=parent):
                self._instalar_actualizacion(resultado, parent)
        elif messagebox.askyesno("Actualización disponible", cuerpo + "¿Abrir la página de descarga?", parent=parent):
            webbrowser.open(resultado.url_setup or resultado.url_pagina)

    def _instalar_actualizacion(self, resultado, parent):
        """Descarga y prepara la versión nueva (con una ventana de avance) y cierra la app para que update.py la aplique."""
        instalacion = updater.carpeta_instalacion()
        if instalacion is None:
            webbrowser.open(resultado.url_pagina)
            return

        ventana = tk.Toplevel(parent)
        ventana.title("Actualizando")
        ventana.resizable(False, False)
        ventana.transient(parent)
        ventana.grab_set()
        ventana.protocol("WM_DELETE_WINDOW", lambda: None)  # no se cierra a media descarga
        tk.Label(ventana, text=f"Descargando la versión {resultado.version_nueva}…", font=("Segoe UI", 10),
                 padx=30, pady=14).pack()
        barra = ttk.Progressbar(ventana, length=280, mode="indeterminate")
        barra.pack(padx=30, pady=(0, 18))
        barra.start(15)

        estado = {"hecho": 0, "total": 0, "fin": False, "error": None}

        def _trabajo():
            try:
                updater.descargar_actualizacion(
                    resultado, instalacion, progreso=lambda h, t: estado.update(hecho=h, total=t))
            except Exception as e:
                estado["error"] = e
            estado["fin"] = True

        threading.Thread(target=_trabajo, daemon=True).start()

        def _sondear():
            if not estado["fin"]:
                if estado["total"] and str(barra.cget("mode")) == "indeterminate":
                    barra.stop()
                    barra.config(mode="determinate", maximum=estado["total"])
                if estado["total"]:
                    barra["value"] = estado["hecho"]
                ventana.after(150, _sondear)
                return
            ventana.destroy()
            error = estado["error"]
            if error is None:
                try:
                    updater.lanzar_actualizacion(instalacion, os.getpid())
                except OSError as e:
                    messagebox.showerror("No se pudo actualizar", f"No se pudo iniciar la actualización ({e}).",
                                         parent=parent)
                    return
                sys.exit(0)  # update.py espera a que este proceso termine para cambiar la carpeta app
            if isinstance(error, updater.PythonNuevoError):
                if messagebox.askyesno("Actualización disponible", f"{error}\n\n¿Abrir la página de descarga?",
                                       parent=parent):
                    webbrowser.open(resultado.url_setup or resultado.url_pagina)
            else:
                messagebox.showerror(
                    "No se pudo actualizar",
                    f"{error}\n\nPuedes descargar el instalador manualmente desde {updater.URL_RELEASES}",
                    parent=parent)

        ventana.after(150, _sondear)
        ventana.wait_window()

    def _abrir_conexiones(self):
        """Botón 🔌: abre todas las conexiones y refresca el gate (puede completar lo que faltaba)."""
        open_connections_dialog(self.root, self.credenciales)
        self._actualizar_gate_ajustes()

    def _abrir_agencias(self):
        """Botón 🏢: edita el catálogo local de agencias y recarga las listas desplegables."""
        if open_agencias_dialog(self.root):
            self.agencias = CatalogDB.get_agencias()
            self._renderizar_filas_venta()
            self._renderizar_filas_oferta()

    @staticmethod
    def _estado_archivos() -> list:
        """Checks obligatorios de archivos: [(etiqueta, ok, detalle)]. Orden fijo: selfie, INE, comprobante, video."""
        def _lleno(ruta) -> bool:
            p = Path(ruta)
            return p.is_file() and p.stat().st_size > 0

        selfie = Path(Settings.LEGALARIO_SELFIE_IMAGE_PATH)
        video = Path(Settings.LEGALARIO_SELFIE_VIDEO_PATH)
        faltan_ine = [
            lado for lado, ruta in (("frontal", Settings.LEGALARIO_FRONT_IMAGE_PATH),
                                    ("trasera", Settings.LEGALARIO_BACK_IMAGE_PATH))
            if not _lleno(ruta)
        ]

        calidad = evaluar_selfie(selfie) if _lleno(selfie) else None
        aceptada = calidad is not None and not calidad.ok and calidad.utilizable             and photo_quality.esta_aceptada(selfie)
        selfie_ok = calidad is not None and (calidad.ok or aceptada)
        ine_ok = not faltan_ine
        comprobante_ok = _lleno(Settings.COMPROBANTE_DOMICILIO_PATH)
        video_ok = _lleno(video) and selfie_ok and video.stat().st_mtime >= selfie.stat().st_mtime
        if video_ok:
            video_detalle = ""
        elif not video.is_file():
            video_detalle = "Falta generarlo con el botón de abajo" if selfie_ok else "Requiere primero la foto de frente"
        elif not selfie_ok:
            video_detalle = "Requiere primero la foto de frente"
        else:
            video_detalle = "Es anterior a la foto de frente; vuelve a generarlo"
        return [
            ("Foto de frente (selfie) cargada y con calidad", selfie_ok,
             "Aceptada con advertencias de calidad" if aceptada else
             ("" if selfie_ok else (calidad.resumen if calidad else "Súbela con el botón de abajo"))),
            ("Foto INE frontal y trasera cargadas", ine_ok,
             "" if ine_ok else "Falta la INE " + " y la INE ".join(faltan_ine)),
            ("Comprobante de domicilio cargado", comprobante_ok,
             "" if comprobante_ok else "Súbelo con el botón de abajo"),
            ("Video generado a partir de la foto de frente", video_ok, video_detalle),
        ]

    def _ajustes_completos(self) -> tuple:
        """(ok, motivos) — todos los ajustes de usuario deben estar llenos y válidos."""
        motivos = []
        celular = self.celular_var.get().strip()
        if not CELULAR_REGEX.match(celular):
            motivos.append("Número de celular")
        if not correo_valido(self.correo_var.get().strip()):
            motivos.append("Correo electrónico")
        if not NOMBRE_INE_REGEX.match(self.nombre_ine_var.get().strip()):
            motivos.append("Nombre como aparece en la INE")
        if not COLABORADOR_REGEX.match(self.colaborador_var.get().strip()):
            motivos.append("Número de colaborador")
        motivos += [etiqueta for etiqueta, ok, _ in self._estado_archivos() if not ok]
        return not motivos, motivos

    def _actualizar_gate_ajustes(self):
        """Bloquea la elección de insumo mientras falten conexiones o ajustes de usuario."""
        ok, motivos = self._ajustes_completos()
        conexiones = self._conexiones_pendientes()
        programas = self._prerrequisitos_pendientes()
        if ok and not conexiones and not programas:
            self.ajustes_aviso.pack_forget()
            self.insumo_combo.configure(state="readonly")
            return
        pendientes = [f"Instalar {p.nombre}" for p in programas]
        pendientes += [f"Conexión {HOSTS_BD[h].titulo}" for h in conexiones] + motivos
        self.ajustes_aviso.configure(
            text="⚠ Completa lo pendiente para continuar (🔌 Conexiones, ⚙ Ajustes o instala lo que falta).\nPendiente: "
                 + ", ".join(pendientes)
        )
        self.ajustes_aviso.pack(fill="x", pady=(0, 8), before=self.insumo_combo)
        self.insumo_combo.configure(state="disabled")
        if self.insumo_var.get():
            self._volver_al_menu()

    @staticmethod
    def _load_user_settings() -> dict:
        if USER_SETTINGS_PATH.exists():
            try:
                return json.loads(USER_SETTINGS_PATH.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                return {}
        return {}

    def _save_user_settings(self):
        USER_SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
        USER_SETTINGS_PATH.write_text(
            json.dumps(self.user_settings, indent=2, ensure_ascii=False),
            encoding="utf-8"
        )

    @staticmethod
    def _add_tooltip(widget, text: str):
        tooltip = {"win": None}

        def _show(_event):
            x = widget.winfo_rootx()
            y = widget.winfo_rooty() + widget.winfo_height() + 4
            win = tk.Toplevel(widget)
            win.wm_overrideredirect(True)
            win.wm_geometry(f"+{x}+{y}")
            tk.Label(
                win, text=text, font=("Segoe UI", 9), bg="#333333", fg="white",
                padx=8, pady=3
            ).pack()
            tooltip["win"] = win

        def _hide(_event):
            if tooltip["win"] is not None:
                tooltip["win"].destroy()
                tooltip["win"] = None

        widget.bind("<Enter>", _show)
        widget.bind("<Leave>", _hide)

    @staticmethod
    def _make_snowflake_icon(size: int = 32, bg: str = "#1565C0", fg: str = "#ffffff") -> tk.PhotoImage:
        img = tk.PhotoImage(width=size, height=size)
        img.put(bg, to=(0, 0, size, size))
        cx = cy = (size - 1) / 2
        radius = size * 0.42

        def set_px(x, y):
            xi, yi = int(round(x)), int(round(y))
            if 0 <= xi < size and 0 <= yi < size:
                img.put(fg, (xi, yi))

        for i in range(6):
            angle = i * math.pi / 3
            dx, dy = math.cos(angle), math.sin(angle)
            for t in range(int(radius) + 1):
                set_px(cx + dx * t, cy + dy * t)
            for frac in (0.55, 0.85):
                bx = cx + dx * radius * frac
                by = cy + dy * radius * frac
                pdx, pdy = -dy, dx
                tick_len = radius * 0.18
                for s in range(-int(tick_len), int(tick_len) + 1):
                    set_px(bx + pdx * s * 0.3, by + pdy * s * 0.3)
        return img

    def _lock_window_size(self, width: int = 600):
        """Mide el estado con más contenido (panel de venta) y fija ese alto para
        toda la navegación, evitando que la ventana crezca/encoja entre pasos."""
        self.root.update_idletasks()
        heights = [self.root.winfo_reqheight()]

        self.title_label.pack_forget()
        self.step1_frame.pack_forget()
        self.step2_header.pack(fill="x")
        for panel in (self.panel_oferta, self.panel_venta, self.panel_agencia):
            panel.pack(fill="x")
            self.root.update_idletasks()
            heights.append(self.root.winfo_reqheight())
            panel.pack_forget()
        self.step2_header.pack_forget()

        self.title_label.pack(fill="x")
        self.step1_frame.pack(fill="x")

        self._fixed_height = max(heights)
        self._center_window(width, self._fixed_height)

    def _center_window(self, width: int, height: int = None):
        self.root.update_idletasks()
        if height is None:
            height = self.root.winfo_reqheight()
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        x = (sw - width) // 2
        y = (sh - height) // 2
        self.root.geometry(f"{width}x{height}+{x}+{y}")

    def _build_ui(self):
        BG = "#f5f5f5"
        ACCENT = "#1565C0"
        FONT_LABEL = ("Segoe UI", 10)
        FONT_TITLE = ("Segoe UI", 13, "bold")
        FONT_BTN = ("Segoe UI", 10, "bold")
        self._FONT_LABEL = FONT_LABEL
        self._FONT_BTN = FONT_BTN
        self._BG = BG

        self.root.configure(bg=BG)

        # ── Título ──────────────────────────────────────────────
        self.title_frame = tk.Frame(self.root, bg=ACCENT, pady=14)
        self.title_frame.pack(fill="x")
        self.title_frame.grid_columnconfigure(0, weight=1)

        self.title_left = tk.Frame(self.title_frame, bg=ACCENT)
        self.title_left.grid(row=0, column=0, sticky="ew", padx=(20, 10))

        self.title_label = tk.Label(
            self.title_left,
            text="Automatización - Provident UAT",
            font=FONT_TITLE,
            bg=ACCENT,
            fg="white",
            anchor="w"
        )
        self.title_label.pack(fill="x")

        # ── Encabezado del paso 2 (dentro de la barra azul) ─────
        self.step2_header = tk.Frame(self.title_left, bg=ACCENT)

        self.back_btn = tk.Button(
            self.step2_header,
            text="◀",
            font=("Segoe UI", 11, "bold"),
            bg="#0d47a1",
            fg="white",
            activebackground="#0a3a75",
            activeforeground="white",
            relief="flat",
            bd=0,
            padx=8,
            pady=2,
            cursor="hand2",
            command=self._volver_al_menu
        )
        self.back_btn.pack(side="left", padx=(0, 12))

        self.step2_title = tk.Label(
            self.step2_header, text="", font=("Segoe UI", 15, "bold"), bg=ACCENT, fg="white", anchor="w"
        )
        self.step2_title.pack(side="left", fill="x", expand=True)

        ajustes_btn = tk.Button(
            self.title_frame,
            text="⚙",
            font=("Segoe UI", 15),
            bg=ACCENT,
            fg="white",
            activebackground="#0d47a1",
            activeforeground="white",
            relief="flat",
            bd=0,
            cursor="hand2",
            command=self._open_settings_dialog
        )
        ajustes_btn.grid(row=0, column=2, sticky="e", padx=(0, 15))
        self._add_tooltip(ajustes_btn, "Ajustes")

        historial_btn = tk.Button(
            self.title_frame,
            text="📋",
            font=("Segoe UI", 15),
            bg=ACCENT,
            fg="white",
            activebackground="#0d47a1",
            activeforeground="white",
            relief="flat",
            bd=0,
            cursor="hand2",
            command=lambda: open_history_dialog(self.root)
        )
        historial_btn.grid(row=0, column=1, sticky="e", padx=(0, 10))
        self._add_tooltip(historial_btn, "Historial")

        conexiones_btn = tk.Button(
            self.title_frame,
            text="🔌",
            font=("Segoe UI", 15),
            bg=ACCENT,
            fg="white",
            activebackground="#0d47a1",
            activeforeground="white",
            relief="flat",
            bd=0,
            cursor="hand2",
            command=self._abrir_conexiones
        )
        conexiones_btn.grid(row=0, column=3, sticky="e", padx=(0, 15))
        self._add_tooltip(conexiones_btn, "Conexiones")

        agencias_btn = tk.Button(
            self.title_frame,
            text="🏢",
            font=("Segoe UI", 15),
            bg=ACCENT,
            fg="white",
            activebackground="#0d47a1",
            activeforeground="white",
            relief="flat",
            bd=0,
            cursor="hand2",
            command=self._abrir_agencias
        )
        agencias_btn.grid(row=0, column=4, sticky="e", padx=(0, 15))
        self._add_tooltip(agencias_btn, "Agencias y estrellas")

        # ── Paso 1: tipo de insumo ──────────────────────────────
        form = tk.Frame(self.root, bg=BG, padx=40, pady=12)
        form.pack(fill="x")

        self.step1_frame = tk.Frame(form, bg=BG)
        self.step1_frame.pack(fill="x")

        tk.Label(
            self.step1_frame, text="¿Qué deseas realizar?", font=FONT_TITLE, bg=BG, anchor="w"
        ).pack(fill="x", pady=(0, 6))
        self.insumo_combo = ttk.Combobox(
            self.step1_frame, textvariable=self.insumo_label_var,
            values=[texto for _, texto in INSUMOS], state="readonly", width=40
        )
        self.insumo_combo.pack(fill="x", pady=(0, 12))
        self.ajustes_aviso = tk.Label(
            self.step1_frame, text="", font=("Segoe UI", 9), bg=BG, fg="#c62828",
            wraplength=480, justify="left", anchor="w"
        )
        self.insumo_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_insumo_changed())

        # ── Paso 2a: opciones de Oferta (lista de filas independientes) ──
        self.panel_oferta = tk.Frame(form, bg=BG)

        OFERTAS_CANVAS_HEIGHT = 300
        ofertas_scroll_area = tk.Frame(self.panel_oferta, bg=BG)
        ofertas_scroll_area.pack(fill="x")

        self.ofertas_canvas = tk.Canvas(
            ofertas_scroll_area, bg=BG, highlightthickness=0, height=OFERTAS_CANVAS_HEIGHT
        )
        ofertas_scrollbar = ttk.Scrollbar(
            ofertas_scroll_area, orient="vertical", command=self.ofertas_canvas.yview
        )
        self.ofertas_canvas.configure(yscrollcommand=ofertas_scrollbar.set)
        self.ofertas_canvas.pack(side="left", fill="both", expand=True)
        ofertas_scrollbar.pack(side="right", fill="y")

        self.ofertas_list_frame = tk.Frame(self.ofertas_canvas, bg=BG)
        self._ofertas_canvas_window = self.ofertas_canvas.create_window(
            (0, 0), window=self.ofertas_list_frame, anchor="nw"
        )

        def _actualizar_scrollregion(_e=None):
            self.ofertas_canvas.configure(scrollregion=self.ofertas_canvas.bbox("all"))

        def _ajustar_ancho_interno(event):
            self.ofertas_canvas.itemconfig(self._ofertas_canvas_window, width=event.width)

        self.ofertas_list_frame.bind("<Configure>", _actualizar_scrollregion)
        self.ofertas_canvas.bind("<Configure>", _ajustar_ancho_interno)

        def _on_mousewheel(event):
            self.ofertas_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

        self.ofertas_canvas.bind("<Enter>", lambda _e: self.ofertas_canvas.bind_all("<MouseWheel>", _on_mousewheel))
        self.ofertas_canvas.bind("<Leave>", lambda _e: self.ofertas_canvas.unbind_all("<MouseWheel>"))

        tk.Button(
            self.panel_oferta,
            text="+ Agregar oferta",
            font=FONT_LABEL,
            bg="#e0e0e0",
            relief="flat",
            cursor="hand2",
            command=self._agregar_fila_oferta
        ).pack(anchor="w", pady=(8, 10))

        # ── Paso 2b: opciones de Venta (lista de lotes independientes, cada uno
        # con su propia agencia/tipo/método/seguro/cantidad — ver _agregar_fila_venta)
        self.panel_venta = tk.Frame(form, bg=BG)

        self.lotes_label = tk.Label(
            self.panel_venta, text="Lotes de venta:", font=FONT_LABEL, bg=BG, anchor="w"
        )
        self.lotes_label.pack(fill="x", pady=(0, 6))

        VENTAS_CANVAS_HEIGHT = 220
        ventas_scroll_area = tk.Frame(self.panel_venta, bg=BG)
        ventas_scroll_area.pack(fill="x")

        self.ventas_canvas = tk.Canvas(
            ventas_scroll_area, bg=BG, highlightthickness=0, height=VENTAS_CANVAS_HEIGHT
        )
        ventas_scrollbar = ttk.Scrollbar(
            ventas_scroll_area, orient="vertical", command=self.ventas_canvas.yview
        )
        self.ventas_canvas.configure(yscrollcommand=ventas_scrollbar.set)
        self.ventas_canvas.pack(side="left", fill="both", expand=True)
        ventas_scrollbar.pack(side="right", fill="y")

        self.ventas_list_frame = tk.Frame(self.ventas_canvas, bg=BG)
        self._ventas_canvas_window = self.ventas_canvas.create_window(
            (0, 0), window=self.ventas_list_frame, anchor="nw"
        )

        def _actualizar_scrollregion_ventas(_e=None):
            self.ventas_canvas.configure(scrollregion=self.ventas_canvas.bbox("all"))

        def _ajustar_ancho_interno_ventas(event):
            self.ventas_canvas.itemconfig(self._ventas_canvas_window, width=event.width)

        self.ventas_list_frame.bind("<Configure>", _actualizar_scrollregion_ventas)
        self.ventas_canvas.bind("<Configure>", _ajustar_ancho_interno_ventas)

        def _on_mousewheel_ventas(event):
            self.ventas_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

        self.ventas_canvas.bind("<Enter>", lambda _e: self.ventas_canvas.bind_all("<MouseWheel>", _on_mousewheel_ventas))
        self.ventas_canvas.bind("<Leave>", lambda _e: self.ventas_canvas.unbind_all("<MouseWheel>"))

        self.agregar_lote_btn = tk.Button(
            self.panel_venta,
            text="+ Agregar lote de venta",
            font=FONT_LABEL,
            bg="#e0e0e0",
            relief="flat",
            cursor="hand2",
            command=self._agregar_fila_venta
        )
        self.agregar_lote_btn.pack(anchor="w", pady=(8, 10))

        tk.Checkbutton(
            self.panel_venta,
            text="Tomar capturas paso a paso de la venta",
            variable=self.tomar_capturas_var,
            font=FONT_LABEL,
            bg=BG,
            activebackground=BG,
            cursor="hand2"
        ).pack(anchor="w", pady=(6, 0))

        if Settings.PARALELISMO_HABILITADO:  # el navegador invisible está incompleto: oculto por ahora
            tk.Label(
                self.panel_venta, text="Navegador:", font=FONT_LABEL, bg=BG, anchor="w"
            ).pack(fill="x", pady=(10, 4))
            navegador_frame = tk.Frame(self.panel_venta, bg=BG)
            navegador_frame.pack(fill="x", pady=(0, 4))
            tk.Radiobutton(
                navegador_frame, text="Ver el navegador paso a paso", value="visible",
                variable=self.navegador_var, font=FONT_LABEL, bg=BG, activebackground=BG,
                cursor="hand2"
            ).pack(anchor="w")
            tk.Radiobutton(
                navegador_frame, text="Ejecutar en segundo plano (sin mostrar el navegador)",
                value="headless", variable=self.navegador_var, font=FONT_LABEL, bg=BG,
                activebackground=BG, cursor="hand2"
            ).pack(anchor="w")

        # ── Paso 2c: opciones de Nueva estructura de agencia ──────
        self.panel_agencia = tk.Frame(form, bg=BG)

        AGENCIAS_CANVAS_HEIGHT = 300
        agencias_scroll_area = tk.Frame(self.panel_agencia, bg=BG)
        agencias_scroll_area.pack(fill="x")

        self.agencias_canvas = tk.Canvas(
            agencias_scroll_area, bg=BG, highlightthickness=0, height=AGENCIAS_CANVAS_HEIGHT
        )
        agencias_scrollbar = ttk.Scrollbar(
            agencias_scroll_area, orient="vertical", command=self.agencias_canvas.yview
        )
        self.agencias_canvas.configure(yscrollcommand=agencias_scrollbar.set)
        self.agencias_canvas.pack(side="left", fill="both", expand=True)
        agencias_scrollbar.pack(side="right", fill="y")

        self.agencias_list_frame = tk.Frame(self.agencias_canvas, bg=BG)
        self._agencias_canvas_window = self.agencias_canvas.create_window(
            (0, 0), window=self.agencias_list_frame, anchor="nw"
        )

        def _actualizar_scrollregion_agencias(_e=None):
            self.agencias_canvas.configure(scrollregion=self.agencias_canvas.bbox("all"))

        def _ajustar_ancho_interno_agencias(event):
            self.agencias_canvas.itemconfig(self._agencias_canvas_window, width=event.width)

        self.agencias_list_frame.bind("<Configure>", _actualizar_scrollregion_agencias)
        self.agencias_canvas.bind("<Configure>", _ajustar_ancho_interno_agencias)

        def _on_mousewheel_agencias(event):
            self.agencias_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

        self.agencias_canvas.bind(
            "<Enter>", lambda _e: self.agencias_canvas.bind_all("<MouseWheel>", _on_mousewheel_agencias)
        )
        self.agencias_canvas.bind("<Leave>", lambda _e: self.agencias_canvas.unbind_all("<MouseWheel>"))

        tk.Button(
            self.panel_agencia,
            text="+ Agregar agencia",
            font=FONT_LABEL,
            bg="#e0e0e0",
            relief="flat",
            cursor="hand2",
            command=self._agregar_fila_agencia
        ).pack(anchor="w", pady=(8, 10))

        # ── Botón Iniciar ────────────────────────────────────────
        btn_frame = tk.Frame(self.root, bg=BG)
        btn_frame.pack(fill="x", side="bottom", pady=(6, 20))

        self.confirm_btn = tk.Button(
            btn_frame,
            text="Elige un insumo para continuar",
            font=FONT_BTN,
            bg=ACCENT,
            fg="white",
            activebackground="#0d47a1",
            activeforeground="white",
            disabledforeground="white",
            relief="flat",
            padx=20,
            pady=8,
            cursor="hand2",
            state="disabled",
            command=self._on_confirm
        )
        self.confirm_btn.pack()

    def _cambiar_cantidad_fila_venta(self, row: dict, delta: int):
        var = row["cantidad_var"]
        var.set(max(1, min(50, var.get() + delta)))
        self._actualizar_texto_boton_venta()

    def _modo_lotes(self) -> str:
        """Qué insumo usa hoy el panel de lotes: "REGISTRO" (Registrar Cliente) o "VENTA"."""
        return "REGISTRO" if self.insumo_var.get() == "REGISTRO" else "VENTA"

    def _filas_lotes(self, modo: str = None) -> list:
        return self.registro_rows if (modo or self._modo_lotes()) == "REGISTRO" else self.ventas_rows

    def _agregar_fila_venta(self, modo: str = None):
        modo = modo or self._modo_lotes()
        fila = {
            "tipo_var": tk.StringVar(value="CN"),
            "agencia_var": tk.StringVar(),
            "metodo_var": tk.StringVar(),
            "seguro_var": tk.StringVar(value="si"),  # "si" / "no"
            "cantidad_var": tk.IntVar(value=1),
        }
        if modo == "REGISTRO":
            fila["receta_var"] = tk.StringVar(value=etiquetas_recetas("CN")[0])
        self._filas_lotes(modo).append(fila)
        if modo == self._modo_lotes():
            self._renderizar_filas_venta()
            self._actualizar_texto_boton_venta()

    @staticmethod
    def _on_tipo_lote_cambiado(row: dict):
        """Al cambiar CN/CF del lote, el desplegable de receta ofrece solo las de ese tipo de venta."""
        if "receta_combo" not in row:  # lote de Venta: sin receta
            return
        opciones = etiquetas_recetas(row["tipo_var"].get())
        row["receta_combo"].configure(values=opciones)
        if row["receta_var"].get() not in opciones:
            row["receta_var"].set(opciones[0])

    def _quitar_fila_venta(self, row: dict):
        filas = self._filas_lotes()
        if len(filas) <= 1:
            return
        filas.remove(row)
        self._renderizar_filas_venta()
        self._actualizar_texto_boton_venta()

    def _actualizar_texto_boton_venta(self):
        """Pluraliza el botón de confirmar cuando el total de ventas pedidas es > 1."""
        if self.insumo_var.get() not in ("VENTA", "REGISTRO"):
            return
        total = sum(row["cantidad_var"].get() for row in self._filas_lotes())
        if self._modo_lotes() == "REGISTRO":
            texto = "▶  Registrar Clientes" if total > 1 else "▶  Registrar Cliente"
        else:
            texto = "▶  Crear Ventas" if total > 1 else "▶  Crear Venta"
        self.confirm_btn.configure(text=texto)

    def _renderizar_filas_venta(self):
        FONT_LABEL = self._FONT_LABEL
        FONT_BTN = self._FONT_BTN
        CARD_BG = "#ffffff"
        for child in self.ventas_list_frame.winfo_children():
            child.destroy()

        filas = self._filas_lotes()
        registro = self._modo_lotes() == "REGISTRO"
        for idx, row in enumerate(filas, start=1):
            card = tk.Frame(self.ventas_list_frame, bg=CARD_BG, relief="groove", bd=1)
            card.pack(fill="x", pady=(0, 10))
            inner = tk.Frame(card, bg=CARD_BG, padx=12, pady=10)
            inner.pack(fill="x")

            header = tk.Frame(inner, bg=CARD_BG)
            header.pack(fill="x", pady=(0, 8))
            tk.Label(
                header, text=f"Lote {idx}", font=("Segoe UI", 10, "bold"), bg=CARD_BG
            ).pack(side="left")
            if len(filas) > 1:
                tk.Button(
                    header, text="✕ Quitar", font=("Segoe UI", 8), bg=CARD_BG, fg="#c62828",
                    relief="flat", cursor="hand2",
                    command=lambda r=row: self._quitar_fila_venta(r)
                ).pack(side="right")

            tk.Label(inner, text="Tipo de cliente:", font=FONT_LABEL, bg=CARD_BG, anchor="w").pack(fill="x")
            tipo_frame = tk.Frame(inner, bg=CARD_BG)
            tipo_frame.pack(fill="x", pady=(2, 8))
            tk.Radiobutton(
                tipo_frame, text="Cliente nuevo (CN)", value="CN", variable=row["tipo_var"],
                font=FONT_LABEL, bg=CARD_BG, activebackground=CARD_BG, cursor="hand2",
                command=lambda r=row: self._on_tipo_lote_cambiado(r)
            ).pack(side="left", padx=(0, 16))
            tk.Radiobutton(
                tipo_frame, text="Cliente frecuente (CF)", value="CF", variable=row["tipo_var"],
                font=FONT_LABEL, bg=CARD_BG, activebackground=CARD_BG, cursor="hand2",
                command=lambda r=row: self._on_tipo_lote_cambiado(r)
            ).pack(side="left")

            tk.Label(inner, text="Agencia:", font=FONT_LABEL, bg=CARD_BG, anchor="w").pack(fill="x")
            agencia_combo = ttk.Combobox(
                inner, textvariable=row["agencia_var"],
                values=[ag["label"] for ag in self.agencias], state="readonly"
            )
            agencia_combo.pack(fill="x", pady=(2, 8))

            tk.Label(inner, text="Método de entrega:", font=FONT_LABEL, bg=CARD_BG, anchor="w").pack(fill="x")
            metodo_combo = ttk.Combobox(
                inner, textvariable=row["metodo_var"],
                values=[m["nombre"] for m in self.metodos], state="readonly"
            )
            metodo_combo.pack(fill="x", pady=(2, 8))

            tk.Label(inner, text="¿Con seguro?", font=FONT_LABEL, bg=CARD_BG, anchor="w").pack(fill="x")
            seguro_frame = tk.Frame(inner, bg=CARD_BG)
            seguro_frame.pack(fill="x", pady=(2, 8))
            tk.Radiobutton(
                seguro_frame, text="Con seguro", value="si", variable=row["seguro_var"],
                font=FONT_LABEL, bg=CARD_BG, activebackground=CARD_BG, cursor="hand2"
            ).pack(side="left", padx=(0, 16))
            tk.Radiobutton(
                seguro_frame, text="Sin seguro", value="no", variable=row["seguro_var"],
                font=FONT_LABEL, bg=CARD_BG, activebackground=CARD_BG, cursor="hand2"
            ).pack(side="left")

            if registro:
                tk.Label(
                    inner, text="Tipo de Insumo:", font=FONT_LABEL, bg=CARD_BG, anchor="w"
                ).pack(fill="x")
                receta_combo = ttk.Combobox(
                    inner, textvariable=row["receta_var"],
                    values=etiquetas_recetas(row["tipo_var"].get()), state="readonly"
                )
                receta_combo.pack(fill="x", pady=(2, 8))
                row["receta_combo"] = receta_combo
                self._add_tooltip(
                    receta_combo,
                    "Tras la venta, deja al cliente listo para la Mobile App (renombra, crea Agreement/cliente, "
                    "etc.). Si la receta tiene pausa de QA, queda esperando en la pantalla de resultados."
                )

            tk.Label(inner, text="Cantidad:", font=FONT_LABEL, bg=CARD_BG, anchor="w").pack(fill="x")
            cantidad_frame = tk.Frame(inner, bg=CARD_BG)
            cantidad_frame.pack(anchor="w", pady=(2, 0))
            tk.Button(
                cantidad_frame, text="−", font=FONT_BTN, width=2, relief="flat", bg="#e0e0e0",
                command=lambda r=row: self._cambiar_cantidad_fila_venta(r, -1)
            ).pack(side="left")
            tk.Label(
                cantidad_frame, textvariable=row["cantidad_var"],
                font=("Segoe UI", 11, "bold"), bg=CARD_BG, width=4
            ).pack(side="left")
            tk.Button(
                cantidad_frame, text="+", font=FONT_BTN, width=2, relief="flat", bg="#e0e0e0",
                command=lambda r=row: self._cambiar_cantidad_fila_venta(r, 1)
            ).pack(side="left")

        # El Canvas de ventas tiene alto fijo (VENTAS_CANVAS_HEIGHT) y hace scroll
        # internamente, así que agregar/quitar filas ya no cambia el tamaño de la ventana.

    def _agregar_fila_oferta(self):
        self.ofertas_rows.append({
            "agencia_var": tk.StringVar(),
            "tipo_var": tk.StringVar(value="AGREGAR"),
            "nivel_var": tk.StringVar(value=""),
            "nivel_label_var": tk.StringVar(value="Ninguno"),
        })
        self._renderizar_filas_oferta()

    def _quitar_fila_oferta(self, row: dict):
        if len(self.ofertas_rows) <= 1:
            return
        self.ofertas_rows.remove(row)
        self._renderizar_filas_oferta()

    def _actualizar_aviso_fila_oferta(self, row: dict):
        aviso = row.get("aviso_label")
        if aviso is None:
            return
        agencia_label = row["agencia_var"].get()
        nivel = row["nivel_var"].get()
        if nivel and agencia_label and not Settings.agencia_es_unbundling(agencia_label):
            aviso.configure(
                text=(
                    f"⚠ '{agencia_label}' no está en la lista de sucursales Unbundling: "
                    f"según la regla de negocio, no debería llevar nivel {nivel}."
                )
            )
        else:
            aviso.configure(text="")

    def _renderizar_filas_oferta(self):
        FONT_LABEL = self._FONT_LABEL
        CARD_BG = "#ffffff"
        for child in self.ofertas_list_frame.winfo_children():
            child.destroy()

        for idx, row in enumerate(self.ofertas_rows, start=1):
            card = tk.Frame(self.ofertas_list_frame, bg=CARD_BG, relief="groove", bd=1)
            card.pack(fill="x", pady=(0, 10))
            inner = tk.Frame(card, bg=CARD_BG, padx=12, pady=10)
            inner.pack(fill="x")

            header = tk.Frame(inner, bg=CARD_BG)
            header.pack(fill="x", pady=(0, 8))
            tk.Label(
                header, text=f"Oferta {idx}", font=("Segoe UI", 10, "bold"), bg=CARD_BG
            ).pack(side="left")
            if len(self.ofertas_rows) > 1:
                tk.Button(
                    header, text="✕ Quitar", font=("Segoe UI", 8), bg=CARD_BG, fg="#c62828",
                    relief="flat", cursor="hand2",
                    command=lambda r=row: self._quitar_fila_oferta(r)
                ).pack(side="right")

            tk.Label(inner, text="Agencia:", font=FONT_LABEL, bg=CARD_BG, anchor="w").pack(fill="x")
            agencia_combo = ttk.Combobox(
                inner, textvariable=row["agencia_var"],
                values=[ag["label"] for ag in self.agencias], state="readonly"
            )
            agencia_combo.pack(fill="x", pady=(2, 8))

            tk.Label(inner, text="Tipo de oferta:", font=FONT_LABEL, bg=CARD_BG, anchor="w").pack(fill="x")
            tipo_frame = tk.Frame(inner, bg=CARD_BG)
            tipo_frame.pack(fill="x", pady=(2, 8))
            tk.Radiobutton(
                tipo_frame, text="Agregar", value="AGREGAR", variable=row["tipo_var"],
                font=FONT_LABEL, bg=CARD_BG, activebackground=CARD_BG, cursor="hand2"
            ).pack(side="left", padx=(0, 16))
            tk.Radiobutton(
                tipo_frame, text="Refin", value="REFIN", variable=row["tipo_var"],
                font=FONT_LABEL, bg=CARD_BG, activebackground=CARD_BG, cursor="hand2"
            ).pack(side="left")

            tk.Label(
                inner, text="Nivel de precio / promoción:", font=FONT_LABEL, bg=CARD_BG, anchor="w"
            ).pack(fill="x")
            nivel_combo = ttk.Combobox(
                inner, textvariable=row["nivel_label_var"],
                values=[texto for _, texto in NIVELES_PRECIO], state="readonly", width=20
            )
            nivel_combo.pack(anchor="w", pady=(2, 4))

            aviso = tk.Label(
                inner, text="", font=("Segoe UI", 8), bg=CARD_BG, fg="#c62828",
                wraplength=460, justify="left", anchor="w"
            )
            aviso.pack(fill="x")
            row["aviso_label"] = aviso

            def _on_fila_changed(_e=None, r=row):
                codigo = next(
                    c for c, texto in NIVELES_PRECIO if texto == r["nivel_label_var"].get()
                )
                r["nivel_var"].set(codigo)
                self._actualizar_aviso_fila_oferta(r)

            agencia_combo.bind("<<ComboboxSelected>>", _on_fila_changed)
            nivel_combo.bind("<<ComboboxSelected>>", _on_fila_changed)

        # El Canvas de ofertas tiene alto fijo (OFERTAS_CANVAS_HEIGHT) y hace scroll
        # internamente, así que agregar/quitar filas ya no cambia el tamaño de la ventana.

    def _agregar_fila_agencia(self):
        self.agencias_rows.append({
            "sucursal_var": tk.StringVar(value=SUCURSALES[0]["nombre"]),
            "modo_var": tk.StringVar(value=MODO_CREAR_NUEVO),
            "combo_label_var": tk.StringVar(value=""),
            "combo": None,
        })
        self._renderizar_filas_agencia()

    def _quitar_fila_agencia(self, row: dict):
        if len(self.agencias_rows) <= 1:
            return
        self.agencias_rows.remove(row)
        self._renderizar_filas_agencia()

    def _combos_de_sucursal(self, nombre_sucursal: str) -> list:
        """Combos DM/AM existentes para esa sucursal, consultados en vivo a
        Challenger_uat (se cachean en memoria mientras dura la ventana). Devuelve
        lista vacía (sin lanzar) si no hay conexión — el usuario puede seguir
        creando un DM/AM nuevo."""
        sucursal = get_sucursal_by_nombre(nombre_sucursal)
        branch = sucursal["branch"]
        if branch in self._combos_cache:
            return self._combos_cache[branch]
        try:
            from services.agency_repository import ChallengerRepository
            combos = ChallengerRepository().get_dm_am_combos(branch)
        except Exception:
            combos = []
        self._combos_cache[branch] = combos
        return combos

    @staticmethod
    def _etiqueta_combo(combo: dict) -> str:
        return (
            f"{combo['dm_code']} ({combo['dm_name']}) · Sección {combo['section']} · "
            f"{combo['am_text']} ({combo['am_name']})"
        )

    def _renderizar_filas_agencia(self):
        FONT_LABEL = self._FONT_LABEL
        CARD_BG = "#ffffff"
        for child in self.agencias_list_frame.winfo_children():
            child.destroy()

        for idx, row in enumerate(self.agencias_rows, start=1):
            card = tk.Frame(self.agencias_list_frame, bg=CARD_BG, relief="groove", bd=1)
            card.pack(fill="x", pady=(0, 10))
            inner = tk.Frame(card, bg=CARD_BG, padx=12, pady=10)
            inner.pack(fill="x")

            header = tk.Frame(inner, bg=CARD_BG)
            header.pack(fill="x", pady=(0, 8))
            tk.Label(
                header, text=f"Agencia {idx}", font=("Segoe UI", 10, "bold"), bg=CARD_BG
            ).pack(side="left")
            if len(self.agencias_rows) > 1:
                tk.Button(
                    header, text="✕ Quitar", font=("Segoe UI", 8), bg=CARD_BG, fg="#c62828",
                    relief="flat", cursor="hand2",
                    command=lambda r=row: self._quitar_fila_agencia(r)
                ).pack(side="right")

            tk.Label(inner, text="Sucursal:", font=FONT_LABEL, bg=CARD_BG, anchor="w").pack(fill="x")
            sucursal_combo = ttk.Combobox(
                inner, textvariable=row["sucursal_var"],
                values=[s["nombre"] for s in SUCURSALES], state="readonly"
            )
            sucursal_combo.pack(fill="x", pady=(2, 8))

            tk.Label(inner, text="DM / AM:", font=FONT_LABEL, bg=CARD_BG, anchor="w").pack(fill="x")
            modo_frame = tk.Frame(inner, bg=CARD_BG)
            modo_frame.pack(fill="x", pady=(2, 8))
            modo_nuevo_rb = tk.Radiobutton(
                modo_frame, text="Crear equipo nuevo", value=MODO_CREAR_NUEVO, variable=row["modo_var"],
                font=FONT_LABEL, bg=CARD_BG, activebackground=CARD_BG, cursor="hand2"
            )
            modo_nuevo_rb.pack(side="left", padx=(0, 16))
            modo_reusar_rb = tk.Radiobutton(
                modo_frame, text="Reutilizar existente", value=MODO_REUSAR, variable=row["modo_var"],
                font=FONT_LABEL, bg=CARD_BG, activebackground=CARD_BG, cursor="hand2"
            )
            modo_reusar_rb.pack(side="left")

            combo_label = tk.Label(
                inner, text="Equipo (DM/AM) a reutilizar:", font=FONT_LABEL, bg=CARD_BG, anchor="w"
            )
            combo_combo = ttk.Combobox(
                inner, textvariable=row["combo_label_var"], values=[], state="readonly"
            )
            aviso = tk.Label(
                inner, text="", font=("Segoe UI", 8), bg=CARD_BG, fg="#c62828",
                wraplength=460, justify="left", anchor="w"
            )

            def _refrescar_combos(r=row, lbl=combo_label, cmb=combo_combo, av=aviso):
                if r["modo_var"].get() != MODO_REUSAR:
                    lbl.pack_forget()
                    cmb.pack_forget()
                    av.configure(text="")
                    av.pack_forget()
                    r["combo"] = None
                    return
                combos = self._combos_de_sucursal(r["sucursal_var"].get())
                etiquetas = [self._etiqueta_combo(c) for c in combos]
                lbl.pack(fill="x")
                cmb.configure(values=etiquetas)
                cmb.pack(fill="x", pady=(2, 4))
                if not combos:
                    av.configure(
                        text="No se encontró ningún equipo existente para esta sucursal "
                        "(o no hay conexión a Challenger_uat/VPN). Elige \"Crear equipo nuevo\"."
                    )
                    av.pack(fill="x")
                elif r["combo_label_var"].get() not in etiquetas:
                    r["combo_label_var"].set(etiquetas[0])
                    r["combo"] = combos[0]
                    av.configure(text="")
                    av.pack_forget()
                else:
                    av.configure(text="")
                    av.pack_forget()

            def _on_combo_elegido(_e=None, r=row):
                combos = self._combos_de_sucursal(r["sucursal_var"].get())
                etiquetas = [self._etiqueta_combo(c) for c in combos]
                if r["combo_label_var"].get() in etiquetas:
                    r["combo"] = combos[etiquetas.index(r["combo_label_var"].get())]

            def _on_sucursal_cambiada(_e=None, r=row, refrescar=_refrescar_combos):
                self._combos_cache.pop(get_sucursal_by_nombre(r["sucursal_var"].get())["branch"], None)
                refrescar()

            sucursal_combo.bind("<<ComboboxSelected>>", _on_sucursal_cambiada)
            modo_nuevo_rb.configure(command=_refrescar_combos)
            modo_reusar_rb.configure(command=_refrescar_combos)
            combo_combo.bind("<<ComboboxSelected>>", _on_combo_elegido)

            _refrescar_combos()

        # El Canvas de agencias tiene alto fijo (AGENCIAS_CANVAS_HEIGHT) y hace scroll
        # internamente, así que agregar/quitar filas ya no cambia el tamaño de la ventana.

    def _on_insumo_changed(self):
        insumo = next(c for c, texto in INSUMOS if texto == self.insumo_label_var.get())
        self.insumo_var.set(insumo)

        self.step1_frame.pack_forget()
        self.panel_oferta.pack_forget()
        self.panel_venta.pack_forget()
        self.panel_agencia.pack_forget()
        self.title_label.pack_forget()

        self.step2_header.pack(fill="x")

        if insumo == "OF":
            self.step2_title.configure(text="Ofertas")
            self.panel_oferta.pack(fill="x")
            self.confirm_btn.configure(text="▶  Insertar Oferta")
        elif insumo == "AGENCIA":
            self.step2_title.configure(text="Nueva estructura de agencia")
            self.panel_agencia.pack(fill="x")
            self.confirm_btn.configure(text="▶  Crear Agencia(s)")
        else:
            registro = insumo == "REGISTRO"
            self.step2_title.configure(text="Registrar Cliente" if registro else "Ventas")
            self.lotes_label.configure(text="Lotes de clientes a registrar:" if registro else "Lotes de venta:")
            self.agregar_lote_btn.configure(text="+ Agregar lote de clientes" if registro else "+ Agregar lote de venta")
            self._renderizar_filas_venta()
            self.panel_venta.pack(fill="x")
            self._actualizar_texto_boton_venta()
        self.confirm_btn.configure(state="normal")
        self._center_window(600, self._fixed_height)

    def _volver_al_menu(self):
        self.step2_header.pack_forget()
        self.panel_oferta.pack_forget()
        self.panel_venta.pack_forget()
        self.panel_agencia.pack_forget()

        self.insumo_var.set("")
        self.insumo_label_var.set(INSUMO_PLACEHOLDER)
        self.confirm_btn.configure(
            text="Elige un insumo para continuar"
            if self._ajustes_completos()[0] else AJUSTES_INCOMPLETOS_TEXTO,
            state="disabled"
        )

        self.title_label.pack(fill="x")
        self.step1_frame.pack(fill="x")
        self._center_window(600, self._fixed_height)

    _GUIA_FOTO = (
        "Luz de frente: ponte frente a una ventana o lámpara. Nada de contraluz ni sombras en un lado.",
        "Sin flash y sin reflejos en la cara.",
        "Celular a la altura de los ojos y a un brazo de distancia: se ven cabeza y hombros.",
        "Cara de frente, centrada, mirando a la cámara y con los ojos abiertos.",
        "Sin lentes oscuros, gorra ni cubrebocas. Fondo liso y solo tú en la foto.",
        "Foto original del celular (en vertical), no una captura ni una imagen reenviada por chat.",
        "Debe ser la misma persona de la INE.",
    )

    def _mostrar_guia_foto(self, parent):
        """Ventana con un esquema de cómo debe quedar la selfie y los consejos de captura."""
        BG = "#f5f5f5"
        win = tk.Toplevel(parent)
        win.title("Cómo tomar la foto de frente")
        win.configure(bg=BG)
        win.resizable(False, False)
        win.transient(parent)

        lienzo = tk.Canvas(win, width=220, height=290, bg="#ffffff", highlightthickness=1,
                           highlightbackground="#bdbdbd")
        lienzo.grid(row=0, column=0, padx=16, pady=16, sticky="n")
        # Marco de la foto, líneas de tercios y silueta: cara ≈ 40 % del alto, centrada, con hombros.
        lienzo.create_rectangle(10, 10, 210, 280, outline="#9e9e9e")
        for f in (1 / 3, 2 / 3):
            lienzo.create_line(10 + 200 * f, 10, 10 + 200 * f, 280, fill="#e0e0e0", dash=(3, 3))
            lienzo.create_line(10, 10 + 270 * f, 210, 10 + 270 * f, fill="#e0e0e0", dash=(3, 3))
        lienzo.create_arc(30, 190, 190, 340, start=0, extent=180, fill="#cfd8dc", outline="#90a4ae")
        lienzo.create_oval(70, 70, 150, 180, fill="#eceff1", outline="#2e7d32", width=3)
        lienzo.create_oval(92, 108, 102, 116, fill="#546e7a")
        lienzo.create_oval(118, 108, 128, 116, fill="#546e7a")
        lienzo.create_arc(95, 135, 125, 165, start=200, extent=140, style="arc", outline="#546e7a", width=2)
        lienzo.create_text(110, 55, text="cara ≈ 1/3 de la foto, centrada", fill="#2e7d32", font=("Segoe UI", 8))
        lienzo.create_text(110, 268, text="cabeza y hombros", fill="#546e7a", font=("Segoe UI", 8))

        texto = tk.Frame(win, bg=BG)
        texto.grid(row=0, column=1, padx=(0, 16), pady=16, sticky="n")
        tk.Label(texto, text="Para que el sistema detecte tu cara", font=("Segoe UI", 11, "bold"), bg=BG,
                 anchor="w").pack(fill="x", pady=(0, 6))
        for consejo in self._GUIA_FOTO:
            tk.Label(texto, text="•  " + consejo, font=("Segoe UI", 9), bg=BG, wraplength=300, justify="left",
                     anchor="w").pack(fill="x", pady=2)
        tk.Button(win, text="Entendido", font=("Segoe UI", 9, "bold"), bg="#1565C0", fg="white", relief="flat",
                  padx=14, pady=4, command=win.destroy).grid(row=1, column=0, columnspan=2, pady=(0, 14))
        win.grab_set()
        win.wait_window()

    def _revisar_selfie(self, parent, origen: str, destino: str) -> bool:
        """
        Revisa la selfie elegida (vista previa con la cara marcada + cada check de calidad) y la guarda en
        `destino` si pasa o, con fallos no duros, si el usuario la acepta de todos modos. Devuelve True si se guardó. El usuario puede elegir otra desde la revisión.
        """
        BG = "#f5f5f5"
        destino = Path(destino)
        resultado_final = {"guardada": False}

        def _preparar(ruta_origen):
            temporal = destino.with_name(destino.stem + ".nueva.jpeg")
            photo_quality.normalizar_y_guardar(ruta_origen, temporal)
            return temporal, photo_quality.evaluar_selfie(temporal)

        temporal, resultado = _preparar(origen)

        win = tk.Toplevel(parent)
        win.title("Revisión de la foto de frente")
        win.configure(bg=BG)
        win.resizable(False, False)
        win.transient(parent)

        cuerpo = tk.Frame(win, bg=BG)
        cuerpo.pack(padx=16, pady=(16, 8))
        imagen = tk.Label(cuerpo, bg=BG)
        imagen.grid(row=0, column=0, padx=(0, 16), sticky="n")
        detalle = tk.Frame(cuerpo, bg=BG)
        detalle.grid(row=0, column=1, sticky="n")
        usar = tk.Button(win, text="Usar esta foto", font=("Segoe UI", 9, "bold"), bg="#1565C0", fg="white",
                         relief="flat", padx=14, pady=4, disabledforeground="#e0e0e0")

        def _pintar():
            png = photo_quality.vista_previa_png(temporal, resultado)
            imagen.image = tk.PhotoImage(data=base64.b64encode(png).decode("ascii"))
            imagen.configure(image=imagen.image)
            for hijo in detalle.winfo_children():
                hijo.destroy()
            if resultado.ok:
                titulo, color = "✔ La foto cumple los checks", "#2e7d32"
            elif resultado.utilizable:
                titulo, color = "⚠ La foto tiene problemas que pueden hacer fallar la venta", "#ef6c00"
            else:
                titulo, color = "✘ La foto no sirve", "#c62828"
            tk.Label(detalle, text=titulo, font=("Segoe UI", 11, "bold"), bg=BG, fg=color,
                     anchor="w").pack(fill="x", pady=(0, 6))
            if resultado.error:
                tk.Label(detalle, text=resultado.error, font=("Segoe UI", 9), bg=BG, fg="#c62828", wraplength=320,
                         justify="left", anchor="w").pack(fill="x")
            for c in resultado.criterios:
                marca, col = ("✔", "#2e7d32") if c.ok else (("✘", "#c62828") if c.bloqueante else ("⚠", "#ef6c00"))
                tk.Label(detalle, text=f"{marca} {c.nombre} ({c.valor})", font=("Segoe UI", 9), bg=BG, fg=col,
                         wraplength=320, justify="left", anchor="w").pack(fill="x")
                if not c.ok:
                    tk.Label(detalle, text=c.consejo, font=("Segoe UI", 8), bg=BG, fg="#616161", wraplength=320,
                             justify="left", anchor="w", padx=14).pack(fill="x", pady=(0, 3))
            if resultado.ok:
                usar.configure(text="Usar esta foto", bg="#1565C0", state="normal")
            elif resultado.utilizable:
                usar.configure(text="Usar de todos modos", bg="#ef6c00", state="normal")
            else:
                usar.configure(text="Usar esta foto", bg="#1565C0", state="disabled")

        def _usar():
            os.replace(temporal, destino)
            if resultado.ok:
                photo_quality.quitar_aceptacion(destino)
            else:
                photo_quality.marcar_aceptada(destino)
            resultado_final["guardada"] = True
            win.destroy()

        def _otra():
            nonlocal temporal, resultado
            ruta = filedialog.askopenfilename(
                parent=win, title="Foto de frente (selfie)",
                filetypes=[("Imágenes", "*.jpg *.jpeg *.png"), ("Todos", "*.*")]
            )
            if not ruta:
                return
            try:
                temporal, resultado = _preparar(ruta)
            except Exception as exc:
                messagebox.showerror("Foto", f"No se pudo cargar la imagen: {exc}", parent=win)
                return
            _pintar()

        botones = tk.Frame(win, bg=BG)
        botones.pack(pady=(0, 14))
        usar.configure(command=_usar)
        usar.pack(in_=botones, side="left", padx=4)
        tk.Button(botones, text="Elegir otra foto…", font=("Segoe UI", 9), relief="flat", bg="#e3f2fd", padx=10,
                  pady=4, command=_otra).pack(side="left", padx=4)
        tk.Button(botones, text="ⓘ Guía", font=("Segoe UI", 9), relief="flat", bg="#e3f2fd", padx=10, pady=4,
                  command=lambda: self._mostrar_guia_foto(win)).pack(side="left", padx=4)
        tk.Button(botones, text="Cancelar", font=("Segoe UI", 9), relief="flat", padx=10, pady=4,
                  command=win.destroy).pack(side="left", padx=4)

        _pintar()
        win.grab_set()
        win.wait_window()
        if temporal.exists():  # cancelada, o la foto temporal sobrante
            temporal.unlink()
        return resultado_final["guardada"]

    def _open_settings_dialog(self):
        BG = "#f5f5f5"
        ACCENT = "#1565C0"
        FONT_LABEL = ("Segoe UI", 10)
        FONT_TITLE = ("Segoe UI", 12, "bold")
        FONT_BTN = ("Segoe UI", 10, "bold")

        dialog = tk.Toplevel(self.root)
        dialog.title("Ajustes")
        dialog.resizable(False, False)
        dialog.configure(bg=BG)
        dialog.transient(self.root)
        dialog.grab_set()

        # Solo se fija el ancho (con un espaciador): el alto lo da el contenido, así no sobra espacio
        # en blanco y la ventana crece si aparecen detalles o errores. Se centra al final.
        tk.Frame(dialog, width=440, height=0, bg=BG).pack()

        tk.Label(
            dialog, text="Ajustes de usuario (valores por defecto)", font=FONT_TITLE, bg=BG,
            wraplength=320
        ).pack(pady=(16, 10))

        form = tk.Frame(dialog, bg=BG, padx=30)
        form.pack(fill="both", expand=True)

        tk.Label(
            form, text="Número de celular:", font=FONT_LABEL, bg=BG, anchor="w"
        ).pack(fill="x")

        celular_entry = tk.Entry(form, font=FONT_LABEL, width=25)
        celular_entry.insert(0, self.celular_var.get())
        celular_entry.pack(fill="x", pady=(4, 10))

        tk.Label(
            form, text="Correo electrónico:", font=FONT_LABEL, bg=BG, anchor="w"
        ).pack(fill="x")

        correo_entry = tk.Entry(form, font=FONT_LABEL, width=25)
        correo_entry.insert(0, self.correo_var.get())
        correo_entry.pack(fill="x", pady=(4, 10))

        tk.Label(
            form, text="Nombre como aparece en la INE (MAYÚSCULAS):", font=FONT_LABEL, bg=BG,
            anchor="w"
        ).pack(fill="x")

        nombre_var = tk.StringVar(value=self.nombre_ine_var.get())
        # Fuerza mayúsculas mientras se escribe.
        nombre_var.trace_add("write", lambda *_: nombre_var.set(nombre_var.get().upper())
                             if nombre_var.get() != nombre_var.get().upper() else None)
        nombre_entry = tk.Entry(form, font=FONT_LABEL, width=25, textvariable=nombre_var)
        nombre_entry.pack(fill="x", pady=(4, 10))

        tk.Label(
            form, text="Número de colaborador (1 dígito, 0-9):", font=FONT_LABEL, bg=BG, anchor="w"
        ).pack(fill="x")

        colaborador_entry = tk.Entry(form, font=FONT_LABEL, width=25)
        colaborador_entry.insert(0, self.colaborador_var.get())
        colaborador_entry.pack(fill="x", pady=(4, 10))

        otp_redireccion_var = tk.BooleanVar(value=self.otp_redireccion_var.get())
        tk.Checkbutton(
            form, text="Obtener el OTP de Legalario por send-code (recomendado)",
            variable=otp_redireccion_var, font=("Segoe UI", 9), bg=BG, anchor="w", activebackground=BG,
        ).pack(fill="x", pady=(0, 10))

        tk.Label(
            form, text="Checks obligatorios:", font=FONT_LABEL, bg=BG, anchor="w"
        ).pack(fill="x")
        checks_frame = tk.Frame(form, bg=BG)
        checks_frame.pack(fill="x", pady=(4, 0))

        def _subir(destino: str, titulo: str, revisar_cara: bool = False):
            ruta = filedialog.askopenfilename(
                parent=dialog, title=titulo,
                filetypes=[("Imágenes", "*.jpg *.jpeg *.png"), ("Todos", "*.*")]
            )
            if not ruta:
                return
            try:
                if revisar_cara:
                    # La selfie solo se guarda si el usuario la revisa y pasa los checks de calidad.
                    if not self._revisar_selfie(dialog, ruta, destino):
                        return
                else:
                    photo_quality.normalizar_y_guardar(ruta, destino, lado_max=0)
            except Exception as exc:
                error_label.config(text=f"No se pudo cargar la imagen: {exc}")
                return
            error_label.config(text="")
            _refrescar_checks()

        gen = {"proc": None}

        def _generar_video():
            if gen["proc"] is not None:
                return
            error_label.config(text="")
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            gen["proc"] = subprocess.Popen(
                [python_ejecutable(), str(PROJECT_ROOT / "utils" / "generate_fake_camera_video.py")],
                cwd=PROJECT_ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, creationflags=flags
            )
            _refrescar_checks()
            dialog.after(300, _esperar_video)

        def _esperar_video():
            proc = gen["proc"]
            if proc is None or not dialog.winfo_exists():
                return
            if proc.poll() is None:
                dialog.after(300, _esperar_video)
                return
            salida = proc.stdout.read() or ""
            gen["proc"] = None
            if proc.returncode != 0:
                error_label.config(
                    text="No se pudo generar el video: " + (salida.strip().splitlines() or ["error"])[-1]
                )
            _refrescar_checks()

        def _boton(parent, texto, comando, habilitado=True):
            tk.Button(
                parent, text=texto, font=("Segoe UI", 8), relief="flat", bg="#e3f2fd",
                command=comando, state="normal" if habilitado else "disabled"
            ).pack(side="left", padx=(0, 6))

        def _refrescar_checks():
            for child in checks_frame.winfo_children():
                child.destroy()
            estado = self._estado_archivos()
            selfie_ok, video_ok = estado[0][1], estado[3][1]
            generando = gen["proc"] is not None
            for i, (etiqueta, ok, detalle) in enumerate(estado):
                tk.Label(
                    checks_frame, text=("✔ " if ok else "✘ ") + etiqueta,
                    font=("Segoe UI", 9), bg=BG, fg="#2e7d32" if ok else "#c62828",
                    anchor="w", wraplength=350, justify="left"
                ).pack(fill="x")
                if detalle:
                    tk.Label(
                        checks_frame, text=detalle, font=("Segoe UI", 8), bg=BG, fg="#757575",
                        anchor="w", wraplength=350, justify="left", padx=14
                    ).pack(fill="x")
                fila = tk.Frame(checks_frame, bg=BG, padx=14)
                fila.pack(fill="x", pady=(0, 4))
                if i == 0:
                    _boton(fila, "Subir foto de frente…", lambda: _subir(
                        Settings.LEGALARIO_SELFIE_IMAGE_PATH, "Foto de frente (selfie)", revisar_cara=True))
                    _boton(fila, "ⓘ Cómo tomar la foto", lambda: self._mostrar_guia_foto(dialog))
                elif i == 1:
                    _boton(fila, "Subir INE frontal…", lambda: _subir(
                        Settings.LEGALARIO_FRONT_IMAGE_PATH, "INE frontal"))
                    _boton(fila, "Subir INE trasera…", lambda: _subir(
                        Settings.LEGALARIO_BACK_IMAGE_PATH, "INE trasera"))
                elif i == 2:
                    _boton(fila, "Subir comprobante de domicilio…", lambda: _subir(
                        Settings.COMPROBANTE_DOMICILIO_PATH, "Comprobante de domicilio"))
                else:
                    if generando:
                        texto = "Generando video…"
                    else:
                        texto = "Regenerar video" if (Path(Settings.LEGALARIO_SELFIE_VIDEO_PATH).is_file())                             else "Generar video"
                    # Solo con la selfie cargada, y solo si falta o está viejo.
                    _boton(fila, texto, _generar_video,
                           habilitado=selfie_ok and not video_ok and not generando)
            return all(ok for _, ok, _ in estado)

        _refrescar_checks()

        error_label = tk.Label(
            form, text="", font=("Segoe UI", 8), bg=BG, fg="#c62828", wraplength=350, justify="left"
        )
        error_label.pack(fill="x", pady=(4, 0))

        tk.Frame(form, height=1, bg="#d0d0d0").pack(fill="x", pady=(12, 6))
        fila_version = tk.Frame(form, bg=BG)
        fila_version.pack(fill="x")
        bloque_version = tk.Frame(fila_version, bg=BG)
        bloque_version.pack(side="left")
        tk.Label(bloque_version, text=f"InsumosGen v{__version__}", font=("Segoe UI", 9, "bold"), bg=BG,
                 anchor="w").pack(fill="x")
        tk.Label(bloque_version, text=ATRIBUCION, font=("Segoe UI", 8), bg=BG, fg="#757575", anchor="w").pack(fill="x")
        boton_buscar = tk.Button(
            fila_version, text="Buscar actualizaciones", font=("Segoe UI", 8), relief="flat", bg="#e3f2fd",
            cursor="hand2")
        boton_buscar.pack(side="right")
        resultado_frame = tk.Frame(form, bg=BG)
        resultado_frame.pack(fill="x", pady=(4, 0))
        # Desde el código fuente (clon de desarrollo) no hay nada que actualizar: la versión sale del repo.
        if not app_instalada():
            boton_buscar.config(state="disabled", cursor="arrow")
            tk.Label(resultado_frame, text="Solo disponible en la app instalada.", font=("Segoe UI", 8),
                     bg=BG, fg="#757575", anchor="w").pack(fill="x")

        def _mostrar_resultado(texto, color="#424242", resultado=None, enlace=None):
            for hijo in resultado_frame.winfo_children():
                hijo.destroy()
            tk.Label(resultado_frame, text=texto, font=("Segoe UI", 8), bg=BG, fg=color, wraplength=350,
                     justify="left", anchor="w").pack(fill="x")
            if resultado is not None:
                tk.Button(
                    resultado_frame, text="Actualizar" if resultado.puede_actualizar_solo else "Ver descarga",
                    font=("Segoe UI", 8, "bold"), relief="flat", bg=ACCENT, fg="white", cursor="hand2",
                    command=lambda: self._ofrecer_actualizacion(resultado, dialog)).pack(anchor="w", pady=(4, 0))
            if enlace:
                tk.Button(resultado_frame, text="Ver releases", font=("Segoe UI", 8), relief="flat", bg="#e3f2fd",
                          cursor="hand2", command=lambda: webbrowser.open(enlace)).pack(anchor="w", pady=(4, 0))

        def _buscar():
            if not app_instalada():  # el botón ya está deshabilitado; por si se invoca de otra forma
                return
            boton_buscar.config(state="disabled")
            _mostrar_resultado("Buscando…")
            salida = {}

            def _trabajo():
                salida["res"] = updater.comprobar()

            hilo = threading.Thread(target=_trabajo, daemon=True)
            hilo.start()

            def _sondear():
                if hilo.is_alive():
                    dialog.after(100, _sondear)
                    return
                boton_buscar.config(state="normal")
                res = salida["res"]
                if res.hay_nueva:
                    _mostrar_resultado(f"Hay una versión nueva: {res.version_nueva}.", "#1565C0", resultado=res)
                elif res.estado == updater.ESTADO_AL_DIA:
                    _mostrar_resultado("Estás al día.", "#2e7d32")
                else:
                    _mostrar_resultado(res.mensaje, "#c62828", enlace=updater.URL_RELEASES)

            dialog.after(100, _sondear)

        boton_buscar.config(command=_buscar)

        def _save():
            celular = celular_entry.get().strip()
            correo = correo_entry.get().strip()
            nombre = " ".join(nombre_var.get().split())
            colaborador = colaborador_entry.get().strip()

            if not CELULAR_REGEX.match(celular):
                error_label.config(text="Ingresa un número de celular válido: exactamente 10 dígitos (solo números).")
                return
            if not correo_valido(correo):
                error_label.config(text="Ingresa un correo electrónico válido (ej. nombre@dominio.com, sin espacios).")
                return
            if not NOMBRE_INE_REGEX.match(nombre):
                error_label.config(
                    text="Ingresa el nombre tal como aparece en la INE, solo letras en mayúsculas."
                )
                return
            if not COLABORADOR_REGEX.match(colaborador):
                error_label.config(text="El número de colaborador debe ser de 1 dígito (0-9).")
                return

            self.celular_var.set(celular)
            self.correo_var.set(correo)
            self.nombre_ine_var.set(nombre)
            self.colaborador_var.set(colaborador)
            self.user_settings["celular"] = celular
            self.user_settings["correo"] = correo
            self.user_settings["nombre_ine"] = nombre
            self.user_settings["numero_colaborador"] = colaborador
            self.otp_redireccion_var.set(otp_redireccion_var.get())
            self.user_settings["legalario_otp_redireccion"] = otp_redireccion_var.get()
            self._save_user_settings()

            if not _refrescar_checks():
                error_label.config(
                    text="Datos guardados, pero los checks obligatorios deben cumplirse "
                         "para poder operar."
                )
                self._actualizar_gate_ajustes()
                return
            dialog.destroy()

        btn_frame = tk.Frame(dialog, bg=BG, pady=10)
        btn_frame.pack(fill="x")
        tk.Button(
            btn_frame,
            text="Guardar",
            font=FONT_BTN,
            bg=ACCENT,
            fg="white",
            activebackground="#0d47a1",
            activeforeground="white",
            relief="flat",
            padx=14,
            pady=6,
            cursor="hand2",
            command=_save
        ).pack()

        self.root.update_idletasks()
        dialog.update_idletasks()
        x = self.root.winfo_x() + (self.root.winfo_width() - dialog.winfo_reqwidth()) // 2
        y = self.root.winfo_y() + (self.root.winfo_height() - dialog.winfo_reqheight()) // 2
        dialog.geometry(f"+{max(x, 0)}+{max(y, 0)}")

        celular_entry.focus_set()
        dialog.wait_window()
        self._actualizar_gate_ajustes()

    def _importar_env_legado(self):
        """
        Migra una sola vez las conexiones de un .env de versiones anteriores al almacén seguro y
        ofrece borrar el archivo (ya no se usa). Sin .env, o sin nada nuevo que importar, no hace nada.
        """
        if not ENV_LEGADO.exists():
            return
        try:
            importados = importar_env(self.credenciales, ENV_LEGADO)
        except (KeyringError, OSError):
            return  # sin almacén seguro: el diálogo "Conexiones" lo explicará cuando haga falta
        if importados and messagebox.askyesno(
            "Conexiones importadas",
            f"Se importaron al almacén seguro de Windows las conexiones del archivo .env: "
            f"{', '.join(importados)}.\n\nEl .env ya no se usa. ¿Quieres borrarlo ahora?",
        ):
            ENV_LEGADO.unlink()

    def _asegurar_conexiones(self, hosts: list) -> bool:
        """
        True si los hosts que la corrida necesita ya están configurados. Si falta alguno, abre
        el diálogo "Conexiones" y vuelve a comprobar (False si el usuario cancela).
        """
        try:
            faltantes = hosts_sin_configurar(self.credenciales, hosts)
        except KeyringError:
            faltantes = list(hosts)  # el diálogo explica por qué no hay almacén seguro
        if not faltantes:
            return True
        open_connections_dialog(
            self.root, self.credenciales, hosts=hosts,
            mensaje="Faltan las conexiones que esta ejecución necesita. Captúralas y prueba que funcionen.",
        )
        try:
            return not hosts_sin_configurar(self.credenciales, hosts)
        except KeyringError:
            return False

    def _on_confirm(self):
        faltan = self._prerrequisitos_pendientes()
        if faltan:
            messagebox.showerror(
                "Faltan programas por instalar",
                "No se puede iniciar la ejecución. Instala:\n\n  • " + "\n  • ".join(p.nombre for p in faltan),
            )
            self._actualizar_gate_ajustes()
            return
        ajustes_ok, pendientes = self._ajustes_completos()
        if not ajustes_ok:
            messagebox.showwarning(
                "Ajustes incompletos",
                "Completa los ajustes de usuario antes de continuar.\n\nPendiente:\n  • "
                + "\n  • ".join(pendientes)
            )
            self._actualizar_gate_ajustes()
            return

        insumo = self.insumo_var.get()

        if not insumo:
            messagebox.showwarning("Campo requerido", "Debes elegir qué deseas realizar.")
            return

        if insumo == "OF":
            if not self.ofertas_rows:
                messagebox.showwarning("Campo requerido", "Agrega al menos una oferta.")
                return
            ofertas_cfg = []
            for idx, row in enumerate(self.ofertas_rows, start=1):
                agencia_label_fila = row["agencia_var"].get()
                if not agencia_label_fila:
                    messagebox.showwarning(
                        "Campo requerido", f"Selecciona la agencia de la oferta {idx}."
                    )
                    return
                ofertas_cfg.append({
                    "agencia_label": agencia_label_fila,
                    "tipo_oferta":   row["tipo_var"].get(),
                    "nivel_precio":  row["nivel_var"].get(),
                })
            ventas = {"OF": len(ofertas_cfg)}
        elif insumo == "AGENCIA":
            if not self.agencias_rows:
                messagebox.showwarning("Campo requerido", "Agrega al menos una agencia.")
                return
            agencias_cfg = []
            for idx, row in enumerate(self.agencias_rows, start=1):
                modo = row["modo_var"].get()
                if modo == MODO_REUSAR and not row.get("combo"):
                    messagebox.showwarning(
                        "Campo requerido",
                        f"Selecciona el equipo (DM/AM) a reutilizar en la agencia {idx}, "
                        "o cambia a \"Crear equipo nuevo\"."
                    )
                    return
                cfg = {"sucursal": row["sucursal_var"].get(), "modo": modo}
                if modo == MODO_REUSAR:
                    cfg["combo"] = row["combo"]
                agencias_cfg.append(cfg)
            ventas = {"AGENCIA": len(agencias_cfg)}
        else:
            filas_lotes = self._filas_lotes()
            if not filas_lotes:
                messagebox.showwarning("Campo requerido", "Agrega al menos un lote.")
                return
            ventas_batches = []
            for idx, row in enumerate(filas_lotes, start=1):
                agencia_label_fila = row["agencia_var"].get()
                if not agencia_label_fila:
                    messagebox.showwarning(
                        "Campo requerido", f"Selecciona la agencia del lote {idx}."
                    )
                    return
                metodo_fila = row["metodo_var"].get()
                if not metodo_fila:
                    messagebox.showwarning(
                        "Campo requerido", f"Selecciona el método de entrega del lote {idx}."
                    )
                    return
                agencia_data = CatalogDB.get_agencia_by_label(agencia_label_fila)
                lote = {
                    "id":             f"lote{idx}",
                    "tipo_cliente":   row["tipo_var"].get(),
                    "agencia_label":  agencia_label_fila,
                    "agencia":        agencia_data["agencia"],
                    "focus_id":       agencia_data["focus_id"],
                    "password":       agencia_data["password"],
                    "metodo_entrega": metodo_fila,
                    "con_seguro":     row["seguro_var"].get() == "si",
                    "cantidad":       row["cantidad_var"].get(),
                }
                if insumo == "REGISTRO":
                    receta_id = receta_id_de_etiqueta(lote["tipo_cliente"], row["receta_var"].get())
                    if not receta_id:
                        messagebox.showwarning(
                            "Campo requerido", f"Selecciona el tipo de insumo del lote {idx}."
                        )
                        return
                    lote["receta"] = receta_id
                ventas_batches.append(lote)
            ventas = {}
            for batch in ventas_batches:
                ventas[batch["tipo_cliente"]] = ventas.get(batch["tipo_cliente"], 0) + batch["cantidad"]
            if sum(ventas.values()) < 1:
                messagebox.showwarning(
                    "Valor inválido", "Debes indicar al menos 1 venta (CF o CN)."
                )
                return
            celular = self.celular_var.get().strip()
            correo = self.correo_var.get().strip()
            if not CELULAR_REGEX.match(celular):
                messagebox.showwarning(
                    "Campo requerido", "Ingresa un número de celular válido: exactamente 10 dígitos (solo números)."
                )
                return
            if not correo_valido(correo):
                messagebox.showwarning(
                    "Campo requerido", "Ingresa un correo electrónico válido (ej. nombre@dominio.com, sin espacios)."
                )
                return
            tomar_capturas = self.tomar_capturas_var.get()

        hosts = hosts_requeridos(insumo)
        if not self._asegurar_conexiones(hosts):
            return

        # La ejecución requiere VPN de Provident (portal UAT y las bases de datos, solo
        # accesibles con ella) y que las credenciales guardadas funcionen: se prueba el
        # portal y, por cada base que la corrida necesita, el login y la lectura de su tabla.
        self.root.configure(cursor="watch")
        self.confirm_btn.configure(state="disabled", text="Verificando conexión…")
        self.root.update_idletasks()
        try:
            vpn_ok, faltantes = verificar_vpn(
                requiere_bd=True, requiere_challenger=(insumo == "AGENCIA"),
                requiere_originacion=insumo in ("VENTA", "REGISTRO"), requiere_cnfs=(insumo == "REGISTRO"),
            )
        finally:
            self.root.configure(cursor="")
            self._on_insumo_changed()
        if not vpn_ok:
            messagebox.showerror(
                "No se puede iniciar la ejecución",
                "La verificación previa encontró estos problemas (cada uno trae su causa):"
                "\n\n  • " + "\n  • ".join(faltantes) +
                "\n\nSi todos son de red (DNS o timeout), revisa la VPN; si son de credenciales o driver, "
                "revisa tus conexiones (botón 🔌 Conexiones)."
            )
            if any(p.startswith("Base de datos") for p in faltantes) and messagebox.askyesno(
                "Conexiones", "¿Quieres revisar las conexiones a las bases de datos?",
            ):
                open_connections_dialog(self.root, self.credenciales, hosts=hosts)
            return
        if insumo == "OF":
            # Oferta no inicia sesión en el portal ni abre navegador: no requiere
            # agencia/credenciales únicas, cada fila ya trae su propia agencia.
            config = {
                "ventas":         ventas,
                "ofertas":        ofertas_cfg,
                # El quinto dígito de idOferta es el número de colaborador: sin él la oferta
                # no se puede generar (utils/offer_id_allocator.py lo exige).
                "numero_colaborador": self.colaborador_var.get(),
                "tomar_capturas": False,
            }
        elif insumo == "AGENCIA":
            # Igual que Oferta: no inicia sesión en el portal ni abre navegador.
            config = {
                "ventas":         ventas,
                "agencias":       agencias_cfg,
                "tomar_capturas": False,
            }
        else:
            config = {
                "ventas":         ventas,
                "ventas_batches": ventas_batches,
                "celular":        self.celular_var.get(),
                "correo":         self.correo_var.get(),
                "nombre_ine":     self.nombre_ine_var.get(),
                "numero_colaborador": self.colaborador_var.get(),
                "legalario_otp_redireccion": self.otp_redireccion_var.get(),
                "tomar_capturas": tomar_capturas,
                "headless":       Settings.PARALELISMO_HABILITADO and self.navegador_var.get() == "headless",
            }

        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.config_path.write_text(
            json.dumps(config, indent=2, ensure_ascii=False),
            encoding="utf-8"
        )

        self.confirmed = True
        self.root.destroy()

    def run(self) -> bool:
        self.root.mainloop()
        return self.confirmed
