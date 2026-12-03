"""Pruebas unitarias (sin navegador) de la obtención del OTP de Legalario en NetworkInterceptor."""
import json

import pytest

from services import network_interceptor as ni
from services.network_interceptor import (
    NetworkInterceptor,
    OtpLegalarioError,
    evaluar_respuesta_otp,
    formatear_otp_legalario,
    sanear_texto,
)

URL_NUEVO = "https://sandbox-api.legalario.com/sdk/invites/send-code-new"
URL_LEGADO = "https://sandbox-api.legalario.com/sdk/invites/send-code"
AHORA = 1_800_000_000


def _ok(**extra):
    datos = {"id": "abc", "otp_code": 2947, "otp_status": "active", "otp_valid_until": AHORA + 300}
    datos.update(extra)
    return {"success": True, "data": datos}


class FakeDriver:
    """Simula lo mínimo de Selenium que usa NetworkInterceptor."""

    def __init__(self, envio=None, ultima_otp=None):
        self.envio = envio or {"url": None, "status": None, "data": None}
        self.ultima_otp = ultima_otp
        self.scripts = []

    def execute_script(self, script, *args):
        self.scripts.append(script)
        if "lastLegalarioOtpUrl ||" in script:
            return dict(self.envio)
        if "return window.__lastLegalarioOtpResponse" in script:
            return self.ultima_otp
        if "window.__lastLegalarioOtpResponse = null" in script:
            return None
        raise AssertionError(f"script inesperado: {script}")


class TestFormatoOtp:
    def test_entero_se_rellena_a_4_digitos(self):
        assert formatear_otp_legalario(2947) == "2947"
        assert formatear_otp_legalario(472) == "0472"
        assert formatear_otp_legalario("0007") == "0007"

    def test_vacio_es_none(self):
        assert formatear_otp_legalario(None) is None
        assert formatear_otp_legalario("") is None


class TestGetLastLegalarioOtpCode:
    def test_sin_respuesta(self):
        assert NetworkInterceptor(FakeDriver()).get_last_legalario_otp_code() is None

    def test_respuesta_sin_otp_code_como_send_code_new(self):
        driver = FakeDriver(ultima_otp={"data": {"id": "abc"}, "message": "Código único enviado"})
        assert NetworkInterceptor(driver).get_last_legalario_otp_code() is None

    def test_respuesta_con_otp_code_entero(self):
        driver = FakeDriver(ultima_otp={"data": {"otp_code": 472}})
        assert NetworkInterceptor(driver).get_last_legalario_otp_code() == "0472"


class TestEvaluarRespuestaOtp:
    def test_respuesta_valida_devuelve_el_codigo(self):
        assert evaluar_respuesta_otp(200, _ok(), URL_LEGADO, ahora=AHORA) == "2947"

    def test_codigo_con_ceros_a_la_izquierda(self):
        assert evaluar_respuesta_otp(200, _ok(otp_code=7), URL_LEGADO, ahora=AHORA) == "0007"

    def test_sin_estado_ni_vigencia_se_acepta(self):
        assert evaluar_respuesta_otp(200, {"data": {"otp_code": 1234}}, URL_LEGADO, ahora=AHORA) == "1234"

    @pytest.mark.parametrize("status,data,causa", [
        (0, {"error": "TypeError: Failed to fetch"}, OtpLegalarioError.ERROR_DE_RED),
        (None, None, OtpLegalarioError.ERROR_DE_RED),
        (429, {"data": {"retry_after": 298}}, OtpLegalarioError.LIMITE_ENVIOS),
        (404, {}, OtpLegalarioError.ENDPOINT_NO_DISPONIBLE),
        (410, {}, OtpLegalarioError.ENDPOINT_NO_DISPONIBLE),
        (500, {"message": "boom"}, OtpLegalarioError.ERROR_HTTP),
        (200, {"data": {"id": "abc"}}, OtpLegalarioError.SIN_CODIGO),
        (200, _ok(otp_status="expired"), OtpLegalarioError.CODIGO_NO_ACTIVO),
        (200, _ok(otp_valid_until=AHORA + 2), OtpLegalarioError.CODIGO_CADUCADO),
        (200, _ok(otp_valid_until=AHORA - 10), OtpLegalarioError.CODIGO_CADUCADO),
    ])
    def test_causas(self, status, data, causa):
        with pytest.raises(OtpLegalarioError) as e:
            evaluar_respuesta_otp(status, data, URL_LEGADO, ahora=AHORA)
        assert e.value.causa == causa

    def test_429_menciona_el_tiempo_de_espera(self):
        with pytest.raises(OtpLegalarioError, match="298"):
            evaluar_respuesta_otp(429, {"data": {"retry_after": 298}}, URL_LEGADO)

    def test_sin_codigo_en_send_code_new_sugiere_activar_la_redireccion(self):
        with pytest.raises(OtpLegalarioError, match="redirección"):
            evaluar_respuesta_otp(200, {"data": {"id": "abc"}}, URL_NUEVO)
        with pytest.raises(OtpLegalarioError) as e:
            evaluar_respuesta_otp(200, {"data": {"id": "abc"}}, URL_LEGADO)
        assert "redirección" not in str(e.value)


