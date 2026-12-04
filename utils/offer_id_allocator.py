import sqlite3
from datetime import date, timedelta
from pathlib import Path
from typing import Callable, Optional
from utils.paths import app_data_dir


DB_PATH = app_data_dir() / "generated_offer_ids.sqlite3"


class OfferIdAllocator:
    """
    Genera identificadores únicos para las ofertas del flujo Cliente Frecuente
    (idOferta, Customer_Id, Agreement_Num), evitando colisiones entre ejecuciones,
    incluso en paralelo. Reutiliza el patrón de utils/birthdate_allocator.py.

    Reglas de negocio (ver config/Context/offers.sql):
      - idOferta      = AAMM(4) + colaborador(1) + consecutivo(3)  -> 8 dígitos
      - Customer_Id   = branch(4) + AAMM(4) + colaborador(1) + consecutivo(4) -> 13 dígitos
      - Agreement_Num = AAMM(4) + colaborador(1) + consecutivo(4) -> 9 dígitos
      - semana        = AAAASS, semana ISO que cambia cada miércoles (no lunes)

    `colaborador` es el número de colaborador de quien corre la app (1 dígito, 0-9,
    asignado en orden a cada persona; se captura en Ajustes). Es lo que evita que dos
    personas generen el mismo idOferta en la tabla compartida botDB.dbo.Ofertas.
    `colaborador` y `consecutivo` son el mismo par de valores para las tres claves;
    solo cambia el ancho de relleno del consecutivo (3 dígitos en idOferta,
    4 dígitos en Customer_Id/Agreement_Num), por lo que el consecutivo se
    limita a 1-999 por colaborador/mes.
    """

    @staticmethod
    def _init_db():
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)

        with sqlite3.connect(DB_PATH, timeout=30) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS used_offer_ids (
                    id_oferta INTEGER PRIMARY KEY,
                    customer_id INTEGER,
                    agreement_num INTEGER,
                    aamm TEXT,
                    persona INTEGER,
                    consecutivo INTEGER,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            conn.commit()

    @staticmethod
    def calcular_semana(hoy: date = None) -> int:
        """
        Retorna la semana en formato AAAASS (año ISO + semana ISO de 2 dígitos),
        donde el número de semana avanza cada miércoles en lugar del lunes
        estándar de ISO 8601.
        """
        hoy = hoy or date.today()
        # Desplazar 2 días hacia atrás convierte el miércoles en el equivalente
        # de "lunes" para efectos del cálculo ISO, de modo que la semana no
        # avanza hasta el miércoles real.
        referencia = hoy - timedelta(days=2)
        anio_iso, semana_iso, _ = referencia.isocalendar()
        return int(f"{anio_iso}{semana_iso:02d}")

    @staticmethod
    def get_unique_ids(
        branch: int,
        colaborador,
        hoy: date = None,
        consulta_max: Optional[Callable[[int, int], int]] = None,
    ) -> dict:
        """
        Retorna un dict con idOferta, Customer_Id, Agreement_Num y semana,
        garantizados como únicos (persistidos en SQLite).

        `colaborador`: número de colaborador, un solo dígito 0-9 (quinto dígito de idOferta).
        `consulta_max`: función opcional `(desde, hasta) -> idOferta máximo` (p. ej.
        `OfferRepository.max_id_oferta_en_rango`) que devuelve el mayor idOferta de botDB
        dentro del rango del colaborador en el mes (0 si no hay). El consecutivo arranca
        por encima de él, así se saltan los idOferta que ya existen en botDB aunque no
        estén en el SQLite local (otra máquina, o filas previas a este registro). Se
        consulta UNA vez y ANTES de tomar el candado de SQLite, para que una VPN lenta
        no bloquee a las demás corridas en paralelo.
        """
        colaborador = str(colaborador).strip()
        if not (len(colaborador) == 1 and colaborador.isdigit()):
            raise ValueError(
                f"Número de colaborador inválido: {colaborador!r}. Debe ser un solo dígito (0-9); "
                "configúralo en Ajustes."
            )
        persona = int(colaborador)
        OfferIdAllocator._init_db()
        hoy = hoy or date.today()
        aamm = hoy.strftime("%y%m")

        primer_consecutivo = 1
        if consulta_max is not None:
            max_remoto = int(consulta_max(int(f"{aamm}{persona}000"), int(f"{aamm}{persona}999")) or 0)
            primer_consecutivo = max_remoto % 1000 + 1 if max_remoto else 1

        with sqlite3.connect(DB_PATH, timeout=30, isolation_level="EXCLUSIVE") as conn:
            conn.execute("BEGIN EXCLUSIVE")

            for consecutivo in range(primer_consecutivo, 1000):
                id_oferta = int(f"{aamm}{persona}{consecutivo:03d}")

                try:
                    customer_id = int(f"{branch:04d}{aamm}{persona}{consecutivo:04d}")
                    agreement_num = int(f"{aamm}{persona}{consecutivo:04d}")

                    conn.execute(
                        """INSERT INTO used_offer_ids
                           (id_oferta, customer_id, agreement_num, aamm, persona, consecutivo)
                           VALUES (?, ?, ?, ?, ?, ?)""",
                        (id_oferta, customer_id, agreement_num, aamm, persona, consecutivo)
                    )
                except sqlite3.IntegrityError:
                    continue

                conn.commit()
                return {
                    "idOferta": id_oferta,
                    "Customer_Id": customer_id,
                    "Agreement_Num": agreement_num,
                    "semana": OfferIdAllocator.calcular_semana(hoy),
                }

            raise RuntimeError(
                f"El colaborador {persona} agotó sus 999 consecutivos de {aamm}; "
                "no hay identificadores disponibles para asignar este mes"
            )


if __name__ == "__main__":
    ids = OfferIdAllocator.get_unique_ids(branch=2025, colaborador=0)
    print(ids)
