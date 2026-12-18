"""Backend WSGI bawaan Python. Route dan halaman dipindahkan bertahap dari Laravel."""

from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import parse_qs, unquote
from wsgiref.simple_server import make_server
import mimetypes
import os
import secrets
import threading
import time
import re
import json
from datetime import date, timedelta
from email.parser import BytesParser
from email.policy import default

import bcrypt
from jinja2 import Environment, FileSystemLoader, select_autoescape

from db import PROJECT_ROOT, connect

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"
templates = Environment(loader=FileSystemLoader(TEMPLATE_DIR), autoescape=select_autoescape(["html", "xml"]))
KOST_MAPS_URL = os.getenv("KOST_MAPS_URL", "https://maps.app.goo.gl/BkUduEtJ1hRADEUG8?g_st=ac")
KOST_WHATSAPP = re.sub(r"\D", "", os.getenv("KOST_WHATSAPP", "081352880404"))
KOST_WHATSAPP_URL = "https://wa.me/" + (KOST_WHATSAPP if KOST_WHATSAPP.startswith("62") else "62" + KOST_WHATSAPP.lstrip("0"))
SESSIONS = {}
LOGIN_FAILURES = {}
SESSION_TTL = 60 * 60 * 8


def send(start_response, body="", status="200 OK", headers=None, content_type="text/html; charset=utf-8"):
    payload = body.encode("utf-8") if isinstance(body, str) else body
    response_headers = [("Content-Type", content_type), ("Content-Length", str(len(payload)),)]
    response_headers.extend(headers or [])
    start_response(status, response_headers)
    return [payload]


def send_json(start_response, payload, status="200 OK", headers=None):
    return send(start_response, json.dumps(payload, ensure_ascii=False, default=str), status,
                headers=headers, content_type="application/json; charset=utf-8")


def redirect(start_response, location, headers=None):
    return send(start_response, "", "303 See Other", [("Location", location), *(headers or [])])


def get_session(environ):
    cookie = SimpleCookie()
    cookie.load(environ.get("HTTP_COOKIE", ""))
    session_id = cookie.get("kost_session")
    now = time.time()
    if session_id and session_id.value in SESSIONS:
        session = SESSIONS[session_id.value]
        if session["expires"] > now:
            session["expires"] = now + SESSION_TTL
            return session_id.value, session
        SESSIONS.pop(session_id.value, None)
    new_id = secrets.token_urlsafe(32)
    session = {"csrf": secrets.token_urlsafe(32), "user": None, "expires": now + SESSION_TTL}
    SESSIONS[new_id] = session
    return new_id, session


def cookie_header(session_id):
    return ("Set-Cookie", f"kost_session={session_id}; HttpOnly; SameSite=Lax; Path=/; Max-Age={SESSION_TTL}")


def login_key(environ, email):
    """Kunci batas percobaan login yang menggabungkan IP dan email."""
    return (environ.get("REMOTE_ADDR", "unknown"), email.casefold())


def login_retry_after(key, now=None):
    """Kembalikan sisa waktu blokir setelah lima login gagal dalam satu menit."""
    now = now or time.time()
    recent = [stamp for stamp in LOGIN_FAILURES.get(key, []) if now - stamp < 60]
    LOGIN_FAILURES[key] = recent
    if len(recent) < 5:
        return 0
    return max(1, int(60 - (now - recent[0])))


def record_login_failure(key, now=None):
    now = now or time.time()
    LOGIN_FAILURES.setdefault(key, []).append(now)


def form_data(environ):
    try:
        size = min(int(environ.get("CONTENT_LENGTH") or 0), 1024 * 1024)
    except ValueError:
        size = 0
    body = environ["wsgi.input"].read(size).decode("utf-8", errors="replace")
    return {key: values[-1] for key, values in parse_qs(body, keep_blank_values=True).items()}


def request_data(environ):
    """Membaca form biasa maupun upload gambar multipart tanpa framework."""
    content_type = environ.get("CONTENT_TYPE", "")
    if not content_type.startswith("multipart/form-data"):
        return form_data(environ), None
    size = min(int(environ.get("CONTENT_LENGTH") or 0), 5 * 1024 * 1024)
    raw = environ["wsgi.input"].read(size)
    message = BytesParser(policy=default).parsebytes(
        b"Content-Type: " + content_type.encode() + b"\r\nMIME-Version: 1.0\r\n\r\n" + raw
    )
    values, upload = {}, None
    for part in message.iter_parts():
        name = part.get_param("name", header="content-disposition")
        filename = part.get_filename()
        content = part.get_payload(decode=True) or b""
        if filename:
            if content:
                upload = {"field": name, "name": Path(filename).name, "type": part.get_content_type(), "data": content}
        elif name:
            values[name] = content.decode("utf-8", errors="replace")
    return values, upload


def api_request_data(environ):
    """Baca JSON, form biasa, atau multipart untuk endpoint API kamar."""
    if "application/json" not in environ.get("CONTENT_TYPE", ""):
        return request_data(environ)
    try:
        size = min(int(environ.get("CONTENT_LENGTH") or 0), 1024 * 1024)
    except ValueError:
        size = 0
    try:
        body = json.loads(environ["wsgi.input"].read(size).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return {}, None
    return (body if isinstance(body, dict) else {}), None


def flash(session, message, kind="success"):
    session["flash"] = {"message": message, "kind": kind}


def save_room_photo(upload):
    if not upload or upload.get("field") != "foto":
        return None
    suffix = Path(upload["name"]).suffix.lower()
    allowed = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}
    if suffix not in allowed or upload["type"] not in {allowed[suffix], "application/octet-stream"}:
        raise ValueError("Foto kamar harus berupa PNG, JPG, atau JPEG.")
    if len(upload["data"]) > 2 * 1024 * 1024:
        raise ValueError("Ukuran foto maksimal 2 MB.")
    relative = f"kamar-images/{secrets.token_hex(16)}{suffix}"
    destination = PROJECT_ROOT / "public" / "storage" / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(upload["data"])
    return relative


def save_identity_photo(upload):
    """Simpan KTP di storage privat; berkas tidak disajikan sebagai file publik."""
    if not upload or upload.get("field") != "foto_ktp":
        raise ValueError("Foto KTP wajib diunggah.")
    suffix = Path(upload["name"]).suffix.lower()
    allowed = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}
    if suffix not in allowed or upload["type"] not in {allowed[suffix], "application/octet-stream"}:
        raise ValueError("Foto KTP harus berupa JPG, JPEG, atau PNG.")
    if not upload["data"] or len(upload["data"]) > 3 * 1024 * 1024:
        raise ValueError("Ukuran foto KTP maksimal 3 MB.")
    name = secrets.token_hex(20) + suffix
    folder = PROJECT_ROOT / "storage" / "private" / "identitas"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(upload["data"])
    return name


def save_kiosk_photo(upload):
    if not upload or upload.get("field") != "gambar":
        return None
    suffix = Path(upload["name"]).suffix.lower()
    allowed = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
    if suffix not in allowed or upload["type"] != allowed[suffix]:
        raise ValueError("Gambar barang harus JPG, PNG, atau WebP.")
    if len(upload["data"]) > 3 * 1024 * 1024:
        raise ValueError("Ukuran gambar maksimal 3 MB.")
    relative = f"kios/{secrets.token_hex(16)}{suffix}"
    destination = PROJECT_ROOT / "public" / "storage" / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(upload["data"])
    return relative


def save_complaint_photo(upload):
    if not upload or upload.get("field") != "foto":
        return None
    suffix = Path(upload["name"]).suffix.lower()
    allowed = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
    if suffix not in allowed or upload["type"] != allowed[suffix]:
        raise ValueError("Foto bukti harus JPG, PNG, atau WebP.")
    if len(upload["data"]) > 3 * 1024 * 1024:
        raise ValueError("Ukuran foto maksimal 3 MB.")
    relative = f"keluhan/{secrets.token_hex(16)}{suffix}"
    target = PROJECT_ROOT / "public" / "storage" / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(upload["data"])
    return relative


def sample_public_rooms():
    """Katalog demo lokal agar tampilan publik tetap bisa dicoba tanpa MySQL."""
    folder = PROJECT_ROOT / "public" / "storage" / "kamar-images"
    photo_dir = folder / "terrarosa"
    # Foto 02/05 adalah bagian luar, 03/04 interior, 01 kamar mandi.
    outside_photos = [photo_dir / "kamar-02.jpeg"]
    inside_photos = [photo_dir / "kamar-03.jpeg", photo_dir / "kamar-04.jpeg"]
    bathroom_photo = photo_dir / "kamar-01.jpeg"
    available_photos = [photo for photo in outside_photos + inside_photos if photo.is_file()]
    if not available_photos:
        available_photos = sorted(folder.glob("*.jpg"))
    samples = []
    for number in range(1, 41):
        floor = 1 if number <= 20 else 2
        room_number = number if floor == 1 else number - 20
        photo = available_photos[(number - 1) % len(available_photos)] if available_photos else None
        samples.append({
            "id": number,
            "no_kamar": f"L{floor}-{room_number:02d}",
            "harga": 625000 if floor == 1 else 650000,
            "fasilitas": "Wi-Fi, air, dapur bersama, parkiran luas, kamar mandi dalam",
            "deskripsi": "Kamar ukuran 3 × 4 meter. Data demo untuk pratinjau katalog; status dan pemesanan asli berasal dari MySQL.",
            "status": "terisi" if number <= 32 else "tersedia",
            "foto": f"kamar-images/terrarosa/{photo.name}" if photo else None,
            "foto_kamar_mandi": f"kamar-images/terrarosa/{bathroom_photo.name}" if bathroom_photo.is_file() else None,
            "foto_parkiran": "kamar-images/terrarosa/kamar-05.jpeg" if (photo_dir / "kamar-05.jpeg").is_file() else None,
        })
    return samples


def assign_catalog_photos(rooms):
    """Pilih hanya foto eksterior hijau/interior untuk kartu katalog; parkiran khusus detail."""
    photo_dir = PROJECT_ROOT / "public" / "storage" / "kamar-images" / "terrarosa"
    catalog_photos = [
        "kamar-02.jpeg",  # eksterior hijau
        "kamar-03.jpeg",  # interior kamar
        "kamar-04.jpeg",  # interior kamar
    ]
    usable = [name for name in catalog_photos if (photo_dir / name).is_file()]
    for index, room in enumerate(rooms):
        room["foto_katalog"] = f"kamar-images/terrarosa/{usable[index % len(usable)]}" if usable else room.get("foto")
    return rooms


def fetch_catalog_rooms(cursor):
    """Ambil kamar dan agregat rating; tetap kompatibel dengan DB sebelum migrasi moderasi."""
    base = "SELECT k.id,k.no_kamar,k.harga,k.fasilitas,k.deskripsi,k.status,k.foto FROM kamars k"
    try:
        cursor.execute("SELECT k.id,k.no_kamar,k.harga,k.fasilitas,k.deskripsi,k.status,k.foto,"
            "(SELECT COALESCE(AVG(r.rating),0) FROM ratings r WHERE r.kamar_id=k.id AND r.status='ditampilkan') AS rating_average,"
            "(SELECT COUNT(*) FROM ratings r WHERE r.kamar_id=k.id AND r.status='ditampilkan') AS rating_total "
            "FROM kamars k ORDER BY k.id DESC")
        return cursor.fetchall()
    except Exception:
        # Database lama mungkin belum memiliki kolom moderasi, atau tabel rating.
        try:
            cursor.execute("SELECT k.id,k.no_kamar,k.harga,k.fasilitas,k.deskripsi,k.status,k.foto,"
                           "(SELECT COALESCE(AVG(r.rating),0) FROM ratings r WHERE r.kamar_id=k.id) AS rating_average,"
                           "(SELECT COUNT(*) FROM ratings r WHERE r.kamar_id=k.id) AS rating_total "
                           "FROM kamars k ORDER BY k.id DESC")
            return cursor.fetchall()
        except Exception:
            cursor.execute(base + " ORDER BY k.id DESC")
            rooms = cursor.fetchall()
            for room in rooms:
                room["rating_average"], room["rating_total"] = 0, 0
            return rooms


def ensure_kiosk_tables(db):
    """Buat tabel kios yang belum ada; tabel atau data lama tidak pernah dihapus."""
    with db.cursor() as cursor:
        cursor.execute("""CREATE TABLE IF NOT EXISTS kios_items (
            id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
            nama VARCHAR(150) NOT NULL, deskripsi TEXT NULL, gambar VARCHAR(255) NULL,
            harga DECIMAL(12,2) NOT NULL, aktif TINYINT(1) NOT NULL DEFAULT 1,
            created_at TIMESTAMP NULL, updated_at TIMESTAMP NULL
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""")
        cursor.execute("""CREATE TABLE IF NOT EXISTS kios_orders (
            id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
            user_id BIGINT UNSIGNED NOT NULL, kios_item_id BIGINT UNSIGNED NOT NULL,
            jumlah INT UNSIGNED NOT NULL DEFAULT 1, harga_satuan DECIMAL(12,2) NOT NULL,
            metode_pembayaran VARCHAR(30) NOT NULL DEFAULT 'tunai', bukti_pembayaran VARCHAR(255) NULL,
            status VARCHAR(40) NOT NULL DEFAULT 'baru',
            group_key CHAR(32) NULL,
            created_at TIMESTAMP NULL, updated_at TIMESTAMP NULL,
            INDEX kios_orders_user_idx (user_id), INDEX kios_orders_item_idx (kios_item_id),
            CONSTRAINT kios_orders_user_fk FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
            CONSTRAINT kios_orders_item_fk FOREIGN KEY (kios_item_id) REFERENCES kios_items(id) ON DELETE RESTRICT
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""")
        cursor.execute("SHOW COLUMNS FROM kios_orders LIKE 'metode_pembayaran'")
        if not cursor.fetchone():
            cursor.execute("ALTER TABLE kios_orders ADD COLUMN metode_pembayaran VARCHAR(30) NOT NULL DEFAULT 'tunai'")
        cursor.execute("SHOW COLUMNS FROM kios_orders LIKE 'bukti_pembayaran'")
        if not cursor.fetchone():
            cursor.execute("ALTER TABLE kios_orders ADD COLUMN bukti_pembayaran VARCHAR(255) NULL")
        cursor.execute("SHOW COLUMNS FROM kios_orders LIKE 'group_key'")
        if not cursor.fetchone():
            cursor.execute("ALTER TABLE kios_orders ADD COLUMN group_key CHAR(32) NULL")


def ensure_complaint_schema(db):
    """Menyiapkan tabel keluhan dan kolom tanggapan tanpa mengubah data lama."""
    with db.cursor() as cursor:
        cursor.execute("""CREATE TABLE IF NOT EXISTS keluhans (
            id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
            user_id BIGINT UNSIGNED NOT NULL, judul VARCHAR(255) NOT NULL,
            deskripsi TEXT NOT NULL, foto VARCHAR(255) NULL,
            status ENUM('pending','proses','selesai') NOT NULL DEFAULT 'pending',
            tanggapan_admin TEXT NULL, created_at TIMESTAMP NULL, updated_at TIMESTAMP NULL,
            INDEX keluhans_user_idx(user_id),
            CONSTRAINT keluhans_user_fk FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""")
        cursor.execute("SHOW COLUMNS FROM keluhans LIKE 'tanggapan_admin'")
        if not cursor.fetchone():
            cursor.execute("ALTER TABLE keluhans ADD COLUMN tanggapan_admin TEXT NULL")


def csrf_valid(data, session):
    return secrets.compare_digest(data.get("csrf", ""), session["csrf"])


def make_monthly_invoice(cursor, booking, room, period=None, late_fee=0):
    """Buat tagihan periode sewa yang belum tersedia; tagihan lama tidak ditimpa."""
    period = period or date.today().strftime("%Y-%m")
    try:
        period_start_month=date.fromisoformat(period+"-01")
    except ValueError:
        return None
    month_end=(period_start_month.replace(day=28)+timedelta(days=4)).replace(day=1)-timedelta(days=1)
    # Pemesanan lama hanya menyimpan tanggal_pemesanan dan durasi_sewa.
    # Gunakan itu sebagai rentang sewa agar penghuni yang sudah ada tetap ditagih.
    lease_start=booking.get("tanggal_masuk") or booking.get("tanggal_pemesanan")
    if isinstance(lease_start,str): lease_start=date.fromisoformat(lease_start[:10])
    lease_end=booking.get("tanggal_keluar")
    if isinstance(lease_end,str): lease_end=date.fromisoformat(lease_end[:10])
    if lease_start and not lease_end:
        months=int(booking.get("durasi_sewa") or 0)
        if months>0:
            end_month=lease_start.month-1+months
            end_year=lease_start.year+end_month//12
            end_month=end_month%12+1
            end_day=min(lease_start.day,[31,29 if end_year%4==0 and (end_year%100!=0 or end_year%400==0) else 28,31,30,31,30,31,31,30,31,30,31][end_month-1])
            lease_end=lease_start.replace(year=end_year,month=end_month,day=end_day)
    if not lease_start or not lease_end:
        return None
    legacy_active = booking.get("status_pemesanan") in {"aktif", "berjalan"} and booking.get("deposit_amount") is None and booking.get("deposit_status") in {None, "belum_bayar"}
    if booking.get("deposit_status") not in {"lunas", "dikembalikan"} and not legacy_active:
        return None
    if isinstance(lease_end,str): lease_end=date.fromisoformat(lease_end[:10])
    lease_end=lease_end-timedelta(days=1)
    start=max(period_start_month,lease_start); end=min(month_end,lease_end)
    if start>end or start>date.today(): return None
    due_base=start if end<date.today() else max(start,date.today())
    due=min(due_base+timedelta(days=7),end)
    # Tarif resmi TerraRosa: lantai 1 Rp625.000 dan lantai 2 Rp650.000.
    # Riwayat harga lama dapat berisi tarif dari data migrasi yang keliru,
    # jadi nomor lantai menjadi sumber tarif untuk kamar standar.
    floor_match=re.match(r"^L([12])[- ]",str(room.get("no_kamar","")).upper())
    amount=float((625000 if floor_match.group(1)=="1" else 650000) if floor_match else room["harga"])
    cursor.execute("SELECT id,nominal,jumlah_dibayar FROM pembayarans WHERE pemesanan_id=%s AND periode_bulan=%s AND tipe_pembayaran='bulanan' ORDER BY id DESC LIMIT 1",(booking["id"],period))
    existing=cursor.fetchone()
    if existing:
        cursor.execute("SELECT COALESCE(SUM(CASE WHEN status='valid' THEN nominal ELSE 0 END),0) AS paid,"
                       "COALESCE(SUM(CASE WHEN status='menunggu_verifikasi' THEN nominal ELSE 0 END),0) AS pending "
                       "FROM transaksi_pembayarans WHERE pembayaran_id=%s",(existing["id"],))
        payment_totals=cursor.fetchone()
        if (round(float(existing["nominal"] or 0),2)!=round(amount,2)
                and float(existing.get("jumlah_dibayar") or 0)==0
                and float(payment_totals["paid"] or 0)==0 and float(payment_totals["pending"] or 0)==0):
            cursor.execute("UPDATE pembayarans SET nominal=%s,harga_saat_tagihan=%s,updated_at=NOW() WHERE id=%s",
                           (amount,amount,existing["id"]))
        return existing["id"]
    invoice_code="INV-"+period.replace("-","")+"-"+secrets.token_hex(4).upper()
    cursor.execute("INSERT INTO pembayarans(user_id,pemesanan_id,kode_tagihan,kunci_tagihan,harga_saat_tagihan,tanggal_pembayaran,jatuh_tempo,periode_bulan,periode_mulai,periode_selesai,nominal,denda,tipe_pembayaran,metode_pembayaran,status_pembayaran,keterangan,jumlah_dibayar,jumlah_pembayaran_pending,created_at,updated_at) VALUES(%s,%s,%s,%s,%s,CURDATE(),%s,%s,%s,%s,%s,%s,'bulanan','transfer','belum_bayar',%s,0,0,NOW(),NOW())",(booking["user_id"],booking["id"],invoice_code,f"{booking['user_id']}:{period}",amount,due.isoformat(),period,start.isoformat(),end.isoformat(),amount,late_fee,f"Tagihan sewa Kamar {room['no_kamar']} periode {period}"))
    invoice_id=cursor.lastrowid
    notice=f"Tagihan baru {invoice_code} untuk {booking.get('name') or 'penghuni'}, kamar {room['no_kamar']}, periode {period} sebesar Rp {amount:,.0f}. Jatuh tempo {due.isoformat()}."
    cursor.execute("SELECT id FROM users WHERE role='admin'")
    notify_ids={booking["user_id"],*(row["id"] for row in cursor.fetchall())}
    for notify_id in notify_ids:
        dedupe=f"invoice-created:{invoice_id}:{notify_id}"
        cursor.execute("SELECT id FROM notifications WHERE user_id=%s AND deduplication_key=%s LIMIT 1",(notify_id,dedupe))
        if not cursor.fetchone():
            cursor.execute("INSERT INTO notifications(user_id,type,message,`read`,reference_type,reference_id,deduplication_key,created_at,updated_at) VALUES(%s,'tagihan_baru',%s,0,'pembayaran',%s,%s,NOW(),NOW())",(notify_id,notice,invoice_id,dedupe))
    return invoice_id


