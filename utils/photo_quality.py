"""
Validación de calidad de la selfie (foto de frente) antes de usarla para el facematch de Legalario.

La selfie alimenta `utils/generate_fake_camera_video.py`, que detecta la cara con el mismo detector
de aquí (`detectar_caras`) y la encuadra en un video 320x240 (cara al 50 % → 68 % del alto del frame).
Si la foto no cumple, el SDK no valida el rostro y la venta falla ya iniciada; por eso se revisa al subirla.

Sin Tk: lo usan la UI (`ui/selector_ui.py`) y el generador, y se prueba sin ventanas.

Los umbrales son una primera estimación: ajústalos con fotos reales que pasaron y que fallaron
(`python -m utils.photo_quality foto1.jpg foto2.jpg ...` imprime las métricas de cada una).
"""
from __future__ import annotations

import functools
import math
import sys
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

# ── Umbrales (ajustables) ─────────────────────────────────────────────────────
LADO_MAX_PX = 1600            # la foto se reduce a esto antes de detectar (y al subirla)
MIN_LADO_PX = 600             # lado corto mínimo de la foto original
MIN_ALTO_CARA_PX = 200        # el video llega a ~163 px de cara en 240p; menos se ve pixelado
CARA_MIN_TAM = (150, 150)     # minSize del detector (igual que el generador del video)
RATIO_CARA = (0.18, 0.50)     # alto de la cara / alto de la foto (50 % = encuadre inicial del video)
CENTRO_X = (0.35, 0.65)       # posición del centro de la cara / ancho de la foto
CENTRO_Y = (0.25, 0.60)       # ... / alto de la foto
MARGEN_MIN = 0.15             # espacio libre a cada lado de la cara, en fracción de su tamaño
BRILLO = (70, 200)            # brillo medio (0-255) de la cara
SOBREEXPUESTO_MAX = 0.08      # fracción de píxeles de la cara quemados (>= 250)
SUBEXPUESTO_MAX = 0.15        # fracción de píxeles de la cara casi negros (<= 20)
ASIMETRIA_MAX = 0.25          # diferencia de brillo entre mitad izquierda y derecha de la cara
NITIDEZ_MIN = 40.0            # varianza del Laplaciano de la cara normalizada a 256x256
INCLINACION_MAX = 12.0        # grados entre la línea de los ojos y la horizontal (aviso)
CARA_SECUNDARIA = 0.35        # otra cara con >= 35 % del área de la principal cuenta como segunda persona


@dataclass
class Criterio:
    clave: str
    nombre: str
    ok: bool
    valor: str = ""
    consejo: str = ""
    bloqueante: bool = True   # False: solo advierte, no cuenta para `ok`
    duro: bool = False        # True: sin remedio (no hay cara, foto ilegible...); no se puede aceptar


@dataclass
class ResultadoFoto:
    criterios: list = field(default_factory=list)
    cara: tuple | None = None     # (x, y, w, h) del detector, sobre `tamano_deteccion`
    tamano_deteccion: tuple = (0, 0)  # (ancho, alto) de la imagen sobre la que se detectó
    error: str = ""

    @property
    def ok(self) -> bool:
        return not self.error and all(c.ok for c in self.criterios if c.bloqueante)

    @property
    def utilizable(self) -> bool:
        """False si falla un criterio duro (sin cara, resolución...): ni aceptándola serviría."""
        return not self.error and not any(c.duro and not c.ok for c in self.criterios)

    @property
    def fallos(self) -> list:
        return [c for c in self.criterios if not c.ok and c.bloqueante]

    @property
    def avisos(self) -> list:
        return [c for c in self.criterios if not c.ok and not c.bloqueante]

    @property
    def resumen(self) -> str:
        """Primer problema con su consejo, para mostrarlo en una línea."""
        if self.error:
            return self.error
        if self.fallos:
            return f"{self.fallos[0].nombre}: {self.fallos[0].consejo}"
        return ""


# ── Carga y detección (compartidas con generate_fake_camera_video.py) ────────

def cargar_imagen_rgb(ruta, lado_max: int = LADO_MAX_PX) -> np.ndarray:
    """Abre la imagen respetando la orientación EXIF (fotos de celular) y la reduce a `lado_max`."""
    ruta = Path(ruta)
    if not ruta.exists():
        raise FileNotFoundError(f"No existe la imagen base: {ruta}")
    with Image.open(ruta) as img:
        img = ImageOps.exif_transpose(img).convert("RGB")
        if max(img.size) > lado_max:
            img.thumbnail((lado_max, lado_max), Image.LANCZOS)
        return np.array(img)


