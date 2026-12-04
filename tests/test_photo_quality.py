import numpy as np
from PIL import Image

from utils import photo_quality
from utils.photo_quality import Criterio, ResultadoFoto


def _guardar(ruta, ancho, alto, color=(128, 128, 128)):
    Image.fromarray(np.full((alto, ancho, 3), color, dtype=np.uint8)).save(ruta, "JPEG")
    return ruta


def test_resultado_ok_ignora_avisos_no_bloqueantes():
    res = ResultadoFoto(criterios=[
        Criterio("a", "A", True),
        Criterio("ojos", "Ojos", False, consejo="mira a la cámara", bloqueante=False),
    ])

    assert res.ok
    assert [c.clave for c in res.avisos] == ["ojos"]


def test_resultado_con_fallo_bloqueante_no_es_ok_y_resume_el_consejo():
    res = ResultadoFoto(criterios=[Criterio("brillo", "Iluminación", False, consejo="Muy oscura.")])

    assert not res.ok
    assert res.resumen == "Iluminación: Muy oscura."


def test_archivo_que_no_es_imagen_devuelve_error(tmp_path):
    ruta = tmp_path / "selfie.jpeg"
    ruta.write_bytes(b"no soy una imagen")

    res = photo_quality.evaluar_selfie(ruta)

    assert not res.ok
    assert "No se pudo leer la imagen" in res.error


def test_foto_sin_cara_y_pequena_se_rechaza_con_consejos(tmp_path):
    ruta = _guardar(tmp_path / "selfie.jpeg", 300, 400)

    res = photo_quality.evaluar_selfie(ruta)
    fallos = {c.clave for c in res.fallos}

    assert not res.ok
    assert {"resolucion", "cara"} <= fallos


def test_normalizar_respeta_orientacion_exif_y_limita_el_tamano(tmp_path):
    origen = tmp_path / "celular.jpg"
    imagen = Image.fromarray(np.zeros((1000, 3000, 3), dtype=np.uint8))
    exif = Image.Exif()
    exif[0x0112] = 6  # girar 90° al mostrar: los píxeles son apaisados, la foto es vertical
    imagen.save(origen, "JPEG", exif=exif)
    destino = tmp_path / "salida" / "selfie.jpeg"

    photo_quality.normalizar_y_guardar(origen, destino, lado_max=1600)

    with Image.open(destino) as guardada:
        ancho, alto = guardada.size
    assert alto > ancho
    assert max(ancho, alto) == 1600


def test_evaluacion_cacheada_se_invalida_al_cambiar_el_archivo(tmp_path):
    ruta = _guardar(tmp_path / "selfie.jpeg", 300, 400)
    primera = photo_quality.evaluar_selfie_cacheada(ruta)
    assert photo_quality.evaluar_selfie_cacheada(ruta) is primera

    _guardar(ruta, 640, 800, color=(10, 10, 10))

    assert photo_quality.evaluar_selfie_cacheada(ruta) is not primera


def test_utilizable_distingue_fallos_duros_de_los_aceptables():
    suave = ResultadoFoto(criterios=[Criterio("brillo", "Luz", False, consejo="Muy oscura.")])
    duro = ResultadoFoto(criterios=[Criterio("cara", "Cara", False, consejo="Sin cara.", duro=True)])

    assert not suave.ok and suave.utilizable
    assert not duro.ok and not duro.utilizable


def test_sin_cara_es_un_fallo_duro(tmp_path):
    ruta = _guardar(tmp_path / "selfie.jpeg", 800, 1000)

    res = photo_quality.evaluar_selfie(ruta)

    assert not res.utilizable


def test_aceptacion_manual_caduca_si_la_foto_cambia(tmp_path):
    ruta = _guardar(tmp_path / "selfie.jpeg", 300, 400)
    assert not photo_quality.esta_aceptada(ruta)

    photo_quality.marcar_aceptada(ruta)
    assert photo_quality.esta_aceptada(ruta)

    _guardar(ruta, 640, 800, color=(10, 10, 10))
    assert not photo_quality.esta_aceptada(ruta)

    photo_quality.marcar_aceptada(ruta)
    photo_quality.quitar_aceptacion(ruta)
    assert not photo_quality.esta_aceptada(ruta)
