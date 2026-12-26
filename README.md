# Catatan Transaksi Jo-E Craft

Prototipe web lokal yang mengubah **pesan transaksi mentah** (seperti chat ke bot) menjadi **baris tabel terstruktur**, lalu menyimpannya ke database. Pembacaan pesan dilakukan oleh model Gemini; hasilnya divalidasi ulang oleh kode sebelum disimpan.

Contoh:

| Pesan yang diketik                               | Hasil                                               |
| ------------------------------------------------ | --------------------------------------------------- |
| `bayar upah penyulam Kubar 430rb`                | keluar, Upah pengrajin, Rp430.000, kas_usaha, usaha |
| `jual pouch ulap doyo 2 tunai 1jt3`              | masuk, Penjualan, Rp1.300.000, Tunai                |
| `pake uang pribadi bayar listrik workshop 130rb` | keluar, uang_pribadi, usaha                         |
| `bayar tadi 75`                                  | perlu_dicek, bot bertanya ke owner                  |

> Ini prototipe untuk pengembangan lokal, bukan aplikasi siap produksi (lihat bagian [Batasan](#batasan)).

## Fitur

- Satu pesan bisa berisi beberapa transaksi.
- Tanggal dan jam otomatis diisi dari **waktu saat pesan diinput** (default WITA).
- Cek silang nominal: angka di pesan (`430rb`, `1jt3`, `250k`, `Rp 1.500.000`) dibaca ulang oleh kode. Jika berbeda dengan hasil model, atau nominal di bawah Rp1.000, baris ditandai `perlu_dicek`.
- Tabel bisa diedit langsung (perubahan otomatis tersimpan), difilter berdasarkan status, dihapus, dan diekspor ke CSV.
- Ringkasan arus kas bulanan menampilkan pemasukan, pengeluaran usaha, dana tercampur, dan saldo akhir kas + bank.
- Login satu akun owner melindungi halaman, API, dan ekspor CSV.
- Bot Telegram menerima pesan transaksi lewat long polling dan menyimpan hasilnya ke database yang sama.
- Database fleksibel lewat satu variabel `DATABASE_URL`: SQLite (default), MySQL/MariaDB (phpMyAdmin), atau PostgreSQL.
- Skrip impor untuk memuat data contoh dari Excel.

## Struktur proyek

```
transaksi-ai/
├── app.py               # backend Flask, model database, prompt, validasi
├── import_excel.py      # memuat sheet "Transaksi" dari Excel ke database
├── templates/
│   └── index.html       # tampilan web (input pesan + tabel)
├── requirements.txt
├── .env.example         # contoh konfigurasi (salin menjadi .env)
└── .gitignore
```

> Folder `templates` harus bernama persis itu dan berada di sebelah `app.py`. Jika tidak, Flask akan menampilkan error `TemplateNotFound`.

## Persyaratan

- Python 3.10 atau lebih baru
- API key Gemini (gratis dengan batas harian) dari [Google AI Studio](https://aistudio.google.com)
- Opsional: MySQL/MariaDB (misalnya XAMPP atau Laragon) atau PostgreSQL

## Instalasi

```bash
# 1. (disarankan) buat virtual environment
python -m venv .venv
.venv\Scripts\activate          # Windows
# source .venv/bin/activate     # macOS / Linux

# 2. pasang dependensi
pip install -r requirements.txt

# 3. buat file konfigurasi
copy .env.example .env          # Windows
# cp .env.example .env          # macOS / Linux
```

Buka `.env`, lalu isi `GEMINI_API_KEY`.

## Konfigurasi (`.env`)

| Variabel          | Wajib | Default                 | Keterangan                                       |
| ----------------- | ----- | ----------------------- | ------------------------------------------------ |
| `GEMINI_API_KEY`  | ya    | -                       | API key dari Google AI Studio                    |
| `GEMINI_MODEL`    | tidak | `gemini-3.1-flash-lite` | Nama model. Ganti jika muncul error 404          |
| `DATABASE_URL`    | tidak | `sqlite:///joecraft.db` | Alamat database (lihat bagian berikut)           |
| `PORT`            | tidak | `8000`                  | Port web server lokal                            |
| `TZ_OFFSET_HOURS` | tidak | `8`                     | Selisih jam dari UTC. WIB = 7, WITA = 8, WIT = 9 |
| `AUTH_USERNAME`   | ya    | -                       | Nama pengguna owner untuk login                  |
| `AUTH_PASSWORD`   | ya    | -                       | Kata sandi owner; simpan hanya di `.env`          |
| `FLASK_SECRET_KEY` | tidak | acak saat mulai         | Kunci cookie sesi; isi nilai acak agar sesi tetap berlaku setelah restart |
| `TELEGRAM_BOT_TOKEN` | untuk bot | -                    | Token rahasia bot dari BotFather                 |
| `TELEGRAM_ALLOWED_CHAT_ID` | untuk bot | -               | ID chat privat yang diizinkan mencatat transaksi |

Setelah mengubah `.env`, hentikan server (Ctrl+C) lalu jalankan ulang. File `.env` hanya dibaca saat server dimulai.

## Pengaturan database

Tabel `transaksi` dibuat otomatis saat aplikasi dijalankan pertama kali. Anda hanya perlu menyiapkan databasenya.

### Opsi A: SQLite (paling mudah)

Tidak perlu instalasi tambahan. Biarkan default:

```
DATABASE_URL=sqlite:///joecraft.db
```

### Opsi B: MySQL / MariaDB (phpMyAdmin)

1. Buat database. Di phpMyAdmin, buka tab **SQL** dan jalankan:
   ```sql
   CREATE DATABASE joecraft CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
   ```
2. Pasang driver:
   ```bash
   pip install pymysql cryptography
   ```
3. Atur `.env` (contoh XAMPP: user `root`, tanpa password):
   ```
   DATABASE_URL=mysql+pymysql://root:@127.0.0.1:3306/joecraft?charset=utf8mb4
   ```
   Dengan password:
   ```
   DATABASE_URL=mysql+pymysql://root:PASSWORD@127.0.0.1:3306/joecraft?charset=utf8mb4
   ```

Catatan:

- Gunakan `127.0.0.1`, bukan `localhost`, karena di Windows `localhost` kadang membuat koneksi gagal.
- Karakter khusus pada password (`@`, `:`, `/`, `#`) harus di-URL-encode, misalnya `@` menjadi `%40`.
- Pastikan layanan MySQL sudah menyala sebelum menjalankan aplikasi.
- Untuk penggunaan serius, buat user database khusus, jangan memakai `root`.

### Opsi C: PostgreSQL

```bash
pip install psycopg2-binary
```

```
DATABASE_URL=postgresql+psycopg2://user:password@localhost:5432/joecraft
```

## Menjalankan

```bash
python app.py
```

Buka `http://localhost:8000` (atau port yang Anda atur).

### Memuat data contoh (opsional)

Untuk mengisi database dengan contoh transaksi dari file Excel (sheet `Transaksi`):

```bash
python import_excel.py Mockup_Dataset_JoECraft_Hybrid_MVP.xlsx
```

Skrip ini menolak berjalan jika tabel sudah berisi data, supaya tidak terjadi duplikat. File Excel harus punya sheet bernama `Transaksi` dengan kolom `nomor, tanggal, jam, pesan_asli, keterangan, kategori, jenis, nominal, uang_dari, dipakai_untuk, metode_bayar, status, bacaan_bot`.

## Cara memakai

1. Ketik atau tempel pesan transaksi di kotak teks (boleh lebih dari satu baris).
2. Klik **Proses & simpan**. Baris baru muncul di tabel dan langsung tersimpan di database.
3. Periksa baris bertanda kuning (`perlu_dicek`). Baca kolom `bacaan_bot`, lalu perbaiki sel yang salah dan ubah statusnya menjadi `tercatat`.
4. Klik sel mana saja untuk mengedit. Perubahan tersimpan otomatis.
5. Gunakan filter **Status** untuk menyaring baris, dan **Unduh CSV** untuk mengekspor semua data.

### Ringkasan arus kas dan login

- Isi `AUTH_USERNAME` dan `AUTH_PASSWORD` di `.env`, lalu jalankan ulang aplikasi. Satu akun owner dipakai untuk masuk; semua API dan ekspor CSV ikut dilindungi.
- Pilih bulan pada ringkasan. Angka hanya menghitung transaksi berstatus `tercatat`; `perlu_dicek` dan `dibatalkan` tidak dihitung.
- `Pengeluaran usaha` mencakup transaksi untuk usaha, termasuk yang dibayar dengan uang pribadi. `Dana tercampur` memisahkan uang pribadi untuk usaha dan kas usaha untuk kebutuhan pribadi.
- Isi saldo awal setiap bulan agar saldo akhir kas + bank dapat dihitung. Rumusnya: `saldo awal + pemasukan - semua pengeluaran dari kas usaha`. Transaksi uang pribadi untuk usaha tercatat sebagai pengeluaran usaha, tetapi tidak mengurangi saldo kas + bank usaha.
- Tabel `saldo_awal_bulanan` dibuat otomatis saat aplikasi mulai. `FLASK_SECRET_KEY` boleh dibiarkan kosong untuk prototipe lokal; sesi login akan berakhir saat server dimulai ulang.

### Integrasi Telegram

1. Buat bot lewat Telegram `@BotFather`, lalu simpan token langsung di `.env` sebagai `TELEGRAM_BOT_TOKEN`. Jangan kirim atau commit token.
2. Jalankan `python telegram_bot.py --discover`, kirim `/start` ke bot, lalu salin `private_chat_id` yang tercetak ke `TELEGRAM_ALLOWED_CHAT_ID`. Mode ini hanya menampilkan ID chat, tidak memproses isi pesan.
3. Hentikan mode discovery dengan `Ctrl+C`, lalu jalankan `python telegram_bot.py` di terminal terpisah. Flask tidak perlu restart untuk bot; database MySQL/SQLite yang sama harus tersedia.
4. Kirim teks transaksi ke bot. Bot menyimpan transaksi lewat fungsi pemrosesan yang sama dan membalas ringkasan hasilnya. Hanya chat privat yang ID-nya cocok dengan allowlist yang diproses.

Telegram tidak mengirim update dengan long polling selama webhook aktif untuk bot yang sama. Jika token pernah dipakai dengan webhook, hapus webhook lewat konfigurasi Bot API sebelum menjalankan polling.

## Kolom dan nilai yang diizinkan

| Kolom            | Isi                                                                                |
| ---------------- | ---------------------------------------------------------------------------------- |
| `nomor`          | ID otomatis                                                                        |
| `tanggal`, `jam` | Waktu saat pesan diinput (tidak bisa diedit)                                       |
| `pesan_asli`     | Teks asli dari pengguna (tidak bisa diedit)                                        |
| `keterangan`     | Ringkasan rapi transaksi                                                           |
| `kategori`       | Bahan baku, Upah pengrajin, Ongkir, Kemasan, Penjualan, Keperluan pribadi, Lainnya |
| `jenis`          | `keluar` atau `masuk`                                                              |
| `nominal`        | Bilangan bulat dalam rupiah                                                        |
| `uang_dari`      | `kas_usaha` atau `uang_pribadi` (kosong untuk `masuk`)                             |
| `dipakai_untuk`  | `usaha` atau `pribadi` (kosong untuk `masuk`)                                      |
| `metode_bayar`   | `Transfer`, `Tunai`, atau kosong                                                   |
| `status`         | `tercatat`, `perlu_dicek`, atau `dibatalkan`                                       |
| `bacaan_bot`     | Pertanyaan bot untuk owner saat status `perlu_dicek`                               |

### Aturan pembacaan

- `jual`, `terima`, `masuk` berarti `jenis=masuk` dengan kategori Penjualan.
- Transaksi `keluar` default-nya `kas_usaha` dan `usaha`.
- `pake uang pribadi ...` untuk keperluan usaha berarti `uang_pribadi` + `usaha`.
- `ambil kas usaha buat ...` untuk kebutuhan rumah berarti `kas_usaha` + `pribadi` + kategori Keperluan pribadi.
- Pesan berisi "salah ketik" atau "batal" berarti `dibatalkan`.
- Pesan yang tidak jelas tujuan atau nominalnya berarti `perlu_dicek` (model tidak boleh menebak).

Aturan ini ada di `SYSTEM_PROMPT` dan fungsi `normalisasi()` pada `app.py`. Ubah di sana jika bisnis Anda punya aturan berbeda.

## API

| Method   | Endpoint                            | Fungsi                                                             |
| -------- | ----------------------------------- | ------------------------------------------------------------------ |
| `GET`    | `/api/ringkasan?bulan=2026-12`      | Ringkasan bulan: pemasukan, pengeluaran usaha, dana tercampur, saldo |
| `PUT`    | `/api/saldo-awal`                   | Simpan saldo awal untuk bulan yang dipilih                          |
| `POST`   | `/api/proses`                       | Body `{"pesan": "..."}`. Membaca pesan dan menyimpan hasilnya      |
| `GET`    | `/api/transaksi?status=perlu_dicek` | Daftar transaksi (maks. 500, terbaru dulu). `status` opsional      |
| `PATCH`  | `/api/transaksi/<nomor>`            | Ubah kolom yang boleh diedit, contoh body `{"status": "tercatat"}` |
| `DELETE` | `/api/transaksi/<nomor>`            | Hapus satu transaksi                                               |
| `GET`    | `/api/export.csv`                   | Unduh semua data sebagai CSV                                       |

## Pemecahan masalah

| Gejala                                                                   | Penyebab dan solusi                                                                                 |
| ------------------------------------------------------------------------ | --------------------------------------------------------------------------------------------------- |
| `An attempt was made to access a socket in a way forbidden...` (Windows) | Port dipakai atau dicadangkan Windows. Ubah `PORT` di `.env`, misalnya `8080`                       |
| `TemplateNotFound: index.html`                                           | `index.html` belum berada di folder `templates` di sebelah `app.py`                                 |
| `Gagal memanggil model: Error code: 404`                                 | Nama model tidak tersedia. Lihat daftar model dengan `client.models.list()` lalu isi `GEMINI_MODEL` |
| Error 429                                                                | Kuota gratis habis atau terlalu banyak permintaan. Tunggu lalu coba lagi                            |
| `GEMINI_API_KEY belum diatur`                                            | Isi `.env`, lalu restart server                                                                     |
| `Can't connect to MySQL server`                                          | MySQL belum menyala, atau host/port salah                                                           |
| `Access denied for user`                                                 | User atau password pada `DATABASE_URL` salah                                                        |
| `Unknown database 'joecraft'`                                            | Database belum dibuat (lihat Opsi B)                                                                |
| Error terkait `cryptography`                                             | Jalankan `pip install cryptography`                                                                 |
| `Tabel sudah berisi data, import dibatalkan`                             | Normal. Kosongkan tabel dulu jika ingin mengimpor ulang                                             |

Untuk melihat daftar model yang tersedia bagi API key Anda:

```python
import os
from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()
client = OpenAI(api_key=os.getenv("GEMINI_API_KEY"),
                base_url="https://generativelanguage.googleapis.com/v1beta/openai/")
for m in client.models.list():
    print(m.id)
```

## Keamanan dan privasi

- **Jangan membagikan atau meng-commit `.env`.** File ini berisi API key. `.gitignore` sudah mengecualikannya.
- Pesan transaksi dikirim ke Google (Gemini API). Pada tier gratis, Google menyatakan data dapat dipakai untuk memperbaiki produknya. Untuk data keuangan asli pelanggan, gunakan tier berbayar dan periksa kebijakan privasinya.
- Aplikasi memakai satu akun owner dari `.env`, tanpa peran pengguna atau pembatasan percobaan login. Jangan membuka port ke jaringan publik atau internet dalam kondisi apa adanya.
- Mode `debug=True` hanya untuk pengembangan lokal. Jangan dipakai di server publik.

## Batasan

- Model hanya melihat satu pesan per permintaan, jadi pesan yang merujuk transaksi sebelumnya (misalnya "yang tadi batal") belum bisa membatalkan baris lama otomatis. Ubah statusnya manual.
- Tidak ada login, pengguna ganda, atau pembatasan akses.
- Tabel menampilkan maksimal 500 baris terbaru, tanpa halaman.
- Belum ada ringkasan arus kas, saldo, atau laporan bulanan.
- Hasil model tetap bisa keliru. Selalu periksa baris `perlu_dicek` dan sampel baris `tercatat`.
- Aplikasi diuji dengan SQLite. Koneksi MySQL dan PostgreSQL memakai SQLAlchemy yang sama, tetapi belum diuji langsung.

## Ide pengembangan

- Ringkasan arus kas bulanan (pemasukan, pengeluaran usaha, dana tercampur, saldo kas)
- Pembatalan otomatis untuk pesan yang merujuk transaksi sebelumnya
- Login dan peran pengguna
- Integrasi WhatsApp atau Telegram sebagai pintu masuk pesan
- Pengujian otomatis dan migrasi database (Alembic)