def submit_pending_payment(cursor, user_id, invoice_id, amount, proof_path, request_key, note, payment_method="transfer"):
    if payment_method not in {"transfer", "tunai"}:
        raise ValueError("Metode pembayaran harus transfer atau tunai.")
    if payment_method == "transfer" and not proof_path:
        raise ValueError("Unggah bukti transfer terlebih dahulu.")
    cursor.execute("SELECT * FROM pembayarans WHERE id=%s FOR UPDATE",(invoice_id,)); invoice=cursor.fetchone()
    if not invoice or int(invoice["user_id"])!=int(user_id): raise ValueError("Tagihan tidak ditemukan atau bukan milik akun ini.")
    cursor.execute("SELECT id,pembayaran_id,user_id,bukti_pembayaran FROM transaksi_pembayarans WHERE request_key=%s LIMIT 1",(request_key,)); existing=cursor.fetchone()
    if existing:
        if int(existing["pembayaran_id"])!=int(invoice_id) or int(existing["user_id"])!=int(user_id): raise ValueError("Kunci transaksi sudah digunakan.")
        return existing["id"]
    cursor.execute("SELECT COALESCE(SUM(nominal),0) AS paid FROM transaksi_pembayarans WHERE pembayaran_id=%s AND status='valid'",(invoice_id,)); paid=float(cursor.fetchone()["paid"] or 0)
    cursor.execute("SELECT COALESCE(SUM(nominal),0) AS pending FROM transaksi_pembayarans WHERE pembayaran_id=%s AND status='menunggu_verifikasi'",(invoice_id,)); pending=float(cursor.fetchone()["pending"] or 0)
    if pending>0: raise ValueError("Masih ada pembayaran yang menunggu verifikasi.")
    try: value=float(amount)
    except (ValueError,TypeError): raise ValueError("Nominal pembayaran tidak valid.")
    if value<=0 or round(value,2)>round(float(invoice["nominal"])-paid,2): raise ValueError("Nominal pembayaran melebihi sisa tagihan.")
    code="TRX-"+secrets.token_hex(12).upper()
    cursor.execute("INSERT INTO transaksi_pembayarans(pembayaran_id,user_id,kode_transaksi,nominal,tanggal_pembayaran,metode_pembayaran,catatan,bukti_pembayaran,status,request_key,created_at,updated_at) VALUES(%s,%s,%s,%s,CURDATE(),%s,%s,%s,'menunggu_verifikasi',%s,NOW(),NOW())",(invoice_id,user_id,code,value,payment_method,note,proof_path,request_key))
    transaction_id=cursor.lastrowid
    new_status="menunggu_verifikasi" if pending+value>0 else ("belum_lunas" if paid>0 else "belum_bayar")
    cursor.execute("UPDATE pembayarans SET jumlah_pembayaran_pending=%s,status_pembayaran=%s,bukti_pembayaran=%s,updated_at=NOW() WHERE id=%s",(value,new_status,proof_path,invoice_id))
    cursor.execute("SELECT id FROM users WHERE role='admin' ORDER BY id LIMIT 1"); admin=cursor.fetchone()
    if admin: cursor.execute("INSERT INTO notifications(user_id,type,message,`read`,created_at,updated_at) VALUES(%s,'pembayaran_menunggu_verifikasi',%s,0,NOW(),NOW())",(admin["id"],f"Pembayaran {code} menunggu verifikasi."))
    return transaction_id


def save_payment_proof(upload):
    if not upload or upload.get("field")!="bukti_pembayaran" or upload.get("type") not in {"image/jpeg","image/png"}:
        raise ValueError("Bukti harus berupa gambar JPG atau PNG.")
    if len(upload["data"])>2*1024*1024: raise ValueError("Ukuran bukti pembayaran maksimal 2 MB.")
    suffix=Path(upload["name"]).suffix.lower()
    if suffix not in {".jpg",".jpeg",".png"}: raise ValueError("Format gambar tidak didukung.")
    relative=f"pembayaran/transaksi/{secrets.token_hex(16)}{suffix}"
    target=PROJECT_ROOT/"public"/"storage"/relative;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(upload["data"])
    return relative


def admin_required(start_response, user, session_cookie):
    if not user:
        return redirect(start_response, "/login", session_cookie)
    if user.get("role") != "admin":
        return redirect(start_response, "/tenant/dashboard", session_cookie)
    return None


def admin_rating_routes(environ, start_response, path, method, session, session_cookie):
    """Moderasi ulasan dan rating kamar oleh admin."""
    if path != "/admin/rating":
        return None
    user = session.get("user")
    denied = admin_required(start_response, user, session_cookie)
    if denied:
        return denied
    try:
        with connect() as db, db.cursor() as cursor:
            if method == "POST":
                data = form_data(environ)
                if not csrf_valid(data, session):
                    return send(start_response, "Formulir kedaluwarsa.", "400 Bad Request")
                try:
                    rating_id = int(data.get("rating_id", "0"))
                except ValueError:
                    rating_id = 0
                status = data.get("status", "")
                if rating_id < 1 or status not in {"ditampilkan", "disembunyikan"}:
                    flash(session, "Pilihan moderasi rating tidak valid.", "error")
                else:
                    cursor.execute("UPDATE ratings SET status=%s,updated_at=NOW() WHERE id=%s", (status, rating_id))
                    db.commit()
                    flash(session, "Ulasan diperbarui: " + ("ditampilkan di katalog." if status == "ditampilkan" else "disembunyikan dari katalog."))
                return redirect(start_response, "/admin/rating", session_cookie)
            if method != "GET":
                return send(start_response, "Metode tidak didukung.", "405 Method Not Allowed")
            cursor.execute("SELECT r.id,r.rating,r.ulasan,r.status,r.created_at,u.name AS user_name,k.no_kamar "
                           "FROM ratings r JOIN users u ON u.id=r.user_id JOIN kamars k ON k.id=r.kamar_id "
                           "ORDER BY r.id DESC LIMIT 300")
            ratings = cursor.fetchall()
        return render(start_response, "admin_ratings.html", user=user, csrf=session["csrf"],
                      active="/admin/rating", ratings=ratings, flash=session.pop("flash", None),
                      response_headers=session_cookie)
    except Exception as error:
        print(f"Admin rating error: {error}")
        return render(start_response, "message.html", title="Rating belum tersedia",
                      message="Jalankan python python_backend/upgrade_database.py --apply untuk menambahkan struktur moderasi rating, lalu muat ulang halaman.",
                      response_headers=session_cookie)


def room_form(start_response, session, room=None, errors=None, old=None, session_cookie=None):
    return render(start_response, "admin_room_form.html", user=session.get("user"), csrf=session["csrf"], active="/admin/kamar",
                  room=room, errors=errors or [], old=old or {}, flash=session.pop("flash", None),
                  response_headers=session_cookie)


def admin_rooms(environ, start_response, path, method, session, session_cookie):
    match = re.fullmatch(r"/(?:admin/)?kamar(?:/(create)|/(\d+)(?:/(edit))?)?", path)
    if not match:
        return None
    user = session.get("user")
    denied = admin_required(start_response, user, session_cookie)
    if denied:
        return denied
    create_action, room_id, edit_action = match.groups()
    action = "create" if create_action else ("edit" if edit_action else None)
    if method == "POST":
        data, upload = request_data(environ)
        if not csrf_valid(data, session):
            return send(start_response, "Formulir kedaluwarsa. Muat ulang halaman.", "400 Bad Request")
        if data.get("_method", "").upper() == "DELETE" and room_id:
            try:
                with connect() as db, db.cursor() as cursor:
                    cursor.execute("SELECT id FROM pemesanans WHERE kamar_id=%s LIMIT 1", (room_id,))
                    if cursor.fetchone():
                        flash(session, "Kamar yang memiliki riwayat pemesanan tidak dapat dihapus.", "error")
                    else:
                        cursor.execute("DELETE FROM kamars WHERE id=%s", (room_id,))
                        db.commit()
                        flash(session, "Data kamar berhasil dihapus.")
            except Exception as error:
                print(f"Delete room error: {error}")
                flash(session, "Kamar gagal dihapus karena masih memiliki data terkait.", "error")
            return redirect(start_response, "/admin/kamar", session_cookie)
        if action in {None, "edit"}:
            return save_room(start_response, session, room_id, data, upload, session_cookie)

    if action == "create" and method == "GET":
        return room_form(start_response, session, session_cookie=session_cookie)
    if action == "edit" and room_id and method == "GET":
        try:
            with connect() as db, db.cursor() as cursor:
                cursor.execute("SELECT * FROM kamars WHERE id=%s", (room_id,))
                room = cursor.fetchone()
        except Exception as error:
            print(f"Room edit read error: {error}")
            return render(start_response, "message.html", title="Data kamar belum tersedia", message="Pastikan MySQL aktif dan database db_dkost dapat diakses.", response_headers=session_cookie)
        if not room:
            return send(start_response, "Kamar tidak ditemukan.", "404 Not Found")
        return room_form(start_response, session, room=room, session_cookie=session_cookie)
    if room_id and method == "GET":
        try:
            with connect() as db, db.cursor() as cursor:
                cursor.execute("SELECT k.*, (SELECT COUNT(*) FROM pemesanans p WHERE p.kamar_id=k.id) AS total_pemesanan FROM kamars k WHERE k.id=%s", (room_id,))
                room = cursor.fetchone()
                cursor.execute("SELECT p.id,p.status_pemesanan,p.tanggal_masuk,p.tanggal_keluar,u.name FROM pemesanans p JOIN users u ON u.id=p.user_id WHERE p.kamar_id=%s ORDER BY p.id DESC LIMIT 20", (room_id,))
                bookings = cursor.fetchall()
        except Exception as error:
            print(f"Room detail read error: {error}")
            return render(start_response, "message.html", title="Detail kamar belum tersedia", message="Pastikan MySQL aktif dan database db_dkost dapat diakses.", response_headers=session_cookie)
        if not room:
            return send(start_response, "Kamar tidak ditemukan.", "404 Not Found")
        return render(start_response, "admin_room_detail.html", user=user, csrf=session["csrf"], active="/admin/kamar",
                      room=room, bookings=bookings, response_headers=session_cookie)
    if path in {"/admin/kamar", "/kamar"} and method == "GET":
        query = parse_qs(environ.get("QUERY_STRING", ""))
        q = query.get("q", [""])[0].strip()
        status = query.get("status", [""])[0]
        conditions, params = [], []
        if q:
            conditions.append("(no_kamar LIKE %s OR fasilitas LIKE %s)")
            params.extend([f"%{q}%", f"%{q}%"])
        if status in {"tersedia", "terisi", "pending", "maintenance"}:
            conditions.append("status=%s")
            params.append(status)
        order = "id DESC"
        if query.get("harga_sort", [""])[0] in {"asc", "desc"}:
            order = "harga " + query["harga_sort"][0].upper()
        elif query.get("nomor_sort", [""])[0] in {"asc", "desc"}:
            order = "no_kamar " + query["nomor_sort"][0].upper()
        sql = "SELECT id,no_kamar,harga,fasilitas,deskripsi,status,foto FROM kamars"
        if conditions:
            sql += " WHERE " + " AND ".join(conditions)
        sql += " ORDER BY " + order + " LIMIT 100"
        try:
            with connect() as db, db.cursor() as cursor:
                cursor.execute(sql, params)
                rooms = cursor.fetchall()
        except Exception as error:
            print(f"Room list read error: {error}")
            return render(start_response, "message.html", title="Data kamar belum tersedia", message="Pastikan MySQL aktif dan database db_dkost dapat diakses.", response_headers=session_cookie)
        return render(start_response, "admin_rooms.html", rooms=rooms, user=user, csrf=session["csrf"], active="/admin/kamar",
                      query={key: value[0] for key, value in query.items()}, flash=session.pop("flash", None),
                      response_headers=session_cookie)
    return None


def save_room(start_response, session, room_id, data, upload, session_cookie):
    no_kamar = data.get("no_kamar", "").strip()
    harga = data.get("harga", "").strip()
    fasilitas = data.get("fasilitas", "").strip()
    deskripsi = data.get("deskripsi", "").strip()
    status = data.get("status", "")
    errors = []
    if not no_kamar or len(no_kamar) > 255: errors.append("Nomor kamar wajib diisi (maksimal 255 karakter).")
    try:
        harga_value = float(harga)
        if harga_value < 0: raise ValueError
    except ValueError:
        errors.append("Harga harus berupa angka nol atau lebih.")
        harga_value = 0
    floor_match = re.match(r"^L([12])[- ]", no_kamar.upper())
    if floor_match:
        expected_price = 625000 if floor_match.group(1) == "1" else 650000
        if harga_value != expected_price:
            errors.append(f"Harga kamar lantai {floor_match.group(1)} harus Rp {expected_price:,.0f} per bulan.")
    if not fasilitas: errors.append("Fasilitas wajib diisi.")
    if status not in {"tersedia", "terisi", "pending", "maintenance"}: errors.append("Status kamar tidak valid.")
    try:
        if errors:
            room = None
            if room_id:
                with connect() as db, db.cursor() as cursor:
                    cursor.execute("SELECT * FROM kamars WHERE id=%s", (room_id,)); room = cursor.fetchone()
            return room_form(start_response, session, room, errors, data, session_cookie)
        photo = save_room_photo(upload)
        with connect() as db, db.cursor() as cursor:
            cursor.execute("SELECT id FROM kamars WHERE no_kamar=%s AND id<>%s LIMIT 1", (no_kamar, int(room_id or 0)))
            if cursor.fetchone():
                return room_form(start_response, session, errors=["Nomor kamar sudah digunakan."], old=data, session_cookie=session_cookie)
            if room_id:
                cursor.execute("SELECT foto FROM kamars WHERE id=%s", (room_id,)); previous = cursor.fetchone()
                if not previous: return send(start_response, "Kamar tidak ditemukan.", "404 Not Found")
                if photo:
                    cursor.execute("UPDATE kamars SET no_kamar=%s,harga=%s,fasilitas=%s,deskripsi=%s,status=%s,foto=%s,updated_at=NOW() WHERE id=%s", (no_kamar,harga_value,fasilitas,deskripsi,status,photo,room_id))
                else:
                    cursor.execute("UPDATE kamars SET no_kamar=%s,harga=%s,fasilitas=%s,deskripsi=%s,status=%s,updated_at=NOW() WHERE id=%s", (no_kamar,harga_value,fasilitas,deskripsi,status,room_id))
                if photo and previous.get("foto"):
                    old_path = (PROJECT_ROOT / "public" / "storage" / previous["foto"]).resolve()
                    storage_root = (PROJECT_ROOT / "public" / "storage").resolve()
                    if storage_root in old_path.parents and old_path.is_file(): old_path.unlink()
                flash(session, "Data kamar berhasil diperbarui.")
            else:
                cursor.execute("INSERT INTO kamars (no_kamar,harga,fasilitas,deskripsi,status,foto,created_at,updated_at) VALUES (%s,%s,%s,%s,%s,%s,NOW(),NOW())", (no_kamar,harga_value,fasilitas,deskripsi,status,photo))
                flash(session, "Kamar berhasil ditambahkan dan langsung tampil di katalog publik.")
            db.commit()
        return redirect(start_response, "/admin/kamar", session_cookie)
    except Exception as error:
        print(f"Save room error: {error}")
        return room_form(start_response, session, errors=[str(error) if isinstance(error, ValueError) else "Gagal menyimpan kamar. Periksa koneksi dan struktur database."], old=data, session_cookie=session_cookie)


