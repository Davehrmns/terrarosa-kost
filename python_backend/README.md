# Backend Python TerraRosa Kost

Backend ini menggunakan Python standar WSGI (tanpa framework web), Jinja2 untuk HTML, dan PyMySQL untuk mengakses database MySQL yang dikonfigurasi di file `.env`.

## Menjalankan saat pengembangan

1. Jalankan MySQL dari XAMPP. Pastikan database yang dipilih di `.env` adalah `db_dkost`.
2. Buka PowerShell di folder utama proyek, lalu pasang dependensi satu kali bila belum tersedia:

   ```powershell
   python -m pip install -r python_backend/requirements.txt
   ```

3. Periksa skema database terlebih dahulu. Perintah ini hanya membaca struktur dan menampilkan perubahan yang diperlukan:

   ```powershell
   python python_backend/upgrade_database.py
   ```

4. Setelah nama database dipastikan benar dan hasil pemeriksaan masuk akal, tambahkan kolom/tabel yang belum tersedia. Script ini tidak menghapus baris atau tabel:

   ```powershell
   python python_backend/upgrade_database.py --apply
   ```

5. Jalankan server Python di port 8001:

   ```powershell
   python python_backend/app.py
   ```

6. Buka `http://127.0.0.1:8001` pada komputer server.

## Menyiapkan 40 kamar TerraRosa Kost

Setelah MySQL XAMPP benar-benar berstatus **Running** dan migrasi di atas berhasil, periksa dulu rencana pengaturan kamar:

```powershell
python python_backend/setup_rooms.py
```

Jika nama database dan jumlah kamar/penghuni yang ditampilkan sudah benar, terapkan:

```powershell
python python_backend/setup_rooms.py --apply
```

Script membuat cadangan JSON daftar kamar lama di `database_backup`, lalu menata 40 nomor kamar, harga lantai 1/2, fasilitas, dan foto. Pemesanan serta transaksi tidak dihapus. Status terisi berasal dari kamar/pemesanan yang memang ada; penghuni fiktif tidak dibuat bila jumlah data aktif belum 32.

## Membuka dari laptop lain di jaringan yang sama

File `.env` proyek ini sudah memakai `PYTHON_HOST=0.0.0.0` dan `PYTHON_PORT=8001`, sehingga satu komputer dapat menjadi server bagi laptop lain. Jalankan MySQL dan backend hanya pada komputer yang menyimpan database. Pada komputer server, cari alamat IPv4 Wi-Fi/Ethernet dengan `ipconfig`; dari laptop lain buka `http://ALAMAT-IP-KOMPUTER-SERVER:8001`. Jika Windows meminta izin firewall, izinkan Python untuk jaringan privat. Jangan jalankan backend kedua pada laptop klien, karena data tetap berada pada database di komputer server.

## Pengingat tagihan otomatis

Saat backend dinyalakan, tugas harian berjalan otomatis di latar belakang. Tugas ini membuat tagihan bulanan yang belum ada, mengirim notifikasi 10 hari sebelum jatuh tempo, menandai tunggakan, dan membatalkan pemesanan deposit yang sudah kedaluwarsa. Jika MySQL belum aktif, tugas mencoba lagi setiap lima menit. Server Python perlu tetap berjalan agar pemeriksaan harian dilakukan.

Untuk menjalankan tugas sekali secara manual (opsional):

```powershell
python python_backend/jobs.py daily
```

## Database dan berkas lama

Python menggunakan nilai koneksi `DB_*` dari `.env`; database tidak disalin, di-reset, atau dihapus. Foto tetap dibaca dari `public/storage`, dan aset CSS halaman dimuat dari `public/build`. `PYTHON_HOST` menentukan antarmuka server dan `PYTHON_PORT` menentukan port.

Jika server MySQL tidak aktif, aplikasi Python tetap dapat dinyalakan untuk membuka halaman login, tetapi halaman yang membaca data akan menampilkan pesan database belum tersambung. Nyalakan MySQL XAMPP sebelum menguji login, katalog, penghuni, transaksi, kios, dan notifikasi.
