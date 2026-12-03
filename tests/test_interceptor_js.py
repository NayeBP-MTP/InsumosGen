"""
Prueba el JavaScript del interceptor (redirección send-code-new → send-code y captura del envío del
OTP) ejecutándolo en Node con un navegador simulado. Se omite si Node no está instalado.
"""
import json
import shutil
import subprocess

import pytest

from services.network_interceptor import INTERCEPTOR_SCRIPT

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="Node.js no está instalado")

HARNESS = r"""
const fs = require("fs");
const script = fs.readFileSync(process.argv[2], "utf-8");
const escenario = JSON.parse(process.argv[3]);

const visto = { fetch: [], xhr: [] };
globalThis.window = globalThis;
globalThis.fetch = async (url, options) => {
    const u = typeof url === "string" ? url : (url instanceof URL ? url.href : url.url);
    visto.fetch.push(u);
    if (escenario.fetchFalla) throw new TypeError("Failed to fetch");
    return new Response(JSON.stringify(escenario.respuesta), { status: escenario.status });
};
class FakeXHR {
    constructor() { this.listeners = {}; this.headers = {}; }
    open(method, url) { visto.xhr.push(String(url)); this.status = escenario.status; }
    setRequestHeader() {}
    addEventListener(tipo, fn) { (this.listeners[tipo] = this.listeners[tipo] || []).push(fn); }
    send() {
        this.responseText = JSON.stringify(escenario.respuesta);
        const tipo = escenario.xhrError ? "error" : "load";
        (this.listeners[tipo] || []).forEach((fn) => fn.call(this));
        (this.listeners["loadend"] || []).forEach((fn) => fn.call(this));
    }
}
globalThis.XMLHttpRequest = FakeXHR;

new Function("window", script)(globalThis);
if (escenario.redireccion) window.__redirectSendCodeNew = true;

(async () => {
    for (const llamada of escenario.llamadas) {
        const [tipo, forma, url] = llamada;
        if (tipo === "fetch") {
            const arg = forma === "string" ? url : forma === "URL" ? new URL(url) : new Request(url, { method: "POST", body: "{}" });
            try { await window.fetch(arg, forma === "Request" ? undefined : { method: "POST", body: "{}" }); } catch (e) {}
        } else {
            const x = new XMLHttpRequest();
            x.open("POST", forma === "URL" ? new URL(url) : url);
            x.send("{}");
        }
    }
    await new Promise((r) => setTimeout(r, 20));
    console.log(JSON.stringify({
        visto,
        envio: { url: window.__lastLegalarioOtpUrl, status: window.__lastLegalarioOtpStatus, data: window.__lastLegalarioOtpResponse },
    }));
})();
"""

NUEVO = "https://sandbox-api.legalario.com/sdk/invites/send-code-new"
LEGADO = "https://sandbox-api.legalario.com/sdk/invites/send-code"
OTRO = "https://sandbox-api.legalario.com/sdk/invites/questions/new"


@pytest.fixture(scope="module")
def rutas(tmp_path_factory):
    d = tmp_path_factory.mktemp("js")
    (d / "interceptor.js").write_text(INTERCEPTOR_SCRIPT, encoding="utf-8")
    (d / "harness.js").write_text(HARNESS, encoding="utf-8")
    return d


def _correr(rutas, **escenario):
    escenario.setdefault("status", 200)
    escenario.setdefault("respuesta", {"data": {"otp_code": 2947}})
    escenario.setdefault("redireccion", True)
    r = subprocess.run(
        ["node", str(rutas / "harness.js"), str(rutas / "interceptor.js"), json.dumps(escenario)],
        capture_output=True, text=True, timeout=30,
    )
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize("forma", ["string", "URL", "Request"])
def test_fetch_se_redirige_con_cualquier_forma_de_url(rutas, forma):
    res = _correr(rutas, llamadas=[["fetch", forma, NUEVO]])
    assert res["visto"]["fetch"] == [LEGADO]
    assert res["envio"]["status"] == 200 and res["envio"]["data"]["data"]["otp_code"] == 2947


@pytest.mark.parametrize("forma", ["string", "URL"])
def test_xhr_se_redirige_con_cualquier_forma_de_url(rutas, forma):
    res = _correr(rutas, llamadas=[["xhr", forma, NUEVO]])
    assert res["visto"]["xhr"] == [LEGADO]
    assert res["envio"]["status"] == 200 and res["envio"]["data"]["data"]["otp_code"] == 2947


def test_sin_activar_la_redireccion_no_se_toca_nada(rutas):
    res = _correr(rutas, redireccion=False, llamadas=[["fetch", "string", NUEVO], ["xhr", "string", NUEVO]])
    assert res["visto"]["fetch"] == [NUEVO] and res["visto"]["xhr"] == [NUEVO]


def test_otras_urls_y_el_endpoint_antiguo_no_se_modifican(rutas):
    res = _correr(rutas, llamadas=[["fetch", "string", OTRO], ["xhr", "string", LEGADO]])
    assert res["visto"]["fetch"] == [OTRO] and res["visto"]["xhr"] == [LEGADO]


def test_se_registra_el_estado_http_de_un_429(rutas):
    cuerpo = {"success": False, "data": {"retry_after": 298}}
    for tipo in ("fetch", "xhr"):
        res = _correr(rutas, status=429, respuesta=cuerpo, llamadas=[[tipo, "string", NUEVO]])
        assert res["envio"]["status"] == 429
        assert res["envio"]["data"]["data"]["retry_after"] == 298


def test_fallo_de_red_se_registra_con_estado_cero(rutas):
    res = _correr(rutas, fetchFalla=True, llamadas=[["fetch", "string", NUEVO]])
    assert res["envio"]["status"] == 0 and "Failed to fetch" in res["envio"]["data"]["error"]
    res = _correr(rutas, xhrError=True, llamadas=[["xhr", "string", NUEVO]])
    assert res["envio"]["status"] == 0
