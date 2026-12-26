import csv
import hmac
import io
import json
import os
import re
import secrets
from datetime import date, datetime, timedelta, timezone

from dotenv import load_dotenv
from flask import Flask, Response, jsonify, redirect, render_template, request, session, url_for
from openai import OpenAI
from sqlalchemy import BigInteger, Date, String, Text, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

load_dotenv()
app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.getenv("FLASK_SECRET_KEY") or secrets.token_hex(32),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.getenv("SESSION_COOKIE_SECURE", "false").lower() == "true",
)
app.permanent_session_lifetime = timedelta(hours=12)
AUTH_USERNAME = os.getenv("AUTH_USERNAME", "").strip()
AUTH_PASSWORD = os.getenv("AUTH_PASSWORD", "")

WITA = timezone(timedelta(hours=int(os.getenv("TZ_OFFSET_HOURS", "8"))))
MODEL = os.getenv("GEMINI_MODEL", "gemini-flash-latest")
MAX_CHARS = 5000

ENUMS = {
    "kategori": ["Bahan baku", "Upah pengrajin", "Ongkir", "Kemasan", "Penjualan", "Keperluan pribadi", "Lainnya"],
    "jenis": ["keluar", "masuk"],
    "uang_dari": ["kas_usaha", "uang_pribadi"],
    "dipakai_untuk": ["usaha", "pribadi"],
    "metode_bayar": ["Transfer", "Tunai"],
    "status": ["tercatat", "perlu_dicek", "dibatalkan"],
}
NULLABLE = {"uang_dari", "dipakai_untuk", "metode_bayar"}
COLUMNS = ["tanggal", "jam", "pesan_asli", "keterangan", "kategori", "jenis", "nominal",
           "uang_dari", "dipakai_untuk", "metode_bayar", "status", "bacaan_bot"]
EDITABLE = [c for c in COLUMNS if c not in ("tanggal", "jam", "pesan_asli")]

# ---------- Database (SQLAlchemy: SQLite / MySQL / PostgreSQL lewat DATABASE_URL) ----------
engine = create_engine(os.getenv("DATABASE_URL", "sqlite:///joecraft.db"), pool_pre_ping=True)


class Base(DeclarativeBase):
    pass


class Transaksi(Base):
    __tablename__ = "transaksi"
    nomor: Mapped[int] = mapped_column(primary_key=True)
    tanggal: Mapped[date] = mapped_column(Date)
    jam: Mapped[str] = mapped_column(String(5))
    pesan_asli: Mapped[str] = mapped_column(Text)
    keterangan: Mapped[str | None] = mapped_column(String(255))
    kategori: Mapped[str] = mapped_column(String(50))
    jenis: Mapped[str] = mapped_column(String(10))
    nominal: Mapped[int | None] = mapped_column(BigInteger)
    uang_dari: Mapped[str | None] = mapped_column(String(20))
    dipakai_untuk: Mapped[str | None] = mapped_column(String(20))
    metode_bayar: Mapped[str | None] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default="tercatat")
    bacaan_bot: Mapped[str | None] = mapped_column(Text)


class SaldoAwalBulanan(Base):
    __tablename__ = "saldo_awal_bulanan"
    bulan: Mapped[str] = mapped_column(String(7), primary_key=True)
    nominal: Mapped[int] = mapped_column(BigInteger)


class TelegramUpdate(Base):
    __tablename__ = "telegram_update"
    update_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)


Base.metadata.create_all(engine)


def csrf_token():
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def same_secret(left, right):
    return hmac.compare_digest(str(left).encode("utf-8"), str(right).encode("utf-8"))


def valid_csrf_token():
    expected = session.get("_csrf_token", "")
    supplied = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token", "")
    return bool(expected and supplied and hmac.compare_digest(expected, supplied))


@app.context_processor
def inject_csrf_token():
    return {"csrf_token": csrf_token()}


@app.before_request
def protect_app():
    if request.endpoint == "static":
        return None
    if request.endpoint == "login":
        if request.method == "GET":
            csrf_token()
        elif request.method == "POST" and not valid_csrf_token():
            return render_template(
                "login.html",
                configured=bool(AUTH_USERNAME and AUTH_PASSWORD),
                error="Sesi formulir kedaluwarsa. Muat ulang halaman lalu coba lagi.",
            ), 400
        return None

    if not AUTH_USERNAME or not AUTH_PASSWORD:
        if request.path.startswith("/api/"):
            return jsonify(error="Autentikasi belum dikonfigurasi. Isi AUTH_USERNAME dan AUTH_PASSWORD di .env."), 503
        return redirect(url_for("login"))

    if session.get("owner") != AUTH_USERNAME:
        if request.path.startswith("/api/"):
            return jsonify(error="Sesi login berakhir. Silakan masuk kembali."), 401
        return redirect(url_for("login"))

    if request.method in {"POST", "PATCH", "DELETE"} and not valid_csrf_token():
        if request.path.startswith("/api/"):
            return jsonify(error="Token keamanan tidak valid. Muat ulang halaman lalu coba lagi."), 400
        return "Permintaan tidak valid. Muat ulang halaman lalu coba lagi.", 400


