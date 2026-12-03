import json
import re
import time

# Script que se inyecta en el navegador (fetch/XHR): captura peticiones y OTPs, sustituye imágenes
# y, cuando se activa `window.__redirectSendCodeNew`, redirige send-code-new → send-code.
INTERCEPTOR_SCRIPT = """
        if (!window.__networkInterceptorInstalled) {
            window.__networkInterceptorInstalled = true;
            window.__capturedRequests = [];
            window.__mockImageContent = null;
            window.__lastSmsOtpResponse = null;
            window.__lastLegalarioOtpResponse = null;

            function getRequestUrl(url) {
                if (typeof url === "string") return url;
                if (url && typeof url.url === "string") return url.url;
                return String(url || "");
            }

            function getLegalarioMockField(url) {
                const requestUrl = getRequestUrl(url);

                if (
                    requestUrl.includes("sdk/onboarding/identify/front") ||
                    requestUrl.includes("sdk/onboarding/identify/reverse")
                ) {
                    return "image_content";
                }

                if (requestUrl.includes("sdk/onboarding/identify/facematch")) {
                    return "selfie";
                }

                return null;
            }

            function isSendConfirmationSms(url) {
                return getRequestUrl(url).includes("/v1/sendconfirmationsms");
            }

            function isLegalarioSendCode(url) {
                return getRequestUrl(url).includes("/sdk/invites/send-code");
            }

            // El SDK envía el SMS con send-code-new, cuya respuesta no trae el código. El endpoint
            // anterior (send-code) hace lo mismo y sí lo devuelve, así que se redirige la propia
            // petición del SDK: un solo envío, sin pedir un segundo código (Legalario bloquea ~5 min
            // un segundo envío al mismo firmante).
            function redirectSendCodeNew(url) {
                if (!window.__redirectSendCodeNew) return url;
                const reemplazar = function(u) {
                    return u.replace("/sdk/invites/send-code-new", "/sdk/invites/send-code");
                };
                try {
                    if (typeof url === "string") return reemplazar(url);
                    if (typeof URL !== "undefined" && url instanceof URL) return reemplazar(url.href);
                    if (typeof Request !== "undefined" && url instanceof Request) {
                        const nueva = reemplazar(url.url);
                        return nueva === url.url ? url : new Request(nueva, url);
                    }
                } catch (e) {}
                return url;
            }

            function registrarEnvioOtp(requestUrl, status, data) {
                window.__lastLegalarioOtpUrl = requestUrl;
                window.__lastLegalarioOtpStatus = status;
                window.__lastLegalarioOtpResponse = data;
            }

            function replaceImageInBody(body, fieldName) {
                try {
                    if (!window.__mockImageContent || !body || !fieldName) return body;

                    if (typeof body === "string") {
                        const parsed = JSON.parse(body);

                        if (Object.prototype.hasOwnProperty.call(parsed, fieldName)) {
                            parsed[fieldName] = window.__mockImageContent;
                            return JSON.stringify(parsed);
                        }

                        return body;
                    }

                    if (
                        typeof body === "object" &&
                        Object.prototype.hasOwnProperty.call(body, fieldName)
                    ) {
                        body[fieldName] = window.__mockImageContent;
                        return body;
                    }

                    return body;
                } catch (e) {
                    return body;
                }
            }

            function captureOtpResponse(requestUrl, response) {
                if (isSendConfirmationSms(requestUrl)) {
                    try {
                        const clonedResponse = response.clone();
                        clonedResponse.json().then((data) => {
                            window.__lastSmsOtpResponse = data;
                        }).catch((e) => {
                            window.__lastSmsOtpResponse = {
                                error: String(e),
                                raw: null
                            };
                        });
                    } catch (e) {
                        window.__lastSmsOtpResponse = {
                            error: String(e),
                            raw: null
                        };
                    }
                }

                if (isLegalarioSendCode(requestUrl)) {
                    try {
                        const clonedResponse = response.clone();
                        clonedResponse.json().then((data) => {
                            registrarEnvioOtp(requestUrl, response.status, data);
                        }).catch((e) => {
                            registrarEnvioOtp(requestUrl, response.status, {
                                error: String(e),
                                raw: null
                            });
                        });
                    } catch (e) {
                        registrarEnvioOtp(requestUrl, response.status, {
                            error: String(e),
                            raw: null
                        });
                    }
                }
            }

            // =========================
            // FETCH
            // =========================
            const originalFetch = window.fetch;

            window.fetch = async function (...args) {
                let [url, options] = args;
                url = redirectSendCodeNew(url);
                const requestUrl = getRequestUrl(url);
                const legalarioMockField = getLegalarioMockField(requestUrl);

                let headersObj = {};

                try {
                    if (options && options.headers) {
                        if (options.headers instanceof Headers) {
                            options.headers.forEach((value, key) => {
                                headersObj[key] = value;
                            });
                        } else {
                            headersObj = options.headers;
                        }
                    }
                } catch (e) {
                    headersObj = { error: String(e) };
                }

                if (legalarioMockField && options && options.body) {
                    options.body = replaceImageInBody(
                        options.body,
                        legalarioMockField
                    );
                }

                const capturedEntry = {
                    transport: "fetch",
                    url: requestUrl,
                    method: options?.method || "GET",
                    headers: headersObj,
                    body: options?.body || null
                };
                window.__capturedRequests.push(capturedEntry);

                let response;
                try {
                    response = await originalFetch.apply(this, [url, options]);
                } catch (e) {
                    if (isLegalarioSendCode(requestUrl)) {
                        registrarEnvioOtp(requestUrl, 0, { error: String(e) });
                    }
                    throw e;
                }

                capturedEntry.status = response.status;
                try {
                    response.clone().text().then(function(t) {
                        capturedEntry.responseText = t.slice(0, requestUrl.includes('/getpesosmsgs') ? 400000 : 500);
                    }).catch(function() {});
                } catch (e) {}

                captureOtpResponse(requestUrl, response);

                return response;
            };

            // =========================
            // XHR
            // =========================
            const originalOpen = XMLHttpRequest.prototype.open;
            const originalSetRequestHeader = XMLHttpRequest.prototype.setRequestHeader;
            const originalSend = XMLHttpRequest.prototype.send;

            XMLHttpRequest.prototype.open = function(method, url) {
                url = redirectSendCodeNew(url);
                arguments[1] = url;
                this.__requestData = {
                    transport: "xhr",
                    method: method,
                    url: getRequestUrl(url),
                    headers: {},
                    body: null
                };

                return originalOpen.apply(this, arguments);
            };

            XMLHttpRequest.prototype.setRequestHeader = function(name, value) {
                if (this.__requestData) {
                    this.__requestData.headers[name] = value;
                }

                return originalSetRequestHeader.apply(this, arguments);
            };

            XMLHttpRequest.prototype.send = function(body) {
                if (this.__requestData) {
                    const legalarioMockField = getLegalarioMockField(
                        this.__requestData.url
                    );

                    if (legalarioMockField) {
                        body = replaceImageInBody(body, legalarioMockField);
                    }

                    this.__requestData.body = body;
                    window.__capturedRequests.push(this.__requestData);

                    const xhrEntry = this.__requestData;
                    this.addEventListener("loadend", function() {
                        xhrEntry.status = this.status;
                        try {
                            xhrEntry.responseText = String(this.responseText).slice(0, xhrEntry.url.includes('/getpesosmsgs') ? 400000 : 500);
                        } catch (e) {}
                    });

                    if (isSendConfirmationSms(this.__requestData.url)) {
                        this.addEventListener("load", function() {
                            try {
                                window.__lastSmsOtpResponse = JSON.parse(
                                    this.responseText
                                );
                            } catch (e) {
                                window.__lastSmsOtpResponse = {
                                    error: String(e),
                                    raw: this.responseText
                                };
                            }
                        });
                    }

                    if (isLegalarioSendCode(this.__requestData.url)) {
                        const urlEnvio = this.__requestData.url;
                        this.addEventListener("load", function() {
                            try {
                                registrarEnvioOtp(urlEnvio, this.status, JSON.parse(this.responseText));
                            } catch (e) {
                                registrarEnvioOtp(urlEnvio, this.status, {
                                    error: String(e),
                                    raw: this.responseText
                                });
                            }
                        });
                        this.addEventListener("error", function() {
                            registrarEnvioOtp(urlEnvio, 0, { error: "Network error" });
                        });
                    }
                }

                return originalSend.call(this, body);
            };
        }
        """

