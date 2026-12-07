"""
Espacia los envíos del OTP de Legalario (send-code).

Legalario limita los envíos de código: tras un envío rechaza el siguiente durante ~5 min (429, que el
navegador ve como "Failed to fetch"/status 0 por no traer CORS). El límite no es por firmante: en la
corrida del 07/12 un ciclo con firmante nuevo fue rechazado 278 s después del envío del anterior. Por eso
cada venta reserva su hora de envío aquí: nunca antes de COOLDOWN_SEGUNDOS tras la reserva previa, ya sea
del mismo proceso o de otro (corridas en paralelo, reintentos). El estado vive en un archivo de la
carpeta de datos, protegido con un candado de archivo para que dos procesos no reserven la misma hora.
"""
import json
import os
import time
from pathlib import Path
from typing import Callable, Optional

from utils.paths import app_data_dir

# ~298 s observados + margen.
COOLDOWN_SEGUNDOS = 305
ARCHIVO = "legalario_ultimo_envio.json"
_CANDADO_VIEJO_SEGUNDOS = 30


def calcular_espera(ahora: float, ultimo_envio: Optional[float], cooldown: float = COOLDOWN_SEGUNDOS) -> float:
    """Segundos que faltan para poder enviar; 0 si ya pasó el cooldown o no hubo envío previo."""
    if not ultimo_envio:
        return 0.0
    return max(0.0, ultimo_envio + cooldown - ahora)


class _Candado:
    """Candado entre procesos con un archivo creado en exclusiva; uno abandonado (>30 s) se ignora."""

    def __init__(self, ruta: Path, timeout: float = 20.0):
        self.ruta = ruta
        self.timeout = timeout

    def __enter__(self):
        limite = time.time() + self.timeout
        while True:
            try:
                os.close(os.open(self.ruta, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                return self
            except FileExistsError:
                try:
                    if time.time() - self.ruta.stat().st_mtime > _CANDADO_VIEJO_SEGUNDOS:
                        self.ruta.unlink()
                        continue
                except OSError:
                    pass
                if time.time() >= limite:
                    raise TimeoutError(f"No se pudo obtener el candado {self.ruta}")
                time.sleep(0.1)

    def __exit__(self, *exc):
        try:
            self.ruta.unlink()
        except OSError:
            pass
        return False


def reservar_envio(
    carpeta: Optional[Path] = None,
    ahora: Callable[[], float] = time.time,
    cooldown: float = COOLDOWN_SEGUNDOS,
) -> float:
    """
    Reserva la próxima hora de envío y devuelve cuántos segundos hay que esperar hasta ella (0 = ya).
    La reserva queda guardada de inmediato, así otro proceso que llegue después cuenta desde esa hora.
    """
    carpeta = carpeta or app_data_dir()
    archivo = carpeta / ARCHIVO
    with _Candado(carpeta / (ARCHIVO + ".lock")):
        try:
            previo = float(json.loads(archivo.read_text(encoding="utf-8")).get("envio", 0))
        except (OSError, ValueError, AttributeError):
            previo = 0.0
        t = ahora()
        espera = calcular_espera(t, previo, cooldown)
        archivo.write_text(json.dumps({"envio": t + espera}), encoding="utf-8")
    return espera


def esperar_turno_de_envio(
    aviso: Callable[[str], None] = print,
    dormir: Callable[[float], None] = time.sleep,
    **kwargs,
) -> float:
    """Reserva y espera el turno de envío del OTP; devuelve los segundos esperados."""
    espera = reservar_envio(**kwargs)
    if espera > 0:
        aviso(
            f"Legalario limita los envíos de OTP: se espera {int(espera)} s desde el envío anterior "
            "para no recibir un 429."
        )
        dormir(espera)
    return espera