def to_dict(t):
    d = {c: getattr(t, c) for c in COLUMNS}
    d["tanggal"] = t.tanggal.isoformat()
    d["nomor"] = t.nomor
    return d


# ---------- Pembacaan pesan (LLM) ----------
SYSTEM_PROMPT = """Kamu adalah bot pencatat keuangan untuk usaha kerajinan Jo-E Craft.
Ubah pesan owner (bahasa Indonesia santai) menjadi baris transaksi.

Keluarkan HANYA JSON: {"transaksi": [ {...}, ... ]}
Satu pesan bisa berisi lebih dari satu transaksi; buat satu objek per transaksi.

Field tiap objek:
- pesan_asli: potongan pesan yang menjadi dasar transaksi ini, tanpa diubah
- keterangan: ringkasan rapi diawali huruf kapital, tanpa nominal. Contoh: "Upah penyulam Kubar", "Jual pouch ulap doyo 2, tunai"
- kategori: Bahan baku | Upah pengrajin | Ongkir | Kemasan | Penjualan | Keperluan pribadi | Lainnya
- jenis: "keluar" atau "masuk"
- nominal: bilangan bulat rupiah ("430rb"=430000, "1jt3"=1300000, "11jt"=11000000, "Rp 1.500.000"=1500000)
- uang_dari: "kas_usaha" atau "uang_pribadi". Hanya untuk jenis keluar (default kas_usaha). Untuk masuk: null
- dipakai_untuk: "usaha" atau "pribadi". Hanya untuk jenis keluar (default usaha). Untuk masuk: null
- metode_bayar: "Transfer", "Tunai", atau null jika tidak disebut
- status: "tercatat", "perlu_dicek", atau "dibatalkan"
- bacaan_bot: null jika tercatat; jika perlu_dicek, isi pertanyaan singkat untuk owner

Aturan:
- "jual", "terima", "masuk" => jenis masuk, kategori Penjualan.
- "pake uang pribadi ..." untuk keperluan usaha => uang_dari uang_pribadi, dipakai_untuk usaha.
- "ambil kas usaha buat ..." untuk kebutuhan rumah => uang_dari kas_usaha, dipakai_untuk pribadi, kategori Keperluan pribadi.
- Pesan yang menyatakan salah ketik atau batal => status dibatalkan.
- Jika tujuan atau nominal tidak jelas (mis. "bayar tadi 75"), status perlu_dicek dan bacaan_bot berisi pertanyaan ke owner. Jangan menebak.
- Jangan mengarang data yang tidak ada di pesan."""


def get_client():
    return OpenAI(
        api_key=os.getenv("GEMINI_API_KEY"),
        base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
    )


def to_int(v):
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return int(v)
    digits = re.sub(r"\D", "", str(v))
    return int(digits) if digits else None


def amounts_in(text):
    """Angka rupiah yang jelas di teks (430rb, 1jt3, 250k, Rp 1.500.000) untuk cek silang hasil model."""
    out, t = set(), text.lower()
    for m in re.finditer(r"(\d+(?:[.,]\d+)?)\s*(jt|juta|rb|ribu|k)(\d)?\b", t):
        num = float(m.group(1).replace(",", "."))
        if m.group(3):  # "1jt3" = 1,3 juta
            num = float(f"{int(num)}.{m.group(3)}")
        out.add(round(num * (1_000_000 if m.group(2) in ("jt", "juta") else 1000)))
    for m in re.finditer(r"rp\.?\s*(\d[\d.]*)", t):
        out.add(int(m.group(1).replace(".", "") or 0))
    return out


