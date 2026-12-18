# Dokumentasi Pengembangan TEOSNI NETTA

## 1. Ringkasan

Pengembangan mengintegrasikan manajemen tagihan sewa, ledger pembayaran, tunggakan, ringkasan dashboard, laporan, dan pengingat keuangan dengan data penyewa, kamar, dan pemesanan yang sudah ada. Perubahan keamanan membatasi operasi administratif, memulihkan perlindungan CSRF, memvalidasi nominal dan bukti pembayaran di server, serta mencegah penghapusan data yang memiliki riwayat.

Tidak ada database atau tabel yang dihapus. Tidak ada migration yang dijalankan selama pekerjaan ini. Status database terakhir menunjukkan migration `2026_12_04_000004` dan `2026_12_04_000005` masih **Pending**.

## 2. File yang dibuat

### Migration dan database

- `database/migrations/2026_12_04_000001_add_automatic_billing_fields_and_room_price_history.php` — kode dan periode invoice, harga historis kamar, serta indeks periode; mengisi histori awal harga kamar.
- `database/migrations/2026_12_04_000002_add_paid_amounts_to_pembayarans.php` — saldo pembayaran valid dan pending pada invoice lama.
- `database/migrations/2026_12_04_000003_create_transaksi_pembayarans_table.php` — ledger transaksi pembayaran; menyalin saldo legacy menjadi transaksi.
- `database/migrations/2026_12_04_000004_add_financial_tracking_to_notifications_and_transactions.php` — idempotensi permintaan, audit pembatalan, referensi dan deduplikasi notifikasi.
- `database/migrations/2026_12_04_000005_add_financial_date_indexes.php` — indeks pencarian/penyaringan yang dapat di-rollback tanpa menghapus baris data.

### Aplikasi dan pengujian

- `app/Models/RiwayatHargaKamar.php` — model histori harga kamar.
- `app/Models/TransaksiPembayaran.php` — model ledger transaksi.
- `app/Services/TagihanSewaService.php` — pembuatan invoice berdasarkan periode sewa dan harga historis.
- `app/Services/PembayaranTransaksiService.php` — pencatatan, verifikasi, pembatalan, idempotensi, locking, dan sinkronisasi saldo invoice.
- `app/Services/FinancialNotificationService.php` — notifikasi dalam aplikasi terkait tagihan dan pembayaran.
- `app/Services/WhatsAppReminderService.php` — penyusunan tautan/pesan pengingat WhatsApp.
- `app/Console/Commands/GenerateTagihanSewa.php` — perintah terjadwal untuk membuat invoice.
- `app/Console/Commands/NotifyFinancialReminders.php` — perintah pengingat jatuh tempo.
- `tests/Feature/AdminSecurityTest.php` — pembatasan akses admin, API mutasi kamar, CSRF/logout, dan validasi ekstensi bukti.
- `tests/Feature/AuthSecurityTest.php` — validasi password registrasi di server.
- `tests/Feature/FinancialDetailsTest.php` — isolasi data keuangan penyewa/kamar, tunggakan, laporan, pengingat, dan perlindungan riwayat.
- `tests/Feature/PembayaranTransaksiServiceTest.php` — ledger, pembayaran parsial, pelunasan, batas nominal, idempotensi, status, dan pembatalan.
- `tests/Feature/TransaksiPembayaranMigrationTest.php` — backfill ledger, kolom pelacakan, dan indeks migration.

## 3. File lama yang dimodifikasi

