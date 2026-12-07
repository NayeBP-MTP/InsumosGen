"""La config de una corrida Oferta (OF) debe llevar el número de colaborador."""
import json
from types import SimpleNamespace

import pytest

from tests.test_primer_arranque import _completar_ajustes, _completar_conexiones, ui  # noqa: F401
from ui import selector_ui


def test_confirmar_oferta_incluye_el_numero_de_colaborador(ui, monkeypatch):  # noqa: F811
    """El quinto dígito de idOferta es el colaborador: el subproceso OF lo lee de esta config."""
    if not ui.agencias:
        pytest.skip("sin catálogo de agencias")
    _completar_conexiones(ui)
    _completar_ajustes(ui, monkeypatch)
    # Sin red: la VPN y las pruebas de conexión a cada base se dan por buenas.
    monkeypatch.setattr(selector_ui, "verificar_vpn", lambda **k: (True, []))
    monkeypatch.setattr(
        selector_ui, "probar_hosts",
        lambda almacen, hosts: {h: SimpleNamespace(ok=True, mensaje="") for h in hosts},
    )
    avisos = []
    monkeypatch.setattr(selector_ui.messagebox, "showwarning", lambda *a, **k: avisos.append(a))

    ui.insumo_label_var.set("Oferta (solo inserción en BD)")
    ui._on_insumo_changed()
    ui.ofertas_rows[0]["agencia_var"].set(ui.agencias[0]["label"])
    ui._on_confirm()

    assert avisos == [] and ui.confirmed
    config = json.loads(ui.config_path.read_text(encoding="utf-8"))
    assert config["numero_colaborador"] == "4" and config["ventas"] == {"OF": 1}
