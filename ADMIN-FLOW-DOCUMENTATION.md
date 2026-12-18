# 📋 ADMIN FLOW DOCUMENTATION - TEOSNI NETTA KOST APP

## 🔄 COMPLETE BOOKING FLOW (Monthly Payment System - OPSI B)

### 1️⃣ TENANT BOOKING (Tenant Side)
```
tenant.kamar.index → tenant.book.show → tenant.booking.store
```
**Status**: `pending` → Menunggu approval admin
**Kamar**: Status kamar tetap `tersedia` (belum terisi)

---

### 2️⃣ ADMIN APPROVAL (Admin Side) ⭐ CRITICAL
```
admin.dashboard → admin.pemesanan.index → admin.pemesanan.show
```

**Actions Available**:
- ✅ **Approve** → Status berubah `menunggu_deposit`, kirim notif ke tenant
- ❌ **Reject** → Status berubah `ditolak`, kamar tetap tersedia, tenant bisa booking lagi

**Logic**:
```php
// Approve
$pemesanan->status_pemesanan = 'menunggu_deposit';
$pemesanan->deposit_status = 'belum_bayar';
$pemesanan->batas_pembayaran_dp = now()->addHours(24);

// Notify tenant
Notification::create([
    'user_id' => $pemesanan->user_id,
    'message' => 'Booking disetujui! Bayar deposit dalam 24 jam'
]);
```

---

### 3️⃣ TENANT UPLOAD DEPOSIT PROOF (Tenant Side)
```
tenant.dashboard → tenant.pay-dp (upload bukti)
```
**Status Changes**:
- `deposit_status`: `belum_bayar` → `menunggu_verifikasi`
- Upload file ke: `storage/pembayaran/deposit/`

---

### 4️⃣ ADMIN VERIFY DEPOSIT (Admin Side) ⭐ CRITICAL
```
admin.pemesanan.show (Verifikasi Deposit Section)
```

**Actions Available**:
- ✅ **Approve Deposit** →
  ```php
  $pemesanan->deposit_status = 'lunas';
  $pemesanan->status_pemesanan = 'menunggu_checkin';
  ```
- ❌ **Reject Deposit** →
  ```php
  $pemesanan->deposit_status = 'ditolak';
  $pemesanan->deposit_bukti_pembayaran = null; // Hapus file
  // Tenant harus upload ulang
  ```

---

### 5️⃣ TENANT CHECK-IN (Tenant Side)
```
tenant.dashboard → tenant.checkin (upload bukti bulan pertama)
```
**Status Changes**:
- Create `Pembayaran` record:
  ```php
  Pembayaran::create([
      'pemesanan_id' => $id,
      'tipe_pembayaran' => 'bulanan',
      'status_pembayaran' => 'menunggu_verifikasi',
      'periode_bulan' => now()->format('Y-m'),
      'nominal' => $pemesanan->kamar->harga
  ]);
  ```

---

### 6️⃣ ADMIN VERIFY CHECK-IN (Admin Side) ⭐ CRITICAL
```
admin.pemesanan.show (Verifikasi Check-in Section)
```

**Actions Available**:
- ✅ **Approve Check-in** →
  ```php
  $pembayaranBulan1->status_pembayaran = 'lunas';
  $pembayaranBulan1->tanggal_pembayaran = now();
  
  $pemesanan->status_pemesanan = 'aktif';
  $pemesanan->kamar->status = 'terisi'; // ⭐ KAMAR TERISI
  
  // Generate monthly bills
  for($i = 2; $i <= $pemesanan->durasi_sewa; $i++) {
      Pembayaran::create([
          'pemesanan_id' => $id,
          'tipe_pembayaran' => 'bulanan',
          'status_pembayaran' => 'belum_bayar',
          'periode_bulan' => Carbon::parse($tanggal_masuk)->addMonths($i)->format('Y-m'),
          'jatuh_tempo' => Carbon::parse($tanggal_masuk)->addMonths($i),
          'nominal' => $kamar->harga
      ]);
  }
  ```
- ❌ **Reject Check-in** →
  ```php
  $pembayaranBulan1->status_pembayaran = 'ditolak';
  $pembayaranBulan1->bukti_pembayaran = null; // Hapus file
  // Tenant harus upload ulang
  ```

---

### 7️⃣ MONTHLY PAYMENT CYCLE (Ongoing)

**Tenant Side**:
```
tenant.pembayaran.index → Upload bukti pembayaran bulan ke-N
```

**Admin Side**:
```
admin.keuangan.index → admin.keuangan.show → Verify pembayaran
```

**Actions**:
- ✅ **Approve** → `status_pembayaran = 'lunas'`, `tanggal_pembayaran = now()`
- ❌ **Reject** → `status_pembayaran = 'ditolak'`, tenant upload ulang