def kiosk_routes(environ, start_response, path, method, session, session_cookie):
    user = session.get("user")
    if path.startswith("/admin/kios"):
        denied = admin_required(start_response, user, session_cookie)
        if denied: return denied
    elif path.startswith("/tenant/kios"):
        if not user: return redirect(start_response, "/login", session_cookie)
        if user.get("role") != "penyewa": return redirect(start_response, "/admin/kios", session_cookie)
    else:
        return None
    try:
        with connect() as db:
            ensure_kiosk_tables(db)
            db.commit()
            with db.cursor() as cursor:
                if path == "/admin/kios" and method == "GET":
                    cursor.execute("SELECT * FROM kios_items ORDER BY id DESC")
                    items = cursor.fetchall()
                    cursor.execute("SELECT o.*,u.name AS user_name,i.nama AS item_name FROM kios_orders o JOIN users u ON u.id=o.user_id JOIN kios_items i ON i.id=o.kios_item_id ORDER BY o.id DESC LIMIT 100")
                    orders = cursor.fetchall()
                    return render(start_response, "admin_kiosk.html", user=user, csrf=session["csrf"], active="/admin/kios", items=items, orders=orders,
                                  flash=session.pop("flash", None), response_headers=session_cookie)
                order_action = re.fullmatch(r"/admin/kios/pesanan/(\d+)", path)
                if method == "POST" and order_action:
                    data=form_data(environ)
                    if not csrf_valid(data,session): return send(start_response,"Formulir kedaluwarsa.","400 Bad Request")
                    state=data.get("status","")
                    reason=data.get("alasan","").strip()
                    if state not in {"disetujui","ditolak","selesai"} or (state=="ditolak" and not reason):
                        flash(session,"Pilih keputusan dan tulis alasan jika menolak pesanan.","error")
                        return redirect(start_response,"/admin/kios",session_cookie)
                    cursor.execute("SELECT user_id,group_key FROM kios_orders WHERE id=%s FOR UPDATE",(order_action.group(1),))
                    order=cursor.fetchone()
                    if not order:
                        flash(session,"Pesanan kios tidak ditemukan.","error")
                    else:
                        if order.get("group_key"):
                            cursor.execute("UPDATE kios_orders SET status=%s,updated_at=NOW() WHERE group_key=%s AND status IN ('baru','menunggu_persetujuan','disetujui')",(state,order["group_key"]))
                        else:
                            cursor.execute("UPDATE kios_orders SET status=%s,updated_at=NOW() WHERE id=%s",(state,order_action.group(1)))
                        message={"disetujui":"Pesanan kios Anda disetujui admin.","ditolak":"Pesanan kios Anda ditolak admin: "+reason,"selesai":"Pesanan kios Anda selesai."}[state]
                        cursor.execute("INSERT INTO notifications(user_id,type,message,`read`,created_at,updated_at) VALUES(%s,'status_pesanan_kios',%s,0,NOW(),NOW())",(order["user_id"],message))
                        db.commit()
                        flash(session,"Status pesanan dan notifikasi penghuni berhasil diperbarui.")
                    return redirect(start_response,"/admin/kios",session_cookie)
                if path == "/tenant/kios" and method == "GET":
                    cursor.execute("SELECT id,nama,deskripsi,gambar,harga FROM kios_items WHERE aktif=1 ORDER BY id DESC")
                    items=cursor.fetchall()
                    cursor.execute("SELECT 1 FROM pemesanans WHERE user_id=%s AND status_pemesanan IN ('aktif','berjalan') LIMIT 1", (user["id"],))
                    has_room=bool(cursor.fetchone())
                    cursor.execute("SELECT o.*,i.nama AS item_name FROM kios_orders o JOIN kios_items i ON i.id=o.kios_item_id WHERE o.user_id=%s ORDER BY o.id DESC LIMIT 30",(user["id"],))
                    orders=cursor.fetchall()
                    return render(start_response, "tenant_kiosk.html", user=user, csrf=session["csrf"], items=items, orders=orders, has_room=has_room,
                                  flash=session.pop("flash", None), response_headers=session_cookie)
                if path == "/tenant/kios/pesan" and method == "POST":
                    data,upload=request_data(environ)
                    if not csrf_valid(data,session): return send(start_response,"Formulir kedaluwarsa.","400 Bad Request")
                    selected=[]
                    try:
                        for key,value in data.items():
                            if key.startswith("pilih_") and value in {"1","on","true"}:
                                item_id=int(key.removeprefix("pilih_"));quantity=int(data.get(f"jumlah_{item_id}","1"))
                                if not 1<=quantity<=50: raise ValueError
                                selected.append((item_id,quantity))
                    except ValueError:
                        flash(session,"Pilih barang dengan jumlah 1 sampai 50.","error")
                        return redirect(start_response,"/tenant/kios",session_cookie)
                    if not selected:
                        flash(session,"Pilih minimal satu barang dan tentukan jumlahnya.","error")
                        return redirect(start_response,"/tenant/kios",session_cookie)
                    payment_method=data.get("metode_pembayaran","")
                    if payment_method not in {"transfer","tunai"}:
                        flash(session,"Pilih pembayaran transfer atau tunai.","error")
                        return redirect(start_response,"/tenant/kios",session_cookie)
                    cursor.execute("SELECT 1 FROM pemesanans WHERE user_id=%s AND status_pemesanan IN ('aktif','berjalan') LIMIT 1",(user["id"],))
                    if not cursor.fetchone():
                        flash(session,"Pemesanan kios hanya tersedia bagi penghuni dengan kamar aktif.","error")
                        return redirect(start_response,"/tenant/kios",session_cookie)
                    placeholders=','.join(['%s']*len(selected))
                    cursor.execute(f"SELECT id,nama,harga FROM kios_items WHERE aktif=1 AND id IN ({placeholders})",[item_id for item_id,_ in selected])
                    items_by_id={int(row["id"]):row for row in cursor.fetchall()}
                    if len(items_by_id)!=len(selected):
                        flash(session,"Ada barang yang sudah tidak tersedia. Periksa kembali keranjang.","error")
                        return redirect(start_response,"/tenant/kios",session_cookie)
                    proof=save_payment_proof(upload) if payment_method=="transfer" else None
                    if payment_method=="transfer" and not proof:
                        flash(session,"Untuk transfer, unggah satu bukti pembayaran untuk seluruh keranjang.","error")
                        return redirect(start_response,"/tenant/kios",session_cookie)
                    group_key=secrets.token_hex(16)
                    total=0
                    for item_id,quantity in selected:
                        item=items_by_id[item_id];total+=float(item["harga"])*quantity
                        cursor.execute("INSERT INTO kios_orders(user_id,kios_item_id,jumlah,harga_satuan,metode_pembayaran,bukti_pembayaran,status,group_key,created_at,updated_at) VALUES(%s,%s,%s,%s,%s,%s,'baru',%s,NOW(),NOW())",(user["id"],item_id,quantity,item["harga"],payment_method,proof,group_key))
                    cursor.execute("SELECT id FROM users WHERE role='admin'")
                    description=', '.join(f"{quantity}x {items_by_id[item_id]['nama']}" for item_id,quantity in selected)
                    for admin in cursor.fetchall():
                        cursor.execute("INSERT INTO notifications(user_id,type,message,`read`,created_at,updated_at) VALUES(%s,'pesanan_kios_baru',%s,0,NOW(),NOW())",(admin["id"],f"{user['name']} memesan {description}. Total Rp {total:,.0f}; kelompok {group_key[:8]}. Periksa dan putuskan seluruh pesanan."))
                    db.commit();flash(session,f"Keranjang terkirim ({len(selected)} jenis barang). Total Rp {total:,.0f}; menunggu persetujuan admin.")
                    return redirect(start_response,"/tenant/kios",session_cookie)
                item_match = re.fullmatch(r"/admin/kios(?:/(\d+))?", path)
                if method == "POST" and item_match:
                    item_id=item_match.group(1)
                    data,upload=request_data(environ)
                    if not csrf_valid(data,session): return send(start_response,"Formulir kedaluwarsa.","400 Bad Request")
                    method_override=data.get("_method","").upper()
                    if method_override == "DELETE" and item_id:
                        cursor.execute("UPDATE kios_items SET aktif=0,updated_at=NOW() WHERE id=%s",(item_id,)); db.commit()
                        flash(session,"Barang kios dinonaktifkan.")
                        return redirect(start_response,"/admin/kios",session_cookie)
                    name=data.get("nama","").strip()
                    desc=data.get("deskripsi","").strip()
                    try: price=float(data.get("harga","")); assert price>=0
                    except (ValueError,AssertionError): price=-1
                    if not name or len(name)>150 or price<0:
                        flash(session,"Nama barang dan harga yang valid wajib diisi.","error")
                        return redirect(start_response,"/admin/kios",session_cookie)
                    photo=save_kiosk_photo(upload)
                    active=1 if data.get("aktif") in {"1","on","true"} else 0
                    if item_id:
                        if photo:
                            cursor.execute("UPDATE kios_items SET nama=%s,deskripsi=%s,gambar=%s,harga=%s,aktif=%s,updated_at=NOW() WHERE id=%s",(name,desc,photo,price,active,item_id))
                        else:
                            cursor.execute("UPDATE kios_items SET nama=%s,deskripsi=%s,harga=%s,aktif=%s,updated_at=NOW() WHERE id=%s",(name,desc,price,active,item_id))
                        flash(session,"Barang berhasil diperbarui.")
                    else:
                        cursor.execute("INSERT INTO kios_items(nama,deskripsi,gambar,harga,aktif,created_at,updated_at) VALUES(%s,%s,%s,%s,%s,NOW(),NOW())",(name,desc,photo,price,active))
                        flash(session,"Barang berhasil ditambahkan ke kios.")
                    db.commit()
                    return redirect(start_response,"/admin/kios",session_cookie)
                order_match=re.fullmatch(r"/tenant/kios/(\d+)/pesan",path)
                if method == "POST" and order_match:
                    data,upload=request_data(environ)
                    if not csrf_valid(data,session): return send(start_response,"Formulir kedaluwarsa.","400 Bad Request")
                    try: quantity=int(data.get("jumlah","0"))
                    except ValueError: quantity=0
                    if not 1<=quantity<=50:
                        flash(session,"Jumlah pesanan harus antara 1 sampai 50.","error")
                        return redirect(start_response,"/tenant/kios",session_cookie)
                    payment_method=data.get("metode_pembayaran","")
                    if payment_method not in {"transfer","tunai"}:
                        flash(session,"Pilih metode pembayaran transfer atau tunai.","error")
                        return redirect(start_response,"/tenant/kios",session_cookie)
                    proof=save_payment_proof(upload) if payment_method=="transfer" else None
                    if payment_method=="transfer" and not proof:
                        flash(session,"Untuk pembayaran transfer, unggah bukti pembayaran.","error")
                        return redirect(start_response,"/tenant/kios",session_cookie)
                    cursor.execute("SELECT 1 FROM pemesanans WHERE user_id=%s AND status_pemesanan IN ('aktif','berjalan') LIMIT 1",(user["id"],))
                    if not cursor.fetchone():
                        flash(session,"Pemesanan kios hanya tersedia bagi penghuni dengan kamar aktif.","error")
                        return redirect(start_response,"/tenant/kios",session_cookie)
                    cursor.execute("SELECT harga FROM kios_items WHERE id=%s AND aktif=1",(order_match.group(1),)); item=cursor.fetchone()
                    if not item:
                        flash(session,"Barang tidak tersedia.","error")
                        return redirect(start_response,"/tenant/kios",session_cookie)
                    cursor.execute("INSERT INTO kios_orders(user_id,kios_item_id,jumlah,harga_satuan,metode_pembayaran,bukti_pembayaran,status,created_at,updated_at) VALUES(%s,%s,%s,%s,%s,%s,'baru',NOW(),NOW())",(user["id"],order_match.group(1),quantity,item["harga"],payment_method,proof))
                    total=float(item["harga"])*quantity
                    cursor.execute("SELECT id FROM users WHERE role='admin'")
                    for admin in cursor.fetchall():
                        cursor.execute("INSERT INTO notifications(user_id,type,message,`read`,created_at,updated_at) VALUES(%s,'pesanan_kios_baru',%s,0,NOW(),NOW())",(admin["id"],f"{user['name']} memesan {quantity} barang (total Rp {total:,.0f}) melalui kios. Periksa pembayaran dan putuskan pesanan."))
                    db.commit(); flash(session,f"Pesanan terkirim. Total Rp {total:,.0f}. Pesanan menunggu persetujuan admin.")
                    return redirect(start_response,"/tenant/kios",session_cookie)
    except Exception as error:
        print(f"Kiosk error: {error}")
        return render(start_response,"message.html",title="Kios belum siap",message="Koneksi database atau tabel kios belum tersedia. Pastikan database aplikasi sudah tersambung.",response_headers=session_cookie)
    return None


def dashboard_route(start_response, path, user, session, session_cookie):
    expected = "admin" if path == "/admin/dashboard" else "penyewa"
    if not user:
        return redirect(start_response, "/login", session_cookie)
    if user.get("role") != expected:
        return redirect(start_response, "/admin/dashboard" if user.get("role") == "admin" else "/tenant/dashboard", session_cookie)
    try:
        with connect() as db, db.cursor() as cursor:
            if expected == "admin":
                cursor.execute("SELECT COUNT(*) AS total, SUM(status='tersedia') AS available, SUM(status='terisi') AS occupied, SUM(status='pending') AS pending FROM kamars")
                rooms = cursor.fetchone() or {}
                cursor.execute("SELECT COUNT(*) AS total FROM users WHERE role='penyewa'")
                tenants = cursor.fetchone() or {}
                cursor.execute("SELECT COALESCE(SUM(nominal),0) AS total FROM transaksi_pembayarans WHERE status='valid' AND MONTH(tanggal_pembayaran)=MONTH(CURDATE()) AND YEAR(tanggal_pembayaran)=YEAR(CURDATE())")
                income = cursor.fetchone() or {}
                stats = {"rooms": rooms.get("total",0) or 0, "available": rooms.get("available",0) or 0,
                         "occupied": rooms.get("occupied",0) or 0,"pending":rooms.get("pending",0) or 0,
                         "tenants":tenants.get("total",0) or 0,"income":income.get("total",0) or 0}
                cursor.execute("SELECT id,no_kamar,harga,status,foto FROM kamars ORDER BY id DESC LIMIT 6")
                recent_rooms=cursor.fetchall()
                cursor.execute("SELECT id,name,email FROM users WHERE role='penyewa' ORDER BY id DESC LIMIT 5")
                recent_tenants=cursor.fetchall()
                return render(start_response,"admin_dashboard.html",user=user,csrf=session["csrf"],active="/admin/dashboard",stats=stats,
                              recent_rooms=recent_rooms,recent_tenants=recent_tenants,response_headers=session_cookie)
            cursor.execute("SELECT p.id,p.status_pemesanan,p.deposit_status,p.deposit_amount,p.tanggal_masuk,p.tanggal_keluar,k.no_kamar,k.harga,k.foto FROM pemesanans p JOIN kamars k ON k.id=p.kamar_id WHERE p.user_id=%s AND p.status_pemesanan IN ('aktif','berjalan') ORDER BY p.id DESC LIMIT 1", (user["id"],))
            active=cursor.fetchone()
            cursor.execute("SELECT p.id,p.status_pemesanan,p.deposit_status,p.deposit_amount,p.kamar_id,k.no_kamar FROM pemesanans p JOIN kamars k ON k.id=p.kamar_id WHERE p.user_id=%s AND p.status_pemesanan IN ('pending','menunggu_dp','menunggu_deposit','menunggu_checkin','ditolak') ORDER BY p.id DESC LIMIT 1",(user["id"],))
            pending=cursor.fetchone()
            invoice=None
            if active:
                cursor.execute("SELECT id,nominal,jatuh_tempo,status_pembayaran FROM pembayarans WHERE user_id=%s ORDER BY jatuh_tempo DESC LIMIT 1",(user["id"],))
                invoice=cursor.fetchone()
            cursor.execute("SELECT id,no_kamar,harga,foto,fasilitas FROM kamars WHERE status='tersedia' ORDER BY id DESC LIMIT 6")
            available=cursor.fetchall()
            return render(start_response,"tenant_dashboard.html",user=user,csrf=session["csrf"],active=active,pending=pending,invoice=invoice,
                          available=available,has_room=bool(active),response_headers=session_cookie)
    except Exception as error:
        print(f"Dashboard query error: {error}")
        return render(start_response,"message.html",title="Dashboard belum siap",message="Data dashboard belum dapat dibaca. Pastikan tabel database dari migrasi aplikasi tersedia.",response_headers=session_cookie)


def complaint_routes(environ,start_response,path,method,session,session_cookie):
    user=session.get("user")
    is_admin=path in {"/admin/keluhan","/keluhan-admin"} or path.startswith("/admin/keluhan/") or path.startswith("/keluhan-admin/")
    is_tenant=path=="/tenant/keluhan"
    if not (is_admin or is_tenant): return None
    denied=admin_required(start_response,user,session_cookie) if is_admin else (redirect(start_response,"/login",session_cookie) if not user else (redirect(start_response,"/admin/dashboard",session_cookie) if user.get("role")!="penyewa" else None))
    if denied: return denied
    try:
        with connect() as db, db.cursor() as cursor:
            ensure_complaint_schema(db)
            db.commit()
            if is_tenant and method=="GET":
                cursor.execute("SELECT 1 FROM pemesanans WHERE user_id=%s AND status_pemesanan IN ('aktif','berjalan') LIMIT 1",(user["id"],)); has_room=bool(cursor.fetchone())
                cursor.execute("SELECT * FROM keluhans WHERE user_id=%s ORDER BY id DESC",(user["id"],)); complaints=cursor.fetchall()
                return render(start_response,"tenant_complaints.html",user=user,csrf=session["csrf"],has_room=has_room,complaints=complaints,flash=session.pop("flash",None),response_headers=session_cookie)
            if is_tenant and method=="POST":
                data,upload=request_data(environ)
                if not csrf_valid(data,session): return send(start_response,"Formulir kedaluwarsa.","400 Bad Request")
                title=data.get("judul","").strip(); description=data.get("deskripsi","").strip()
                if not title or len(title)>255 or not description:
                    flash(session,"Judul dan detail keluhan wajib diisi.","error"); return redirect(start_response,"/tenant/keluhan",session_cookie)
                cursor.execute("SELECT 1 FROM pemesanans WHERE user_id=%s AND status_pemesanan IN ('aktif','berjalan') LIMIT 1",(user["id"],))
                if not cursor.fetchone():
                    flash(session,"Anda perlu memiliki kamar aktif untuk mengirim keluhan.","error"); return redirect(start_response,"/tenant/keluhan",session_cookie)
                photo=save_complaint_photo(upload)
                cursor.execute("INSERT INTO keluhans(user_id,judul,deskripsi,foto,status,created_at,updated_at) VALUES(%s,%s,%s,%s,'pending',NOW(),NOW())",(user["id"],title,description,photo)); db.commit()
                flash(session,"Keluhan berhasil dikirim. Admin dapat memperbarui status dan memberi tanggapan."); return redirect(start_response,"/tenant/keluhan",session_cookie)
            if is_admin and method=="GET":
                query=parse_qs(environ.get("QUERY_STRING","")); search=query.get("q",[""])[0].strip(); status=query.get("status",[""])[0]
                sql="SELECT k.*,u.name AS user_name FROM keluhans k JOIN users u ON u.id=k.user_id"; clauses=[]; args=[]
                if search: clauses.append("(k.judul LIKE %s OR k.deskripsi LIKE %s OR u.name LIKE %s)"); args.extend([f"%{search}%"]*3)
                if status in {"pending","proses","selesai"}: clauses.append("k.status=%s"); args.append(status)
                if clauses: sql+=" WHERE "+" AND ".join(clauses)
                sql+=" ORDER BY k.id DESC LIMIT 100"; cursor.execute(sql,args); complaints=cursor.fetchall()
                cursor.execute("SELECT SUM(status='pending') AS pending,SUM(status='selesai') AS done FROM keluhans"); counts=cursor.fetchone() or {}
                return render(start_response,"admin_complaints.html",user=user,csrf=session["csrf"],active="/admin/keluhan",complaints=complaints,counts=counts,query={key:value[0] for key,value in query.items()},flash=session.pop("flash",None),response_headers=session_cookie)
            match=re.fullmatch(r"/(?:admin/)?keluhan(?:-admin)?/(\d+)",path)
            if is_admin and method=="POST" and match:
                data=form_data(environ)
                if not csrf_valid(data,session): return send(start_response,"Formulir kedaluwarsa.","400 Bad Request")
                if data.get("_method","").upper()=="DELETE":
                    cursor.execute("DELETE FROM keluhans WHERE id=%s",(match.group(1),)); db.commit(); flash(session,"Keluhan dihapus.")
                else:
                    state=data.get("status",""); reply=data.get("pesan_admin","").strip()
                    if state not in {"pending","proses","selesai"} or not reply or len(reply)>1000:
                        flash(session,"Pilih status dan isi tanggapan (maksimal 1.000 karakter).","error"); return redirect(start_response,"/admin/keluhan",session_cookie)
                    cursor.execute("SELECT user_id,judul FROM keluhans WHERE id=%s",(match.group(1),)); complaint=cursor.fetchone()
                    if not complaint: return send(start_response,"Keluhan tidak ditemukan.","404 Not Found")
                    cursor.execute("UPDATE keluhans SET status=%s,tanggapan_admin=%s,updated_at=NOW() WHERE id=%s",(state,reply,match.group(1)))
                    status_label={"pending":"Menunggu ditangani","proses":"Sedang diproses","selesai":"Selesai ditangani"}[state]
                    cursor.execute("INSERT INTO notifications(user_id,type,message,`read`,created_at,updated_at) VALUES(%s,'pembaruan_keluhan',%s,0,NOW(),NOW())",(complaint["user_id"],f"Pembaruan keluhan \"{complaint['judul']}\": {status_label}. Pesan admin: {reply}"))
                    db.commit(); flash(session,"Status dan tanggapan terkirim kepada penghuni.")
                return redirect(start_response,"/admin/keluhan",session_cookie)
    except Exception as error:
        print(f"Complaint error: {error}")
        return render(start_response,"message.html",title="Keluhan belum tersedia",message="Database keluhan belum lengkap atau MySQL belum tersambung.",response_headers=session_cookie)
    return None


