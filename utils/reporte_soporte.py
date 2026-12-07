"""
Reporte de soporte: texto compacto y sin secretos con lo necesario para diagnosticar una corrida
fallida, pensado para copiarse al portapapeles y pegarse en un chat (botón "Copiar reporte").

Lleva: contexto (versión, sistema, estrella), las operaciones fallidas con su error completo, la cola
del log de la corrida (sin el ruido de chromedriver) y el resumen de red de Legalario del último
diagnóstico. Sin Tk: se prueba sin ventanas.
"""
import json
import platform
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Optional

from utils.paths import app_data_dir

MAX_CARACTERES = 12000
LINEAS_LOG = 150
DIAGNOSTICOS = 2          # últimos N ciclos fallidos de diagnostico_cf que se resumen
MAX_ERROR = 1500          # tope por error individual

# Líneas de volcado nativo de chromedriver/Selenium: ocupan mucho y no ayudan a diagnosticar.
_RUIDO = re.compile(
    r"^\s*(#\d+\s+0x[0-9a-fA-F]+|\(No symbol\)|Stacktrace:|GetHandleVerifier|BaseThreadInitThunk|"
    r"RtlUserThreadStart|Symbols not available)"
)


_CLAVES_SECRETAS = ("password", "passwd", "pwd", "token", "access_token", "authorization", "secret", "api_key")
_RE_CLAVE_SECRETA = re.compile(
    r'(\\?"(?:' + "|".join(_CLAVES_SECRETAS) + r')\\?"\s*:\s*\\?")[^"\\]*', re.IGNORECASE
)
_RE_ASIGNACION = re.compile(r"(?i)(password|passwd|pwd|token)(\s*[=:]\s*)\S+")
_RE_BEARER = re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]+")


def limpiar_ruido(texto: str) -> str:
    """Quita las líneas de volcado nativo de chromedriver."""
    return "\n".join(l for l in texto.splitlines() if not _RUIDO.match(l))


def ocultar_secretos(texto: str, secretos: Iterable[str] = ()) -> str:
    """Oculta tokens y contraseñas (por clave JSON, `clave=valor` o Bearer) y los valores literales que se pasen."""
    texto = _RE_CLAVE_SECRETA.sub(r"\1***", texto)
    texto = _RE_ASIGNACION.sub(r"\1\2***", texto)
    texto = _RE_BEARER.sub("Bearer ***", texto)
    for secreto in secretos:
        if secreto and len(secreto) >= 4:
            texto = texto.replace(secreto, "***")
    return texto


def _cola(ruta: Optional[Path], lineas: int) -> Optional[str]:
    if not ruta or not Path(ruta).exists():
        return None
    try:
        texto = Path(ruta).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    return "\n".join(limpiar_ruido(texto).splitlines()[-lineas:])


def log_mas_reciente(carpeta: Optional[Path] = None) -> Optional[Path]:
    """Último `run_*.log` de la carpeta de logs (para el reporte desde el historial)."""
    carpeta = (carpeta or app_data_dir()) / "logs"
    logs = sorted(carpeta.glob("run_*.log"), key=lambda p: p.stat().st_mtime) if carpeta.exists() else []
    return logs[-1] if logs else None