class TestObtenerOtp:
    def test_devuelve_el_codigo_del_envio_del_sdk(self, monkeypatch):
        monkeypatch.setattr(ni.time, "time", lambda: AHORA)
        driver = FakeDriver(envio={"url": URL_LEGADO, "status": 200, "data": _ok()})
        assert NetworkInterceptor(driver).obtener_otp_legalario() == "2947"

    def test_espera_a_que_llegue_la_respuesta(self, monkeypatch):
        monkeypatch.setattr(ni.time, "time", lambda: AHORA)
        monkeypatch.setattr(ni.time, "sleep", lambda s: None)
        respuestas = [
            {"url": None, "status": None, "data": None},
            {"url": URL_LEGADO, "status": 200, "data": _ok()},
        ]
        driver = FakeDriver()
        driver.execute_script = lambda script, *a: respuestas.pop(0) if len(respuestas) > 1 else respuestas[0]
        assert NetworkInterceptor(driver).obtener_otp_legalario() == "2947"

    def test_sin_respuesta_falla_con_sin_envio(self, monkeypatch):
        reloj = iter(range(AHORA, AHORA + 1000))
        monkeypatch.setattr(ni.time, "time", lambda: next(reloj))
        monkeypatch.setattr(ni.time, "sleep", lambda s: None)
        with pytest.raises(OtpLegalarioError) as e:
            NetworkInterceptor(FakeDriver()).obtener_otp_legalario(espera=3)
        assert e.value.causa == OtpLegalarioError.SIN_ENVIO

    def test_nunca_pide_un_segundo_codigo(self, monkeypatch):
        """Solo lee lo que capturó el navegador: ningún script envía peticiones por su cuenta."""
        monkeypatch.setattr(ni.time, "time", lambda: AHORA)
        driver = FakeDriver(envio={"url": URL_LEGADO, "status": 429, "data": {"data": {"retry_after": 290}}})
        with pytest.raises(OtpLegalarioError) as e:
            NetworkInterceptor(driver).obtener_otp_legalario()
        assert e.value.causa == OtpLegalarioError.LIMITE_ENVIOS
        assert not any("fetch(" in s or "XMLHttpRequest" in s for s in driver.scripts)


class TestErrorEnvioOtp:
    def test_sin_envio_o_envio_correcto_no_es_error(self):
        assert NetworkInterceptor(FakeDriver()).error_envio_otp() is None
        driver = FakeDriver(envio={"url": URL_LEGADO, "status": 200, "data": _ok()})
        assert NetworkInterceptor(driver).error_envio_otp() is None

    def test_envio_fallido_devuelve_el_error(self):
        driver = FakeDriver(envio={"url": URL_LEGADO, "status": 429, "data": {"data": {"retry_after": 5}}})
        assert NetworkInterceptor(driver).error_envio_otp().causa == OtpLegalarioError.LIMITE_ENVIOS
        driver = FakeDriver(envio={"url": URL_LEGADO, "status": 0, "data": {"error": "x"}})
        assert NetworkInterceptor(driver).error_envio_otp().causa == OtpLegalarioError.ERROR_DE_RED


class TestSanearDiagnosticos:
    def test_oculta_tokens_secretos_y_bearer(self):
        texto = json.dumps({
            "headers": {"Authorization": "Bearer eyJabc.def-ghi"},
            "responseText": '{"access_token":"eyJsecreto","client_secret":"zzz","apiKey":"k123","otp_code":2947}',
        })
        limpio = sanear_texto(texto)
        for secreto in ("eyJabc", "eyJsecreto", "zzz", "k123"):
            assert secreto not in limpio
        assert "2947" in limpio  # el resto del diagnóstico se conserva

    def test_save_to_file_escribe_sin_secretos(self, tmp_path):
        ruta = tmp_path / "diag.json"
        NetworkInterceptor(FakeDriver()).save_to_file(
            [{"headers": {"Authorization": "Bearer abc.def"}, "body": '{"password":"Clave1*"}'}], str(ruta))
        contenido = ruta.read_text(encoding="utf-8")
        assert "abc.def" not in contenido and "Clave1*" not in contenido
        assert json.loads(contenido)[0]["headers"]["Authorization"] == "Bearer ***"