# Segundos de margen para considerar caducado un OTP (da tiempo a teclearlo).
OTP_MARGEN_CADUCIDAD = 5

_CLAVES_SECRETAS = (
    "access_token", "refresh_token", "client_secret", "clientSecret", "apiKey", "api_key",
    "password", "token",
)
_RE_CLAVE_SECRETA = re.compile(
    r'(\\?"(?:' + "|".join(_CLAVES_SECRETAS) + r')\\?"\s*:\s*\\?")[^"\\]*'
)
_RE_BEARER = re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]+")


def sanear_texto(texto: str) -> str:
    """Oculta tokens, secretos y contraseñas de un texto/JSON antes de escribirlo a un diagnóstico."""
    texto = _RE_CLAVE_SECRETA.sub(r"\1***", texto)
    return _RE_BEARER.sub("Bearer ***", texto)


class OtpLegalarioError(Exception):
    """El OTP de Legalario no se pudo obtener; `causa` identifica por qué (ver CAUSAS)."""

    SIN_ENVIO = "sin_envio"
    ERROR_DE_RED = "error_de_red"
    LIMITE_ENVIOS = "limite_envios"
    ENDPOINT_NO_DISPONIBLE = "endpoint_no_disponible"
    ERROR_HTTP = "error_http"
    SIN_CODIGO = "sin_codigo"
    CODIGO_NO_ACTIVO = "codigo_no_activo"
    CODIGO_CADUCADO = "codigo_caducado"

    def __init__(self, causa: str, mensaje: str):
        super().__init__(mensaje)
        self.causa = causa


