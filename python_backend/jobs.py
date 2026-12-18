"""Tugas harian pengganti Laravel Scheduler untuk tagihan dan pengingat."""

from datetime import date, timedelta
import sys

from app import make_monthly_invoice
from db import connect


def notify_once(cursor, user_id, kind, message, key, invoice_id):
    cursor.execute("SELECT id FROM notifications WHERE user_id=%s AND deduplication_key=%s LIMIT 1", (user_id, key))
    if cursor.fetchone():
        return False
    cursor.execute(
        "INSERT INTO notifications(user_id,type,message,`read`,reference_type,reference_id,deduplication_key,created_at,updated_at) VALUES(%s,%s,%s,0,'pembayaran',%s,%s,NOW(),NOW())",
        (user_id, kind, message, invoice_id, key),
    )
    return True


def run_daily():
    today = date.today()
    due_soon = today + timedelta(days=10)
    made, reminders, overdue, expired = 0, 0, 0, 0
    with connect() as db, db.cursor() as cursor:
        # Tagihan bulanan aktif dibuat hanya jika periode dan masa sewa valid.
        cursor.execute("SELECT p.*,u.name,k.no_kamar,k.harga FROM pemesanans p JOIN users u ON u.id=p.user_id JOIN kamars k ON k.id=p.kamar_id WHERE p.status_pemesanan='aktif' AND p.deposit_status='lunas' AND p.tanggal_masuk<=CURDATE() AND p.tanggal_keluar>CURDATE()")
        for booking in cursor.fetchall():
            period_start = booking["tanggal_masuk"].replace(day=1)
            last_month = today.replace(day=1)
            while period_start <= last_month:
                if make_monthly_invoice(cursor, booking, {"no_kamar": booking["no_kamar"], "harga": booking["harga"]}, period_start.strftime("%Y-%m")):
                    made += 1
                # Month increment without requiring an extra package.
                month = period_start.month % 12 + 1
                year = period_start.year + (1 if period_start.month == 12 else 0)
                period_start = period_start.replace(year=year, month=month, day=1)

        # Pemesanan deposit kadaluarsa dibatalkan, kamar kembali tersedia.
        cursor.execute("SELECT id,user_id,kamar_id,batas_pembayaran_dp FROM pemesanans WHERE status_pemesanan IN ('pending','menunggu_deposit') AND deposit_status='belum_bayar' AND batas_pembayaran_dp<CURRENT_TIMESTAMP")
        for booking in cursor.fetchall():
            cursor.execute("UPDATE pemesanans SET status_pemesanan='batal',alasan_penolakan='Otomatis dibatalkan: batas pembayaran deposit terlewati.',updated_at=NOW() WHERE id=%s", (booking["id"],))
            cursor.execute("UPDATE kamars SET status='tersedia',updated_at=NOW() WHERE id=%s", (booking["kamar_id"],))
            cursor.execute("INSERT INTO notifications(user_id,type,message,`read`,created_at,updated_at) VALUES(%s,'pemesanan_kadaluarsa','Pemesanan Anda dibatalkan karena batas pembayaran deposit terlewati.',0,NOW(),NOW())", (booking["user_id"],))
            expired += 1

        cursor.execute("SELECT i.id,i.user_id,i.kode_tagihan,i.periode_bulan,i.jatuh_tempo,i.nominal,i.pemesanan_id,u.name,k.no_kamar,(SELECT COALESCE(SUM(t.nominal),0) FROM transaksi_pembayarans t WHERE t.pembayaran_id=i.id AND t.status='valid') AS paid FROM pembayarans i JOIN users u ON u.id=i.user_id LEFT JOIN pemesanans p ON p.id=i.pemesanan_id LEFT JOIN kamars k ON k.id=p.kamar_id WHERE i.jatuh_tempo IS NOT NULL AND i.nominal>(SELECT COALESCE(SUM(t.nominal),0) FROM transaksi_pembayarans t WHERE t.pembayaran_id=i.id AND t.status='valid') AND (i.jatuh_tempo=%s OR i.jatuh_tempo<CURDATE())", (due_soon,))
        for invoice in cursor.fetchall():
            days_left = (invoice["jatuh_tempo"] - today).days
            if days_left == 10:
                kind, label, key = "tagihan_mendekati_jatuh_tempo", "10 hari lagi jatuh tempo", f"invoice-due-soon:{invoice['id']}:{invoice['jatuh_tempo']}"
                reminders += 1
            else:
                kind, label, key = "tagihan_terlambat", "sudah melewati jatuh tempo", f"invoice-overdue:{invoice['id']}:{invoice['jatuh_tempo']}"
                overdue += 1
            remaining = max(0, float(invoice["nominal"]) - float(invoice["paid"]))
            number = f"{remaining:,.0f}".replace(",", ".")
            message = f"Tagihan {label}: {invoice['kode_tagihan'] or invoice['id']} untuk kamar {invoice['no_kamar'] or '—'}, sisa Rp {number}, jatuh tempo {invoice['jatuh_tempo']}."
            notify_once(cursor, invoice["user_id"], kind, message, key, invoice["id"])
            cursor.execute("SELECT id FROM users WHERE role='admin'")
            for admin in cursor.fetchall():
                notify_once(cursor, admin["id"], kind, message, key, invoice["id"])
        db.commit()
    print(f"Tugas harian selesai: {made} tagihan dibuat, {reminders} pengingat H-10, {overdue} tunggakan, {expired} pemesanan kedaluwarsa.")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] not in {"daily", "run"}:
        raise SystemExit("Gunakan: python python_backend/jobs.py daily")
    run_daily()