- `bootstrap/app.php`, `app/Http/Middleware/VerifyCsrfToken.php` — tidak mengecualikan route login atau kamar dari CSRF; middleware memakai implementasi Laravel.
- `routes/web.php`, `routes/api.php`, `routes/console.php` — proteksi role admin, route keuangan, API kamar tulis yang memerlukan sesi admin/CSRF, dan jadwal tugas.
- `app/Http/Controllers/AuthController.php` — aturan password server-side dan rotasi sesi registrasi.
- `app/Http/Controllers/AdminController.php` — statistik keuangan dashboard.
- `app/Http/Controllers/PembayaranController.php` — invoice, pembayaran, tunggakan, laporan, filter dan ekspor CSV.
- `app/Http/Controllers/TenantController.php` — tampilan/detail keuangan penyewa dan pengajuan pembayaran.
- `app/Http/Controllers/KamarController.php`, `app/Http/Controllers/Api/KamarController.php` — validasi harga/foto dan pencegahan penghapusan kamar ber-riwayat.
- `app/Http/Controllers/PenghuniController.php` — informasi keuangan penyewa dan pencegahan penghapusan penyewa ber-riwayat.
- `app/Http/Controllers/PemesananController.php` — konsistensi alur pemesanan dan pembayaran deposit.
- `app/Models/Kamar.php`, `app/Models/Pembayaran.php`, `app/Models/Notification.php` — relasi/histori harga, status dan total ledger, serta referensi notifikasi.
- `resources/views/admin/dashboard.blade.php`, `resources/views/layouts/admin.blade.php`, `resources/views/admin/notifications/index.blade.php` — ringkasan dan akses notifikasi keuangan.
- `resources/views/keuangan/create.blade.php`, `resources/views/keuangan/index.blade.php`, `resources/views/keuangan/laporan.blade.php`, `resources/views/keuangan/show.blade.php`, `resources/views/keuangan/tagihan-create.blade.php`, `resources/views/keuangan/tagihan.blade.php`, `resources/views/keuangan/tunggakan.blade.php` — halaman pembayaran, invoice, tunggakan, dan laporan.
- `resources/views/tenant/checkin.blade.php`, `resources/views/tenant/kamar-index.blade.php`, `resources/views/tenant/pay-dp.blade.php`, `resources/views/tenant/pay_booking.blade.php`, `resources/views/tenant/pembayaran.blade.php`, `resources/views/tenant/pembayaran-recap.blade.php` — informasi/pengajuan keuangan tenant.
- `resources/views/kamar/index.blade.php`, `resources/views/kamar/show.blade.php`, `resources/views/penghuni/index.blade.php`, `resources/views/penghuni/show.blade.php` — informasi finansial di daftar dan detail kamar/penyewa.

Route `GET admin/keuangan/{id}/edit`, `PUT admin/keuangan/{id}`, dan aliasnya dihapus karena controller tidak mempunyai metode `edit`/`update`, tidak ada view atau pemanggil internal, dan pengubahan invoice dapat merusak ledger. Pembayaran dikoreksi melalui transaksi pembatalan yang menyimpan alasan dan pelaku, bukan dengan mengedit/menimpa transaksi.

## 4. Database, tabel, dan relasi

- `pembayarans` tetap menjadi tabel invoice dan mengacu ke penyewa (`user_id`) serta pemesanan (`pemesanan_id`). Kode invoice dan kunci periode bersifat unik. Kolom `harga_saat_tagihan` menyimpan harga ketika invoice dibuat.
- `riwayat_harga_kamars` menyimpan harga kamar dan tanggal mulai berlaku; satu kamar tidak dapat memiliki dua catatan dengan tanggal berlaku yang sama.
- `transaksi_pembayarans` adalah sumber transaksi: setiap baris terkait ke invoice dan penyewa; kode transaksi unik; nominal `DECIMAL(15,2)`; status transaksi `menunggu_verifikasi`, `valid`, atau `dibatalkan`.
- Relasi verifikator dan pembatal mengarah ke `users`; penghapusan user terkait tidak menghapus transaksi. Invoice dan user yang memiliki transaksi dilindungi dengan `RESTRICT`.
- `notifications` dapat menyimpan referensi invoice/transaksi dan kunci deduplikasi per user.
- Kolom uang pada migration keuangan memakai `DECIMAL`, bukan `FLOAT`/`DOUBLE`. Batas transaksi di service dihitung dalam satuan minor integer agar tidak bergantung pada perbandingan float.
- Indeks periode/status invoice, jatuh tempo, nomor/status kamar, status pemesanan, dan status/tanggal transaksi membantu filter serta lookup.

Status invoice berasal dari saldo transaksi berstatus `valid` dan tanggal jatuh tempo: lunas jika saldo valid memenuhi nominal; terlambat jika masih ada sisa dan jatuh tempo lewat; selainnya belum lunas atau belum bayar. Transaksi pending/batal tidak menambah pendapatan. Pembayaran parsial disimpan sebagai transaksi baru, tidak menimpa riwayat.

Migration historis `000001`–`000003` telah berstatus **Ran** pada pemeriksaan database. `000004` dan `000005` **Pending**. Tidak dijalankan migration selama tugas ini. Jangan melakukan rollback umum pada database terisi: `000003 down()` menghapus seluruh ledger transaksi; `000001 down()` menghapus histori harga kamar dan kolom invoice; `000004 down()` menghapus metadata audit/idempotensi.

Foreign key legacy yang memiliki aturan cascade tidak diubah. Foreign key histori harga kamar juga masih memakai cascade; karena itu controller web dan API menolak penghapusan kamar yang memiliki pemesanan atau histori harga. Controller penyewa menolak penghapusan penyewa ber-riwayat. Penghapusan langsung melalui SQL tetap tunduk pada aturan foreign key masing-masing.

## 5. Route dan halaman

