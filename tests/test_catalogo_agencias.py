import pytest

from utils import catalog_db
from utils.catalog_db import CatalogDB


@pytest.fixture(autouse=True)
def catalogo_temporal(tmp_path, monkeypatch):
    monkeypatch.setattr(catalog_db, "DB_PATH", tmp_path / "catalog.sqlite3")
    CatalogDB.init_db()


def _validar(**kw):
    datos = dict(label="Izcalli 265", agencia="2075000001265", focus_id="2075000012346",
                 password="clave", seccion="C", agencia_original=None)
    datos.update(kw)
    return CatalogDB.validar_agencia(**datos)


def test_agencia_valida_no_tiene_errores():
    assert _validar() == []


@pytest.mark.parametrize("campo,valor", [
    ("label", " "), ("agencia", "abc"), ("focus_id", ""), ("password", ""), ("seccion", "CC"),
])
def test_datos_invalidos(campo, valor):
    assert _validar(**{campo: valor})


def test_agencia_y_etiqueta_duplicadas():
    assert any("etiqueta" in e for e in _validar(agencia="2075000009999", label="izcalli 335"))
    assert any("ya está" in e for e in _validar(label="Otra", agencia="2075000000335"))


def test_crear_editar_y_desactivar():
    CatalogDB.guardar_agencia("Izcalli 265", "2075000001265", "2075000012346", "clave", "c")
    nueva = CatalogDB.get_agencia_by_label("Izcalli 265")
    assert nueva["seccion"] == "C" and nueva["password"] == "clave"

    # editar: la propia fila no cuenta como duplicada
    assert _validar(password="nueva", agencia_original="2075000001265") == []
    CatalogDB.guardar_agencia("Izcalli 265", "2075000001265", "2075000012346", "nueva", "C",
                              agencia_original="2075000001265")
    assert CatalogDB.get_agencia_by_label("Izcalli 265")["password"] == "nueva"

    CatalogDB.set_agencia_activa("2075000001265", False)
    assert CatalogDB.get_agencia_by_label("Izcalli 265") is None
    assert "Izcalli 265" not in [a["label"] for a in CatalogDB.get_agencias()]
    assert "Izcalli 265" in [a["label"] for a in CatalogDB.get_agencias(incluir_inactivas=True)]
    CatalogDB.set_agencia_activa("2075000001265", True)
    assert CatalogDB.get_agencia_by_label("Izcalli 265")


def test_editar_una_agencia_de_fabrica_sobrevive_a_init_db():
    CatalogDB.guardar_agencia("Izcalli 335", "2075000000335", "2075000343335", "otra", "R",
                              agencia_original="2075000000335")
    CatalogDB.init_db()  # vuelve a sembrar con INSERT OR IGNORE: no debe pisar el cambio
    assert CatalogDB.get_agencia_by_label("Izcalli 335")["password"] == "otra"