def tenant_admin_routes(environ,start_response,path,method,session,session_cookie):
    if not (path=="/admin/penghuni" or path.startswith("/admin/penghuni/") or path=="/penghuni" or path.startswith("/penghuni/")):
        return None
    user=session.get("user")
    denied=admin_required(start_response,user,session_cookie)
    if denied: return denied
    root="/penghuni" if path=="/penghuni" or path.startswith("/penghuni/") else "/admin/penghuni"
    match=re.fullmatch(r"/(?:admin/)?penghuni(?:/(\d+))?(?:/(create|edit|checkout))?",path)
    if not match: return None
    tenant_id,action=match.groups()
    try:
        with connect() as db, db.cursor() as cursor:
            if method=="GET" and path in {"/admin/penghuni","/penghuni"}:
                query=parse_qs(environ.get("QUERY_STRING","")); search=query.get("q",[""])[0].strip(); status=query.get("status",[""])[0]
                sql="SELECT u.id,u.name,u.email,u.no_hp,EXISTS(SELECT 1 FROM pemesanans p WHERE p.user_id=u.id AND p.status_pemesanan IN ('aktif','berjalan')) AS aktif,(SELECT k.no_kamar FROM pemesanans p JOIN kamars k ON k.id=p.kamar_id WHERE p.user_id=u.id AND p.status_pemesanan IN ('aktif','berjalan') ORDER BY p.id DESC LIMIT 1) AS no_kamar FROM users u WHERE u.role='penyewa'"; args=[]
                if search: sql+=" AND (u.name LIKE %s OR u.email LIKE %s OR u.no_hp LIKE %s)"; args.extend([f"%{search}%"]*3)
                if status=="aktif": sql+=" AND EXISTS(SELECT 1 FROM pemesanans p WHERE p.user_id=u.id AND p.status_pemesanan IN ('aktif','berjalan'))"
                if status=="non": sql+=" AND NOT EXISTS(SELECT 1 FROM pemesanans p WHERE p.user_id=u.id AND p.status_pemesanan IN ('aktif','berjalan'))"
                sql+=" ORDER BY u.id DESC LIMIT 100"; cursor.execute(sql,args); tenants=cursor.fetchall()
                return render(start_response,"admin_tenants.html",user=user,csrf=session["csrf"],active="/admin/penghuni",tenants=tenants,query={k:v[0] for k,v in query.items()},flash=session.pop("flash",None),root=root,response_headers=session_cookie)
            if action=="create" and method=="GET":
                return render(start_response,"admin_tenant_form.html",user=user,csrf=session["csrf"],active="/admin/penghuni",tenant=None,errors=[],old={},response_headers=session_cookie)
            if action=="edit" and tenant_id and method=="GET":
                cursor.execute("SELECT id,name,email,no_hp FROM users WHERE id=%s AND role='penyewa'",(tenant_id,)); tenant=cursor.fetchone()
                if not tenant: return send(start_response,"Penghuni tidak ditemukan.","404 Not Found")
                return render(start_response,"admin_tenant_form.html",user=user,csrf=session["csrf"],active="/admin/penghuni",tenant=tenant,errors=[],old={},response_headers=session_cookie)
            data=form_data(environ) if method=="POST" else {}
            override=data.get("_method","").upper()
            if method=="POST" and not csrf_valid(data,session): return send(start_response,"Formulir kedaluwarsa.","400 Bad Request")
            if override=="PUT" and action is None and tenant_id:
                name=data.get("name","").strip(); email=data.get("email","").strip().lower(); phone=data.get("no_hp","").strip()
                new_password=data.get("password","")
                cursor.execute("SELECT id FROM users WHERE (email=%s OR no_hp=%s) AND id<>%s LIMIT 1",(email,phone,tenant_id))
                errors=[]
                if not name or len(name)>255: errors.append("Nama wajib diisi.")
                if "@" not in email: errors.append("Email tidak valid.")
                if not phone.isdigit() or not 10<=len(phone)<=15: errors.append("Nomor HP harus terdiri dari 10 sampai 15 angka.")
                if new_password and (len(new_password)<8 or not any(c.isupper() for c in new_password) or not any(c.islower() for c in new_password) or not any(c.isdigit() for c in new_password)):
                    errors.append("Kata sandi baru minimal 8 karakter dan harus berisi huruf besar, huruf kecil, serta angka.")
                if cursor.fetchone(): errors.append("Email atau nomor HP sudah digunakan.")
                if errors:
                    cursor.execute("SELECT id,name,email,no_hp FROM users WHERE id=%s AND role='penyewa'",(tenant_id,)); tenant=cursor.fetchone()
                    return render(start_response,"admin_tenant_form.html",user=user,csrf=session["csrf"],active="/admin/penghuni",tenant=tenant,errors=errors,old=data,response_headers=session_cookie)
                if new_password:
                    password_hash=bcrypt.hashpw(new_password.encode(),bcrypt.gensalt()).decode().replace("$2b$","$2y$",1)
                    cursor.execute("UPDATE users SET name=%s,email=%s,no_hp=%s,password=%s,updated_at=NOW() WHERE id=%s AND role='penyewa'",(name,email,phone,password_hash,tenant_id))
                else:
                    cursor.execute("UPDATE users SET name=%s,email=%s,no_hp=%s,updated_at=NOW() WHERE id=%s AND role='penyewa'",(name,email,phone,tenant_id))
                db.commit(); flash(session,"Email dan data penghuni diperbarui." if new_password else "Data penghuni diperbarui."); return redirect(start_response,root,session_cookie)
            if method=="POST" and path==root:
                name=data.get("name","").strip(); email=data.get("email","").strip().lower(); phone=data.get("no_hp","").strip()
                initial_password=data.get("password","") or "12345678"
                errors=[]
                if not name or len(name)>255: errors.append("Nama wajib diisi.")
                if "@" not in email: errors.append("Email tidak valid.")
                if not phone.isdigit() or not 10<=len(phone)<=15: errors.append("Nomor HP harus terdiri dari 10 sampai 15 angka.")
                if len(initial_password)<8 or not any(c.isupper() for c in initial_password) or not any(c.islower() for c in initial_password) or not any(c.isdigit() for c in initial_password): errors.append("Kata sandi harus minimal 8 karakter dan memuat huruf besar, huruf kecil, serta angka.")
                cursor.execute("SELECT id FROM users WHERE email=%s OR no_hp=%s LIMIT 1",(email,phone))
                if cursor.fetchone(): errors.append("Email atau nomor HP sudah terdaftar.")
                if errors:
                    return render(start_response,"admin_tenant_form.html",user=user,csrf=session["csrf"],active="/admin/penghuni",tenant=None,errors=errors,old=data,response_headers=session_cookie)
                password_hash=bcrypt.hashpw(initial_password.encode(),bcrypt.gensalt()).decode().replace("$2b$","$2y$",1)
                cursor.execute("INSERT INTO users(name,email,no_hp,password,role,created_at,updated_at) VALUES(%s,%s,%s,%s,'penyewa',NOW(),NOW())",(name,email,phone,password_hash)); db.commit(); flash(session,"Akun penghuni dibuat. Kata sandi awal: 12345678."); return redirect(start_response,root,session_cookie)
            if method=="POST" and action=="checkout" and tenant_id:
                cursor.execute("SELECT id,kamar_id FROM pemesanans WHERE user_id=%s AND status_pemesanan='aktif'",(tenant_id,)); active=cursor.fetchall()
                for booking in active:
                    cursor.execute("UPDATE pemesanans SET status_pemesanan='selesai',tanggal_keluar=CURDATE(),deposit_status='dikembalikan',updated_at=NOW() WHERE id=%s",(booking["id"],))
                    cursor.execute("UPDATE kamars SET status='tersedia',updated_at=NOW() WHERE id=%s",(booking["kamar_id"],))
                db.commit(); flash(session,"Check-out selesai. Data penghuni dan riwayat tetap disimpan."); return redirect(start_response,root,session_cookie)
            if override=="DELETE" and tenant_id:
                cursor.execute("SELECT 1 FROM pemesanans WHERE user_id=%s LIMIT 1",(tenant_id,)); has_booking=cursor.fetchone()
                cursor.execute("SELECT 1 FROM pembayarans WHERE user_id=%s LIMIT 1",(tenant_id,)); has_payment=cursor.fetchone()
                if has_booking or has_payment: flash(session,"Penghuni dengan riwayat pemesanan atau keuangan tidak dapat dihapus.","error")
                else: cursor.execute("DELETE FROM users WHERE id=%s AND role='penyewa'",(tenant_id,)); db.commit(); flash(session,"Akun penghuni dihapus.")
                return redirect(start_response,root,session_cookie)
            if tenant_id and method=="GET":
                cursor.execute("SELECT id,name,email,no_hp FROM users WHERE id=%s AND role='penyewa'",(tenant_id,)); tenant=cursor.fetchone()
                if not tenant: return send(start_response,"Penghuni tidak ditemukan.","404 Not Found")
                cursor.execute("SELECT p.*,k.no_kamar,k.harga FROM pemesanans p JOIN kamars k ON k.id=p.kamar_id WHERE p.user_id=%s ORDER BY p.id DESC LIMIT 50",(tenant_id,)); bookings=cursor.fetchall()
                cursor.execute("SELECT * FROM pembayarans WHERE user_id=%s ORDER BY id DESC LIMIT 50",(tenant_id,)); invoices=cursor.fetchall()
                return render(start_response,"admin_tenant_detail.html",user=user,csrf=session["csrf"],active="/admin/penghuni",tenant=tenant,bookings=bookings,invoices=invoices,response_headers=session_cookie)
    except Exception as error:
        print(f"Tenant admin error: {error}")
        return render(start_response,"message.html",title="Data penghuni belum tersedia",message="Periksa koneksi database dan kelengkapan tabel pemesanan/pembayaran.",response_headers=session_cookie)
    return None


def booking_routes(environ,start_response,path,method,session,session_cookie):
    user=session.get("user")
    if path in {"/tenant/kamar","/tenant/kamar/"} and method=="GET":
        if not user:
            return redirect(start_response, "/login", session_cookie)
        if user.get("role") != "penyewa":
            return redirect(start_response, "/admin/dashboard", session_cookie)
        try:
            with connect() as db,db.cursor() as cursor:
                cursor.execute("SELECT id,no_kamar,harga,fasilitas,deskripsi,status,foto FROM kamars WHERE status='tersedia' ORDER BY id DESC")
                rooms=cursor.fetchall()
            return render(start_response,"tenant_rooms.html",rooms=rooms,user=user,csrf=session["csrf"],response_headers=session_cookie)
        except Exception as error:
            print(f"Tenant room list error: {error}")
            return render(start_response,"message.html",title="Katalog kamar belum tersedia",message="Periksa koneksi MySQL dan tabel kamars.",response_headers=session_cookie)
    room_detail=re.fullmatch(r"/tenant/kamar/(\d+)",path)
    if room_detail and method=="GET":
        if not user:return redirect(start_response,"/login",session_cookie)
        if user.get("role")!="penyewa":return redirect(start_response,"/admin/dashboard",session_cookie)
        try:
            with connect() as db,db.cursor() as cursor:
                cursor.execute("SELECT id,no_kamar,harga,fasilitas,deskripsi,status,foto FROM kamars WHERE id=%s",(room_detail.group(1),)); room=cursor.fetchone()
                if room:
                    cursor.execute("SELECT COALESCE(AVG(rating),0) AS average,COUNT(*) AS total FROM ratings WHERE kamar_id=%s AND status='ditampilkan'",(room_detail.group(1),)); rating_stats=cursor.fetchone()
                    cursor.execute("SELECT r.rating,r.ulasan,u.name,r.created_at FROM ratings r JOIN users u ON u.id=r.user_id WHERE r.kamar_id=%s AND r.status='ditampilkan' ORDER BY r.id DESC LIMIT 10",(room_detail.group(1),)); reviews=cursor.fetchall()
            if not room:return send(start_response,"Kamar tidak ditemukan.","404 Not Found")
            return render(start_response,"public_room_detail.html",room=room,user=user,csrf=session["csrf"],tenant_mode=True,rating_stats=rating_stats,reviews=reviews,bathroom_image="kamar-images/terrarosa/kamar-01.jpeg",parking_image="kamar-images/terrarosa/kamar-05.jpeg",maps_url=KOST_MAPS_URL,whatsapp_url=KOST_WHATSAPP_URL,response_headers=session_cookie)
        except Exception as error:
            print(f"Tenant room detail error: {error}")
            return send(start_response,"Data kamar tidak dapat dibaca.","500 Internal Server Error")
    booking_form=re.fullmatch(r"/tenant/booking/(\d+)",path)
    pay_form=re.fullmatch(r"/tenant/booking/(\d+)/payment",path)
    upload_dp=re.fullmatch(r"/tenant/booking/(\d+)/upload-dp",path)
    if booking_form or path=="/tenant/booking/store" or pay_form or upload_dp:
        if not user:return redirect(start_response,"/login",session_cookie)
        if user.get("role")!="penyewa":return redirect(start_response,"/admin/dashboard",session_cookie)
        try:
            with connect() as db,db.cursor() as cursor:
                if booking_form and method=="GET":
                    cursor.execute("SELECT * FROM kamars WHERE id=%s",(booking_form.group(1),)); room=cursor.fetchone()
                    if not room:return send(start_response,"Kamar tidak ditemukan.","404 Not Found")
                    cursor.execute("SELECT COUNT(*) AS total FROM pemesanans WHERE user_id=%s AND status_pemesanan IN ('pending','menunggu_dp','menunggu_deposit','aktif','berjalan')",(user["id"],)); count=cursor.fetchone()["total"]
                    if room["status"]!="tersedia" or count>=2:
                        flash(session,"Kamar tidak tersedia atau batas dua pemesanan aktif sudah tercapai.","error")
                        return redirect(start_response,"/tenant/kamar",session_cookie)
                    return render(start_response,"booking_form.html",user=user,csrf=session["csrf"],room=room,today=date.today().isoformat(),flash=session.pop("flash",None),response_headers=session_cookie)
                if path=="/tenant/booking/store" and method=="POST":
                    data=form_data(environ)
                    if not csrf_valid(data,session):return send(start_response,"Formulir kedaluwarsa.","400 Bad Request")
                    try: room_id=int(data.get("kamar_id","0")); duration=int(data.get("durasi_sewa","0")); move_in=date.fromisoformat(data.get("tanggal_masuk",""))
                    except (ValueError,TypeError):return send(start_response,"Data tanggal/durasi tidak valid.","400 Bad Request")
                    if not 1<=duration<=24 or move_in<date.today():
                        flash(session,"Tanggal masuk tidak boleh sebelum hari ini; durasi harus 1–24 bulan.","error"); return redirect(start_response,f"/tenant/booking/{room_id}",session_cookie)
                    cursor.execute("SELECT * FROM kamars WHERE id=%s AND status='tersedia' FOR UPDATE",(room_id,)); room=cursor.fetchone()
                    cursor.execute("SELECT COUNT(*) AS total FROM pemesanans WHERE user_id=%s AND status_pemesanan IN ('pending','menunggu_dp','menunggu_deposit','aktif','berjalan')",(user["id"],)); count=cursor.fetchone()["total"]
                    if not room or count>=2:
                        flash(session,"Kamar sudah tidak tersedia atau batas pemesanan tercapai.","error"); return redirect(start_response,"/tenant/kamar",session_cookie)
                    month=move_in.month-1+duration; year=move_in.year+month//12; month=month%12+1
                    day=min(move_in.day,[31,29 if year%4==0 and (year%100!=0 or year%400==0) else 28,31,30,31,30,31,31,30,31,30,31][month-1])
                    move_out=move_in.replace(year=year,month=month,day=day)
                    price=float(room["harga"]); deposit=price; total=price*duration
                    cursor.execute("INSERT INTO pemesanans(user_id,kamar_id,tanggal_pemesanan,tanggal_masuk,tanggal_keluar,durasi_sewa,total_harga,status_pemesanan,deposit_amount,deposit_status,payment_type,batas_pembayaran_dp,created_at,updated_at) VALUES(%s,%s,CURDATE(),%s,%s,%s,%s,'menunggu_deposit',%s,'belum_bayar','monthly',DATE_ADD(NOW(),INTERVAL 24 HOUR),NOW(),NOW())",(user["id"],room_id,move_in.isoformat(),move_out.isoformat(),duration,total,deposit))
                    booking_id=cursor.lastrowid
                    cursor.execute("SELECT id FROM users WHERE role='admin'")
                    for admin in cursor.fetchall():
                        cursor.execute("INSERT INTO notifications(user_id,type,message,`read`,created_at,updated_at) VALUES(%s,'pemesanan_baru',%s,0,NOW(),NOW())",(admin["id"],f"{user['name']} mengajukan Kamar {room['no_kamar']} untuk check-in {move_in.isoformat()}. Deposit menunggu pembayaran/verifikasi."))
                    cursor.execute("UPDATE kamars SET status='pending',updated_at=NOW() WHERE id=%s",(room_id,)); db.commit()
                    return redirect(start_response,f"/tenant/booking/{booking_id}/payment",session_cookie)
                if pay_form and method=="GET":
                    cursor.execute("SELECT p.*,k.no_kamar,k.harga,k.foto FROM pemesanans p JOIN kamars k ON k.id=p.kamar_id WHERE p.id=%s AND p.user_id=%s",(pay_form.group(1),user["id"])); booking=cursor.fetchone()
                    if not booking:return send(start_response,"Pemesanan tidak ditemukan.","404 Not Found")
                    return render(start_response,"booking_payment.html",user=user,csrf=session["csrf"],booking=booking,flash=session.pop("flash",None),response_headers=session_cookie)
                if upload_dp and method=="POST":
                    data,upload=request_data(environ)
                    if not csrf_valid(data,session):return send(start_response,"Formulir kedaluwarsa.","400 Bad Request")
                    payment_method=data.get("metode_pembayaran", "transfer")
                    if payment_method not in {"transfer", "tunai"}:
                        flash(session,"Pilih metode transfer bank atau tunai.","error")
                        return redirect(start_response,f"/tenant/booking/{upload_dp.group(1)}/payment",session_cookie)
                    proof=None
                    if payment_method=="transfer":
                        if not upload or upload.get("field")!="bukti_pembayaran" or upload["type"] not in {"image/jpeg","image/png"} or len(upload["data"])>2*1024*1024:
                            flash(session,"Untuk transfer, unggah bukti JPG/PNG maksimal 2 MB.","error")
                            return redirect(start_response,f"/tenant/booking/{upload_dp.group(1)}/payment",session_cookie)
                        relative=f"pembayaran/deposit/{secrets.token_hex(16)}{Path(upload['name']).suffix.lower()}"
                        dest=PROJECT_ROOT/"public"/"storage"/relative;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(upload["data"])
                        proof=relative
                    cursor.execute("SELECT * FROM pemesanans WHERE id=%s AND user_id=%s FOR UPDATE",(upload_dp.group(1),user["id"])); booking=cursor.fetchone()
                    if not booking or booking["deposit_status"] not in {"belum_bayar","dikembalikan"}:
                        flash(session,"Deposit sudah dibayar atau sedang menunggu verifikasi.","error")
                        return redirect(start_response,"/tenant/dashboard",session_cookie)
                    deposit_amount=float(booking.get("deposit_amount") or booking.get("dp_amount") or 0)
                    cursor.execute("SELECT id FROM pembayarans WHERE pemesanan_id=%s AND tipe_pembayaran='deposit' ORDER BY id DESC LIMIT 1",(booking["id"],)); invoice=cursor.fetchone()
                    if not invoice:
                        cursor.execute("INSERT INTO pembayarans(user_id,pemesanan_id,tanggal_pembayaran,jatuh_tempo,nominal,metode_pembayaran,bukti_pembayaran,status_pembayaran,keterangan,tipe_pembayaran,periode_bulan,denda,jumlah_dibayar,jumlah_pembayaran_pending,created_at,updated_at) VALUES(%s,%s,CURDATE(),%s,%s,%s,%s,'belum_bayar','Deposit satu bulan','deposit',NULL,0,0,0,NOW(),NOW())",(user["id"],booking["id"],booking.get("batas_pembayaran_dp"),deposit_amount,payment_method,proof))
                        invoice_id=cursor.lastrowid
                    else: invoice_id=invoice["id"]
                    submit_pending_payment(cursor,user["id"],invoice_id,deposit_amount,proof,secrets.token_hex(16),"Pembayaran deposit",payment_method)
                    cursor.execute("UPDATE pembayarans SET metode_pembayaran=%s,bukti_pembayaran=%s WHERE id=%s",(payment_method,proof,invoice_id))
                    cursor.execute("UPDATE pemesanans SET bukti_deposit=%s,deposit_status='menunggu_verifikasi',status_pemesanan='menunggu_deposit',updated_at=NOW() WHERE id=%s",(proof,booking["id"]))
                    db.commit()
                    flash(session,"Permintaan pembayaran deposit terkirim. Admin akan memeriksa pembayaran "+("tunai" if payment_method=="tunai" else "transfer")+".")
                    return redirect(start_response,"/tenant/dashboard",session_cookie)
        except Exception as error:
            print(f"Booking error: {error}")
            return render(start_response,"message.html",title="Pemesanan belum dapat diproses",message="Pastikan migrasi database Python sudah diterapkan dan coba kembali.",response_headers=session_cookie)
    if path=="/admin/pemesanan" or path.startswith("/admin/pemesanan/") or path=="/pemesanan" or path.startswith("/pemesanan/"):
        denied=admin_required(start_response,user,session_cookie)
        if denied:return denied
        action=re.fullmatch(r"/(?:admin/)?pemesanan/(\d+)/(approve|reject|verify-dp|verify-checkin)",path)
        if path in {"/admin/pemesanan","/pemesanan"} and method=="GET":
            try:
                with connect() as db,db.cursor() as cursor:
                    cursor.execute("SELECT p.*,u.name AS user_name,u.email,k.no_kamar,k.foto,k.harga,(SELECT t.bukti_pembayaran FROM transaksi_pembayarans t JOIN pembayarans i ON i.id=t.pembayaran_id WHERE i.pemesanan_id=p.id AND t.status='menunggu_verifikasi' ORDER BY t.id DESC LIMIT 1) AS pending_proof,(SELECT t.metode_pembayaran FROM transaksi_pembayarans t JOIN pembayarans i ON i.id=t.pembayaran_id WHERE i.pemesanan_id=p.id AND t.status='menunggu_verifikasi' ORDER BY t.id DESC LIMIT 1) AS pending_method,(SELECT t.id FROM transaksi_pembayarans t JOIN pembayarans i ON i.id=t.pembayaran_id WHERE i.pemesanan_id=p.id AND t.status='menunggu_verifikasi' ORDER BY t.id DESC LIMIT 1) AS pending_tx_id FROM pemesanans p JOIN users u ON u.id=p.user_id JOIN kamars k ON k.id=p.kamar_id ORDER BY p.id DESC LIMIT 100"); bookings=cursor.fetchall()
                return render(start_response,"admin_bookings.html",user=user,csrf=session["csrf"],active="/admin/pemesanan",bookings=bookings,flash=session.pop("flash",None),response_headers=session_cookie)
            except Exception as error:
                print(f"Booking admin list error: {error}")
                return render(start_response,"message.html",title="Pemesanan belum tersedia",message="Periksa struktur database pemesanan.",response_headers=session_cookie)
        booking_detail=re.fullmatch(r"/(?:admin/)?pemesanan/(\d+)",path)
        if booking_detail and method=="GET":
            try:
                with connect() as db,db.cursor() as cursor:
                    cursor.execute("SELECT p.*,u.name AS user_name,u.email,u.no_hp,k.no_kamar,k.harga,k.foto FROM pemesanans p JOIN users u ON u.id=p.user_id JOIN kamars k ON k.id=p.kamar_id WHERE p.id=%s",(booking_detail.group(1),));booking=cursor.fetchone()
                    if not booking:return send(start_response,"Pemesanan tidak ditemukan.","404 Not Found")
                    cursor.execute("SELECT i.*,t.kode_transaksi,t.nominal AS nominal_transaksi,t.status AS status_transaksi,t.metode_pembayaran AS metode_transaksi,t.bukti_pembayaran AS bukti_transaksi FROM pembayarans i LEFT JOIN transaksi_pembayarans t ON t.pembayaran_id=i.id WHERE i.pemesanan_id=%s ORDER BY i.id DESC,t.id DESC",(booking["id"],));payments=cursor.fetchall()
                return render(start_response,"admin_booking_detail.html",user=user,csrf=session["csrf"],active="/admin/pemesanan",booking=booking,payments=payments,response_headers=session_cookie)
            except Exception as error:
                print(f"Booking detail error: {error}")
                return render(start_response,"message.html",title="Detail pemesanan belum tersedia",message="Pastikan tabel transaksi sudah tersedia pada database.",response_headers=session_cookie)
        if action and method=="POST":
            data=form_data(environ)
            if not csrf_valid(data,session):return send(start_response,"Formulir kedaluwarsa.","400 Bad Request")
            booking_id,kind=action.groups()
            try:
                with connect() as db,db.cursor() as cursor:
                    cursor.execute("SELECT * FROM pemesanans WHERE id=%s FOR UPDATE",(booking_id,)); booking=cursor.fetchone()
                    if not booking:return send(start_response,"Pemesanan tidak ditemukan.","404 Not Found")
                    if kind=="approve":
                        state="menunggu_checkin" if booking.get("deposit_status")=="lunas" else "menunggu_deposit"
                        cursor.execute("UPDATE pemesanans SET status_pemesanan=%s,updated_at=NOW() WHERE id=%s",(state,booking_id)); flash(session,"Pemesanan disetujui. Tahap berikutnya: "+state.replace('_',' ')+".")
                    elif kind=="reject":
                        reason=data.get("alasan_penolakan","").strip() or "Pemesanan ditolak admin."
                        cursor.execute("UPDATE pemesanans SET status_pemesanan='ditolak',alasan_penolakan=%s,updated_at=NOW() WHERE id=%s",(reason,booking_id));cursor.execute("UPDATE kamars SET status='tersedia',updated_at=NOW() WHERE id=%s",(booking["kamar_id"],));flash(session,"Pemesanan ditolak dan kamar dikembalikan tersedia.","error")
                    elif kind=="verify-checkin":
                        cursor.execute("SELECT i.id AS invoice_id,t.id AS transaction_id,t.nominal,i.nominal AS invoice_amount FROM pembayarans i JOIN transaksi_pembayarans t ON t.pembayaran_id=i.id WHERE i.pemesanan_id=%s AND i.tipe_pembayaran='bulanan' AND t.status='menunggu_verifikasi' ORDER BY t.id LIMIT 1",(booking_id,)); first_payment=cursor.fetchone()
                        if booking.get("status_pemesanan")!="menunggu_checkin" or booking.get("deposit_status")!="lunas" or not first_payment:
                            flash(session,"Tidak ada pembayaran bulan pertama yang siap diverifikasi.","error")
                        elif float(first_payment["nominal"])<float(first_payment["invoice_amount"]):
                            flash(session,"Pembayaran bulan pertama belum mencukupi.","error")
                        else:
                            cursor.execute("UPDATE transaksi_pembayarans SET status='valid',verified_by=%s,verified_at=NOW(),updated_at=NOW() WHERE id=%s",(user["id"],first_payment["transaction_id"]))
                            cursor.execute("UPDATE pembayarans SET jumlah_dibayar=(SELECT COALESCE(SUM(nominal),0) FROM transaksi_pembayarans WHERE pembayaran_id=%s AND status='valid'),jumlah_pembayaran_pending=0,status_pembayaran='lunas',updated_at=NOW() WHERE id=%s",(first_payment["invoice_id"],first_payment["invoice_id"]))
                            cursor.execute("UPDATE pemesanans SET status_pemesanan='aktif',bulan_dibayar_sampai=DATE_FORMAT(CURDATE(),'%%Y-%%m-01'),updated_at=NOW() WHERE id=%s",(booking_id,))
                            cursor.execute("UPDATE kamars SET status='terisi',updated_at=NOW() WHERE id=%s",(booking["kamar_id"],))
                            cursor.execute("INSERT INTO notifications(user_id,type,message,`read`,created_at,updated_at) VALUES(%s,'checkin_terverifikasi','Pembayaran bulan pertama dan check-in Anda telah diverifikasi admin.',0,NOW(),NOW())",(booking["user_id"],));flash(session,"Check-in berhasil diverifikasi. Status penghuni dan kamar sudah aktif.")
                    else:
                        verdict=data.get("action","")
                        cursor.execute("SELECT t.id,t.pembayaran_id,t.nominal FROM transaksi_pembayarans t JOIN pembayarans b ON b.id=t.pembayaran_id WHERE b.pemesanan_id=%s AND b.tipe_pembayaran='deposit' AND t.status='menunggu_verifikasi' ORDER BY t.id DESC LIMIT 1",(booking_id,)); transaction=cursor.fetchone()
                        if booking.get("deposit_status")!="menunggu_verifikasi" or not transaction:
                            flash(session,"Tidak ditemukan bukti deposit yang menunggu verifikasi.","error")
                        elif verdict=="approve":
                            cursor.execute("UPDATE transaksi_pembayarans SET status='valid',verified_by=%s,verified_at=NOW(),updated_at=NOW() WHERE id=%s",(user["id"],transaction["id"]))
                            cursor.execute("UPDATE pembayarans SET jumlah_dibayar=(SELECT COALESCE(SUM(nominal),0) FROM transaksi_pembayarans WHERE pembayaran_id=%s AND status='valid'),jumlah_pembayaran_pending=0,status_pembayaran='lunas',updated_at=NOW() WHERE id=%s",(transaction["pembayaran_id"],transaction["pembayaran_id"]))
                            cursor.execute("UPDATE pemesanans SET deposit_status='lunas',status_pemesanan='menunggu_checkin',updated_at=NOW() WHERE id=%s",(booking_id,));flash(session,"Deposit diverifikasi. Penghuni dapat melanjutkan proses check-in.")
                            cursor.execute("INSERT INTO notifications(user_id,type,message,`read`,created_at,updated_at) VALUES(%s,'deposit_terverifikasi','Deposit pemesanan Anda telah diverifikasi admin.',0,NOW(),NOW())",(booking["user_id"],))
                        elif verdict=="reject":
                            reason=data.get("alasan_penolakan", "").strip() or "Foto bukti tidak terbaca atau nominal tidak sesuai."
                            cursor.execute("UPDATE transaksi_pembayarans SET status='dibatalkan',cancelled_by=%s,cancelled_at=NOW(),cancellation_reason=%s,updated_at=NOW() WHERE id=%s",(user["id"],reason,transaction["id"]))
                            cursor.execute("UPDATE pembayarans SET jumlah_pembayaran_pending=0,status_pembayaran='belum_bayar',bukti_pembayaran=NULL,updated_at=NOW() WHERE id=%s",(transaction["pembayaran_id"],))
                            cursor.execute("UPDATE pemesanans SET deposit_status='belum_bayar',status_pemesanan='menunggu_deposit',bukti_deposit=NULL,updated_at=NOW() WHERE id=%s",(booking_id,))
                            cursor.execute("INSERT INTO notifications(user_id,type,message,`read`,created_at,updated_at) VALUES(%s,'deposit_ditolak',%s,0,NOW(),NOW())",(booking["user_id"],f"Bukti deposit ditolak admin: {reason} Silakan kirim ulang bukti atau konfirmasi pembayaran tunai."))
                            flash(session,"Bukti deposit ditolak. Penghuni sudah diberi alasan dan dapat mengajukan ulang.","error")
                        else:flash(session,"Tentukan tindakan approve atau reject.","error")
                    db.commit()
                return redirect(start_response,"/admin/pemesanan",session_cookie)
            except Exception as error:
                print(f"Booking admin action error: {error}")
                return render(start_response,"message.html",title="Pembaruan gagal",message="Database tidak dapat memperbarui status pemesanan.",response_headers=session_cookie)
    return None