def resumen_diagnosticos(carpeta: Optional[Path] = None, cantidad: int = DIAGNOSTICOS) -> list:
    """
    Resume los últimos diagnósticos de fallas CF (`diagnostico_cf/ciclo*_falla_*`): hora, URL donde
    falló y los envíos `send-code` de Legalario (estado y hora del firmante) con el OTP capturado.
    Cada elemento es un texto de varias líneas.
    """
    carpeta = (carpeta or app_data_dir()) / "diagnostico_cf"
    if not carpeta.exists():
        return []
    urls = sorted(carpeta.glob("ciclo*_falla_url.txt"), key=lambda p: p.stat().st_mtime)[-cantidad:]
    bloques = []
    for url_file in reversed(urls):
        base = url_file.name[: -len("_url.txt")]
        hora = datetime.fromtimestamp(url_file.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
        lineas = [f"- {base} ({hora})"]
        try:
            lineas.append(f"  URL al fallar: {url_file.read_text(encoding='utf-8').strip()}")
        except OSError:
            pass
        try:
            peticiones = json.loads((carpeta / f"{base}_requests.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            peticiones = []
        for p in peticiones if isinstance(peticiones, list) else []:
            url = str(p.get("url", ""))
            if "/sdk/invites/send-code" not in url:
                continue
            try:
                firmante = json.loads(p.get("body") or "{}").get("signer_id", "")
            except ValueError:
                firmante = ""
            hora_firmante = ""
            if re.fullmatch(r"[0-9a-f]{24}", firmante or ""):  # ObjectId: los 4 primeros bytes son la hora
                hora_firmante = datetime.fromtimestamp(int(firmante[:8], 16), timezone.utc).strftime("%H:%M:%S UTC")
            lineas.append(
                f"  send-code: estado {p.get('status')} firmante {firmante[-6:] or '?'} {hora_firmante}".rstrip()
            )
        try:
            otp = (carpeta / f"{base}_otp_legalario.json").read_text(encoding="utf-8")
            lineas.append(f"  OTP Legalario capturado: {' '.join(otp.split())[:300]}")
        except OSError:
            pass
        bloques.append("\n".join(lineas))
    return bloques


def construir_reporte(
    contexto: dict,
    fallos: list,
    log_path: Optional[Path] = None,
    diag_dir: Optional[Path] = None,
    secretos: Iterable[str] = (),
    max_caracteres: int = MAX_CARACTERES,
    ahora: Optional[datetime] = None,
) -> str:
    """
    `contexto`: pares etiqueta → valor (versión, estrella…). `fallos`: dicts con las llaves opcionales
    tipo, venta, agencia, metodo, seguro, intentos, error. Devuelve el texto listo para pegar.
    """
    ahora = ahora or datetime.now()
    partes = [
        f"=== Reporte de InsumosGen · {ahora:%Y-%m-%d %H:%M} ===",
        f"Sistema: {platform.platform()} · Python {sys.version.split()[0]}",
    ]
    partes += [f"{k}: {v}" for k, v in contexto.items() if v not in (None, "")]

    partes.append(f"\n--- Operaciones fallidas ({len(fallos)}) ---")
    if not fallos:
        partes.append("Ninguna.")
    for f in fallos:
        titulo = " · ".join(str(x) for x in (
            f.get("tipo"), f.get("venta"), f.get("agencia"), f.get("metodo"), f.get("seguro"),
            f"intentos {f['intentos']}" if f.get("intentos") is not None else None,
        ) if x)
        error = limpiar_ruido(str(f.get("error") or "(sin detalle)")).strip()
        if len(error) > MAX_ERROR:
            error = error[:MAX_ERROR] + " …(recortado)"
        partes.append(f"* {titulo}\n  {error}")

    diagnosticos = resumen_diagnosticos(diag_dir)
    if diagnosticos:
        partes.append("\n--- Últimos diagnósticos (diagnostico_cf) ---")
        partes += diagnosticos

    cola = _cola(log_path, LINEAS_LOG)
    partes.append(f"\n--- Cola del log ({Path(log_path).name if log_path else 'sin log'}) ---")
    partes.append(cola if cola else "(sin log: con consola la salida se ve en la consola)")

    texto = ocultar_secretos("\n".join(partes), secretos)
    if len(texto) > max_caracteres:
        # Se conserva el final: lo más reciente del log es lo que más sirve.
        texto = (
            f"[reporte recortado a los últimos {max_caracteres} caracteres]\n"
            + texto[-max_caracteres:]
        )
    return texto


def fallos_de_slots(slots: dict) -> list:
    """Operaciones no exitosas de los slots de run.py, en el formato de `construir_reporte`."""
    fallos = []
    for tipo in ("OF", "CF", "CN", "AGENCIA"):
        total = len(slots.get(tipo, []))
        for i, slot in enumerate(slots.get(tipo, []), start=1):
            if slot.get("estado") == "exitosa":
                continue
            cfg = slot.get("config", {})
            seguro = cfg.get("con_seguro")
            fallos.append({
                "tipo": tipo,
                "venta": f"{i} de {total}",
                "agencia": cfg.get("agencia_label") or cfg.get("sucursal", ""),
                "metodo": cfg.get("metodo_entrega", ""),
                "seguro": "" if seguro is None else ("Con seguro" if seguro else "Sin seguro"),
                "intentos": slot.get("intentos"),
                "error": slot.get("error_completo") or slot.get("detalle"),
            })
    return fallos


def fallos_de_historial(registros: list, maximo: int = 5) -> list:
    """Últimos intentos fallidos del historial (más recientes primero), en el formato de `construir_reporte`."""
    fallidos = [r for r in registros if r.get("estado") != "exitosa"]
    return [
        {
            "tipo": r.get("tipo"), "venta": f"{r.get('fecha', '')} ronda {r.get('ronda', '')}",
            "agencia": r.get("agencia"), "metodo": r.get("metodo"), "seguro": r.get("seguro"),
            "error": r.get("detalle"),
        }
        for r in reversed(fallidos[-maximo:])
    ]


def contexto_de_soporte(run_config: dict, ronda: Optional[int] = None) -> dict:
    """Contexto de la corrida para el encabezado del reporte: versión, estrella, agencias, tipo y ronda."""
    from version import __version__

    batches = run_config.get("ventas_batches") or []
    agencias = sorted({b.get("agencia_label", "") for b in batches if b.get("agencia_label")})
    return {
        "Versión de InsumosGen": __version__,
        "Estrella": run_config.get("focus_id"),
        "Agencia(s)": ", ".join(agencias) or run_config.get("agencia_label"),
        "Colaborador": run_config.get("numero_colaborador"),
        "Ronda": ronda,
    }


def secretos_de_soporte(run_config: dict) -> list:
    """Valores que nunca deben salir en un reporte: contraseña del portal y las de las bases de datos."""
    secretos = [run_config.get("password") or ""]
    try:
        from config.credentials import CredentialStore
        from config.databases import HOSTS

        almacen = CredentialStore()
        for host in HOSTS:
            try:
                secretos.append(almacen.get_connection(host).password)
            except Exception:
                continue
    except Exception:
        pass
    return [x for x in secretos if x]
