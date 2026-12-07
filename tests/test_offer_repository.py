"""Pruebas de OfferRepository (sobre SqlServerRepository) sin red ni BD: una conexión falsa captura el SQL."""
import pytest

from services.offer_repository import OfferData, OfferIdTakenError, OfferRepository


class _Cursor:
    def __init__(self, rowcount, fila=None):
        self.rowcount = rowcount
        self.fila = fila
        self.llamadas = []

    def execute(self, sql, params=()):
        self.llamadas.append((sql, tuple(params)))
        return self

    def fetchone(self):
        return self.fila


class _Conexion:
    def __init__(self, cursor):
        self._cursor = cursor
        self.commits = 0

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def cursor(self):
        return self._cursor

    def execute(self, sql, params=()):
        return self._cursor.execute(sql, params)

    def commit(self):
        self.commits += 1


def _repo(monkeypatch, rowcount=1, fila=None):
    repo = OfferRepository()
    cursor = _Cursor(rowcount, fila)
    monkeypatch.setattr(repo, "_get_connection", lambda *a, **k: _Conexion(cursor), raising=False)
    return repo, cursor


def _oferta():
    return OfferData(
        idOferta=26110018, nombreCliente="JOSÉ LUIS RUIZ", porcentajeCalidadCliente=80.0,
        montoOferta=1500, tipoDeOferta="AD", agenciaCliente=2075000000335, seccionCliente="R",
        amOferta="amOferta", branchOferta=2075, descOferta="TARIFA MÁX 1500 AGREGAR 14000/65 A",
        semana=202649, Customer_Id=2075261100018, Agreement_Num=None,
        FechaNacimiento="1990-01-01 00:00:00.000", RFC="RUXX900101AAA",
    )


def test_insert_es_condicional_y_atomico(monkeypatch):
    repo, cursor = _repo(monkeypatch, rowcount=1)
    repo.insert_offer(_oferta())
    sql, params = cursor.llamadas[0]
    assert "WHERE NOT EXISTS" in sql and "UPDLOCK" in sql and "HOLDLOCK" in sql
    assert params[-1] == 26110018  # el idOferta que se comprueba


def test_insert_con_id_ocupado_lanza_error(monkeypatch):
    repo, _ = _repo(monkeypatch, rowcount=0)
    with pytest.raises(OfferIdTakenError):
        repo.insert_offer(_oferta())


def test_delete_solo_borra_la_fila_propia_y_no_vendida(monkeypatch):
    repo, cursor = _repo(monkeypatch, rowcount=1)
    assert repo.delete_offer(26110018, 2075261100018, "JOSÉ LUIS RUIZ") == 1
    sql, params = cursor.llamadas[0]
    assert "Customer_Id" in sql and "nombreCliente" in sql and "VendidaProvidigital] IS NULL" in sql
    assert params == (26110018, 2075261100018, "JOSÉ LUIS RUIZ")


def test_delete_exige_customer_id_y_nombre(monkeypatch):
    repo, _ = _repo(monkeypatch)
    with pytest.raises(TypeError):
        repo.delete_offer(26110018)


def test_max_id_oferta_en_rango(monkeypatch):
    repo, cursor = _repo(monkeypatch, fila=(26114042,))
    assert repo.max_id_oferta_en_rango(26114000, 26114999) == 26114042
    assert cursor.llamadas[0][1] == (26114000, 26114999)
    repo, _ = _repo(monkeypatch, fila=(None,))
    assert repo.max_id_oferta_en_rango(26114000, 26114999) == 0


def test_usa_la_base_botdb_en_pesos_offer():
    repo = OfferRepository()
    assert (repo.base, repo.host) == ("botDB", "PESOS_OFFER")


def test_insert_offer_en_dry_run_registra_el_insert_sin_conectar():
    repo = OfferRepository(dry_run=True)
    oferta = _oferta()
    repo.insert_offer(oferta)  # en dry-run no se ejecuta nada: no hay conflicto de idOferta posible

    (sql, params), = repo.dry_run_log
    assert sql.startswith("INSERT INTO [dbo].[Ofertas] (")
    assert sql.count("?") == len(params)
    assert params[0] == oferta.idOferta
    assert "[idOferta]" in sql and "[FechaActualizacion]" in sql


def test_delete_offer_en_dry_run():
    repo = OfferRepository(dry_run=True)
    assert repo.delete_offer(26110018, 2075261100018, "JOSÉ LUIS RUIZ") == 0
    (sql, params), = repo.dry_run_log
    assert sql.startswith("DELETE FROM [dbo].[Ofertas] WHERE [idOferta] = ?")
    assert params == (26110018, 2075261100018, "JOSÉ LUIS RUIZ")