def tenant_finance_routes(environ,start_response,path,method,session,session_cookie):
    user=session.get("user")
    handled=path in {"/tenant/pembayaran","/tenant/pembayaran/recap","/tenant/payment/process","/tenant/checkin"}
    if not handled:return None
    if not user:return redirect(start_response,"/login",session_cookie)
    if user.get("role")!="penyewa":return redirect(start_response,"/admin/dashboard",session_cookie)
    try:
        with connect() as db,db.cursor() as cursor:
            if path=="/tenant/checkin" and method=="GET":
                cursor.execute("SELECT p.*,k.no_kamar,k.harga,k.foto FROM pemesanans p JOIN kamars k ON k.id=p.kamar_id WHERE p.user_id=%s AND p.status_pemesanan='menunggu_checkin' AND p.deposit_status='lunas' ORDER BY p.id DESC LIMIT 1",(user["id"],)); booking=cursor.fetchone()
                if not booking:
                    flash(session,"Belum ada pemesanan yang siap untuk check-in.","error");return redirect(start_response,"/tenant/dashboard",session_cookie)
                invoice_id=make_monthly_invoice(cursor,booking,{"no_kamar":booking["no_kamar"],"harga":booking["harga"]})
                db.commit()
                cursor.execute("SELECT * FROM pembayarans WHERE pemesanan_id=%s AND periode_bulan=%s ORDER BY id DESC LIMIT 1",(booking["id"],date.today().strftime("%Y-%m"))); invoice=cursor.fetchone()
                return render(start_response,"tenant_checkin.html",user=user,csrf=session["csrf"],request_key=secrets.token_hex(16),booking=booking,invoice=invoice,flash=session.pop("flash",None),response_headers=session_cookie)
            if path=="/tenant/checkin" and method=="POST":
                data,upload=request_data(environ)
                if not csrf_valid(data,session):return send(start_response,"Formulir kedaluwarsa.","400 Bad Request")
                cursor.execute("SELECT p.*,k.no_kamar,k.harga FROM pemesanans p JOIN kamars k ON k.id=p.kamar_id WHERE p.id=%s AND p.user_id=%s AND p.status_pemesanan='menunggu_checkin' AND p.deposit_status='lunas'",(data.get("pemesanan_id"),user["id"])); booking=cursor.fetchone()
                if not booking:
                    flash(session,"Pemesanan tidak memenuhi syarat check-in.","error");return redirect(start_response,"/tenant/dashboard",session_cookie)
                invoice_id=make_monthly_invoice(cursor,booking,{"no_kamar":booking["no_kamar"],"harga":booking["harga"]})
                period=date.today().strftime("%Y-%m");cursor.execute("SELECT * FROM pembayarans WHERE pemesanan_id=%s AND periode_bulan=%s ORDER BY id DESC LIMIT 1",(booking["id"],period)); invoice=cursor.fetchone()
                if not invoice:
                    flash(session,"Tagihan bulan pertama belum dapat dibuat.","error");return redirect(start_response,"/tenant/checkin",session_cookie)
                payment_method=data.get("metode_pembayaran", "transfer")
                proof=save_payment_proof(upload) if payment_method=="transfer" else None
                due=float(invoice["nominal"])-float(invoice.get("jumlah_dibayar") or 0)
                submit_pending_payment(cursor,user["id"],invoice["id"],data.get("nominal") or due,proof,data.get("request_key") or secrets.token_hex(16),"Pembayaran awal check-in",payment_method)
                db.commit();flash(session,"Bukti pembayaran bulan pertama terkirim. Admin akan mengonfirmasi check-in.");return redirect(start_response,"/tenant/dashboard",session_cookie)
            if path in {"/tenant/pembayaran","/tenant/pembayaran/recap"} and method=="GET":
                cursor.execute("SELECT p.*,k.no_kamar,k.harga FROM pemesanans p JOIN kamars k ON k.id=p.kamar_id WHERE p.user_id=%s AND p.status_pemesanan IN ('aktif','berjalan') ORDER BY p.id DESC LIMIT 1",(user["id"],)); active=cursor.fetchone()
                if active:
                    make_monthly_invoice(cursor,active,{"no_kamar":active["no_kamar"],"harga":active["harga"]});db.commit()
                cursor.execute("SELECT i.*,k.no_kamar,(SELECT COALESCE(SUM(t.nominal),0) FROM transaksi_pembayarans t WHERE t.pembayaran_id=i.id AND t.status='valid') AS paid,(SELECT COALESCE(SUM(t.nominal),0) FROM transaksi_pembayarans t WHERE t.pembayaran_id=i.id AND t.status='menunggu_verifikasi') AS pending FROM pembayarans i LEFT JOIN pemesanans p ON p.id=i.pemesanan_id LEFT JOIN kamars k ON k.id=p.kamar_id WHERE i.user_id=%s ORDER BY i.jatuh_tempo DESC,i.id DESC LIMIT 100",(user["id"],)); invoices=cursor.fetchall()
                payment_summary={"count":len(invoices),"billed":sum(float(item.get("nominal") or 0) for item in invoices),
                                 "paid":sum(float(item.get("paid") or 0) for item in invoices),
                                 "pending":sum(float(item.get("pending") or 0) for item in invoices),
                                 "outstanding":sum(max(0,float(item.get("nominal") or 0)-float(item.get("paid") or 0)) for item in invoices)}
                cursor.execute("SELECT t.*,i.periode_bulan,i.tipe_pembayaran,k.no_kamar FROM transaksi_pembayarans t JOIN pembayarans i ON i.id=t.pembayaran_id LEFT JOIN pemesanans p ON p.id=i.pemesanan_id LEFT JOIN kamars k ON k.id=p.kamar_id WHERE t.user_id=%s ORDER BY t.id DESC LIMIT 100",(user["id"],)); history=cursor.fetchall()
                return render(start_response,"tenant_payments.html",user=user,csrf=session["csrf"],invoices=invoices,history=history,active=active,payment_summary=payment_summary,today=date.today().isoformat(),recap=path.endswith("recap"),flash=session.pop("flash",None),response_headers=session_cookie)
            if path in {"/tenant/pembayaran","/tenant/payment/process"} and method=="POST":
                data,upload=request_data(environ)
                if not csrf_valid(data,session):return send(start_response,"Formulir kedaluwarsa.","400 Bad Request")
                invoice_id=data.get("pembayaran_id") or data.get("invoice_id"); amount=data.get("jumlah_pembayaran") or data.get("nominal")
                try:
                    payment_method=data.get("metode_pembayaran", "transfer")
                    proof=save_payment_proof(upload) if payment_method=="transfer" else None
                    key=data.get("request_key") or secrets.token_hex(16)
                    submit_pending_payment(cursor,user["id"],int(invoice_id),amount,proof,key,"Pembayaran tagihan sewa",payment_method)
                    db.commit();flash(session,"Permintaan pembayaran berhasil dikirim. Tunggu konfirmasi admin.")
                except Exception as error:
                    db.rollback();print(f"Tenant payment submission error: {error}")
                    flash(session,str(error) if isinstance(error,ValueError) else "Pembayaran gagal dikirim. Periksa tagihan dan coba lagi.","error")
                return redirect(start_response,"/tenant/pembayaran",session_cookie)
    except Exception as error:
        print(f"Tenant finance error: {error}")
        return render(start_response,"message.html",title="Pembayaran belum tersedia",message="Pastikan skema tagihan/transaksi tersedia. Jalankan upgrade_database.py terlebih dahulu.",response_headers=session_cookie)
    return None


