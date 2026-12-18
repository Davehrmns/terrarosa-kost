"""Pemeriksa dan peningkat skema MySQL tanpa reset data.

Jalankan `python python_backend/upgrade_database.py` untuk melihat perbedaan.
Tambahkan `--apply` untuk hanya menambah tabel/kolom yang belum ada.
Tidak ada perintah DROP, TRUNCATE, atau penghapusan data di skrip ini.
"""

import argparse

from db import connect


REQUIRED_BASE_TABLES = {"users", "kamars", "pemesanans", "pembayarans"}

# Definisi kolom tambahan yang dipakai migrasi Laravel terakhir. Hanya ADD COLUMN.
COLUMNS = {
    "users": {
        "nik": "VARCHAR(16) NULL",
        "ktp_path": "VARCHAR(255) NULL",
    },
    "kamars": {
        "deskripsi": "TEXT NULL",
        "status": "ENUM('tersedia','terisi','pending','maintenance') NOT NULL DEFAULT 'tersedia'",
    },
    "pemesanans": {
        "payment_type": "ENUM('full','monthly') NOT NULL DEFAULT 'full'",
        "deposit_amount": "DECIMAL(15,2) NULL",
        "deposit_status": "ENUM('belum_bayar','menunggu_verifikasi','lunas','dikembalikan') NOT NULL DEFAULT 'belum_bayar'",
        "bukti_deposit": "VARCHAR(255) NULL",
        "bulan_dibayar_sampai": "DATE NULL",
        "bulan_nunggak": "INT NOT NULL DEFAULT 0",
        "tanggal_checkout_actual": "DATE NULL",
        "status_pemesanan": "VARCHAR(40) NOT NULL DEFAULT 'pending'",
    },
    "pembayarans": {
        "tipe_pembayaran": "VARCHAR(40) NOT NULL DEFAULT 'lain_lain'",
        "periode_bulan": "VARCHAR(7) NULL",
        "denda": "DECIMAL(15,2) NOT NULL DEFAULT 0",
        "kode_tagihan": "VARCHAR(255) NULL",
        "kunci_tagihan": "VARCHAR(255) NULL",
        "harga_saat_tagihan": "DECIMAL(15,2) NULL",
        "periode_mulai": "DATE NULL",
        "periode_selesai": "DATE NULL",
        "jumlah_dibayar": "DECIMAL(15,2) NOT NULL DEFAULT 0",
        "jumlah_pembayaran_pending": "DECIMAL(15,2) NULL",
    },
    "notifications": {
        "reference_type": "VARCHAR(255) NULL",
        "reference_id": "BIGINT UNSIGNED NULL",
        "deduplication_key": "VARCHAR(255) NULL",
    },
    "transaksi_pembayarans": {
        "request_key": "CHAR(36) NULL",
        "cancellation_reason": "TEXT NULL",
    },
    "kios_orders": {
        "metode_pembayaran": "VARCHAR(30) NOT NULL DEFAULT 'tunai'",
        "bukti_pembayaran": "VARCHAR(255) NULL",
        "group_key": "CHAR(32) NULL",
    },
    "keluhans": {
        "tanggapan_admin": "TEXT NULL",
    },
    "ratings": {
        "pemesanan_id": "BIGINT UNSIGNED NULL",
        "status": "ENUM('ditampilkan','disembunyikan') NOT NULL DEFAULT 'ditampilkan'",
    },
}

