"""Reporte de soporte (botón "Copiar reporte"): contenido, recortes y secretos. Sin red ni navegador."""
import json
import os
import time
from datetime import datetime

import pytest

from utils import reporte_soporte as rs

AHORA = datetime(2026, 12, 7, 14, 0)


def _reporte(fallos=None, **kw):
    return rs.construir_reporte({"Estrella": "2075000343335"}, fallos or [], ahora=AHORA, **kw)


class TestLimpieza:
    def test_quita_el_volcado_de_chromedriver(self):
        texto = "Message: no such element\nStacktrace:\n\t(No symbol) 0x7ff\n#0 0x7ff6a1 <unknown>\nfin"
        assert rs.limpiar_ruido(texto) == "Message: no such element\nfin"

    def test_oculta_claves_json_asignaciones_y_bearer(self):
        t = rs.ocultar_secretos('{"password":"abc123","x":1} password=hola Bearer abc.def')
        assert "abc123" not in t and "hola" not in t and "abc.def" not in t and '"x":1' in t

    def test_oculta_valores_literales(self):
        assert "Estrella1*" not in rs.ocultar_secretos("clave Estrella1* ok", ["Estrella1*"])

    def test_no_oculta_con_secretos_vacios_o_cortos(self):
        assert rs.ocultar_secretos("a b c", ["", "a"]) == "a b c"


class TestReporte:
    def test_incluye_contexto_y_error_completo_de_cada_fallo(self):
        error = "No se pudo obtener el OTP de Legalario [error_de_red]: " + "x" * 300
        r = _reporte([{"tipo": "CF", "venta": "1 de 2", "agencia": "Izcalli 335",
                       "metodo": "BBVA", "seguro": "Sin seguro", "intentos": 1, "error": error}])
        assert "Estrella: 2075000343335" in r and "2026-12-07 14:00" in r
        assert "CF · 1 de 2 · Izcalli 335 · BBVA · Sin seguro · intentos 1" in r
        assert error in r  # completo, no el resumen de 90 caracteres

    def test_sin_fallos_lo_dice(self):
        assert "Ninguna." in _reporte()

    def test_oculta_secretos_en_todo_el_texto(self, tmp_path):
        log = tmp_path / "run.log"
        log.write_text("login con Estrella1* ok\n", encoding="utf-8")
        r = _reporte([{"tipo": "CF", "error": "falló con Estrella1*"}], log_path=log, secretos=["Estrella1*"])
        assert "Estrella1*" not in r and "***" in r

    def test_recorta_al_tope_conservando_el_final(self, tmp_path):
        log = tmp_path / "run.log"
        log.write_text("\n".join(f"linea {i}" for i in range(5000)), encoding="utf-8")
        r = _reporte(log_path=log, max_caracteres=500)
        assert len(r) < 600 and r.startswith("[reporte recortado") and r.rstrip().endswith("linea 4999")

    def test_error_enorme_se_recorta(self):
        r = _reporte([{"tipo": "CF", "error": "e" * 5000}])
        assert "…(recortado)" in r and len(r) < 3000

    def test_cola_del_log_sin_ruido_y_limitada(self, tmp_path):
        log = tmp_path / "run_1.log"
        lineas = [f"linea {i}" for i in range(300)] + ["#0 0x7ff6 <unknown>"]
        log.write_text("\n".join(lineas), encoding="utf-8")
        r = _reporte(log_path=log)
        assert "linea 299" in r and "linea 100" not in r and "0x7ff6" not in r
        assert "run_1.log" in r

    def test_sin_log_no_truena(self, tmp_path):
        assert "sin log" in _reporte(log_path=tmp_path / "no_existe.log")
        assert "sin log" in _reporte()