def admin_finance_routes(environ,start_response,path,method,session,session_cookie):
    prefixes=("/admin/keuangan","/admin/tagihan","/admin/tunggakan","/admin/laporan-keuangan","/keuangan","/tagihan")
    if not any(path==prefix or path.startswith(prefix+"/") for prefix in prefixes):return None
    user=session.get("user");denied=admin_required(start_response,user,session_cookie)
    if denied:return denied
    try:
        with connect() as db,db.cursor() as cursor:
            tx_match=re.fullmatch(r"/(?:admin/)?keuangan/transaksi/(\d+)/(verify|cancel)",path)
            if tx_match and method=="POST":
                data=form_data(environ)
                if not csrf_valid(data,session):return send(start_response,"Formulir kedaluwarsa.","400 Bad Request")
                tx_id,action=tx_match.groups()
                cursor.execute("SELECT * FROM transaksi_pembayarans WHERE id=%s FOR UPDATE",(tx_id,));tx=cursor.fetchone()
                if not tx:return send(start_response,"Transaksi tidak ditemukan.","404 Not Found")
                cursor.execute("SELECT * FROM pembayarans WHERE id=%s FOR UPDATE",(tx["pembayaran_id"],));invoice=cursor.fetchone()
                if action=="verify" and tx["status"]=="menunggu_verifikasi":
                    cursor.execute("SELECT COALESCE(SUM(nominal),0) AS total FROM transaksi_pembayarans WHERE pembayaran_id=%s AND status='valid'",(tx["pembayaran_id"],));paid=float(cursor.fetchone()["total"] or 0)
                    if paid+float(tx["nominal"])>float(invoice["nominal"]):
                        flash(session,"Pembayaran ditolak karena melebihi nominal tagihan.","error")
                    else:
                        cursor.execute("UPDATE transaksi_pembayarans SET status='valid',verified_by=%s,verified_at=NOW(),updated_at=NOW() WHERE id=%s",(user["id"],tx_id))
                        cursor.execute("SELECT COALESCE(SUM(nominal),0) AS total FROM transaksi_pembayarans WHERE pembayaran_id=%s AND status='valid'",(tx["pembayaran_id"],));paid=float(cursor.fetchone()["total"] or 0)
                        cursor.execute("SELECT COALESCE(SUM(nominal),0) AS total FROM transaksi_pembayarans WHERE pembayaran_id=%s AND status='menunggu_verifikasi'",(tx["pembayaran_id"],));pending=float(cursor.fetchone()["total"] or 0)
                        invoice_state="lunas" if paid>=float(invoice["nominal"]) else ("belum_lunas" if paid>0 else ("menunggu_verifikasi" if pending else "belum_bayar"))
                        cursor.execute("UPDATE pembayarans SET jumlah_dibayar=%s,jumlah_pembayaran_pending=%s,status_pembayaran=%s,updated_at=NOW() WHERE id=%s",(paid,pending,invoice_state,tx["pembayaran_id"]))
                        if invoice.get("tipe_pembayaran")=="deposit":
                            cursor.execute("UPDATE pemesanans SET deposit_status='lunas',status_pemesanan='menunggu_checkin',updated_at=NOW() WHERE id=%s",(invoice["pemesanan_id"],))
                        cursor.execute("INSERT INTO notifications(user_id,type,message,`read`,created_at,updated_at) VALUES(%s,'pembayaran_terverifikasi',%s,0,NOW(),NOW())",(tx["user_id"],f"Transaksi {tx['kode_transaksi']} telah diverifikasi."));flash(session,f"Transaksi {tx['kode_transaksi']} diverifikasi.")
                elif action=="cancel" and tx["status"] in {"menunggu_verifikasi","valid"}:
                    reason=data.get("cancellation_reason","").strip()
                    if not reason:flash(session,"Alasan pembatalan wajib diisi.","error")
                    else:
                        cursor.execute("UPDATE transaksi_pembayarans SET status='dibatalkan',cancelled_by=%s,cancelled_at=NOW(),cancellation_reason=%s,updated_at=NOW() WHERE id=%s",(user["id"],reason,tx_id))
                        cursor.execute("SELECT COALESCE(SUM(nominal),0) AS total FROM transaksi_pembayarans WHERE pembayaran_id=%s AND status='valid'",(tx["pembayaran_id"],));paid=float(cursor.fetchone()["total"] or 0)
                        cursor.execute("SELECT COALESCE(SUM(nominal),0) AS total FROM transaksi_pembayarans WHERE pembayaran_id=%s AND status='menunggu_verifikasi'",(tx["pembayaran_id"],));pending=float(cursor.fetchone()["total"] or 0)
                        invoice_state="lunas" if paid>=float(invoice["nominal"]) else ("belum_lunas" if paid else ("menunggu_verifikasi" if pending else "belum_bayar"))
                        cursor.execute("UPDATE pembayarans SET jumlah_dibayar=%s,jumlah_pembayaran_pending=%s,status_pembayaran=%s,updated_at=NOW() WHERE id=%s",(paid,pending,invoice_state,tx["pembayaran_id"]))
                        if invoice.get("tipe_pembayaran")=="deposit":
                            cursor.execute("UPDATE pemesanans SET deposit_status='belum_bayar',status_pemesanan='menunggu_deposit',bukti_deposit=NULL,updated_at=NOW() WHERE id=%s",(invoice["pemesanan_id"],))
                            cursor.execute("UPDATE pembayarans SET bukti_pembayaran=NULL WHERE id=%s",(tx["pembayaran_id"],))
                        cursor.execute("INSERT INTO notifications(user_id,type,message,`read`,created_at,updated_at) VALUES(%s,'pembayaran_dibatalkan',%s,0,NOW(),NOW())",(tx["user_id"],f"Transaksi {tx['kode_transaksi']} dibatalkan: {reason}"));flash(session,"Transaksi dibatalkan.")
                else:flash(session,"Status transaksi sudah berubah atau tidak dapat diproses.","error")
                db.commit();return redirect(start_response,"/admin/keuangan",session_cookie)
            confirm_invoice=re.fullmatch(r"/(?:admin/)?keuangan/(\d+)/confirm",path)
            if confirm_invoice and method=="POST":
                data=form_data(environ)
                if not csrf_valid(data,session):return send(start_response,"Formulir kedaluwarsa.","400 Bad Request")
                invoice_id=confirm_invoice.group(1)
                cursor.execute("SELECT t.id FROM transaksi_pembayarans t WHERE t.pembayaran_id=%s AND t.status='menunggu_verifikasi' ORDER BY t.id LIMIT 1",(invoice_id,)); pending_tx=cursor.fetchone()
                if not pending_tx:
                    flash(session,"Tidak ada transaksi yang menunggu verifikasi.","error")
                else:
                    # Alihkan verifikasi tagihan lama ke endpoint verifikasi transaksi.
                    cursor.execute("SELECT * FROM transaksi_pembayarans WHERE id=%s FOR UPDATE",(pending_tx["id"],)); tx=cursor.fetchone()
                    cursor.execute("SELECT * FROM pembayarans WHERE id=%s FOR UPDATE",(invoice_id,)); invoice=cursor.fetchone()
                    cursor.execute("SELECT COALESCE(SUM(nominal),0) AS total FROM transaksi_pembayarans WHERE pembayaran_id=%s AND status='valid'",(invoice_id,)); paid=float(cursor.fetchone()["total"] or 0)
                    if not invoice or paid+float(tx["nominal"])>float(invoice["nominal"]):
                        flash(session,"Nominal transaksi melampaui sisa tagihan.","error")
                    else:
                        cursor.execute("UPDATE transaksi_pembayarans SET status='valid',verified_by=%s,verified_at=NOW(),updated_at=NOW() WHERE id=%s",(user["id"],tx["id"]))
                        paid+=float(tx["nominal"])
                        cursor.execute("SELECT COALESCE(SUM(nominal),0) AS total FROM transaksi_pembayarans WHERE pembayaran_id=%s AND status='menunggu_verifikasi'",(invoice_id,)); pending=float(cursor.fetchone()["total"] or 0)
                        state="lunas" if paid>=float(invoice["nominal"]) else ("menunggu_verifikasi" if pending else ("belum_lunas" if paid else "belum_bayar"))
                        cursor.execute("UPDATE pembayarans SET jumlah_dibayar=%s,jumlah_pembayaran_pending=%s,status_pembayaran=%s,updated_at=NOW() WHERE id=%s",(paid,pending,state,invoice_id))
                        if invoice.get("tipe_pembayaran")=="deposit":cursor.execute("UPDATE pemesanans SET deposit_status='lunas',status_pemesanan='menunggu_checkin',updated_at=NOW() WHERE id=%s",(invoice["pemesanan_id"],))
                        cursor.execute("INSERT INTO notifications(user_id,type,message,`read`,created_at,updated_at) VALUES(%s,'pembayaran_terverifikasi',%s,0,NOW(),NOW())",(tx["user_id"],f"Transaksi {tx['kode_transaksi']} telah diverifikasi."))
                        flash(session,f"Transaksi {tx['kode_transaksi']} diverifikasi.")
                db.commit();return redirect(start_response,"/admin/keuangan",session_cookie)
            delete_invoice=re.fullmatch(r"/(?:admin/)?keuangan/(\d+)",path)
            if delete_invoice and method=="POST":
                data=form_data(environ)
                if not csrf_valid(data,session):return send(start_response,"Formulir kedaluwarsa.","400 Bad Request")
                invoice_id=delete_invoice.group(1)
                cursor.execute("SELECT * FROM pembayarans WHERE id=%s FOR UPDATE",(invoice_id,)); invoice=cursor.fetchone()
                cursor.execute("SELECT COUNT(*) AS total FROM transaksi_pembayarans WHERE pembayaran_id=%s",(invoice_id,)); tx_count=cursor.fetchone()["total"]
                if not invoice:flash(session,"Tagihan tidak ditemukan.","error")
                elif tx_count or float(invoice.get("jumlah_dibayar") or 0)>0:flash(session,"Tagihan yang memiliki riwayat transaksi tidak dapat dihapus.","error")
                else:
                    cursor.execute("DELETE FROM pembayarans WHERE id=%s",(invoice_id,));flash(session,"Tagihan berhasil dihapus.")
                db.commit();return redirect(start_response,"/admin/keuangan",session_cookie)
            invoice_detail=re.fullmatch(r"/(?:admin/)?keuangan/(\d+)",path)
            if invoice_detail and method=="GET":
                invoice_id=invoice_detail.group(1)
                cursor.execute("SELECT i.*,u.name AS user_name,k.no_kamar,(SELECT COALESCE(SUM(t.nominal),0) FROM transaksi_pembayarans t WHERE t.pembayaran_id=i.id AND t.status='valid') AS paid,(SELECT COALESCE(SUM(t.nominal),0) FROM transaksi_pembayarans t WHERE t.pembayaran_id=i.id AND t.status='menunggu_verifikasi') AS pending FROM pembayarans i JOIN users u ON u.id=i.user_id LEFT JOIN pemesanans p ON p.id=i.pemesanan_id LEFT JOIN kamars k ON k.id=p.kamar_id WHERE i.id=%s",(invoice_id,)); invoice=cursor.fetchone()
                if not invoice:return send(start_response,"Tagihan tidak ditemukan.","404 Not Found")
                cursor.execute("SELECT * FROM transaksi_pembayarans WHERE pembayaran_id=%s ORDER BY id DESC",(invoice_id,)); transactions=cursor.fetchall()
                return render(start_response,"admin_invoice_detail.html",user=user,csrf=session["csrf"],invoice=invoice,transactions=transactions,active="/admin/keuangan",response_headers=session_cookie)
            if path in {"/admin/tagihan/create","/tagihan/create"} and method=="GET":
                cursor.execute("SELECT p.id,p.user_id,p.kamar_id,p.tanggal_masuk,p.tanggal_keluar,p.deposit_amount,p.deposit_status,u.name,k.no_kamar,k.harga FROM pemesanans p JOIN users u ON u.id=p.user_id JOIN kamars k ON k.id=p.kamar_id WHERE p.status_pemesanan IN ('aktif','berjalan') ORDER BY u.name")
                bookings=cursor.fetchall()
                return render(start_response,"admin_invoice_form.html",user=user,csrf=session["csrf"],active="/admin/tagihan",bookings=bookings,today=date.today().strftime("%Y-%m"),response_headers=session_cookie)
            if path in {"/admin/tagihan","/tagihan"} and method=="POST":
                data=form_data(environ)
                if not csrf_valid(data,session):return send(start_response,"Formulir kedaluwarsa.","400 Bad Request")
                try:booking_id=int(data.get("pemesanan_id","0"));period=data.get("periode_bulan","");late_fee=float(data.get("denda") or 0)
                except (ValueError,TypeError):return send(start_response,"Data tagihan tidak valid.","400 Bad Request")
                cursor.execute("SELECT p.*,u.name,k.no_kamar,k.harga FROM pemesanans p JOIN users u ON u.id=p.user_id JOIN kamars k ON k.id=p.kamar_id WHERE p.id=%s AND p.status_pemesanan IN ('aktif','berjalan')",(booking_id,));booking=cursor.fetchone()
                if not booking:flash(session,"Pemesanan aktif tidak ditemukan.","error")
                elif not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])",period):flash(session,"Periode harus dalam format YYYY-MM.","error")
                elif make_monthly_invoice(cursor,booking,{"no_kamar":booking["no_kamar"],"harga":booking["harga"]},period,late_fee) is None:flash(session,"Tagihan gagal dibuat: periode sudah ada, belum berjalan, atau di luar masa sewa.","error")
                else:flash(session,"Tagihan bulanan berhasil dibuat.")
                db.commit();return redirect(start_response,"/admin/tagihan",session_cookie)
            query=parse_qs(environ.get("QUERY_STRING",""));period=query.get("periode_bulan",[""])[0];search=query.get("q",[""])[0].strip()
            # Halaman keuangan dibuka pada periode berjalan agar angka tagihan tidak
            # mencampur seluruh bulan. Pengguna tetap dapat memilih Semua Periode.
            if "periode_bulan" not in query:
                period=date.today().strftime("%Y-%m")
            if path in {"/admin/laporan-keuangan/export","/laporan-keuangan/export"} and method=="GET":
                cursor.execute("SELECT t.kode_transaksi,t.tanggal_pembayaran,u.name,k.no_kamar,i.periode_bulan,t.nominal,t.status FROM transaksi_pembayarans t JOIN users u ON u.id=t.user_id JOIN pembayarans i ON i.id=t.pembayaran_id LEFT JOIN pemesanans p ON p.id=i.pemesanan_id LEFT JOIN kamars k ON k.id=p.kamar_id WHERE (%s='' OR DATE_FORMAT(t.tanggal_pembayaran,'%%Y-%%m')=%s) ORDER BY t.id DESC",(period,period)); rows=cursor.fetchall()
                import csv,io
                output=io.StringIO();writer=csv.writer(output);writer.writerow(["Kode transaksi","Tanggal","Penghuni","Kamar","Periode","Nominal","Status"])
                for row in rows:writer.writerow([row["kode_transaksi"],row["tanggal_pembayaran"],row["name"],row["no_kamar"],row["periode_bulan"],row["nominal"],row["status"]])
                return send(start_response,output.getvalue(),headers=[("Content-Disposition",'attachment; filename="laporan-keuangan.csv"')],content_type="text/csv; charset=utf-8")
            if method=="GET" and (path.startswith("/admin/") or path in {"/keuangan","/tagihan"}):
                month_filter=period
                if path.endswith("/laporan-keuangan") or path=="/laporan-keuangan":
                    cursor.execute("SELECT COUNT(DISTINCT i.id) AS invoice_count,COALESCE(SUM(i.nominal),0) AS billed,COALESCE(SUM((SELECT COALESCE(SUM(t.nominal),0) FROM transaksi_pembayarans t WHERE t.pembayaran_id=i.id AND t.status='valid')),0) AS received,COALESCE(SUM(GREATEST(i.nominal-(SELECT COALESCE(SUM(t.nominal),0) FROM transaksi_pembayarans t WHERE t.pembayaran_id=i.id AND t.status='valid'),0)),0) AS outstanding,COALESCE(SUM((SELECT COALESCE(SUM(t.nominal),0) FROM transaksi_pembayarans t WHERE t.pembayaran_id=i.id AND t.status='menunggu_verifikasi')),0) AS pending FROM pembayarans i WHERE (%s='' OR i.periode_bulan=%s)",(month_filter,month_filter));totals=cursor.fetchone()
                    cursor.execute("SELECT SUBSTR(t.tanggal_pembayaran,1,7) AS periode,COUNT(*) AS count,SUM(t.nominal) AS total FROM transaksi_pembayarans t WHERE t.status='valid' AND (%s='' OR SUBSTR(t.tanggal_pembayaran,1,7)=%s) GROUP BY SUBSTR(t.tanggal_pembayaran,1,7) ORDER BY periode DESC LIMIT 24",(month_filter,month_filter)); groups=cursor.fetchall()
                    return render(start_response,"admin_finance_report.html",user=user,csrf=session["csrf"],active="/admin/laporan-keuangan",totals=totals,groups=groups,period=month_filter,response_headers=session_cookie)
                where="";args=[]
                if month_filter:where+=" AND i.periode_bulan=%s";args.append(month_filter)
                if path.endswith("/tunggakan"):where+=" AND i.jatuh_tempo<CURDATE() AND i.nominal>(SELECT COALESCE(SUM(t.nominal),0) FROM transaksi_pembayarans t WHERE t.pembayaran_id=i.id AND t.status='valid')"
                if search:where+=" AND (u.name LIKE %s OR k.no_kamar LIKE %s OR i.kode_tagihan LIKE %s)";args.extend([f"%{search}%"]*3)
                cursor.execute("SELECT i.*,u.name AS user_name,k.no_kamar,(SELECT COALESCE(SUM(t.nominal),0) FROM transaksi_pembayarans t WHERE t.pembayaran_id=i.id AND t.status='valid') AS paid,(SELECT COALESCE(SUM(t.nominal),0) FROM transaksi_pembayarans t WHERE t.pembayaran_id=i.id AND t.status='menunggu_verifikasi') AS pending FROM pembayarans i JOIN users u ON u.id=i.user_id LEFT JOIN pemesanans p ON p.id=i.pemesanan_id LEFT JOIN kamars k ON k.id=p.kamar_id WHERE 1=1"+where+" ORDER BY i.jatuh_tempo DESC,i.id DESC LIMIT 200",args);invoices=cursor.fetchall()
                tx_where="";tx_args=[]
                if month_filter:tx_where+=" AND DATE_FORMAT(t.tanggal_pembayaran,'%%Y-%%m')=%s";tx_args.append(month_filter)
                if search:tx_where+=" AND (u.name LIKE %s OR k.no_kamar LIKE %s OR t.kode_transaksi LIKE %s OR i.kode_tagihan LIKE %s)";tx_args.extend([f"%{search}%"]*4)
                cursor.execute("SELECT t.*,u.name AS user_name,i.periode_bulan,i.tipe_pembayaran,k.no_kamar FROM transaksi_pembayarans t JOIN users u ON u.id=t.user_id JOIN pembayarans i ON i.id=t.pembayaran_id LEFT JOIN pemesanans p ON p.id=i.pemesanan_id LEFT JOIN kamars k ON k.id=p.kamar_id WHERE 1=1"+tx_where+" ORDER BY t.id DESC LIMIT 200",tx_args);transactions=cursor.fetchall()
                title="Tunggakan" if path.endswith("/tunggakan") else ("Daftar Tagihan" if path.endswith("/tagihan") or path=="/tagihan" else "Keuangan")
                return render(start_response,"admin_finance.html",user=user,csrf=session["csrf"],active="/admin/tagihan" if title=="Daftar Tagihan" else "/admin/keuangan",invoices=invoices,transactions=transactions,title=title,period=month_filter,today=date.today().isoformat(),search=search,flash=session.pop("flash",None),response_headers=session_cookie)
    except Exception as error:
        print(f"Admin finance error: {error}")
        return render(start_response,"message.html",title="Keuangan belum tersedia",message="Pastikan tabel tagihan dan transaksi sudah dibuat dengan upgrade_database.py.",response_headers=session_cookie)
    return None


def notification_routes(environ,start_response,path,method,session,session_cookie):
    if path not in {"/notifications","/admin/notifications","/notifications/mark-all","/admin/notifications/mark-all"} and not re.fullmatch(r"/(?:admin/)?notifications/\d+",path):return None
    user=session.get("user")
    if not user:return redirect(start_response,"/login",session_cookie)
    admin_path=path.startswith("/admin/")
    if admin_path and user.get("role")!="admin":return redirect(start_response,"/tenant/dashboard",session_cookie)
    page_path="/admin/notifications" if admin_path else "/notifications"
    try:
        with connect() as db,db.cursor() as cursor:
            if path in {"/notifications/mark-all","/admin/notifications/mark-all"} and method=="POST":
                data=form_data(environ)
                if not csrf_valid(data,session):return send(start_response,"Formulir kedaluwarsa.","400 Bad Request")
                cursor.execute("UPDATE notifications SET `read`=1,updated_at=NOW() WHERE user_id=%s",(user["id"],));db.commit();flash(session,"Semua notifikasi ditandai dibaca.");return redirect(start_response,page_path,session_cookie)
            match=re.fullmatch(r"/(?:admin/)?notifications/(\d+)",path)
            if match and method in {"POST", "DELETE"}:
                data=form_data(environ)
                token=data.get("csrf", "") or environ.get("HTTP_X_CSRF_TOKEN", "")
                if not secrets.compare_digest(token, session["csrf"]):return send(start_response,"Formulir kedaluwarsa.","400 Bad Request")
                if method=="DELETE" or data.get("_method","").upper()=="DELETE":cursor.execute("DELETE FROM notifications WHERE id=%s AND user_id=%s",(match.group(1),user["id"]))
                else:cursor.execute("UPDATE notifications SET `read`=1,updated_at=NOW() WHERE id=%s AND user_id=%s",(match.group(1),user["id"]))
                db.commit();return redirect(start_response,page_path,session_cookie)
            if path in {"/notifications","/admin/notifications"} and method=="GET":
                cursor.execute("SELECT * FROM notifications WHERE user_id=%s ORDER BY id DESC LIMIT 200",(user["id"],));notifications=cursor.fetchall()
                cursor.execute("SELECT COUNT(*) AS total FROM notifications WHERE user_id=%s AND `read`=0",(user["id"],));unread=cursor.fetchone()["total"]
                return render(start_response,"notifications.html",user=user,csrf=session["csrf"],notifications=notifications,unread=unread,response_headers=session_cookie)
    except Exception as error:
        print(f"Notifications error: {error}")
        return render(start_response,"message.html",title="Notifikasi belum tersedia",message="Tabel notifications tidak ditemukan atau database belum tersambung.",response_headers=session_cookie)
    return None


def room_move_routes(environ, start_response, path, method, session, session_cookie):
    """Permintaan pindah kamar penghuni yang harus disetujui admin."""
    if path not in {"/tenant/pindah-kamar", "/admin/pindah-kamar"}:
        return None
    user=session.get("user")
    is_admin=path.startswith("/admin/")
    denied=admin_required(start_response,user,session_cookie) if is_admin else (redirect(start_response,"/login",session_cookie) if not user else (redirect(start_response,"/admin/dashboard",session_cookie) if user.get("role")!="penyewa" else None))
    if denied:return denied
    try:
        with connect() as db,db.cursor() as cursor:
            cursor.execute("""CREATE TABLE IF NOT EXISTS permintaan_pindah_kamar (
                id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
                user_id BIGINT UNSIGNED NOT NULL,pemesanan_id BIGINT UNSIGNED NOT NULL,
                kamar_lama_id BIGINT UNSIGNED NOT NULL,kamar_baru_id BIGINT UNSIGNED NOT NULL,
                alasan TEXT NULL,status VARCHAR(30) NOT NULL DEFAULT 'menunggu',
                tanggapan_admin TEXT NULL,created_at TIMESTAMP NULL,updated_at TIMESTAMP NULL,
                KEY pindah_user_status_idx(user_id,status),KEY pindah_booking_idx(pemesanan_id)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""")
            if not is_admin and method=="GET":
                cursor.execute("SELECT p.id,p.kamar_id,p.tanggal_masuk,p.tanggal_keluar,k.no_kamar,k.harga FROM pemesanans p JOIN kamars k ON k.id=p.kamar_id WHERE p.user_id=%s AND p.status_pemesanan IN ('aktif','berjalan') ORDER BY p.id DESC LIMIT 1",(user["id"],));booking=cursor.fetchone()
                cursor.execute("SELECT id,no_kamar,harga,fasilitas,foto FROM kamars WHERE status='tersedia' ORDER BY no_kamar");rooms=cursor.fetchall()
                cursor.execute("SELECT r.*,old.no_kamar AS kamar_lama,new.no_kamar AS kamar_baru FROM permintaan_pindah_kamar r JOIN kamars old ON old.id=r.kamar_lama_id JOIN kamars new ON new.id=r.kamar_baru_id WHERE r.user_id=%s ORDER BY r.id DESC LIMIT 30",(user["id"],));requests=cursor.fetchall()
                return render(start_response,"tenant_room_move.html",user=user,csrf=session["csrf"],booking=booking,rooms=rooms,requests=requests,flash=session.pop("flash",None),response_headers=session_cookie)
            if not is_admin and method=="POST":
                data=form_data(environ)
                if not csrf_valid(data,session):return send(start_response,"Formulir kedaluwarsa.","400 Bad Request")
                try:target_id=int(data.get("kamar_baru_id","0"))
                except ValueError:target_id=0
                reason=data.get("alasan","").strip()
                if len(reason)>1000:return send(start_response,"Alasan maksimal 1.000 karakter.","400 Bad Request")
                cursor.execute("SELECT p.id,p.kamar_id,p.status_pemesanan,k.no_kamar FROM pemesanans p JOIN kamars k ON k.id=p.kamar_id WHERE p.user_id=%s AND p.status_pemesanan IN ('aktif','berjalan') ORDER BY p.id DESC LIMIT 1 FOR UPDATE",(user["id"],));booking=cursor.fetchone()
                cursor.execute("SELECT id,no_kamar FROM kamars WHERE id=%s AND status='tersedia' FOR UPDATE",(target_id,));target=cursor.fetchone()
                cursor.execute("SELECT id FROM permintaan_pindah_kamar WHERE user_id=%s AND status='menunggu' LIMIT 1",(user["id"],));pending=cursor.fetchone()
                if not booking or not target or int(booking["kamar_id"])==target_id or pending:
                    flash(session,"Pilih kamar kosong yang berbeda. Pastikan tidak ada permintaan pindah yang sedang menunggu.","error")
                    return redirect(start_response,"/tenant/pindah-kamar",session_cookie)
                cursor.execute("INSERT INTO permintaan_pindah_kamar(user_id,pemesanan_id,kamar_lama_id,kamar_baru_id,alasan,status,created_at,updated_at) VALUES(%s,%s,%s,%s,%s,'menunggu',NOW(),NOW())",(user["id"],booking["id"],booking["kamar_id"],target_id,reason or None))
                cursor.execute("SELECT id FROM users WHERE role='admin' ORDER BY id LIMIT 1");admin=cursor.fetchone()
                if admin:cursor.execute("INSERT INTO notifications(user_id,type,message,`read`,created_at,updated_at) VALUES(%s,'permintaan_pindah_kamar',%s,0,NOW(),NOW())",(admin["id"],f"{user['name']} meminta pindah dari kamar {booking['no_kamar']} ke kamar {target['no_kamar']}."))
                db.commit();flash(session,"Permintaan pindah kamar terkirim. Kamar saat ini tetap aktif sampai admin memutuskan.")
                return redirect(start_response,"/tenant/pindah-kamar",session_cookie)
            if is_admin and method=="GET":
                cursor.execute("SELECT r.*,u.name AS user_name,u.email,old.no_kamar AS kamar_lama,new.no_kamar AS kamar_baru,new.harga AS harga_baru FROM permintaan_pindah_kamar r JOIN users u ON u.id=r.user_id JOIN kamars old ON old.id=r.kamar_lama_id JOIN kamars new ON new.id=r.kamar_baru_id ORDER BY FIELD(r.status,'menunggu','disetujui','ditolak'),r.id DESC LIMIT 100")
                requests=cursor.fetchall()
                return render(start_response,"admin_room_moves.html",user=user,csrf=session["csrf"],active="/admin/pindah-kamar",requests=requests,flash=session.pop("flash",None),response_headers=session_cookie)
            if is_admin and method=="POST":
                data=form_data(environ)
                if not csrf_valid(data,session):return send(start_response,"Formulir kedaluwarsa.","400 Bad Request")
                try:move_id=int(data.get("permintaan_id","0"))
                except ValueError:move_id=0
                decision=data.get("keputusan","");reply=data.get("tanggapan","").strip()
                if decision not in {"disetujui","ditolak"}:
                    flash(session,"Pilih keputusan disetujui atau ditolak.","error");return redirect(start_response,"/admin/pindah-kamar",session_cookie)
                cursor.execute("SELECT * FROM permintaan_pindah_kamar WHERE id=%s FOR UPDATE",(move_id,));request=cursor.fetchone()
                if not request or request["status"]!="menunggu":
                    flash(session,"Permintaan tidak ditemukan atau sudah diproses.","error")
                elif decision=="disetujui":
                    cursor.execute("SELECT id,kamar_id FROM pemesanans WHERE id=%s AND user_id=%s AND status_pemesanan IN ('aktif','berjalan') FOR UPDATE",(request["pemesanan_id"],request["user_id"]));booking=cursor.fetchone()
                    cursor.execute("SELECT id,no_kamar FROM kamars WHERE id=%s AND status='tersedia' FOR UPDATE",(request["kamar_baru_id"],));new_room=cursor.fetchone()
                    if not booking or int(booking["kamar_id"])!=int(request["kamar_lama_id"]) or not new_room:
                        flash(session,"Permintaan tidak dapat disetujui: kamar lama atau kamar tujuan sudah berubah.","error")
                    else:
                        cursor.execute("UPDATE kamars SET status='tersedia',updated_at=NOW() WHERE id=%s",(request["kamar_lama_id"],))
                        cursor.execute("UPDATE kamars SET status='terisi',updated_at=NOW() WHERE id=%s",(request["kamar_baru_id"],))
                        cursor.execute("UPDATE pemesanans SET kamar_id=%s,updated_at=NOW() WHERE id=%s",(request["kamar_baru_id"],request["pemesanan_id"]))
                        cursor.execute("UPDATE permintaan_pindah_kamar SET status='disetujui',tanggapan_admin=%s,updated_at=NOW() WHERE id=%s",(reply or "Disetujui admin.",move_id))
                        cursor.execute("INSERT INTO notifications(user_id,type,message,`read`,created_at,updated_at) VALUES(%s,'pindah_kamar_disetujui',%s,0,NOW(),NOW())",(request["user_id"],f"Permintaan pindah kamar disetujui. Kamar Anda sekarang {new_room['no_kamar']}. Harga baru Rp {float(new_room['harga']):,.0f} per bulan berlaku pada tagihan berikutnya."))
                        flash(session,"Pindah kamar disetujui. Kamar lama dikosongkan dan kamar baru ditandai terisi.")
                else:
                    cursor.execute("UPDATE permintaan_pindah_kamar SET status='ditolak',tanggapan_admin=%s,updated_at=NOW() WHERE id=%s",(reply or "Permintaan belum dapat disetujui.",move_id))
                    cursor.execute("INSERT INTO notifications(user_id,type,message,`read`,created_at,updated_at) VALUES(%s,'pindah_kamar_ditolak',%s,0,NOW(),NOW())",(request["user_id"],"Permintaan pindah kamar ditolak admin. "+(reply or "Silakan hubungi pengelola untuk informasi.")))
                    flash(session,"Keputusan penolakan dan pesan sudah dikirim kepada penghuni.")
                db.commit();return redirect(start_response,"/admin/pindah-kamar",session_cookie)
    except Exception as error:
        print(f"Room move error: {error}")
        return render(start_response,"message.html",title="Pindah kamar belum tersedia",message="Pastikan MySQL aktif dan jalankan upgrade_database.py --apply agar tabel permintaan pindah kamar tersedia.",response_headers=session_cookie)
    return None


