from datetime import date

import pytest

from utils import offer_id_allocator
from utils.offer_id_allocator import OfferIdAllocator

HOY = date(2026, 11, 18)


@pytest.fixture(autouse=True)
def _db_temporal(tmp_path, monkeypatch):
    monkeypatch.setattr(offer_id_allocator, "DB_PATH", tmp_path / "ids.sqlite3")


def test_quinto_digito_es_el_colaborador():
    ids = OfferIdAllocator.get_unique_ids(branch=2075, colaborador="4", hoy=HOY)
    assert ids["idOferta"] == 26114001
    assert ids["Customer_Id"] == 2075261140001
    assert ids["Agreement_Num"] == 261140001


def test_consecutivos_incrementan_por_colaborador():
    a = OfferIdAllocator.get_unique_ids(branch=2075, colaborador=0, hoy=HOY)["idOferta"]
    b = OfferIdAllocator.get_unique_ids(branch=2075, colaborador=0, hoy=HOY)["idOferta"]
    c = OfferIdAllocator.get_unique_ids(branch=2075, colaborador=5, hoy=HOY)["idOferta"]
    assert (a, b, c) == (26110001, 26110002, 26115001)


def test_arranca_por_encima_del_maximo_en_botdb():
    rangos = []

    def consulta_max(desde, hasta):
        rangos.append((desde, hasta))
        return 26114042

    ids = OfferIdAllocator.get_unique_ids(
        branch=2075, colaborador=4, hoy=HOY, consulta_max=consulta_max
    )
    assert rangos == [(26114000, 26114999)]  # una sola consulta, solo el rango del colaborador
    assert ids["idOferta"] == 26114043


def test_botdb_vacio_arranca_en_1():
    ids = OfferIdAllocator.get_unique_ids(
        branch=2075, colaborador=4, hoy=HOY, consulta_max=lambda d, h: 0
    )
    assert ids["idOferta"] == 26114001


def test_sqlite_local_mayor_que_botdb_manda_el_local():
    OfferIdAllocator.get_unique_ids(branch=2075, colaborador=4, hoy=HOY)  # 001 local
    OfferIdAllocator.get_unique_ids(branch=2075, colaborador=4, hoy=HOY)  # 002 local
    ids = OfferIdAllocator.get_unique_ids(
        branch=2075, colaborador=4, hoy=HOY, consulta_max=lambda d, h: 26114001
    )
    assert ids["idOferta"] == 26114003


def test_colaborador_agota_sus_999():
    with pytest.raises(RuntimeError):
        OfferIdAllocator.get_unique_ids(
            branch=2075, colaborador=4, hoy=HOY, consulta_max=lambda d, h: 26114999
        )


def test_consulta_a_botdb_va_antes_del_candado(monkeypatch):
    """La consulta de red no debe ocurrir con la transacción EXCLUSIVE de SQLite abierta."""
    import sqlite3

    def consulta_max(desde, hasta):
        # Si el candado estuviera tomado, esta segunda conexión se bloquearía (timeout 0).
        with sqlite3.connect(offer_id_allocator.DB_PATH, timeout=0) as otra:
            otra.execute("BEGIN EXCLUSIVE")
            otra.rollback()
        return 0

    OfferIdAllocator.get_unique_ids(branch=2075, colaborador=1, hoy=HOY, consulta_max=consulta_max)


@pytest.mark.parametrize("valor", ["", "04", "10", "a", None, -1])
def test_colaborador_invalido(valor):
    with pytest.raises(ValueError):
        OfferIdAllocator.get_unique_ids(branch=2075, colaborador=valor, hoy=HOY)