def formatear_otp_legalario(code):
    """El código es de 4 dígitos; la API lo devuelve como entero (se pierden ceros a la izquierda)."""
    if code is None or code == "":
        return None
    texto = str(code)
    return texto.zfill(4) if texto.isdigit() else texto


def evaluar_respuesta_otp(status, data, url: str = "", ahora: float = None) -> str:
    """
    Interpreta la respuesta de send-code/send-code-new: devuelve el código (str) o lanza
    OtpLegalarioError con la causa concreta (red, límite de envíos, endpoint retirado, respuesta sin
    código, código no activo o caducado).
    """
    ahora = time.time() if ahora is None else ahora
    data = data if isinstance(data, dict) else {}
    cuerpo = data.get("data") if isinstance(data.get("data"), dict) else {}

    if not status:
        raise OtpLegalarioError(
            OtpLegalarioError.ERROR_DE_RED,
            f"La petición de envío del OTP a Legalario falló antes de recibir respuesta "
            f"({data.get('error', 'sin detalle')}).",
        )
    if status == 429:
        espera = cuerpo.get("retry_after")
        raise OtpLegalarioError(
            OtpLegalarioError.LIMITE_ENVIOS,
            "Legalario limitó los envíos de código a este firmante (429)"
            + (f": reintenta en {espera} s." if espera else ".")
            + " Algo pidió un segundo código; no pidas más de uno por venta.",
        )
    if status in (404, 405, 410):
        raise OtpLegalarioError(
            OtpLegalarioError.ENDPOINT_NO_DISPONIBLE,
            f"El endpoint de envío del OTP ya no existe ({status}: {url}). Legalario lo retiró: "
            "hay que cambiar la forma de obtener el código.",
        )
    if status >= 400:
        raise OtpLegalarioError(
            OtpLegalarioError.ERROR_HTTP,
            f"Legalario respondió {status} al enviar el OTP: {data.get('message', 'sin mensaje')}.",
        )

    codigo = formatear_otp_legalario(cuerpo.get("otp_code"))
    if codigo is None:
        sugerencia = (
            " La petición fue a send-code-new, que no devuelve el código: activa la redirección a "
            "send-code (Ajustes)." if "send-code-new" in url else ""
        )
        raise OtpLegalarioError(
            OtpLegalarioError.SIN_CODIGO,
            f"La respuesta de Legalario no trae el código del OTP.{sugerencia}",
        )
    estado = cuerpo.get("otp_status")
    if estado is not None and estado != "active":
        raise OtpLegalarioError(
            OtpLegalarioError.CODIGO_NO_ACTIVO, f"El OTP de Legalario no está activo (estado: {estado})."
        )
    vence = cuerpo.get("otp_valid_until")
    if isinstance(vence, (int, float)) and vence <= ahora + OTP_MARGEN_CADUCIDAD:
        raise OtpLegalarioError(
            OtpLegalarioError.CODIGO_CADUCADO, "El OTP de Legalario ya caducó antes de poder usarlo."
        )
    return codigo


