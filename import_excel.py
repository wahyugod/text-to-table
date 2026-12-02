"""Muat contoh data sheet 'Transaksi' dari Excel ke database.
Pemakaian: python import_excel.py Mockup_Dataset_JoECraft_Hybrid_MVP.xlsx
"""
import sys

import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import COLUMNS, Transaksi, engine

path = sys.argv[1] if len(sys.argv) > 1 else "Mockup_Dataset_JoECraft_Hybrid_MVP.xlsx"
df = pd.read_excel(path, sheet_name="Transaksi").sort_values("nomor")
df = df.astype(object).where(pd.notna, None)

with Session(engine) as s:
    if s.scalar(select(func.count()).select_from(Transaksi)):
        sys.exit("Tabel sudah berisi data, import dibatalkan agar tidak dobel.")
    for r in df.to_dict("records"):
        row = {c: r.get(c) for c in COLUMNS}
        row["tanggal"] = pd.to_datetime(row["tanggal"]).date()
        row["jam"] = str(row["jam"])[:5]
        row["nominal"] = int(row["nominal"]) if row["nominal"] is not None else None
        s.add(Transaksi(**row))
    s.commit()
    print("Berhasil mengimpor", len(df), "baris.")
