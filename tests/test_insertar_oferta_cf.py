"""_insertar_oferta_cf debe registrar la fila insertada aunque la verificación falle."""
import pytest

from services.offer_repository import OfferIdTakenError
from tests import test_login_cf as cf
from tests.test_offer_repository import _oferta


class _Repo:
    def __init__(self, ocupados=0, verifica=True):
        self.ocupados = ocupados
        self.verifica = verifica
        self.insertadas = []

    def get_max_semana(self):
        return 0

    def insert_offer(self, oferta):
        if self.ocupados:
            self.ocupados -= 1
            raise OfferIdTakenError("ocupado")
        self.insertadas.append(oferta.idOferta)

    def verify_offer_inserted(self, oferta):
        if not self.verifica:
            raise AssertionError("no coincide")
        return {"idOferta": oferta.idOferta, "idEstatusOferta": 1, "agenciaCliente": 1, "VendidaProvidigital": None}


@pytest.fixture
def construir(monkeypatch):
    ids = iter(range(26110018, 26110100))

    def _construir(*a, **k):
        o = _oferta()
        o.idOferta = next(ids)
        return o

    monkeypatch.setattr(cf, "_construir_oferta_cf", _construir)


def test_registra_la_oferta_aunque_falle_la_verificacion(construir):
    ctx = {}
    with pytest.raises(AssertionError):
        cf._insertar_oferta_cf(_Repo(verifica=False), 1, contexto_falla=ctx)
    assert ctx["idOferta"] == 26110018
    assert ctx["Customer_Id"] == 2075261100018 and ctx["nombreCliente"] == "JOSÉ LUIS RUIZ"


def test_id_ocupado_reintenta_con_otro_y_registra_el_bueno(construir):
    ctx = {}
    repo = _Repo(ocupados=2)
    oferta = cf._insertar_oferta_cf(repo, 1, contexto_falla=ctx)
    assert oferta.idOferta == 26110020 == ctx["idOferta"] == repo.insertadas[0]


def test_id_ocupado_en_todos_los_intentos_no_registra_nada(construir):
    ctx = {}
    with pytest.raises(OfferIdTakenError):
        cf._insertar_oferta_cf(_Repo(ocupados=99), 1, contexto_falla=ctx)
    assert ctx == {}  # la fila ocupada es de otra persona: nunca se debe limpiar
