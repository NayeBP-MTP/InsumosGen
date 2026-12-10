"""Botón "Copiar reporte": copia al portapapeles, avisa y cae a un archivo si el portapapeles falla."""
import tkinter as tk

import pytest

from ui import portapapeles
from ui.results_ui import ResultsUI

SLOTS_FALLA = {"CF": [{"estado": "pendiente", "intentos": 1, "detalle": "x", "config": {}}]}
SLOTS_OK = {"CF": [{"estado": "exitosa", "intentos": 1, "detalle": "ok", "config": {}}]}


@pytest.fixture
def resultados():
    creadas = []

    def crear(slots, reporte=lambda: "TEXTO DEL REPORTE"):
        try:
            ui = ResultsUI({"agencia_label": "Izcalli 335"}, slots, 1, reporte=reporte)
        except tk.TclError:
            pytest.skip("sin pantalla para Tk")
        creadas.append(ui)
        return ui

    yield crear
    for ui in creadas:
        ui.root.destroy()


def test_copia_el_reporte_al_portapapeles_y_avisa(resultados, monkeypatch):
    ui = resultados(SLOTS_FALLA)
    ui.copiar_btn.invoke()
    assert ui.root.clipboard_get() == "TEXTO DEL REPORTE"
    assert ui.copiar_btn.cget("text") == "✔ Copiado"


def test_boton_deshabilitado_si_no_hay_fallos(resultados):
    assert str(resultados(SLOTS_OK).copiar_btn.cget("state")) == "disabled"


def test_sin_reporte_no_hay_boton(resultados):
    assert not hasattr(resultados(SLOTS_FALLA, reporte=None), "copiar_btn")


def test_si_el_portapapeles_falla_guarda_un_archivo(resultados, monkeypatch, tmp_path):
    ui = resultados(SLOTS_FALLA)
    avisos = []
    monkeypatch.setattr(portapapeles, "app_data_dir", lambda: tmp_path)
    monkeypatch.setattr(portapapeles.messagebox, "showwarning", lambda *a, **k: avisos.append(a))

    def falla(_):
        raise tk.TclError("portapapeles ocupado")

    monkeypatch.setattr(ui.root, "clipboard_append", falla)
    assert portapapeles.copiar_reporte(ui.root, ui.copiar_btn, ui.reporte) is False
    assert (tmp_path / "reporte_soporte.txt").read_text(encoding="utf-8") == "TEXTO DEL REPORTE"
    assert avisos and "reporte_soporte.txt" in avisos[0][1]


def test_si_el_reporte_no_se_puede_armar_avisa_sin_truenar(resultados, monkeypatch):
    errores = []
    monkeypatch.setattr(portapapeles.messagebox, "showerror", lambda *a, **k: errores.append(a))

    def roto():
        raise RuntimeError("boom")

    ui = resultados(SLOTS_FALLA, reporte=roto)
    ui.copiar_btn.invoke()
    assert errores and "boom" in errores[0][1]