def normalizar_y_guardar(origen, destino, lado_max: int = LADO_MAX_PX, calidad: int = 95):
    """Convierte la foto subida a JPEG con la orientación correcta, sin pasarse de `lado_max`."""
    destino = Path(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(origen) as img:
        img = ImageOps.exif_transpose(img).convert("RGB")
        if lado_max and max(img.size) > lado_max:
            img.thumbnail((lado_max, lado_max), Image.LANCZOS)
        img.save(destino, "JPEG", quality=calidad)


def _cascada(nombre: str) -> cv2.CascadeClassifier:
    return cv2.CascadeClassifier(cv2.data.haarcascades + nombre)


def detectar_caras(gris: np.ndarray, min_size: tuple = CARA_MIN_TAM) -> list:
    """Cajas (x, y, w, h) de las caras frontales. Mismos parámetros que usa el generador del video."""
    caras = _cascada("haarcascade_frontalface_default.xml").detectMultiScale(
        gris, 1.1, 5, minSize=min_size
    )
    return [tuple(int(v) for v in c) for c in caras]


def cara_principal(caras: list):
    return max(caras, key=lambda c: c[2] * c[3]) if caras else None


# ── Evaluación ────────────────────────────────────────────────────────────────

def _sin_cara(rgb: np.ndarray) -> Criterio:
    """Explica por qué no hay cara: girada, muy lejos o simplemente no se ve."""
    gris = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    for giro, texto in ((cv2.ROTATE_90_CLOCKWISE, "La foto está girada. Tómala con el celular en vertical "
                                                  "o gírala antes de subirla."),
                        (cv2.ROTATE_180, "La foto está de cabeza."),
                        (cv2.ROTATE_90_COUNTERCLOCKWISE, "La foto está girada. Tómala con el celular en "
                                                         "vertical o gírala antes de subirla.")):
        if detectar_caras(cv2.rotate(gris, giro)):
            return Criterio("cara", "Una sola cara visible", False, "0 caras", texto, duro=True)
    if detectar_caras(gris, min_size=(60, 60)):
        return Criterio("cara", "Una sola cara visible", False, "cara muy pequeña",
                        "La cara se ve muy pequeña: acércate a la cámara o recorta la foto.", duro=True)
    return Criterio("cara", "Una sola cara visible", False, "0 caras",
                    "No se detecta una cara de frente. Mira a la cámara, sin lentes oscuros, gorra "
                    "ni cubrebocas, y con buena luz.", duro=True)


def evaluar_selfie(ruta) -> ResultadoFoto:
    """Revisa la selfie y devuelve todos los criterios (los que fallan traen un consejo)."""
    try:
        with Image.open(ruta) as original:
            ancho_orig, alto_orig = ImageOps.exif_transpose(original).size
        rgb = cargar_imagen_rgb(ruta)
    except Exception as exc:  # archivo ausente, corrupto o no es imagen
        return ResultadoFoto(error=f"No se pudo leer la imagen: {exc}")

    alto_img, ancho_img = rgb.shape[:2]
    res = ResultadoFoto(tamano_deteccion=(ancho_img, alto_img))
    crit = res.criterios

    crit.append(Criterio(
        "resolucion", "Resolución suficiente", min(ancho_orig, alto_orig) >= MIN_LADO_PX,
        f"{ancho_orig}x{alto_orig}px",
        f"La foto es muy pequeña: usa una de al menos {MIN_LADO_PX}px de lado corto (foto original, "
        "no una captura de pantalla ni reenviada por chat).", duro=True
    ))

    gris = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    caras = detectar_caras(gris)
    principal = cara_principal(caras)
    if principal is None:
        crit.append(_sin_cara(rgb))
        return res
    res.cara = principal

    extra = [c for c in caras if c is not principal
             and c[2] * c[3] >= CARA_SECUNDARIA * principal[2] * principal[3]]
    crit.append(Criterio(
        "cara", "Una sola cara visible", not extra, f"{1 + len(extra)} cara(s)",
        "Se detecta más de una cara. En la foto debe salir solo el cliente."
    ))

    x, y, w, h = principal
    cx, cy = x + w / 2.0, y + h / 2.0
    alto_cara = h * 1.15  # igual que el generador: de frente a barbilla
    ratio = alto_cara / alto_img
    crit.append(Criterio(
        "tamano", "Distancia a la cámara", RATIO_CARA[0] <= ratio <= RATIO_CARA[1],
        f"cara = {ratio:.0%} de la foto",
        "Estás muy lejos: acércate para que la cara ocupe cerca de un tercio de la foto."
        if ratio < RATIO_CARA[0] else
        "Estás muy cerca: aléjate un poco para que se vean cabeza y hombros."
    ))
    crit.append(Criterio(
        "alto_px", "Cara con suficiente detalle", alto_cara >= MIN_ALTO_CARA_PX,
        f"{alto_cara:.0f}px de alto",
        "La cara tiene pocos píxeles: sube una foto de mayor resolución o más cercana."
    ))

    fx, fy = cx / ancho_img, cy / alto_img
    centrada = CENTRO_X[0] <= fx <= CENTRO_X[1] and CENTRO_Y[0] <= fy <= CENTRO_Y[1]
    if fx < CENTRO_X[0]:
        pista = "Mueve la cara hacia la derecha: está muy pegada al borde izquierdo."
    elif fx > CENTRO_X[1]:
        pista = "Mueve la cara hacia la izquierda: está muy pegada al borde derecho."
    elif fy < CENTRO_Y[0]:
        pista = "Baja la cámara: la cara está muy arriba."
    else:
        pista = "Sube la cámara: la cara está muy abajo."
    crit.append(Criterio("centrado", "Cara centrada", centrada,
                         f"centro en ({fx:.0%}, {fy:.0%})", pista))

    margen_x = min(x, ancho_img - (x + w)) / w
    margen_y = min(y, alto_img - (y + h)) / h
    crit.append(Criterio(
        "margenes", "Cara completa, sin recortes", min(margen_x, margen_y) >= MARGEN_MIN,
        f"margen mínimo {min(margen_x, margen_y):.0%}",
        "La cara queda muy cerca del borde o recortada: deja espacio alrededor de la cabeza."
    ))

    # Zona de la cara: base de las métricas de luz y nitidez.
    cara_gris = gris[max(y, 0):y + h, max(x, 0):x + w]
    brillo = float(cara_gris.mean())
    quemado = float((cara_gris >= 250).mean())
    oscuro = float((cara_gris <= 20).mean())
    crit.append(Criterio(
        "brillo", "Iluminación adecuada",
        BRILLO[0] <= brillo <= BRILLO[1] and quemado <= SOBREEXPUESTO_MAX and oscuro <= SUBEXPUESTO_MAX,
        f"brillo {brillo:.0f}/255",
        "Muy oscura: ponte frente a una ventana o una lámpara, con la luz de frente."
        if brillo < BRILLO[0] or oscuro > SUBEXPUESTO_MAX else
        "Demasiada luz o reflejos en la cara: evita el flash y la luz directa del sol."
    ))

    mitad = cara_gris.shape[1] // 2
    izq, der = float(cara_gris[:, :mitad].mean()), float(cara_gris[:, mitad:].mean())
    asimetria = abs(izq - der) / max(izq, der, 1.0)
    crit.append(Criterio(
        "sombras", "Luz pareja (sin sombras laterales)", asimetria <= ASIMETRIA_MAX,
        f"diferencia {asimetria:.0%}",
        "Un lado de la cara está en sombra: busca luz de frente, no de un costado ni de atrás."
    ))

    normal = cv2.resize(cara_gris, (256, 256), interpolation=cv2.INTER_AREA)
    nitidez = float(cv2.Laplacian(normal, cv2.CV_64F).var())
    crit.append(Criterio(
        "nitidez", "Foto nítida (sin desenfoque)", nitidez >= NITIDEZ_MIN, f"nitidez {nitidez:.0f}",
        "La foto sale borrosa: sostén firme el celular, espera a que enfoque y limpia el lente."
    ))

    # Ojos: aviso, no bloquea (el detector de ojos falla con facilidad).
    zona_ojos = cara_gris[: int(h * 0.62), :]
    ojos = _cascada("haarcascade_eye.xml").detectMultiScale(
        zona_ojos, 1.1, 5, minSize=(max(w // 10, 12), max(w // 10, 12))
    )
    crit.append(Criterio(
        "ojos", "Ambos ojos visibles", len(ojos) >= 2, f"{len(ojos)} ojos",
        "No se ven bien ambos ojos: sin lentes oscuros, ojos abiertos y mirando a la cámara.",
        bloqueante=False
    ))
    if len(ojos) >= 2:
        a, b = sorted(ojos, key=lambda o: o[0])[:2]
        dx, dy = (b[0] + b[2] / 2) - (a[0] + a[2] / 2), (b[1] + b[3] / 2) - (a[1] + a[3] / 2)
        angulo = abs(math.degrees(math.atan2(dy, dx))) if dx else 90.0
        crit.append(Criterio(
            "inclinacion", "Cabeza derecha", angulo <= INCLINACION_MAX, f"{angulo:.0f}° de inclinación",
            "Tienes la cabeza inclinada: ponla derecha, mirando de frente.", bloqueante=False
        ))
    return res


# ── Aceptación manual ("Usar de todos modos") ─────────────────────────────────
# Los umbrales son estimaciones: si la foto falla algún criterio no duro, el usuario puede aceptarla bajo
# su responsabilidad. Queda una marca junto al archivo ligada a su tamaño y fecha: si la foto cambia, caduca.

def _firma(ruta: Path) -> str:
    info = ruta.stat()
    return f"{info.st_mtime_ns}:{info.st_size}"


def _marca(ruta: Path) -> Path:
    return ruta.with_name(ruta.name + ".aceptada")


def marcar_aceptada(ruta) -> None:
    ruta = Path(ruta)
    _marca(ruta).write_text(_firma(ruta), encoding="utf-8")


def quitar_aceptacion(ruta) -> None:
    _marca(Path(ruta)).unlink(missing_ok=True)


def esta_aceptada(ruta) -> bool:
    ruta = Path(ruta)
    try:
        return _marca(ruta).read_text(encoding="utf-8") == _firma(ruta)
    except OSError:
        return False


# ── Caché por archivo (la UI revalida seguido) ────────────────────────────────

@functools.lru_cache(maxsize=8)
def _evaluar_cacheado(ruta: str, mtime_ns: int, tamano: int) -> ResultadoFoto:
    return evaluar_selfie(ruta)


def evaluar_selfie_cacheada(ruta) -> ResultadoFoto:
    """Igual que `evaluar_selfie`, pero no repite el análisis mientras el archivo no cambie."""
    ruta = Path(ruta)
    try:
        info = ruta.stat()
    except OSError as exc:
        return ResultadoFoto(error=f"No se pudo leer la imagen: {exc}")
    return _evaluar_cacheado(str(ruta), info.st_mtime_ns, info.st_size)


# ── Vista previa con la cara marcada ──────────────────────────────────────────

def vista_previa_png(ruta, resultado: ResultadoFoto | None = None, alto: int = 320) -> bytes:
    """PNG de la foto reducida a `alto` px, con un recuadro en la cara (verde si pasa, rojo si no)."""
    rgb = cargar_imagen_rgb(ruta)
    if resultado is not None and resultado.cara is not None:
        x, y, w, h = resultado.cara
        color = (46, 125, 50) if resultado.ok else (198, 40, 40)
        grosor = max(3, rgb.shape[0] // 150)
        cv2.rectangle(rgb, (x, y), (x + w, y + h), color, grosor)
    escala = alto / rgb.shape[0]
    chica = cv2.resize(rgb, (max(1, int(rgb.shape[1] * escala)), alto), interpolation=cv2.INTER_AREA)
    ok, png = cv2.imencode(".png", cv2.cvtColor(chica, cv2.COLOR_RGB2BGR))
    return png.tobytes() if ok else b""


def main(rutas: list):
    """Calibración: imprime las métricas de cada foto para ajustar los umbrales."""
    sys.stdout.reconfigure(encoding="utf-8")  # la consola de Windows (cp1252) no imprime ✔/⚠
    for ruta in rutas:
        res = evaluar_selfie(ruta)
        print(f"\n{ruta}: {'OK' if res.ok else 'RECHAZADA'}")
        if res.error:
            print(f"  {res.error}")
        for c in res.criterios:
            marca = "✔" if c.ok else ("✘" if c.bloqueante else "⚠")
            print(f"  {marca} {c.nombre:<38} {c.valor}")
            if not c.ok:
                print(f"      → {c.consejo}")


if __name__ == "__main__":
    main(sys.argv[1:])
