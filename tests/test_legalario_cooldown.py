"""Espaciado de los envíos del OTP de Legalario (sin red ni navegador)."""
import json

from utils import legalario_cooldown as lc


def test_sin_envio_previo_no_espera():
    assert lc.calcular_espera(1000, None) == 0
    assert lc.calcular_espera(1000, 0) == 0


def test_espera_lo_que_falta_del_cooldown():
    assert lc.calcular_espera(1100, 1000, cooldown=305) == 205


def test_pasado_el_cooldown_no_espera():
    assert lc.calcular_espera(2000, 1000, cooldown=305) == 0


def test_la_primera_reserva_no_espera_y_la_segunda_espera_el_cooldown(tmp_path):
    reloj = [5000.0]
    assert lc.reservar_envio(tmp_path, ahora=lambda: reloj[0], cooldown=300) == 0
    reloj[0] += 10  # otra venta llega 10 s después
    assert lc.reservar_envio(tmp_path, ahora=lambda: reloj[0], cooldown=300) == 290


def test_reservas_seguidas_se_encadenan(tmp_path):
    """Tres procesos que llegan a la vez se escalonan cada cooldown, no salen juntos."""
    t = lambda: 9000.0  # noqa: E731
    esperas = [lc.reservar_envio(tmp_path, ahora=t, cooldown=300) for _ in range(3)]
    assert esperas == [0, 300, 600]


def test_archivo_ilegible_se_trata_como_sin_envio(tmp_path):
    (tmp_path / lc.ARCHIVO).write_text("no es json", encoding="utf-8")
    assert lc.reservar_envio(tmp_path, ahora=lambda: 1.0, cooldown=300) == 0
    assert json.loads((tmp_path / lc.ARCHIVO).read_text(encoding="utf-8"))["envio"] == 1.0


def test_candado_abandonado_no_bloquea(tmp_path):
    candado = tmp_path / (lc.ARCHIVO + ".lock")
    candado.write_text("", encoding="utf-8")
    import os, time
    viejo = time.time() - 120
    os.utime(candado, (viejo, viejo))
    assert lc.reservar_envio(tmp_path, ahora=lambda: 1.0, cooldown=300) == 0
    assert not candado.exists()


def test_esperar_turno_avisa_y_duerme(tmp_path):
    avisos, pausas = [], []
    lc.reservar_envio(tmp_path, ahora=lambda: 100.0, cooldown=300)
    espera = lc.esperar_turno_de_envio(
        aviso=avisos.append, dormir=pausas.append,
        carpeta=tmp_path, ahora=lambda: 160.0, cooldown=300,
    )
    assert espera == 240 and pausas == [240]
    assert "240 s" in avisos[0] and "429" in avisos[0]


def test_esperar_turno_sin_espera_no_avisa(tmp_path):
    avisos, pausas = [], []
    lc.esperar_turno_de_envio(aviso=avisos.append, dormir=pausas.append, carpeta=tmp_path)
    assert avisos == [] and pausas == []