- `admin/dashboard` — kartu statistik dan grafik ringkasan keuangan dari query database.
- `admin/tagihan` — daftar/filter invoice; `admin/tagihan/create` dan `POST admin/tagihan` untuk pembuatan manual.
- `admin/tunggakan` — invoice yang masih bersisa, pencarian/filter, urutan, detail dan riwayat pembayaran.
- `admin/keuangan` — pencatatan transaksi pembayaran oleh admin.
- `admin/keuangan/transaksi/{id}/verify` dan `/cancel` — verifikasi atau pembatalan dengan audit.
- `admin/laporan-keuangan` dan `/export` — ringkasan laporan dan ekspor CSV.
- Detail penyewa/kamar menunjukkan ringkasan terkait penyewa/pemesanan saat ini berdasarkan ID; histori transaksi tetap tertaut ke pemilik/pemesanan asal.
- Endpoint `GET api/kamar` dan detail tetap publik. Mutasi API kamar memerlukan middleware `web`, `auth`, `user-access:admin`, dan CSRF.
- Login dibatasi `throttle:5,1`. Route logout tetap POST di middleware web dan memerlukan autentikasi/token CSRF.
- Tugas scheduler: `tagihan:generate` setiap hari pukul 00:10; `finance:notify-payment-reminders` setiap hari pukul 08:00; keduanya memakai `withoutOverlapping()`.

## 6. Keamanan transaksi

- Validasi nominal, metode, tanggal, UUID permintaan, catatan, serta tipe/ekstensi/ukuran file dilakukan di server.
- `DB::transaction()` dan `lockForUpdate()` melindungi perubahan invoice/transaksi bersamaan; batas nominal dihitung ulang di service, bukan dipercaya dari frontend.
- `request_key` mencegah pencatatan ulang request dan constraint unik menjadi perlindungan database tambahan.
- Hanya route admin yang dapat memverifikasi atau membatalkan transaksi. Alasan, waktu, dan pelaku pembatalan disimpan.
- Penghapusan invoice ditolak jika sudah memiliki transaksi. Kamar/penyewa dengan histori tidak dapat dihapus melalui controller terkait.
- Tidak ada pengecualian CSRF untuk login, logout, atau `/kamar/*`; semua form mutasi yang diperiksa menggunakan token Blade.
- Pengingat WhatsApp hanya membuka tautan dengan pesan terisi. Aplikasi tidak mengklaim pesan telah terkirim.

## 7. Backup dan penerapan migration

Tidak ada backup baru dibuat karena tidak ada perubahan langsung ke database. Sebelum deployment atau penerapan migration, operator harus membuat dan memverifikasi backup yang sesuai dengan engine database. Contoh MySQL pada Windows (ganti placeholder dari pengaturan deployment secara lokal; jangan menaruh credential di source control):

```powershell
New-Item -ItemType Directory -Force .\backups
cmd /c "mysqldump --single-transaction --routines --triggers -u DB_USER -p DB_NAME > backups\teosni-before-finance-migrations.sql"
```

Pastikan file backup terbentuk dan dapat dibaca/di-restore ke lingkungan pemulihan sebelum melanjutkan. Untuk SQLite, hentikan aplikasi dan salin file database aktual yang dikonfigurasi ke lokasi backup terpisah.

Urutan deployment yang disarankan:

1. Pastikan backup berhasil dan jalur pemulihan telah diuji.
2. Jalankan `php artisan migrate:status`; konfirmasi hanya migration yang telah ditinjau yang masih pending.
3. Tinjau perubahan dengan `php artisan migrate --pretend`.
4. Setelah persetujuan operator, jalankan `php artisan migrate --force`.
5. Periksa kembali status migration, log, dan laporan keuangan setelah migrasi.

Jangan gunakan `migrate:fresh`, `db:wipe`, atau rollback umum pada database berisi data. Penerapan migration tidak dilakukan otomatis dalam pekerjaan ini.

## 8. Menjalankan aplikasi dan scheduler

```powershell
composer install
php artisan serve
```

Jalankan aset frontend sesuai konfigurasi proyek, misalnya `npm install` bila dependency belum tersedia dan `npm run dev` untuk pengembangan. Perintah pembuatan tagihan dapat dipanggil melalui scheduler Laravel; di lingkungan lokal gunakan `php artisan schedule:work`. Di server, konfigurasi cron untuk menjalankan `php artisan schedule:run` setiap menit. Pastikan jadwal dan zona waktu server sesuai sebelum mengaktifkannya.

Cara menggunakan fitur keuangan:

1. Admin membuka **Tagihan**, memilih penyewa/pemesanan dan periode untuk membuat invoice manual, atau menunggu scheduler setelah dikonfigurasi.
2. Admin membuka **Keuangan** untuk mencatat pembayaran. Penyewa dapat mengirim pembayaran untuk diverifikasi.
3. Admin meninjau bukti dan memverifikasi atau membatalkan transaksi dengan alasan.
4. Pantau invoice terbuka di **Tunggakan**, lalu gunakan **Laporan Keuangan** untuk filter dan ekspor CSV.
5. Untuk pengingat WhatsApp, admin menekan tautan yang disediakan dan mengirim pesan dari WhatsApp; status terkirim tidak dicatat oleh aplikasi.