def tenant_room_services(environ, start_response, path, method, session, session_cookie):
    """Fitur penghuni: detail sewa, perpanjangan, dan rating kamar."""
    if path not in {"/tenant/kamar-saya", "/tenant/perpanjang-sewa", "/tenant/rating"}:
        return None
    user = session.get("user")
    if not user:
        return redirect(start_response, "/login", session_cookie)
    if user.get("role") != "penyewa":
        return redirect(start_response, "/admin/dashboard", session_cookie)
    try:
        with connect() as db, db.cursor() as cursor:
            cursor.execute(
                "SELECT p.*,COALESCE(p.tanggal_masuk,p.tanggal_pemesanan) AS tanggal_masuk,"
                "COALESCE(p.tanggal_keluar,DATE_ADD(COALESCE(p.tanggal_masuk,p.tanggal_pemesanan),INTERVAL p.durasi_sewa MONTH)) AS tanggal_keluar,"
                "k.no_kamar,k.harga,k.fasilitas,k.deskripsi,k.foto "
                "FROM pemesanans p JOIN kamars k ON k.id=p.kamar_id "
                "WHERE p.user_id=%s AND p.status_pemesanan IN ('aktif','berjalan') "
                "ORDER BY p.id DESC LIMIT 1", (user["id"],))
            booking = cursor.fetchone()

            if path == "/tenant/kamar-saya" and method == "GET":
                if not booking:
                    flash(session, "Belum ada kamar aktif pada akun Anda.", "error")
                    return redirect(start_response, "/tenant/dashboard", session_cookie)
                return render(start_response, "tenant_my_room.html", user=user, csrf=session["csrf"],
                              booking=booking, today=date.today(), response_headers=session_cookie)

            if path == "/tenant/perpanjang-sewa" and method == "GET":
                if not booking:
                    flash(session, "Perpanjangan hanya tersedia untuk penghuni dengan kamar aktif.", "error")
                    return redirect(start_response, "/tenant/dashboard", session_cookie)
                return render(start_response, "tenant_renewal.html", user=user, csrf=session["csrf"],
                              booking=booking, response_headers=session_cookie)

            if path == "/tenant/perpanjang-sewa" and method == "POST":
                data = form_data(environ)
                if not csrf_valid(data, session):
                    return send(start_response, "Formulir kedaluwarsa.", "400 Bad Request")
                try:
                    months = int(data.get("durasi_perpanjangan", "0"))
                except ValueError:
                    months = 0
                if not booking or not 1 <= months <= 12:
                    flash(session, "Durasi perpanjangan harus 1 sampai 12 bulan.", "error")
                    return redirect(start_response, "/tenant/perpanjang-sewa", session_cookie)
                amount = float(booking["harga"]) * months
                cursor.execute(
                    "INSERT INTO pembayarans(user_id,pemesanan_id,tanggal_pembayaran,jatuh_tempo,nominal,"
                    "metode_pembayaran,status_pembayaran,keterangan,created_at,updated_at) "
                    "VALUES(%s,%s,CURDATE(),DATE_ADD(CURDATE(),INTERVAL 7 DAY),%s,'transfer','belum_bayar',%s,NOW(),NOW())",
                    (user["id"], booking["id"], amount, f"Perpanjangan sewa {months} bulan"))
                db.commit()
                flash(session, "Permintaan perpanjangan tersimpan. Tagihan jatuh tempo dalam 7 hari.")
                return redirect(start_response, "/tenant/pembayaran", session_cookie)

            if path == "/tenant/rating" and method == "GET":
                cursor.execute(
                    "SELECT p.id,p.tanggal_masuk,p.tanggal_keluar,k.no_kamar,k.foto,r.rating,r.ulasan "
                    "FROM pemesanans p JOIN kamars k ON k.id=p.kamar_id "
                    "LEFT JOIN ratings r ON r.user_id=p.user_id AND r.kamar_id=p.kamar_id "
                    "WHERE p.user_id=%s AND p.status_pemesanan IN ('aktif','berjalan','selesai') "
                    "ORDER BY p.created_at DESC,p.id DESC LIMIT 1", (user["id"],))
                rateable = cursor.fetchone()
                if not rateable:
                    flash(session, "Rating tersedia setelah Anda memiliki pemesanan aktif atau selesai.", "error")
                    return redirect(start_response, "/tenant/dashboard", session_cookie)
                return render(start_response, "tenant_rating.html", user=user, csrf=session["csrf"],
                              booking=rateable, flash=session.pop("flash",None), response_headers=session_cookie)

            if path == "/tenant/rating" and method == "POST":
                data = form_data(environ)
                if not csrf_valid(data, session):
                    return send(start_response, "Formulir kedaluwarsa.", "400 Bad Request")
                try:
                    booking_id, stars = int(data.get("pemesanan_id", "0")), int(data.get("rating", "0"))
                except ValueError:
                    booking_id, stars = 0, 0
                review = data.get("ulasan", "").strip()
                if stars not in range(1, 6) or len(review) > 500:
                    flash(session, "Rating harus 1–5 bintang dan ulasan maksimal 500 karakter.", "error")
                    return redirect(start_response, "/tenant/rating", session_cookie)
                cursor.execute("SELECT id,kamar_id FROM pemesanans WHERE id=%s AND user_id=%s AND status_pemesanan IN ('aktif','berjalan','selesai')", (booking_id, user["id"]))
                owned = cursor.fetchone()
                if not owned:
                    flash(session, "Pemesanan tidak valid untuk diberi rating.", "error")
                else:
                    cursor.execute(
                        "INSERT INTO ratings(user_id,pemesanan_id,kamar_id,rating,ulasan,created_at,updated_at) "
                        "VALUES(%s,%s,%s,%s,%s,NOW(),NOW()) ON DUPLICATE KEY UPDATE "
                        "pemesanan_id=VALUES(pemesanan_id),rating=VALUES(rating),ulasan=VALUES(ulasan),updated_at=NOW()",
                        (user["id"], booking_id, owned["kamar_id"], stars, review or None))
                    db.commit()
                    flash(session, "Rating berhasil dikirim. Terima kasih atas masukan Anda.")
                return redirect(start_response, "/tenant/rating", session_cookie)
    except Exception as error:
        print(f"Tenant room service error: {error}")
        return render(start_response, "message.html", title="Fitur penghuni belum tersedia",
                      message="Periksa koneksi database dan jalankan pemeriksaan upgrade_database.py untuk tabel rating.",
                      response_headers=session_cookie)
    return None


def admin_transaction_routes(environ, start_response, path, method, session, session_cookie):
    """Pencatatan check-in langsung oleh admin dan pembayaran manual."""
    if path not in {"/transaksi", "/transaksi/check-in", "/transaksi/store", "/keuangan/create", "/keuangan", "/admin/transaksi", "/admin/transaksi/check-in", "/admin/transaksi/store", "/admin/keuangan/create", "/admin/keuangan"}:
        return None
    user = session.get("user")
    denied = admin_required(start_response, user, session_cookie)
    if denied:
        return denied
    try:
        with connect() as db, db.cursor() as cursor:
            if path in {"/transaksi/check-in", "/admin/transaksi/check-in"} and method == "GET":
                cursor.execute("SELECT u.id,u.name,u.email FROM users u WHERE u.role='penyewa' AND NOT EXISTS "
                               "(SELECT 1 FROM pemesanans p WHERE p.user_id=u.id AND p.status_pemesanan IN "
                               "('pending','menunggu_dp','menunggu_deposit','menunggu_checkin','aktif','berjalan')) ORDER BY u.name")
                tenants = cursor.fetchall()
                cursor.execute("SELECT id,no_kamar,harga FROM kamars WHERE status='tersedia' ORDER BY no_kamar")
                rooms = cursor.fetchall()
                cursor.execute("SELECT p.id,p.user_id,p.kamar_id,p.tanggal_masuk,p.tanggal_keluar,p.deposit_status,"
                               "u.name AS user_name,u.email,k.no_kamar,k.harga,"
                               "(SELECT t.id FROM transaksi_pembayarans t JOIN pembayarans i ON i.id=t.pembayaran_id "
                               "WHERE i.pemesanan_id=p.id AND i.tipe_pembayaran='bulanan' AND t.status='menunggu_verifikasi' "
                               "ORDER BY t.id DESC LIMIT 1) AS pending_tx_id,"
                               "(SELECT t.metode_pembayaran FROM transaksi_pembayarans t JOIN pembayarans i ON i.id=t.pembayaran_id "
                               "WHERE i.pemesanan_id=p.id AND i.tipe_pembayaran='bulanan' AND t.status='menunggu_verifikasi' "
                               "ORDER BY t.id DESC LIMIT 1) AS pending_method,"
                               "(SELECT t.bukti_pembayaran FROM transaksi_pembayarans t JOIN pembayarans i ON i.id=t.pembayaran_id "
                               "WHERE i.pemesanan_id=p.id AND i.tipe_pembayaran='bulanan' AND t.status='menunggu_verifikasi' "
                               "ORDER BY t.id DESC LIMIT 1) AS pending_proof "
                               "FROM pemesanans p JOIN users u ON u.id=p.user_id JOIN kamars k ON k.id=p.kamar_id "
                               "WHERE p.status_pemesanan='menunggu_checkin' AND p.deposit_status='lunas' ORDER BY p.id DESC")
                app_checkins = cursor.fetchall()
                return render(start_response, "admin_manual_checkin.html", user=user, csrf=session["csrf"],
                              active="/transaksi", tenants=tenants, rooms=rooms, app_checkins=app_checkins,
                              today=date.today().isoformat(), flash=session.pop("flash", None),
                              response_headers=session_cookie)
            if path in {"/transaksi/store", "/admin/transaksi/store"} and method == "POST":
                data = form_data(environ)
                if not csrf_valid(data, session):
                    return send(start_response, "Formulir kedaluwarsa.", "400 Bad Request")
                try:
                    tenant_id, room_id = int(data.get("user_id", "0")), int(data.get("kamar_id", "0"))
                    duration, start = int(data.get("durasi", "0")), date.fromisoformat(data.get("tanggal_masuk", ""))
                except (ValueError, TypeError):
                    return send(start_response, "Data check-in tidak valid.", "400 Bad Request")
                if not 1 <= duration <= 24 or start < date.today():
                    flash(session, "Tanggal masuk tidak boleh lampau dan durasi harus 1–24 bulan.", "error")
                    return redirect(start_response, "/transaksi/check-in", session_cookie)
                cursor.execute("SELECT id FROM users WHERE id=%s AND role='penyewa'", (tenant_id,))
                tenant = cursor.fetchone()
                if tenant:
                    cursor.execute("SELECT id FROM pemesanans WHERE user_id=%s AND status_pemesanan IN "
                                   "('pending','menunggu_dp','menunggu_deposit','menunggu_checkin','aktif','berjalan') LIMIT 1 FOR UPDATE",
                                   (tenant_id,))
                    if cursor.fetchone():
                        flash(session, "Penghuni sudah memiliki pesanan atau kamar aktif. Lanjutkan check-in dari data pemesanan agar kamar dan akun tetap terhubung.", "error")
                        return redirect(start_response, "/transaksi/check-in", session_cookie)
                cursor.execute("SELECT * FROM kamars WHERE id=%s AND status='tersedia' FOR UPDATE", (room_id,))
                room = cursor.fetchone()
                if not tenant or not room:
                    flash(session, "Penghuni atau kamar tersedia tidak ditemukan.", "error")
                    return redirect(start_response, "/transaksi/check-in", session_cookie)
                month = start.month - 1 + duration
                year, month = start.year + month // 12, month % 12 + 1
                day = min(start.day, [31, 29 if year % 4 == 0 and (year % 100 != 0 or year % 400 == 0) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1])
                end = start.replace(year=year, month=month, day=day)
                price = float(room["harga"])
                cursor.execute("INSERT INTO pemesanans(user_id,kamar_id,tanggal_pemesanan,tanggal_masuk,tanggal_keluar,durasi_sewa,total_harga,status_pemesanan,deposit_status,payment_type,created_at,updated_at) VALUES(%s,%s,%s,%s,%s,%s,%s,'aktif','lunas','monthly',NOW(),NOW())", (tenant_id, room_id, start.isoformat(), start.isoformat(), end.isoformat(), duration, price * duration))
                cursor.execute("UPDATE kamars SET status='terisi',updated_at=NOW() WHERE id=%s", (room_id,))
                db.commit()
                flash(session, "Check-in penghuni berhasil dicatat dan kamar ditandai terisi.")
                return redirect(start_response, "/admin/penghuni", session_cookie)
            if path in {"/keuangan/create", "/admin/keuangan/create"} and method == "GET":
                query = parse_qs(environ.get("QUERY_STRING", ""))
                cursor.execute("SELECT i.id,i.nominal,i.jatuh_tempo,i.keterangan,u.name,k.no_kamar FROM pembayarans i JOIN users u ON u.id=i.user_id LEFT JOIN pemesanans p ON p.id=i.pemesanan_id LEFT JOIN kamars k ON k.id=p.kamar_id WHERE i.nominal>i.jumlah_dibayar ORDER BY i.jatuh_tempo")
                invoices = cursor.fetchall()
                return render(start_response, "admin_manual_payment.html", user=user, csrf=session["csrf"],
                              active="/admin/keuangan", invoices=invoices,
                              selected=query.get("pembayaran_id", [""])[0], today=date.today().isoformat(),
                              response_headers=session_cookie)
            if path in {"/keuangan", "/admin/keuangan"} and method == "POST":
                data, upload = request_data(environ)
                if not csrf_valid(data, session):
                    return send(start_response, "Formulir kedaluwarsa.", "400 Bad Request")
                try:
                    invoice_id, amount = int(data.get("pembayaran_id", "0")), float(data.get("jumlah_pembayaran", "0"))
                    paid_date = date.fromisoformat(data.get("tanggal_pembayaran", ""))
                except (ValueError, TypeError):
                    return send(start_response, "Data pembayaran tidak valid.", "400 Bad Request")
                cursor.execute("SELECT * FROM pembayarans WHERE id=%s FOR UPDATE", (invoice_id,))
                invoice = cursor.fetchone()
                if not invoice or amount <= 0:
                    flash(session, "Tagihan tidak ditemukan atau nominal tidak valid.", "error")
                    return redirect(start_response, "/admin/keuangan", session_cookie)
                cursor.execute("SELECT COALESCE(SUM(nominal),0) AS paid FROM transaksi_pembayarans WHERE pembayaran_id=%s AND status='valid'", (invoice_id,))
                existing = float(cursor.fetchone()["paid"] or 0)
                if amount + existing > float(invoice["nominal"]):
                    flash(session, "Nominal melebihi sisa tagihan.", "error")
                    return redirect(start_response, "/keuangan/create", session_cookie)
                proof = save_payment_proof(upload) if upload else None
                cursor.execute("INSERT INTO transaksi_pembayarans(pembayaran_id,user_id,kode_transaksi,nominal,tanggal_pembayaran,metode_pembayaran,catatan,bukti_pembayaran,status,request_key,verified_by,verified_at,created_at,updated_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'valid',%s,%s,NOW(),NOW(),NOW())", (invoice_id, invoice["user_id"], "TRX-"+secrets.token_hex(12).upper(), amount, paid_date.isoformat(), data.get("metode_pembayaran") or "transfer", data.get("catatan") or "Pembayaran dicatat admin", proof, secrets.token_hex(16), user["id"]))
                cursor.execute("UPDATE pembayarans SET jumlah_dibayar=%s,status_pembayaran=%s,updated_at=NOW() WHERE id=%s", (existing + amount, "lunas" if existing + amount >= float(invoice["nominal"]) else "belum_lunas", invoice_id))
                db.commit()
                flash(session, "Pembayaran manual berhasil dicatat.")
                return redirect(start_response, f"/admin/keuangan", session_cookie)
            if path in {"/transaksi", "/admin/transaksi"} and method == "GET":
                cursor.execute("SELECT p.id,p.tanggal_masuk,p.tanggal_keluar,p.status_pemesanan,u.name,k.no_kamar FROM pemesanans p JOIN users u ON u.id=p.user_id JOIN kamars k ON k.id=p.kamar_id ORDER BY p.id DESC LIMIT 200")
                rows = cursor.fetchall()
                return render(start_response, "admin_transactions.html", user=user, csrf=session["csrf"],
                              active="/admin/transaksi", rows=rows, response_headers=session_cookie)
    except Exception as error:
        print(f"Admin transaction error: {error}")
        return render(start_response, "message.html", title="Transaksi belum tersedia",
                      message="Periksa koneksi database dan jalankan upgrade_database.py bila tabel tambahan belum ada.",
                      response_headers=session_cookie)
    return None


