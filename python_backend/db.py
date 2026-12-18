"""Koneksi MySQL sederhana yang membaca pengaturan dari file .env proyek."""

from pathlib import Path
import os

import pymysql
from pymysql.cursors import DictCursor


PROJECT_ROOT = Path(__file__).resolve().parent.parent


def load_project_env() -> None:
    """Membaca pasangan KEY=VALUE dari .env tanpa menimpa environment OS."""
    env_file = PROJECT_ROOT / ".env"
    if not env_file.exists():
        return

    for raw_line in env_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip("\"'")
        if key.startswith("DB_") or key in {"PYTHON_HOST", "PYTHON_PORT", "KOST_MAPS_URL", "KOST_WHATSAPP"}:
            os.environ.setdefault(key, value)


load_project_env()


def connect():
    """Membuka koneksi ke database yang sama dengan konfigurasi Laravel."""
    if os.getenv("DB_CONNECTION", "mysql").lower() not in {"mysql", "mariadb"}:
        raise RuntimeError("Backend Python saat ini memerlukan MySQL/MariaDB.")

    return pymysql.connect(
        host=os.getenv("DB_HOST", "127.0.0.1"),
        port=int(os.getenv("DB_PORT", "3306")),
        user=os.getenv("DB_USERNAME", "root"),
        password=os.getenv("DB_PASSWORD", ""),
        database=os.getenv("DB_DATABASE", "db_dkost"),
        charset=os.getenv("DB_CHARSET", "utf8mb4"),
        cursorclass=DictCursor,
        autocommit=False,
    )