## 9. Pengujian

### Sudah dijalankan

- Pengujian terarah: `php artisan test tests\Feature\AdminSecurityTest.php tests\Feature\AuthSecurityTest.php tests\Feature\FinancialDetailsTest.php tests\Feature\PembayaranTransaksiServiceTest.php tests\Feature\TransaksiPembayaranMigrationTest.php` — exit code 0; 24 test, 125 assertion.
- Cakupan mencakup pembayaran parsial/pelunasan, pembulatan nominal decimal, overpayment, idempotensi, transaksi pending/batal, verifikasi, scope tenant/kamar, laporan, reminder, proteksi akses, bukti pembayaran, perlindungan histori dan indeks migration.
- `php -l` untuk controller, middleware, route, migration, dan service yang diubah — lulus.
- `vendor\bin\pint --test` untuk file keamanan/migration/service/test yang diformat — lulus. `routes/web.php` masih memiliki temuan format lama pada file secara keseluruhan; tidak diformat ulang agar tidak menimbulkan perubahan tidak terkait.
- `php artisan view:cache` — berhasil; cache hasil kompilasi kemudian dibersihkan dengan `php artisan view:clear`.
- `php artisan route:list` — route admin/keuangan dan metode mutasi API kamar telah diperiksa bersama middleware-nya.
- `php artisan migrate:status` — pemeriksaan baca-saja; tidak ada migration dijalankan.
- Pemeriksaan browser lokal: `/login`, `/admin/dashboard`, `/admin/tagihan`, `/admin/tunggakan`, `/admin/laporan-keuangan`, dan `/keuangan` berhasil dimuat (HTTP 200). Struktur ringkasan dashboard, tabel tunggakan, laporan, dan navigasi keuangan terlihat. Tidak ada form dikirim atau data diubah; halaman admin ditinjau menggunakan sesi browser lokal yang sudah terautentikasi.

### Gagal atau belum diuji

- `php artisan test` penuh: 24 test berlabel deprecated, 3 gagal, 1 lulus (127 assertion). Dua test login terhenti karena migration lama menjalankan `ALTER TABLE ... MODIFY COLUMN` yang tidak didukung SQLite; satu `ExampleTest` mengharapkan `/` berstatus 200 padahal route memang mengarahkan guest ke login (302). Ini merupakan masalah baseline yang tidak berkaitan dengan perubahan keuangan/security di sini.
- Banyak test menampilkan deprecation `PDO::MYSQL_ATTR_SSL_CA` dari konfigurasi driver test.
- Interaksi UI end-to-end (filter, submit form, unggah berkas), pengiriman WhatsApp aktual, scheduler pada cron produksi, dan pengujian konkurensi dua koneksi MySQL **BELUM DIUJI**.
- Validasi upload pada unit/feature test mencakup ekstensi, tetapi alur unggah foto kamar secara visual di browser **BELUM DIUJI**.
- Login/registrasi penuh, pemesanan dan fitur lama (keluhan, rating, notifikasi) belum terverifikasi end-to-end di browser; tidak diklaim berhasil berdasarkan pemeriksaan kode saja.

## 10. Selesai dan belum selesai

### Selesai pada source code

- Ledger pembayaran terpisah, pembayaran sebagian/pelunasan, status berdasarkan transaksi valid/jatuh tempo, idempotensi dan audit pembatalan.
- Pembuatan tagihan manual/terjadwal, harga historis, nomor invoice, filter tagihan dan perlindungan duplikasi periode.
- Dashboard, daftar tunggakan, ringkasan finansial detail penyewa/kamar, laporan dan ekspor CSV.
- Notifikasi dalam aplikasi dan tautan pengingat WhatsApp manual.
- Proteksi role admin, CSRF, validasi file/nominal, penguncian transaksi dan perlindungan penghapusan data ber-riwayat.

### Belum selesai / memerlukan konfigurasi atau keputusan operasional

- Terapkan migration `000004` dan `000005` setelah backup dan persetujuan deployment.
- Konfigurasikan cron Laravel Scheduler di server produksi.
- Ekspor PDF/Excel belum dibuat; ekspor yang tersedia adalah CSV.
- Pengiriman WhatsApp otomatis tidak tersedia dan memang tidak dilakukan; admin mengirim secara manual.
- Audit perilaku cascade legacy untuk operasi SQL langsung tetap menjadi risiko operasional; tidak diubah karena dapat memengaruhi data lama.
- Perbaikan migration lama agar test login dapat berjalan dengan SQLite, serta penyelarasan `ExampleTest` terhadap perilaku redirect root, berada di luar perubahan ini.
