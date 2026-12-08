"""Con Cheque, tras el "Sí" se confirma el modal "Solicitar Cheque"; con otros métodos no."""
import pytest

from config.settings import Settings
from flows import venta_comun


class PaginaFalsa:
    def __init__(self):
        self.llamadas = []

    def click_metodo_entrega(self, metodo):
        self.llamadas.append(("metodo", metodo))

    def click_si(self):
        self.llamadas.append(("si",))

    def confirmar_solicitud_cheque(self):
        self.llamadas.append(("solicitar_cheque",))

    def seleccionar_oficina_postal_finabien(self, **kw):
        self.llamadas.append(("oficina_postal",))


class DriverFalso:
    current_url = "https://portal/paymenttypepage"


@pytest.fixture
def flujo(monkeypatch):
    monkeypatch.setattr(venta_comun.time, "sleep", lambda s: None)
    monkeypatch.setattr(venta_comun, "take_step_screenshot", lambda *a, **k: None)

    def ejecutar(metodo):
        monkeypatch.setattr(Settings, "METODO_ENTREGA", metodo)
        pagina = PaginaFalsa()
        venta_comun.flujo_metodo_entrega(DriverFalso(), None, None, pagina)
        return pagina.llamadas

    return ejecutar


def test_cheque_confirma_la_solicitud_despues_del_si(flujo):
    assert flujo("Cheque") == [("metodo", "Cheque"), ("si",), ("solicitar_cheque",)]


@pytest.mark.parametrize("metodo", ["BBVA", "HSBC", "Efectivo"])
def test_otros_metodos_no_piden_solicitar_cheque(flujo, metodo):
    llamadas = flujo(metodo)
    assert ("solicitar_cheque",) not in llamadas and ("si",) in llamadas