def normalisasi(item, pesan):
    r = {k: (item.get(k) if item.get(k) in opts else None) for k, opts in ENUMS.items()}
    r["pesan_asli"] = str(item.get("pesan_asli") or pesan).strip()
    r["keterangan"] = item.get("keterangan")
    r["nominal"] = to_int(item.get("nominal"))
    r["bacaan_bot"] = item.get("bacaan_bot")
    r["kategori"] = r["kategori"] or "Lainnya"
    r["status"] = r["status"] or "tercatat"
    catatan = []
    if r["jenis"] is None:
        r["jenis"] = "keluar"
        catatan.append("jenis transaksi tidak jelas")
    if r["jenis"] == "masuk":
        r["uang_dari"] = r["dipakai_untuk"] = None
    else:
        r["uang_dari"] = r["uang_dari"] or "kas_usaha"
        r["dipakai_untuk"] = r["dipakai_untuk"] or "usaha"
    if r["status"] != "dibatalkan":
        n = r["nominal"]
        if n is None or n < 1000:
            catatan.append("nominal tidak jelas")
        else:
            kuat = amounts_in(r["pesan_asli"])
            if kuat and n not in kuat and n != sum(kuat):
                catatan.append(f"nominal {n:,} tidak cocok dengan angka di pesan".replace(",", "."))
        if catatan:
            r["status"] = "perlu_dicek"
            r["bacaan_bot"] = r["bacaan_bot"] or "Perlu dicek owner: " + ", ".join(catatan) + "."
    if r["status"] == "perlu_dicek" and not r["bacaan_bot"]:
        r["bacaan_bot"] = "Bot belum yakin dengan pesan ini, mohon dicek owner."
    return r


# ---------- Routes ----------
@app.route("/login", methods=["GET", "POST"])
def login():
    configured = bool(AUTH_USERNAME and AUTH_PASSWORD)
    if configured and session.get("owner") == AUTH_USERNAME:
        return redirect(url_for("index"))

    error = None
    if request.method == "POST":
        if not configured:
            error = "Isi AUTH_USERNAME dan AUTH_PASSWORD di .env, lalu jalankan ulang aplikasi."
        else:
            username = request.form.get("username", "")
            password = request.form.get("password", "")
            if same_secret(username, AUTH_USERNAME) and same_secret(password, AUTH_PASSWORD):
                session.clear()
                session.permanent = True
                session["owner"] = AUTH_USERNAME
                csrf_token()
                return redirect(url_for("index"))
            error = "Nama pengguna atau kata sandi salah."

    return render_template("login.html", configured=configured, error=error)


@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.get("/")
def index():
    return render_template("index.html", enums=ENUMS, default_month=datetime.now(WITA).strftime("%Y-%m"))


@app.get("/api/ringkasan")
def ringkasan():
    bulan = request.args.get("bulan", datetime.now(WITA).strftime("%Y-%m"))
    if not re.fullmatch(r"\d{4}-\d{2}", bulan):
        return jsonify(error="Format bulan harus YYYY-MM."), 400
    try:
        year, month_number = (int(part) for part in bulan.split("-"))
        mulai = date(year, month_number, 1)
    except ValueError:
        return jsonify(error="Bulan tidak valid."), 400
    berikutnya = date(year + (month_number == 12), month_number % 12 + 1, 1)

    with Session(engine) as s:
        rows = s.scalars(
            select(Transaksi).where(
                Transaksi.tanggal >= mulai,
                Transaksi.tanggal < berikutnya,
                Transaksi.status == "tercatat",
            )
        ).all()
        saldo_awal = s.get(SaldoAwalBulanan, bulan)

    nominal = lambda row: int(row.nominal or 0)
    pemasukan = sum(nominal(row) for row in rows if row.jenis == "masuk")
    pengeluaran_usaha = sum(
        nominal(row) for row in rows if row.jenis == "keluar" and row.dipakai_untuk == "usaha"
    )
    pribadi_ke_usaha = sum(
        nominal(row) for row in rows
        if row.jenis == "keluar" and row.uang_dari == "uang_pribadi" and row.dipakai_untuk == "usaha"
    )
    usaha_ke_pribadi = sum(
        nominal(row) for row in rows
        if row.jenis == "keluar" and row.uang_dari == "kas_usaha" and row.dipakai_untuk == "pribadi"
    )
    pengeluaran_dari_kas_usaha = sum(
        nominal(row) for row in rows if row.jenis == "keluar" and row.uang_dari == "kas_usaha"
    )
    perubahan_saldo = pemasukan - pengeluaran_dari_kas_usaha
    saldo_awal_nominal = saldo_awal.nominal if saldo_awal else None

    return jsonify(
        bulan=bulan,
        pemasukan=pemasukan,
        pengeluaran_usaha=pengeluaran_usaha,
        pribadi_ke_usaha=pribadi_ke_usaha,
        usaha_ke_pribadi=usaha_ke_pribadi,
        perubahan_saldo=perubahan_saldo,
        saldo_awal=saldo_awal_nominal,
        saldo_akhir=(saldo_awal_nominal + perubahan_saldo) if saldo_awal_nominal is not None else None,
        transaksi_tercatat=len(rows),
    )


