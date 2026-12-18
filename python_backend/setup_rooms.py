from __future__ import annotations

import argparse
import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from db import PROJECT_ROOT, connect

FACILITIES = "Wi-Fi, air, dapur bersama, parkiran luas, kamar mandi dalam"
DESCRIPTION = "Kamar ukuran 3 × 4 meter. Fasilitas: Wi-Fi, air, dapur bersama, parkiran luas, dan kamar mandi dalam."
PHOTO_DIR = PROJECT_ROOT / "public" / "storage" / "kamar-images" / "terrarosa"
# Foto kamar mandi (01) dipakai hanya pada tampilan detail. Foto utama kamar
# diselang-seling antara eksterior hijau/putih dan interior (03/04).
PHOTO_NAMES = ["kamar-02.jpeg", "kamar-03.jpeg", "kamar-04.jpeg"]


def safe_json(value):
    if isinstance(value, (datetime, Decimal)):
        return str(value)
    return value


def room_label(index: int) -> tuple[str, int, int]:
    floor = 1 if index < 20 else 2
    number = index + 1 if floor == 1 else index - 19
    return f"L{floor}-{number:02d}", floor, number


def configure(apply: bool) -> None:
    with connect() as db, db.cursor() as cursor:
        cursor.execute("SELECT DATABASE() AS db_name")
        database_name = cursor.fetchone()["db_name"]
        cursor.execute("SELECT * FROM kamars ORDER BY id")
        old_rooms = cursor.fetchall()
        if len(old_rooms) > 40:
            raise RuntimeError(f"Database memiliki {len(old_rooms)} kamar. Script berhenti tanpa menghapus kamar.")

        cursor.execute("SELECT kamar_id,status_pemesanan FROM pemesanans WHERE status_pemesanan IN ('aktif','berjalan','pending','menunggu_dp','menunggu_deposit','menunggu_checkin')")
        bookings = cursor.fetchall()
        active_ids = {row["kamar_id"] for row in bookings if row["status_pemesanan"] in {"aktif", "berjalan"}}
        pending_ids = {row["kamar_id"] for row in bookings if row["status_pemesanan"] not in {"aktif", "berjalan"}}
        occupied_ids = active_ids | {row["id"] for row in old_rooms if row.get("status") == "terisi"}
        reserved_ids = occupied_ids | pending_ids

        pending_only = pending_ids - occupied_ids
        if pending_only:
            raise RuntimeError(f"Ada {len(pending_only)} kamar dengan pemesanan yang masih menunggu. Selesaikan/putuskan pemesanan tersebut sebelum menetapkan tepat 32 terisi dan 8 tersedia.")
        if len(occupied_ids) > 32:
            raise RuntimeError(f"Ada {len(occupied_ids)} kamar terisi/berpenghuni aktif. Tidak bisa menetapkan tepat 32 tanpa mengubah data hunian.")
        if len(reserved_ids) > 32:
            raise RuntimeError(f"Ada {len(reserved_ids)} kamar terisi atau menunggu pemesanan. Tidak tersedia cukup unit untuk menetapkan 8 kamar tersedia.")
        # Pertahankan penghuni dan pesanan yang nyata; isi status kamar kosong
        # berikutnya hanya untuk memenuhi contoh kapasitas 32/8 yang diminta.
        print(f"Database: {database_name}")
        print(f"Kamar saat ini: {len(old_rooms)}; kamar terisi: {len(occupied_ids)}; kamar dipesan/menunggu: {len(pending_ids - occupied_ids)}; calon tersedia: {40-len(reserved_ids)}")
        if len(occupied_ids) == 32 and len(pending_ids) == 0:
            print("CATATAN: status 32 kamar akan terisi sesuai permintaan; kamar tambahan yang tidak memiliki pemesanan aktif dapat berstatus terisi tanpa akun penghuni terkait.")
        if not apply:
            print("Mode pemeriksaan saja. Jalankan dengan --apply untuk menyimpan 40 kamar dan data fasilitas/foto.")
            return

        backup_dir = PROJECT_ROOT / "database_backup"
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup_path = backup_dir / f"terrarosa_rooms_{datetime.now():%Y%m%d_%H%M%S}.json"
        backup_path.write_text(json.dumps(old_rooms, ensure_ascii=False, default=safe_json, indent=2), encoding="utf-8")
        print(f"Cadangan data kamar: {backup_path}")

        photos = [f"kamar-images/terrarosa/{name}" for name in PHOTO_NAMES if (PHOTO_DIR / name).is_file()]
        room_ids = [row["id"] for row in old_rooms]
        if len(room_ids) < 40:
            for index in range(len(room_ids), 40):
                label, floor, _ = room_label(index)
                price = 625000 if floor == 1 else 650000
                photo = photos[index % len(photos)] if photos else None
                cursor.execute(
                    "INSERT INTO kamars(no_kamar,harga,fasilitas,deskripsi,status,foto,created_at,updated_at) VALUES(%s,%s,%s,%s,'tersedia',%s,NOW(),NOW())",
                    (label, price, FACILITIES, DESCRIPTION, photo),
                )
                room_ids.append(cursor.lastrowid)

        # Setelah penyisipan kamar, tetapkan target 32 kamar terisi dan 8 tersedia.
        # Prioritas tetap diberikan kepada kamar dengan pemesanan aktif.
        candidates = [room_id for room_id in room_ids if room_id not in (active_ids | pending_ids)]
        occupied_ids = set(active_ids) | {room_id for room_id in occupied_ids if room_id in room_ids}
        occupied_ids.update(candidates[:max(0, 32-len(occupied_ids))])
        if len(occupied_ids) != 32:
            raise RuntimeError("Tidak dapat menentukan 32 kamar terisi tanpa mengubah pemesanan aktif/menunggu.")

        # Temporary names prevent conflicts with a unique room-number index.
        for room_id in room_ids:
            cursor.execute("UPDATE kamars SET no_kamar=%s WHERE id=%s", (f"__TR_TEMP_{room_id}__", room_id))

        for index, room_id in enumerate(room_ids):
            label, floor, _ = room_label(index)
            price = 625000 if floor == 1 else 650000
            photo = photos[index % len(photos)] if photos else next((row.get("foto") for row in old_rooms if row["id"] == room_id), None)
            if room_id in occupied_ids:
                status = "terisi"
            elif room_id in pending_ids:
                status = "pending"
            else:
                status = "tersedia"
            cursor.execute(
                "UPDATE kamars SET no_kamar=%s,harga=%s,fasilitas=%s,deskripsi=%s,status=%s,foto=%s,updated_at=NOW() WHERE id=%s",
                (label, price, FACILITIES, DESCRIPTION, status, photo, room_id),
            )
        db.commit()
        print(f"Selesai: 40 kamar disimpan, {len(occupied_ids)} terisi, {len(pending_ids - occupied_ids)} menunggu, {40-len(reserved_ids)} tersedia; gambar yang ditemukan: {len(photos)}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Siapkan 40 kamar TerraRosa Kost tanpa menghapus pemesanan atau transaksi.")
    parser.add_argument("--apply", action="store_true", help="Simpan perubahan ke database setelah membuat cadangan JSON.")
    configure(parser.parse_args().apply)
