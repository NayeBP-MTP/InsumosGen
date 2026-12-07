import time
from typing import Optional

import pyodbc

from config.credentials import ConnectionSettings, CredentialStore
from config.databases import HOSTS, host_de


def credenciales_de_host(host: str, store: Optional[CredentialStore] = None) -> ConnectionSettings:
    """Conexión guardada del host en el almacén de credenciales (`CredentialsMissing` si falta)."""
    if host not in HOSTS:
        raise ValueError(f"Host '{host}' desconocido. Hosts: {', '.join(HOSTS)}.")
    return (store or CredentialStore()).get_connection(host)


class SqlServerRepository:
    """
    Base de los repositorios de SQL Server. Se construye con el nombre de la BASE; el host (y con
    él las credenciales del almacén de credenciales) se resuelve con config/databases.py, así una base nunca se abre
    con las credenciales de otro host.

    Con `dry_run=True` las escrituras (`_escribir`) no se ejecutan: se guardan en `dry_run_log`
    como (sql, params). Las lecturas siguen yendo a la BD.
    """

    def __init__(self, base: str, dry_run: bool = False, store: Optional[CredentialStore] = None):
        self.base = base
        self.host = host_de(base)
        self.dry_run = dry_run
        self._store = store
        self.dry_run_log: list = []

    @property
    def credenciales(self) -> ConnectionSettings:
        # Lazy: construir el repositorio (p. ej. en dry-run o en pruebas) no exige credenciales.
        return credenciales_de_host(self.host, self._store)

    def _connection_string(self) -> str:
        return self.credenciales.connection_string(self.base)

    def _get_connection(self, intentos: int = 3):
        """
        Reintenta la conexión ante errores transitorios ("Named pipe provider: no se
        pudo abrir...", '08001'/'08S01'): con varias corridas en paralelo abriendo
        conexiones al mismo tiempo contra la VPN, el primer intento a veces falla
        aunque el servidor esté disponible.
        """
        connection_string = self._connection_string()
        for intento in range(1, intentos + 1):
            try:
                return pyodbc.connect(connection_string)
            except pyodbc.Error as exc:
                sqlstate = exc.args[0] if exc.args else ""
                if sqlstate not in ("08001", "08S01") or intento == intentos:
                    raise
                print(
                    f"Conexión a {self.base} ({self.host}) falló "
                    f"(intento {intento}/{intentos}, {sqlstate}), reintentando…"
                )
                time.sleep(2 * intento)

    def test_connection(self) -> bool:
        """Verifica que la conexión pueda establecerse. Útil para diagnóstico."""
        with self._get_connection() as conn:
            conn.execute("SELECT 1").fetchone()
        return True

    def _escribir(self, sql: str, params=()) -> Optional[int]:
        """
        Ejecuta una escritura con commit y devuelve las filas afectadas, o la registra en
        `dry_run_log` si `dry_run` (y devuelve None: no se ejecutó nada).
        """
        if self.dry_run:
            self.dry_run_log.append((sql, tuple(params)))
            return None
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(sql, params)
            afectadas = cursor.rowcount
            conn.commit()
        return afectadas

    def _escribir_transaccion(self, sentencias) -> None:
        """
        Ejecuta varias escrituras [(sql, params), ...] en UNA transacción (un solo commit; si una
        falla no queda ninguna). Con `dry_run` las deja en `dry_run_log` en el mismo orden.
        """
        sentencias = [(sql, tuple(params)) for sql, params in sentencias]
        if self.dry_run:
            self.dry_run_log.extend(sentencias)
            return
        with self._get_connection() as conn:
            cursor = conn.cursor()
            try:
                for sql, params in sentencias:
                    cursor.execute(sql, params)
                conn.commit()
            except Exception:
                conn.rollback()
                raise