---

### 8️⃣ CHECK-OUT (End of Contract)

**Admin Side**:
```
admin.penghuni.index → admin.penghuni.checkout
```

**Logic**:
```php
$pemesanan->status_pemesanan = 'selesai';
$pemesanan->tanggal_keluar = now();
$pemesanan->kamar->status = 'tersedia'; // Kamar available lagi

// Refund deposit (jika ada)
if ($pemesanan->deposit_status === 'lunas') {
    // Process refund or mark as refunded
}
```

---

## 🎯 ADMIN PAGES NEEDED

### ✅ Already Exists:
1. `admin/dashboard.blade.php` - Overview
2. `admin/pemesanan/index.blade.php` - List bookings
3. `admin/pemesanan/show.blade.php` - Detail booking with verifications
4. `kamar/index.blade.php` - Manage rooms
5. `keluhan/index.blade.php` - View complaints

### ⚠️ Needs Improvement:
6. `keuangan/index.blade.php` - Financial overview (monthly payments)
7. `keuangan/show.blade.php` - Detail payment with verification
8. `penghuni/index.blade.php` - Active tenants list
9. `admin/notifications/index.blade.php` - Notification center

---

## 🔔 NOTIFICATION SYSTEM

**Trigger Points**:
1. Tenant books → Notify Admin "New booking pending"
2. Admin approves → Notify Tenant "Booking approved, pay deposit"
3. Tenant uploads deposit → Notify Admin "Deposit proof uploaded"
4. Admin verifies deposit → Notify Tenant "Deposit approved, ready for check-in"
5. Tenant uploads check-in payment → Notify Admin "Check-in payment uploaded"
6. Admin verifies check-in → Notify Tenant "Check-in approved, kamar aktif"
7. Monthly payment uploaded → Notify Admin "Payment month-N uploaded"
8. Monthly payment verified → Notify Tenant "Payment month-N verified"

---

## 📊 ADMIN DASHBOARD STATS

**Real-time Metrics**:
- Total Kamar
- Kamar Terisi / Kosong
- Occupancy Rate (%)
- Pendapatan Bulan Ini
- Pending Approvals (Booking, Deposit, Check-in, Monthly)
- Keluhan Pending
- Tenant Aktif

**Quick Actions**:
- Tambah Kamar
- Lihat Pending Bookings
- Lihat Pending Payments
- Lihat Keluhan

---

## 🚨 CRITICAL ADMIN FUNCTIONS

### Priority 1 (Must Have):
1. ✅ Approve/Reject Booking
2. ✅ Verify Deposit
3. ✅ Verify Check-in Payment
4. ⚠️ Verify Monthly Payments
5. ⚠️ Process Keluhan (Change status)
6. ⚠️ Check-out Tenant

### Priority 2 (Should Have):
7. View Financial Reports
8. Export Payment History
9. Send Manual Notifications
10. View Tenant History

---

## 🔐 SECURITY & VALIDATION

**Admin Actions Must Check**:
- ✅ User is admin (`checkAdmin()`)
- ✅ Pemesanan exists and valid
- ✅ File is valid image (for bukti pembayaran)
- ✅ Status transitions are valid (can't skip steps)
- ✅ Kamar availability before approval

**Prevent**:
- ❌ Double approval (check current status)
- ❌ Invalid status transitions
- ❌ Orphaned files (delete rejected proofs)
- ❌ Payment verification without uploaded proof

---

## 📝 DATABASE STATUS FLOW

### pemesanans.status_pemesanan:
```
pending → menunggu_deposit → menunggu_checkin → aktif → selesai
                ↓ (reject)           ↓ (reject)
              ditolak              ditolak
```

### pemesanans.deposit_status:
```
belum_bayar → menunggu_verifikasi → lunas
                      ↓ (reject)
                    ditolak → belum_bayar (reset)
```

### pembayarans.status_pembayaran:
```
belum_bayar → menunggu_verifikasi → lunas
                      ↓ (reject)
                    ditolak → belum_bayar (reset)
```

### kamars.status:
```
tersedia → (booking approved) → tetap tersedia
        → (check-in approved) → terisi
        → (check-out) → tersedia
```

---

## 🎨 UI/UX CONSISTENCY

**Design Pattern**:
- Use `booking-page-wrapper` for form pages
- Use `alert-success` / `alert-error` for notifications
- Use SweetAlert2 for confirmations
- Use card-based layout (`booking-form-card`)
- Use consistent colors:
  - Emerald = Success/Active
  - Amber = Pending/Warning
  - Blue = Info
  - Rose = Error/Reject
  - Slate = Neutral

**Button Pattern**:
- Approve = Emerald gradient
- Reject = Rose gradient
- Back/Cancel = Slate
- Submit = Emerald

---

END OF DOCUMENTATION