TABLES = {
    "riwayat_harga_kamars": """CREATE TABLE riwayat_harga_kamars (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
        kamar_id BIGINT UNSIGNED NOT NULL,
        harga DECIMAL(15,2) NOT NULL,
        berlaku_mulai DATE NOT NULL,
        created_at TIMESTAMP NULL,
        updated_at TIMESTAMP NULL,
        UNIQUE KEY riwayat_harga_kamar_tanggal_unique (kamar_id, berlaku_mulai)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    "transaksi_pembayarans": """CREATE TABLE transaksi_pembayarans (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
        pembayaran_id BIGINT UNSIGNED NOT NULL,
        user_id BIGINT UNSIGNED NOT NULL,
        kode_transaksi VARCHAR(255) NOT NULL UNIQUE,
        nominal DECIMAL(15,2) NOT NULL,
        tanggal_pembayaran DATE NOT NULL,
        metode_pembayaran VARCHAR(50) NOT NULL,
        catatan TEXT NULL,
        bukti_pembayaran VARCHAR(255) NULL,
        status ENUM('menunggu_verifikasi','valid','dibatalkan') NOT NULL DEFAULT 'menunggu_verifikasi',
        verified_by BIGINT UNSIGNED NULL,
        verified_at TIMESTAMP NULL,
        cancelled_by BIGINT UNSIGNED NULL,
        cancelled_at TIMESTAMP NULL,
        request_key CHAR(36) NULL,
        cancellation_reason TEXT NULL,
        created_at TIMESTAMP NULL,
        updated_at TIMESTAMP NULL,
        KEY transaksi_invoice_status_idx (pembayaran_id,status),
        UNIQUE KEY transaksi_request_key_unique (request_key)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    "notifications": """CREATE TABLE notifications (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
        user_id BIGINT UNSIGNED NOT NULL,
        type VARCHAR(255) NOT NULL DEFAULT 'info',
        message TEXT NOT NULL,
        `read` TINYINT(1) NOT NULL DEFAULT 0,
        reference_type VARCHAR(255) NULL,
        reference_id BIGINT UNSIGNED NULL,
        deduplication_key VARCHAR(255) NULL,
        created_at TIMESTAMP NULL,
        updated_at TIMESTAMP NULL,
        KEY notification_user_idx(user_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    "keluhans": """CREATE TABLE keluhans (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
        user_id BIGINT UNSIGNED NOT NULL,
        judul VARCHAR(255) NOT NULL,
        deskripsi TEXT NOT NULL,
        foto VARCHAR(255) NULL,
        status ENUM('pending','proses','selesai') NOT NULL DEFAULT 'pending',
        tanggapan_admin TEXT NULL,
        created_at TIMESTAMP NULL,
        updated_at TIMESTAMP NULL,
        KEY keluhan_user_idx(user_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    "ratings": """CREATE TABLE ratings (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
        user_id BIGINT UNSIGNED NOT NULL,
        pemesanan_id BIGINT UNSIGNED NULL,
        kamar_id BIGINT UNSIGNED NOT NULL,
        rating TINYINT UNSIGNED NOT NULL,
        ulasan VARCHAR(500) NULL,
        status ENUM('ditampilkan','disembunyikan') NOT NULL DEFAULT 'ditampilkan',
        created_at TIMESTAMP NULL,
        updated_at TIMESTAMP NULL,
        UNIQUE KEY rating_user_kamar_unique(user_id,kamar_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    "kios_items": """CREATE TABLE kios_items (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
        nama VARCHAR(150) NOT NULL,
        deskripsi TEXT NULL,
        gambar VARCHAR(255) NULL,
        harga DECIMAL(12,2) NOT NULL,
        aktif TINYINT(1) NOT NULL DEFAULT 1,
        created_at TIMESTAMP NULL,
        updated_at TIMESTAMP NULL
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    "kios_orders": """CREATE TABLE kios_orders (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
        user_id BIGINT UNSIGNED NOT NULL,
        kios_item_id BIGINT UNSIGNED NOT NULL,
        jumlah INT UNSIGNED NOT NULL DEFAULT 1,
        harga_satuan DECIMAL(12,2) NOT NULL,
        metode_pembayaran VARCHAR(30) NOT NULL DEFAULT 'tunai',
        bukti_pembayaran VARCHAR(255) NULL,
        status VARCHAR(40) NOT NULL DEFAULT 'baru',
        created_at TIMESTAMP NULL,
        updated_at TIMESTAMP NULL,
        KEY kios_order_user_idx (user_id),
        KEY kios_order_item_idx (kios_item_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    "permintaan_pindah_kamar": """CREATE TABLE permintaan_pindah_kamar (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
        user_id BIGINT UNSIGNED NOT NULL,
        pemesanan_id BIGINT UNSIGNED NOT NULL,
        kamar_lama_id BIGINT UNSIGNED NOT NULL,
        kamar_baru_id BIGINT UNSIGNED NOT NULL,
        alasan TEXT NULL,
        status VARCHAR(30) NOT NULL DEFAULT 'menunggu',
        tanggapan_admin TEXT NULL,
        created_at TIMESTAMP NULL,
        updated_at TIMESTAMP NULL,
        KEY pindah_user_status_idx(user_id,status),
        KEY pindah_booking_idx(pemesanan_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    "checkouts": """CREATE TABLE checkouts (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
        pemesanan_id BIGINT UNSIGNED NOT NULL,
        user_id BIGINT UNSIGNED NOT NULL,
        tanggal_request DATE NOT NULL,
        tanggal_checkout_diinginkan DATE NOT NULL,
        tipe_checkout ENUM('normal','early') NOT NULL,
        bulan_tidak_terpakai INT NULL,
        jumlah_refund DECIMAL(15,2) NULL,
        admin_fee DECIMAL(15,2) NULL,
        potongan_kerusakan DECIMAL(15,2) NULL,
        refund_final DECIMAL(15,2) NULL,
        status_checkout ENUM('pending','approved','rejected','completed') NOT NULL DEFAULT 'pending',
        alasan_checkout TEXT NULL,
        catatan_admin TEXT NULL,
        catatan_kerusakan TEXT NULL,
        created_at TIMESTAMP NULL,
        updated_at TIMESTAMP NULL,
        KEY checkout_pemesanan_idx (pemesanan_id),
        KEY checkout_user_idx (user_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
}


def inspect_and_upgrade(apply=False):
    with connect() as db, db.cursor() as cursor:
        cursor.execute("SELECT DATABASE() AS db_name")
        db_name = cursor.fetchone()["db_name"]
        cursor.execute("SHOW TABLES")
        tables = {next(iter(row.values())) for row in cursor.fetchall()}
        missing_base = REQUIRED_BASE_TABLES - tables
        if missing_base:
            raise RuntimeError("Database dasar tidak lengkap: " + ", ".join(sorted(missing_base)) + ". Impor database proyek terlebih dahulu.")

        changes = []
        for table, columns in COLUMNS.items():
            if table not in tables:
                continue
            cursor.execute(f"SHOW COLUMNS FROM `{table}`")
            existing = {row["Field"] for row in cursor.fetchall()}
            for name, definition in columns.items():
                if name not in existing:
                    changes.append((f"Tambah kolom {table}.{name}", f"ALTER TABLE `{table}` ADD COLUMN `{name}` {definition}"))

        for table, statement in TABLES.items():
            if table not in tables:
                changes.append((f"Buat tabel {table}", statement))

        if "kamars" in tables:
            cursor.execute("SHOW COLUMNS FROM kamars LIKE 'status'")
            status_column=cursor.fetchone()
            if status_column and "pending" not in (status_column.get("Type") or ""):
                changes.append(("Perluas status kamar untuk alur pending/maintenance", "ALTER TABLE kamars MODIFY COLUMN status ENUM('tersedia','terisi','pending','maintenance') NOT NULL DEFAULT 'tersedia'"))
        if "pemesanans" in tables:
            cursor.execute("SHOW COLUMNS FROM pemesanans LIKE 'status_pemesanan'")
            status_column=cursor.fetchone()
            status_type=(status_column or {}).get("Type","")
            if status_column and not status_type.lower().startswith("varchar") and ("menunggu_deposit" not in status_type or "berjalan" not in status_type):
                changes.append(("Perluas status pemesanan agar semua tahap lama dan baru tetap dikenal", "ALTER TABLE pemesanans MODIFY COLUMN status_pemesanan VARCHAR(40) NOT NULL DEFAULT 'pending'"))
        if "pembayarans" in tables:
            cursor.execute("SHOW COLUMNS FROM pembayarans LIKE 'status_pembayaran'")
            status_column=cursor.fetchone()
            if status_column and status_column.get("Type", "").lower().startswith("enum("):
                changes.append(("Pertahankan status tagihan lama sambil mengizinkan status lunas sebagian", "ALTER TABLE pembayarans MODIFY COLUMN status_pembayaran VARCHAR(40) NOT NULL DEFAULT 'belum_bayar'"))

        print(f"Database terpilih: {db_name}")
        if not changes:
            print("Struktur tambahan aplikasi sudah tersedia; tidak ada perubahan.")
            if not apply:
                return
        for title, statement in changes:
            print(("MENERAPKAN: " if apply else "PERLU: ") + title)
            if apply:
                cursor.execute(statement)
        if apply:
            # Isi kolom baru dari nilai lama hanya bila targetnya masih kosong.
            # Ini mempertahankan histori pemesanan dan saldo pada database Laravel.
            cursor.execute("SHOW COLUMNS FROM pemesanans")
            booking_columns = {row["Field"] for row in cursor.fetchall()}
            if {"tanggal_masuk", "tanggal_pemesanan"} <= booking_columns:
                cursor.execute("UPDATE pemesanans SET tanggal_masuk=tanggal_pemesanan WHERE tanggal_masuk IS NULL AND tanggal_pemesanan IS NOT NULL")
            if {"tanggal_keluar", "tanggal_masuk", "durasi_sewa"} <= booking_columns:
                cursor.execute("UPDATE pemesanans SET tanggal_keluar=DATE_ADD(tanggal_masuk, INTERVAL durasi_sewa MONTH) WHERE tanggal_keluar IS NULL AND tanggal_masuk IS NOT NULL AND durasi_sewa>0")
            if {"deposit_amount", "dp_amount"} <= booking_columns:
                cursor.execute("UPDATE pemesanans SET deposit_amount=dp_amount WHERE deposit_amount IS NULL AND dp_amount IS NOT NULL")
            if {"deposit_status", "dp_status"} <= booking_columns:
                cursor.execute("UPDATE pemesanans SET deposit_status=CASE WHEN dp_status='lunas' THEN 'lunas' WHEN dp_status='menunggu_verifikasi' THEN 'menunggu_verifikasi' ELSE deposit_status END WHERE deposit_status='belum_bayar' AND dp_status IN ('lunas','menunggu_verifikasi')")
            if {"bukti_deposit", "bukti_dp"} <= booking_columns:
                cursor.execute("UPDATE pemesanans SET bukti_deposit=bukti_dp WHERE bukti_deposit IS NULL AND bukti_dp IS NOT NULL")

            # Saldo pembayaran sebelum tabel transaksi diperkenalkan dicatat
            # sebagai transaksi lama. Kode stabil membuat proses ini aman diulang.
            if "transaksi_pembayarans" in tables or any("Buat tabel transaksi_pembayarans" in title for title, _ in changes):
                cursor.execute("SHOW COLUMNS FROM pembayarans")
                payment_columns = {row["Field"] for row in cursor.fetchall()}
                cursor.execute("SHOW COLUMNS FROM transaksi_pembayarans")
                transaction_columns = {row["Field"] for row in cursor.fetchall()}
                required = {"jumlah_dibayar", "jumlah_pembayaran_pending", "tanggal_pembayaran", "metode_pembayaran", "user_id", "bukti_pembayaran", "created_at", "updated_at"}
                transaction_required = {"pembayaran_id", "user_id", "kode_transaksi", "nominal", "tanggal_pembayaran", "metode_pembayaran", "catatan", "bukti_pembayaran", "status", "verified_at", "created_at", "updated_at"}
                if required <= payment_columns and transaction_required <= transaction_columns:
                    cursor.execute("""INSERT INTO transaksi_pembayarans
                        (pembayaran_id,user_id,kode_transaksi,nominal,tanggal_pembayaran,metode_pembayaran,catatan,bukti_pembayaran,status,verified_at,created_at,updated_at)
                        SELECT p.id,p.user_id,CONCAT('TRX-LEGACY-',p.id,'-VALID'),p.jumlah_dibayar,p.tanggal_pembayaran,
                               COALESCE(NULLIF(p.metode_pembayaran,''),'transfer'),'Saldo pembayaran lama',p.bukti_pembayaran,'valid',
                               p.tanggal_pembayaran,p.created_at,p.updated_at
                        FROM pembayarans p LEFT JOIN transaksi_pembayarans t
                          ON t.kode_transaksi=CONCAT('TRX-LEGACY-',p.id,'-VALID')
                        WHERE COALESCE(p.jumlah_dibayar,0)>0 AND t.id IS NULL""")
                    cursor.execute("""INSERT INTO transaksi_pembayarans
                        (pembayaran_id,user_id,kode_transaksi,nominal,tanggal_pembayaran,metode_pembayaran,catatan,bukti_pembayaran,status,created_at,updated_at)
                        SELECT p.id,p.user_id,CONCAT('TRX-LEGACY-',p.id,'-PENDING'),p.jumlah_pembayaran_pending,p.tanggal_pembayaran,
                               COALESCE(NULLIF(p.metode_pembayaran,''),'transfer'),'Pembayaran lama menunggu verifikasi',p.bukti_pembayaran,'menunggu_verifikasi',p.created_at,p.updated_at
                        FROM pembayarans p LEFT JOIN transaksi_pembayarans t
                          ON t.kode_transaksi=CONCAT('TRX-LEGACY-',p.id,'-PENDING')
                        WHERE COALESCE(p.jumlah_pembayaran_pending,0)>0 AND t.id IS NULL""")
                    print("Saldo pembayaran lama disalin ke histori transaksi tanpa mengubah tagihan sumber.")
            db.commit()
            print(f"Selesai. {len(changes)} perubahan struktur tambahan diterapkan; data lama tidak dihapus.")
        else:
            print(f"Pemeriksaan saja: {len(changes)} perubahan diperlukan. Jalankan ulang dengan --apply setelah memastikan nama database benar.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Periksa/tambahkan skema database tanpa reset data")
    parser.add_argument("--apply", action="store_true", help="Terapkan tabel/kolom yang belum ada")
    inspect_and_upgrade(parser.parse_args().apply)