def api_room_routes(environ, start_response, path, method, session, session_cookie):
    """API JSON untuk kamar, setara routes/api.php Laravel."""
    if path != "/api/kamar" and not re.fullmatch(r"/api/kamar/\d+", path):
        return None
    item_match = re.fullmatch(r"/api/kamar/(\d+)", path)
    if method == "GET":
        query = parse_qs(environ.get("QUERY_STRING", ""))
        search = query.get("q", [""])[0].strip()
        status = query.get("status", [""])[0].strip()
        try:
            with connect() as db, db.cursor() as cursor:
                if item_match:
                    cursor.execute("SELECT * FROM kamars WHERE id=%s", (item_match.group(1),))
                    room = cursor.fetchone()
                    if not room:
                        return send_json(start_response, {"message": "Kamar tidak ditemukan."}, "404 Not Found")
                    return send_json(start_response, {"data": room})
                conditions, params = [], []
                if search:
                    conditions.append("(no_kamar LIKE %s OR fasilitas LIKE %s OR deskripsi LIKE %s)")
                    params.extend([f"%{search}%"] * 3)
                if status:
                    conditions.append("status=%s")
                    params.append(status)
                sql = "SELECT * FROM kamars"
                if conditions:
                    sql += " WHERE " + " AND ".join(conditions)
                sql += " ORDER BY id DESC"
                cursor.execute(sql, params)
                return send_json(start_response, {"data": cursor.fetchall()})
        except Exception as error:
            print(f"Room API read error: {error}")
            return send_json(start_response, {"message": "Database kamar belum dapat dibaca."}, "503 Service Unavailable")

    user = session.get("user")
    if not user:
        return send_json(start_response, {"message": "Login admin diperlukan."}, "401 Unauthorized", session_cookie)
    if user.get("role") != "admin":
        return send_json(start_response, {"message": "Akses hanya untuk admin."}, "403 Forbidden", session_cookie)

    data, upload = api_request_data(environ)
    token = environ.get("HTTP_X_CSRF_TOKEN", "") or data.get("csrf", "") or data.get("_token", "")
    if not secrets.compare_digest(token, session.get("csrf", "")):
        return send_json(start_response, {"message": "Token CSRF tidak valid."}, "419 Authentication Timeout", session_cookie)
    no_kamar = str(data.get("no_kamar", "")).strip()
    fasilitas = str(data.get("fasilitas", "")).strip()
    deskripsi = str(data.get("deskripsi", "")).strip()
    try:
        price = float(data.get("harga", ""))
    except (ValueError, TypeError):
        price = -1
    status = str(data.get("status", "")).strip()
    allowed_status = {"tersedia", "terisi", "pending"}
    if method in {"POST", "PUT", "PATCH"}:
        errors = {}
        if not no_kamar or len(no_kamar) > 255:
            errors["no_kamar"] = ["Nomor kamar wajib diisi maksimal 255 karakter."]
        if price < 0:
            errors["harga"] = ["Harga harus berupa angka nol atau lebih."]
        if not fasilitas:
            errors["fasilitas"] = ["Fasilitas wajib diisi."]
        if status not in allowed_status:
            errors["status"] = ["Status harus tersedia, terisi, atau pending."]
        if errors:
            return send_json(start_response, {"message": "Validasi gagal", "errors": errors}, "422 Unprocessable Entity", session_cookie)

    try:
        with connect() as db, db.cursor() as cursor:
            if method == "POST" and path == "/api/kamar":
                cursor.execute("SELECT id FROM kamars WHERE no_kamar=%s LIMIT 1", (no_kamar,))
                if cursor.fetchone():
                    return send_json(start_response, {"message": "Validasi gagal", "errors": {"no_kamar": ["Nomor kamar sudah digunakan."]}}, "422 Unprocessable Entity", session_cookie)
                photo = save_room_photo(upload) if upload else None
                cursor.execute("INSERT INTO kamars(no_kamar,harga,fasilitas,deskripsi,status,foto,created_at,updated_at) VALUES(%s,%s,%s,%s,%s,%s,NOW(),NOW())", (no_kamar, price, fasilitas, deskripsi or None, status, photo))
                room_id = cursor.lastrowid
                db.commit()
                cursor.execute("SELECT * FROM kamars WHERE id=%s", (room_id,))
                return send_json(start_response, {"message": "Kamar berhasil ditambahkan", "data": cursor.fetchone()}, "201 Created", session_cookie)

            if item_match and method in {"PUT", "PATCH"}:
                room_id = item_match.group(1)
                cursor.execute("SELECT * FROM kamars WHERE id=%s", (room_id,))
                room = cursor.fetchone()
                if not room:
                    return send_json(start_response, {"message": "Kamar tidak ditemukan."}, "404 Not Found", session_cookie)
                cursor.execute("SELECT id FROM kamars WHERE no_kamar=%s AND id<>%s LIMIT 1", (no_kamar, room_id))
                if cursor.fetchone():
                    return send_json(start_response, {"message": "Validasi gagal", "errors": {"no_kamar": ["Nomor kamar sudah digunakan."]}}, "422 Unprocessable Entity", session_cookie)
                photo = save_room_photo(upload) if upload else room.get("foto")
                cursor.execute("UPDATE kamars SET no_kamar=%s,harga=%s,fasilitas=%s,deskripsi=%s,status=%s,foto=%s,updated_at=NOW() WHERE id=%s", (no_kamar, price, fasilitas, deskripsi or None, status, photo, room_id))
                db.commit()
                cursor.execute("SELECT * FROM kamars WHERE id=%s", (room_id,))
                return send_json(start_response, {"message": "Kamar berhasil diupdate", "data": cursor.fetchone()}, headers=session_cookie)

            if item_match and method == "DELETE":
                room_id = item_match.group(1)
                cursor.execute("SELECT id FROM kamars WHERE id=%s", (room_id,))
                room = cursor.fetchone()
                if not room:
                    return send_json(start_response, {"message": "Kamar tidak ditemukan."}, "404 Not Found", session_cookie)
                cursor.execute("SELECT id FROM pemesanans WHERE kamar_id=%s LIMIT 1", (room_id,))
                has_bookings = cursor.fetchone()
                cursor.execute("SELECT id FROM riwayat_harga_kamars WHERE kamar_id=%s LIMIT 1", (room_id,))
                has_price_history = cursor.fetchone()
                if has_bookings or has_price_history:
                    return send_json(start_response, {"message": "Kamar dengan riwayat pemesanan atau harga tidak dapat dihapus."}, "409 Conflict", session_cookie)
                cursor.execute("DELETE FROM kamars WHERE id=%s", (room_id,))
                db.commit()
                return send_json(start_response, {"message": "Kamar berhasil dihapus"}, headers=session_cookie)
    except ValueError as error:
        return send_json(start_response, {"message": str(error)}, "422 Unprocessable Entity", session_cookie)
    except Exception as error:
        print(f"Room API write error: {error}")
        return send_json(start_response, {"message": "Permintaan API gagal diproses."}, "500 Internal Server Error", session_cookie)
    return send_json(start_response, {"message": "Metode API tidak didukung."}, "405 Method Not Allowed", session_cookie)


def render(start_response, name, **context):
    response_headers = context.pop("response_headers", None)
    # The Laravel admin layout shows a live notification dropdown on every page.
    if (name.startswith("admin_") or name == "notifications.html") and (context.get("user") or {}).get("role") == "admin":
        context.setdefault("notification_preview", [])
        context.setdefault("unread_notifications", 0)
        try:
            with connect() as db, db.cursor() as cursor:
                cursor.execute("SELECT id,message,created_at FROM notifications WHERE user_id=%s ORDER BY id DESC LIMIT 5", (context["user"]["id"],))
                context["notification_preview"] = cursor.fetchall()
                cursor.execute("SELECT COUNT(*) AS total FROM notifications WHERE user_id=%s AND `read`=0", (context["user"]["id"],))
                context["unread_notifications"] = cursor.fetchone()["total"]
        except Exception as error:
            print(f"Admin notification preview error: {error}")
    return send(start_response, templates.get_template(name).render(**context), headers=response_headers)


def safe_static(path, start_response):
    for prefix, folder in (("/storage/", PROJECT_ROOT / "public" / "storage"), ("/build/", PROJECT_ROOT / "public" / "build")):
        if path.startswith(prefix):
            root = folder.resolve()
            target = (folder / Path(path[len(prefix):])).resolve()
            if root not in target.parents or not target.is_file():
                break
            data = target.read_bytes()
            kind = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
            return send(start_response, data, headers=[("Cache-Control", "public, max-age=3600")], content_type=kind)
    return None


def application(environ, start_response):
    path = unquote(environ.get("PATH_INFO", "/"))
    method = environ.get("REQUEST_METHOD", "GET").upper()
    session_id, session = get_session(environ)
    session_cookie = [cookie_header(session_id)]
    user = session.get("user")

    # Endpoint health bawaan Laravel; tetap tersedia untuk pemeriksaan server.
    if path == "/up" and method in {"GET", "HEAD"}:
        return send(start_response, "OK", "200 OK", content_type="text/plain; charset=utf-8")

    static_response = safe_static(path, start_response)
    if static_response is not None:
        return static_response

    api_response=api_room_routes(environ,start_response,path,method,session,session_cookie)
    if api_response is not None:
        return api_response

    kiosk_response = kiosk_routes(environ, start_response, path, method, session, session_cookie)
    if kiosk_response is not None:
        return kiosk_response

    complaint_response = complaint_routes(environ,start_response,path,method,session,session_cookie)
    if complaint_response is not None:
        return complaint_response

    rating_admin_response = admin_rating_routes(environ, start_response, path, method, session, session_cookie)
    if rating_admin_response is not None:
        return rating_admin_response

    tenant_admin_response=tenant_admin_routes(environ,start_response,path,method,session,session_cookie)
    if tenant_admin_response is not None:
        return tenant_admin_response

    finance_response=tenant_finance_routes(environ,start_response,path,method,session,session_cookie)
    if finance_response is not None:
        return finance_response

    notification_response=notification_routes(environ,start_response,path,method,session,session_cookie)
    if notification_response is not None:
        return notification_response

    room_move_response=room_move_routes(environ,start_response,path,method,session,session_cookie)
    if room_move_response is not None:
        return room_move_response

    tenant_room_response=tenant_room_services(environ,start_response,path,method,session,session_cookie)
    if tenant_room_response is not None:
        return tenant_room_response

    admin_transaction_response=admin_transaction_routes(environ,start_response,path,method,session,session_cookie)
    if admin_transaction_response is not None:
        return admin_transaction_response

    admin_finance_response=admin_finance_routes(environ,start_response,path,method,session,session_cookie)
    if admin_finance_response is not None:
        return admin_finance_response

    booking_response=booking_routes(environ,start_response,path,method,session,session_cookie)
    if booking_response is not None:
        return booking_response

    room_response = admin_rooms(environ, start_response, path, method, session, session_cookie)
    if room_response is not None:
        return room_response

    if path in {"/", "/cari-kamar"} and method == "GET":
        try:
            with connect() as db, db.cursor() as cursor:
                rooms = fetch_catalog_rooms(cursor)
            return render(start_response, "public_rooms.html", rooms=assign_catalog_photos(rooms), user=user, maps_url=KOST_MAPS_URL, whatsapp_url=KOST_WHATSAPP_URL, response_headers=session_cookie)
        except Exception as error:
            print(f"Python backend database error: {error}")
            rooms = assign_catalog_photos(sample_public_rooms())
            return render(start_response, "public_rooms.html", rooms=rooms, user=user, demo_mode=True, maps_url=KOST_MAPS_URL, whatsapp_url=KOST_WHATSAPP_URL, response_headers=session_cookie)

    if path.startswith("/cari-kamar/") and method == "GET":
        room_id = path.removeprefix("/cari-kamar/").strip("/")
        if not room_id.isdigit():
            return send(start_response, "Tidak ditemukan", "404 Not Found")
        try:
            with connect() as db, db.cursor() as cursor:
                cursor.execute("SELECT id,no_kamar,harga,fasilitas,deskripsi,status,foto FROM kamars WHERE id=%s", (int(room_id),))
                room = cursor.fetchone()
            if room is None:
                return send(start_response, "Kamar tidak ditemukan", "404 Not Found")
            with connect() as db, db.cursor() as cursor:
                cursor.execute("SELECT COALESCE(AVG(rating),0) AS average,COUNT(*) AS total FROM ratings WHERE kamar_id=%s AND status='ditampilkan'", (room_id,))
                rating_stats = cursor.fetchone()
                cursor.execute("SELECT r.rating,r.ulasan,u.name,r.created_at FROM ratings r JOIN users u ON u.id=r.user_id WHERE r.kamar_id=%s AND r.status='ditampilkan' ORDER BY r.id DESC LIMIT 10", (room_id,))
                reviews = cursor.fetchall()
            return render(start_response, "public_room_detail.html", room=room, user=user, rating_stats=rating_stats, reviews=reviews, bathroom_image="kamar-images/terrarosa/kamar-01.jpeg", parking_image="kamar-images/terrarosa/kamar-05.jpeg", maps_url=KOST_MAPS_URL, whatsapp_url=KOST_WHATSAPP_URL, response_headers=session_cookie)
        except Exception as error:
            print(f"Python backend database error: {error}")
            room = next((item for item in sample_public_rooms() if item["id"] == int(room_id)), None)
            if room:
                return render(start_response, "public_room_detail.html", room=room, user=user, demo_mode=True,
                              rating_stats={"average": 0, "total": 0}, reviews=[],
                              bathroom_image="kamar-images/terrarosa/kamar-01.jpeg",
                              parking_image="kamar-images/terrarosa/kamar-05.jpeg",
                              maps_url=KOST_MAPS_URL, whatsapp_url=KOST_WHATSAPP_URL,
                              response_headers=session_cookie)
            return send(start_response, "Kamar contoh tidak ditemukan.", "404 Not Found")

    if path == "/login" and method == "GET":
        return render(start_response, "auth.html", mode="login", csrf=session["csrf"], errors=[], old={}, current_user=user, response_headers=session_cookie)

    if path == "/login" and method == "POST":
        data = form_data(environ)
        if not secrets.compare_digest(data.get("csrf", ""), session["csrf"]):
            return send(start_response, "Formulir kedaluwarsa. Muat ulang lalu coba lagi.", "400 Bad Request")
        email, password = data.get("email", "").strip().lower(), data.get("password", "")
        attempt_key = login_key(environ, email)
        retry_after = login_retry_after(attempt_key)
        if retry_after:
            return send(start_response, "Terlalu banyak percobaan login. Coba lagi sebentar.", "429 Too Many Requests",
                        headers=[("Retry-After", str(retry_after))])
        if not email or "@" not in email or len(email) > 255 or not password:
            record_login_failure(attempt_key)
            return render(start_response, "auth.html", mode="login", csrf=session["csrf"],
                          errors=["Email yang valid dan kata sandi wajib diisi."], old={"email": email}, current_user=user, response_headers=session_cookie)
        try:
            with connect() as db, db.cursor() as cursor:
                cursor.execute("SELECT id,name,email,password,role FROM users WHERE email=%s LIMIT 1", (email,))
                account = cursor.fetchone()
            stored_hash = (account or {}).get("password", "")
            if stored_hash.startswith("$2y$"):
                stored_hash = "$2b$" + stored_hash[4:]
            valid = account and bcrypt.checkpw(password.encode(), stored_hash.encode())
        except Exception as error:
            print(f"Login database error: {error}")
            return render(start_response, "message.html", title="Database belum tersambung", message="Periksa status MySQL dan nama DB_DATABASE di file .env.", response_headers=session_cookie)
        if not valid:
            record_login_failure(attempt_key)
            return render(start_response, "auth.html", mode="login", csrf=session["csrf"], errors=["Email atau kata sandi salah."], old={"email": email}, current_user=user, response_headers=session_cookie)
        LOGIN_FAILURES.pop(attempt_key, None)
        session["user"] = {"id": account["id"], "name": account["name"], "email": account["email"], "role": account["role"]}
        session["csrf"] = secrets.token_urlsafe(32)
        destination = "/admin/dashboard" if account["role"] == "admin" else "/tenant/dashboard"
        # Rotate the session ID after authentication and let the newly verified
        # account replace the previous role in this browser session.
        new_session_id = secrets.token_urlsafe(32)
        SESSIONS.pop(session_id, None)
        SESSIONS[new_session_id] = session
        return redirect(start_response, destination, [cookie_header(new_session_id)])

    if path == "/register" and method == "GET":
        return render(start_response, "auth.html", mode="register", csrf=session["csrf"], errors=[], old={}, response_headers=session_cookie)

    if path == "/register" and method == "POST":
        data, ktp_upload = request_data(environ)
        if data.get("csrf") != session["csrf"]:
            return send(start_response, "Formulir kedaluwarsa. Muat ulang lalu coba lagi.", "400 Bad Request")
        first, last = data.get("first_name", "").strip(), data.get("last_name", "").strip()
        email, phone, password = data.get("email", "").strip().lower(), data.get("no_hp", "").strip(), data.get("password", "")
        nik = re.sub(r"\D", "", data.get("nik", ""))
        errors = []
        if not first or not last or len(first) > 100 or len(last) > 100: errors.append("Nama depan dan belakang wajib diisi (maksimal 100 karakter masing-masing).")
        if "@" not in email or len(email) > 255: errors.append("Email tidak valid.")
        if not phone.isdigit() or not 10 <= len(phone) <= 15: errors.append("Nomor WhatsApp harus terdiri dari 10 sampai 15 angka.")
        if not re.fullmatch(r"\d{16}", nik): errors.append("NIK harus terdiri dari 16 angka.")
        if not ktp_upload or ktp_upload.get("field") != "foto_ktp": errors.append("Foto KTP wajib diunggah.")
        if len(password) < 8 or not any(c.isupper() for c in password) or not any(c.islower() for c in password) or not any(c.isdigit() for c in password):
            errors.append("Kata sandi harus minimal 8 karakter dan berisi huruf besar, huruf kecil, dan angka.")
        if errors:
            return render(start_response, "auth.html", mode="register", csrf=session["csrf"], errors=errors, old=data, response_headers=session_cookie)
        try:
            hashed = bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode().replace("$2b$", "$2y$", 1)
            with connect() as db, db.cursor() as cursor:
                cursor.execute("SELECT id FROM users WHERE email=%s OR no_hp=%s OR nik=%s LIMIT 1", (email, phone, nik))
                if cursor.fetchone():
                    errors.append("Email, nomor WhatsApp, atau NIK sudah terdaftar.")
                    return render(start_response, "auth.html", mode="register", csrf=session["csrf"], errors=errors, old=data, response_headers=session_cookie)
                ktp_path = save_identity_photo(ktp_upload)
                cursor.execute("INSERT INTO users (name,email,no_hp,nik,ktp_path,password,role,created_at,updated_at) VALUES (%s,%s,%s,%s,%s,%s,'penyewa',NOW(),NOW())", (first+" "+last,email,phone,nik,ktp_path,hashed))
                user_id = cursor.lastrowid
                cursor.execute("SELECT id FROM users WHERE role='admin' ORDER BY id LIMIT 1")
                admin = cursor.fetchone()
                if admin:
                    cursor.execute("INSERT INTO notifications (user_id,type,message,`read`,created_at,updated_at) VALUES (%s,'new_registration',%s,0,NOW(),NOW())", (admin["id"], "Penghuni baru: "+first+" "+last+" telah mendaftar."))
                db.commit()
                session["user"] = {"id": user_id, "name": first+" "+last, "email": email, "role": "penyewa"}
                session["csrf"] = secrets.token_urlsafe(32)
                new_session_id = secrets.token_urlsafe(32)
                SESSIONS.pop(session_id, None)
                SESSIONS[new_session_id] = session
                return redirect(start_response, "/tenant/dashboard", [cookie_header(new_session_id)])
        except Exception as error:
            print(f"Registration database error: {error}")
            return render(start_response, "message.html", title="Pendaftaran gagal", message="Database belum siap atau skemanya belum lengkap.", response_headers=session_cookie)

    if path == "/logout" and method == "POST":
        data = form_data(environ)
        if data.get("csrf") != session["csrf"]:
            return send(start_response, "Formulir kedaluwarsa.", "400 Bad Request")
        SESSIONS.pop(session_id, None)
        return redirect(start_response, "/login", [("Set-Cookie", "kost_session=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0")])

    if path in {"/admin/dashboard", "/tenant/dashboard"} and method == "GET":
        return dashboard_route(start_response,path,user,session,session_cookie)

    return send(start_response, "Halaman belum dipindahkan ke backend Python.", "404 Not Found")


if __name__ == "__main__":
    host, port = os.getenv("PYTHON_HOST", "127.0.0.1"), int(os.getenv("PYTHON_PORT", "8001"))
    print(f"Backend Python berjalan di http://{host}:{port}")
    def daily_background_jobs():
        """Jalankan pengingat tagihan tanpa perlu membuka Task Scheduler."""
        from jobs import run_daily
        while True:
            try:
                run_daily()
                delay = 24 * 60 * 60
            except Exception as error:
                # Coba lagi nanti jika MySQL belum dinyalakan.
                print(f"Tugas harian belum berjalan ({error}); mencoba kembali dalam 5 menit.")
                delay = 5 * 60
            time.sleep(delay)

    threading.Thread(target=daily_background_jobs, name="kost-daily-jobs", daemon=True).start()
    with make_server(host, port, application) as server:
        server.serve_forever()