class NetworkInterceptor:
    def __init__(self, driver):
        self.driver = driver

    def install_network_interceptor(self):
        self.driver.execute_script(INTERCEPTOR_SCRIPT)

    def activar_redireccion_send_code(self):
        """
        Activa la redirección send-code-new → send-code (ver `redirectSendCodeNew` en el script).
        Se activa justo antes de pulsar "Enviar SMS" para que no afecte a ningún otro paso.
        """
        self.driver.execute_script("window.__redirectSendCodeNew = true;")

    def clear_captured_requests(self):
        self.driver.execute_script("window.__capturedRequests = [];")

    def clear_last_sms_otp_response(self):
        self.driver.execute_script("window.__lastSmsOtpResponse = null;")

    def clear_last_legalario_otp_response(self):
        self.driver.execute_script(
            "window.__lastLegalarioOtpResponse = null;"
            " window.__lastLegalarioOtpStatus = null; window.__lastLegalarioOtpUrl = null;"
        )

    def clear_all_otp_responses(self):
        self.clear_last_sms_otp_response()
        self.clear_last_legalario_otp_response()

    def get_captured_requests(self):
        return self.driver.execute_script(
            "return window.__capturedRequests || [];"
        )

    def get_legalario_requests(self):
        requests = self.get_captured_requests()
        return [
            req for req in requests
            if "legalario.com" in str(req.get("url", "")).lower()
        ]

    def get_legalario_requests_by_endpoint(self, endpoint: str):
        requests = self.get_legalario_requests()
        return [
            req for req in requests
            if endpoint in str(req.get("url", ""))
        ]

    def get_last_sms_otp_response(self):
        return self.driver.execute_script(
            "return window.__lastSmsOtpResponse || null;"
        )

    def get_last_sms_otp_code(self):
        response = self.get_last_sms_otp_response()

        if not response:
            return None

        body = response.get("body", {})
        code = body.get("code")

        return str(code) if code else None

    def get_last_legalario_otp_response(self):
        return self.driver.execute_script(
            "return window.__lastLegalarioOtpResponse || null;"
        )

    def get_last_legalario_otp_code(self):
        response = self.get_last_legalario_otp_response()

        if not response:
            return None

        data = response.get("data", {})
        return formatear_otp_legalario(data.get("otp_code"))

    def get_last_legalario_otp_envio(self) -> dict:
        """Último envío de OTP visto por el interceptor: {url, status, data} (valores None si no hubo)."""
        return self.driver.execute_script(
            "return {url: window.__lastLegalarioOtpUrl || null,"
            " status: window.__lastLegalarioOtpStatus === undefined ? null : window.__lastLegalarioOtpStatus,"
            " data: window.__lastLegalarioOtpResponse || null};"
        )

    def error_envio_otp(self):
        """OtpLegalarioError si el último envío de OTP ya falló (red, 429, 404…); None si no hay fallo."""
        envio = self.get_last_legalario_otp_envio()
        status = envio.get("status")
        if status is None or (200 <= status < 400):
            return None
        try:
            evaluar_respuesta_otp(status, envio.get("data"), envio.get("url") or "")
        except OtpLegalarioError as e:
            return e
        return None

    def obtener_otp_legalario(self, espera: float = 10, sondeo: float = 0.5) -> str:
        """
        Devuelve el OTP de Legalario de la respuesta del envío que hizo el SDK (con la redirección
        activa es send-code, que sí trae el código). Espera hasta `espera` s a que llegue esa respuesta
        y lanza OtpLegalarioError con la causa concreta si no hay código válido. Nunca pide un segundo
        código: Legalario limita los envíos por firmante (429).
        """
        limite = time.time() + espera
        while True:
            envio = self.get_last_legalario_otp_envio()
            if envio.get("status") is not None:
                return evaluar_respuesta_otp(envio["status"], envio.get("data"), envio.get("url") or "")
            if time.time() >= limite:
                raise OtpLegalarioError(
                    OtpLegalarioError.SIN_ENVIO,
                    "No se vio ninguna respuesta de send-code del SDK de Legalario: el SMS no se envió "
                    "o el interceptor no la capturó.",
                )
            time.sleep(sondeo)

    def set_mock_image_content(self, data_url: str):
        self.driver.execute_script(
            "window.__mockImageContent = arguments[0];",
            data_url
        )

    def save_to_file(self, requests, file_path: str):
        # Los diagnósticos se comparten: nunca llevan tokens, secretos ni contraseñas.
        texto = sanear_texto(json.dumps(requests, indent=2, ensure_ascii=False))
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(texto)
        return file_path

    def save_all_requests_to_file(self, file_path: str):
        requests = self.get_captured_requests()
        return self.save_to_file(requests, file_path)

    def force_facematch_request(
        self,
        selfie_data_url: str,
        onboarding_id: str,
        auth_token: str = None,
        base_url: str = None,
        front_data_url: str = None,
    ) -> dict:
        """
        Envía directamente el request de facematch a la API de Legalario.
        Si se proporciona auth_token y base_url, los usa directamente.
        De lo contrario, los busca en window.__capturedRequests.
        Retorna dict con {ok, status, body, error}.
        """
        script = """
        const callback       = arguments[arguments.length - 1];
        const selfieDataUrl  = arguments[0];
        const onboardingId   = arguments[1];
        const givenAuthToken = arguments[2];
        const givenBaseUrl   = arguments[3];
        const frontDataUrl   = arguments[4] || selfieDataUrl;

        const base64 = selfieDataUrl.includes(',')
            ? selfieDataUrl.split(',')[1]
            : selfieDataUrl;

        const frontBase64 = frontDataUrl.includes(',')
            ? frontDataUrl.split(',')[1]
            : frontDataUrl;

        const videoDataUrl = 'data:video/mp4;base64,' + base64;

        let authHeader = givenAuthToken || null;
        let baseUrl    = givenBaseUrl   || null;

        if (!authHeader) {
            const prevRequests = (window.__capturedRequests || []).filter(function(r) {
                return r.url && r.url.includes('legalario.com')
                    && r.headers && (r.headers['Authorization'] || r.headers['authorization']);
            });
            if (!prevRequests.length) {
                callback({ ok: false, status: 0, body: null, error: 'No Authorization header found' });
                return;
            }
            const lastReq = prevRequests[prevRequests.length - 1];
            authHeader = lastReq.headers['Authorization'] || lastReq.headers['authorization'];
            if (!baseUrl) {
                const m = lastReq.url.match(/^(https?:\\/\\/[^/]+)/);
                baseUrl = m ? m[1] : 'https://sandbox-api.legalario.com';
            }
        }

        if (!baseUrl) { baseUrl = 'https://sandbox-api.legalario.com'; }
        const endpoint = baseUrl + '/sdk/onboarding/identify/facematch';

        fetch(endpoint, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'Authorization': authHeader
            },
            body: JSON.stringify({
                onboarding_id: onboardingId,
                front: frontDataUrl,
                selfie: base64,
                happy: selfieDataUrl,
                blink: selfieDataUrl,
                video: videoDataUrl
            })
        })
        .then(function(r) {
            return r.json().then(function(body) {
                callback({ ok: r.ok, status: r.status, body: body, error: null });
            }).catch(function() {
                callback({ ok: r.ok, status: r.status, body: null, error: null });
            });
        })
        .catch(function(e) {
            callback({ ok: false, status: 0, body: null, error: String(e) });
        });
        """
        result = self.driver.execute_async_script(
            script, selfie_data_url, onboarding_id, auth_token, base_url, front_data_url
        )
        return result or {}

    def save_legalario_requests_to_file(self, file_path: str):
        requests = self.get_legalario_requests()
        return self.save_to_file(requests, file_path)