class TestDiagnosticos:
    def _diag(self, carpeta, ciclo, estados):
        d = carpeta / "diagnostico_cf"
        d.mkdir(exist_ok=True)
        (d / f"ciclo{ciclo}_falla_url.txt").write_text("https://portal/confirmcellphonepage", encoding="utf-8")
        peticiones = [
            {"url": "https://sandbox-api.legalario.com/sdk/invites/send-code", "status": st,
             "body": json.dumps({"signer_id": "6b170af299d942588607376f"})}
            for st in estados
        ] + [{"url": "https://otra.com/x", "status": 200, "body": ""}]
        (d / f"ciclo{ciclo}_falla_requests.json").write_text(json.dumps(peticiones), encoding="utf-8")
        (d / f"ciclo{ciclo}_falla_otp_legalario.json").write_text('{"legalario_otp": {"error": "Network error"}}', encoding="utf-8")

    def test_resume_send_code_con_estado_firmante_y_hora(self, tmp_path):
        self._diag(tmp_path, 2, ["200", "0"])
        (bloque,) = rs.resumen_diagnosticos(tmp_path)
        assert "ciclo2_falla" in bloque and "confirmcellphonepage" in bloque
        assert bloque.count("send-code:") == 2 and "estado 0" in bloque and "estado 200" in bloque
        assert "607376f"[-6:] in bloque and "19:37:22 UTC" in bloque
        assert "Network error" in bloque and "otra.com" not in bloque

    def test_solo_los_ultimos_ciclos_mas_recientes_primero(self, tmp_path):
        for ciclo in (1, 2, 3):
            self._diag(tmp_path, ciclo, ["200"])
            f = tmp_path / "diagnostico_cf" / f"ciclo{ciclo}_falla_url.txt"
            os.utime(f, (time.time() + ciclo, time.time() + ciclo))
        bloques = rs.resumen_diagnosticos(tmp_path)
        assert len(bloques) == 2 and "ciclo3_falla" in bloques[0] and "ciclo2_falla" in bloques[1]

    def test_sin_carpeta_o_json_corrupto(self, tmp_path):
        assert rs.resumen_diagnosticos(tmp_path) == []
        self._diag(tmp_path, 1, ["200"])
        (tmp_path / "diagnostico_cf" / "ciclo1_falla_requests.json").write_text("no es json", encoding="utf-8")
        (bloque,) = rs.resumen_diagnosticos(tmp_path)
        assert "ciclo1_falla" in bloque and "send-code:" not in bloque

    def test_aparece_en_el_reporte(self, tmp_path):
        self._diag(tmp_path, 1, ["0"])
        assert "diagnostico_cf" in _reporte(diag_dir=tmp_path)


class TestFallos:
    def test_de_slots_solo_los_no_exitosos_con_error_completo(self):
        slots = {
            "CF": [
                {"estado": "exitosa", "intentos": 1, "detalle": "ok", "config": {}},
                {"estado": "pendiente", "intentos": 2, "detalle": "corto", "error_completo": "largo completo",
                 "config": {"agencia_label": "Izcalli 335", "metodo_entrega": "BBVA", "con_seguro": False}},
            ],
            "OF": [{"estado": "pendiente", "intentos": 1, "detalle": "Número de colaborador inválido",
                    "config": {"agencia_label": "Izcalli 335"}}],
        }
        fallos = rs.fallos_de_slots(slots)
        assert [f["tipo"] for f in fallos] == ["OF", "CF"]
        cf = fallos[1]
        assert cf["venta"] == "2 de 2" and cf["error"] == "largo completo" and cf["seguro"] == "Sin seguro"
        assert fallos[0]["error"] == "Número de colaborador inválido"  # sin error_completo usa el detalle

    def test_de_historial_ultimos_fallidos_mas_recientes_primero(self):
        registros = [
            {"estado": "fallida", "detalle": f"error {i}", "tipo": "CF", "fecha": f"d{i}", "ronda": 1}
            for i in range(15)
        ] + [{"estado": "exitosa", "detalle": "ok"}]
        fallos = rs.fallos_de_historial(registros, maximo=3)
        assert [f["error"] for f in fallos] == ["error 14", "error 13", "error 12"]


class TestContexto:
    def test_version_estrella_agencias_y_colaborador(self):
        from version import __version__

        ctx = rs.contexto_de_soporte(
            {"focus_id": "123", "numero_colaborador": "4",
             "ventas_batches": [{"agencia_label": "B"}, {"agencia_label": "A"}]}, 2,
        )
        assert ctx["Versión de InsumosGen"] == __version__
        assert ctx["Estrella"] == "123" and ctx["Agencia(s)"] == "A, B"
        assert ctx["Colaborador"] == "4" and ctx["Ronda"] == 2

    def test_secretos_incluyen_la_contrasena_del_portal(self):
        assert "Estrella1*" in rs.secretos_de_soporte({"password": "Estrella1*"})


def test_reporte_ya_ocultado_no_lleva_la_contrasena_del_portal_de_extremo_a_extremo(tmp_path):
    config = {"focus_id": "123", "password": "Estrella1*"}
    r = rs.construir_reporte(
        rs.contexto_de_soporte(config),
        [{"tipo": "CF", "error": "login fallido con Estrella1*"}],
        secretos=rs.secretos_de_soporte(config), ahora=AHORA,
    )
    assert "Estrella1*" not in r and "Estrella: 123" in r