@app.put("/api/saldo-awal")
def simpan_saldo_awal():
    data = request.get_json(silent=True) or {}
    bulan = str(data.get("bulan", ""))
    raw_nominal = str(data.get("nominal", "")).strip()
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", bulan):
        return jsonify(error="Format bulan harus YYYY-MM."), 400
    if not re.fullmatch(r"\d+", raw_nominal):
        return jsonify(error="Saldo awal harus berupa angka nol atau lebih."), 400
    nominal = int(raw_nominal)

    with Session(engine) as s:
        row = s.get(SaldoAwalBulanan, bulan)
        if row is None:
            row = SaldoAwalBulanan(bulan=bulan, nominal=nominal)
            s.add(row)
        else:
            row.nominal = nominal
        s.commit()
    return jsonify(ok=True, bulan=bulan, nominal=nominal)


def proses_pesan(pesan, telegram_update_id=None):
    pesan = str(pesan or "").strip()
    if not pesan:
        return {"error": "Pesan masih kosong."}, 400
    if len(pesan) > MAX_CHARS:
        return {"error": f"Pesan terlalu panjang (maks {MAX_CHARS} karakter)."}, 400
    if not os.getenv("GEMINI_API_KEY"):
        return {"error": "GEMINI_API_KEY belum diatur di file .env."}, 500

    if telegram_update_id is not None:
        with Session(engine) as s:
            if s.get(TelegramUpdate, telegram_update_id):
                return {"already_processed": True, "rows": []}, 200

    try:
        resp = get_client().chat.completions.create(
            model=MODEL,
            messages=[{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": pesan}],
            response_format={"type": "json_object"},
            temperature=0,
            max_tokens=4000,
        )
        items = json.loads(resp.choices[0].message.content).get("transaksi", [])
    except json.JSONDecodeError:
        return {"error": "Model mengembalikan format yang tidak valid. Coba lagi."}, 502
    except Exception as exc:
        return {"error": f"Gagal memanggil model: {exc}"}, 502

    items = [i for i in items if isinstance(i, dict)]
    if not items:
        return {"error": "Tidak ada transaksi yang terdeteksi di pesan ini."}, 422

    now = datetime.now(WITA)  # tanggal & jam = waktu saat pesan diinput
    with Session(engine, expire_on_commit=False) as s:
        if telegram_update_id is not None and s.get(TelegramUpdate, telegram_update_id):
            return {"already_processed": True, "rows": []}, 200
        rows = [Transaksi(tanggal=now.date(), jam=now.strftime("%H:%M"), **normalisasi(i, pesan)) for i in items]
        s.add_all(rows)
        if telegram_update_id is not None:
            s.add(TelegramUpdate(update_id=telegram_update_id))
        s.commit()
        return {"rows": [to_dict(r) for r in rows]}, 200


@app.post("/api/proses")
def proses():
    payload, status = proses_pesan((request.get_json(silent=True) or {}).get("pesan", ""))
    return jsonify(payload), status


@app.get("/api/transaksi")
def daftar():
    q = select(Transaksi).order_by(Transaksi.nomor.desc()).limit(500)
    status = request.args.get("status")
    if status in ENUMS["status"]:
        q = q.where(Transaksi.status == status)
    with Session(engine) as s:
        return jsonify(rows=[to_dict(r) for r in s.scalars(q)])


@app.patch("/api/transaksi/<int:nomor>")
def ubah(nomor):
    data = request.get_json(silent=True) or {}
    with Session(engine) as s:
        t = s.get(Transaksi, nomor)
        if t is None:
            return jsonify(error="Data tidak ditemukan."), 404
        for k, v in data.items():
            if k not in EDITABLE:
                continue
            if k in ENUMS:
                if v in (None, ""):
                    if k not in NULLABLE:
                        return jsonify(error=f"Kolom {k} tidak boleh kosong."), 400
                    v = None
                elif v not in ENUMS[k]:
                    return jsonify(error=f"Nilai {k} tidak valid."), 400
            elif k == "nominal":
                v = to_int(v)
            setattr(t, k, v if v != "" else None)
        s.commit()
        return jsonify(row=to_dict(t))


@app.delete("/api/transaksi/<int:nomor>")
def hapus(nomor):
    with Session(engine) as s:
        t = s.get(Transaksi, nomor)
        if t is None:
            return jsonify(error="Data tidak ditemukan."), 404
        s.delete(t)
        s.commit()
    return jsonify(ok=True)


@app.get("/api/export.csv")
def export_csv():
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["nomor"] + COLUMNS)
    with Session(engine) as s:
        for t in s.scalars(select(Transaksi).order_by(Transaksi.nomor)):
            d = to_dict(t)
            w.writerow([d["nomor"]] + ["" if d[c] is None else d[c] for c in COLUMNS])
    return Response("\ufeff" + buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=transaksi.csv"})


if __name__ == "__main__":
    app.run(debug=True, port=int(os.getenv("PORT", "8000")))
