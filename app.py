import csv
import io
import json
import os
import re
from datetime import date, datetime, timedelta, timezone

from dotenv import load_dotenv
from flask import Flask, Response, jsonify, render_template, request
from openai import OpenAI
from sqlalchemy import BigInteger, Date, String, Text, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

load_dotenv()
app = Flask(__name__)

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


Base.metadata.create_all(engine)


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
@app.get("/")
def index():
    return render_template("index.html", enums=ENUMS)


@app.post("/api/proses")
def proses():
    pesan = (request.get_json(silent=True) or {}).get("pesan", "").strip()
    if not pesan:
        return jsonify(error="Pesan masih kosong."), 400
    if len(pesan) > MAX_CHARS:
        return jsonify(error=f"Pesan terlalu panjang (maks {MAX_CHARS} karakter)."), 400
    if not os.getenv("GEMINI_API_KEY"):
        return jsonify(error="GEMINI_API_KEY belum diatur di file .env."), 500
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
        return jsonify(error="Model mengembalikan format yang tidak valid. Coba lagi."), 502
    except Exception as exc:
        return jsonify(error=f"Gagal memanggil model: {exc}"), 502

    items = [i for i in items if isinstance(i, dict)]
    if not items:
        return jsonify(error="Tidak ada transaksi yang terdeteksi di pesan ini."), 422

    now = datetime.now(WITA)  # tanggal & jam = waktu saat pesan diinput
    with Session(engine, expire_on_commit=False) as s:
        rows = [Transaksi(tanggal=now.date(), jam=now.strftime("%H:%M"), **normalisasi(i, pesan)) for i in items]
        s.add_all(rows)
        s.commit()
        return jsonify(rows=[to_dict(r) for r in rows])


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
