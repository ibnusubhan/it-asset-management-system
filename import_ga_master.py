import os
import sqlite3
import pandas as pd

excel_file = "Aktiva PT. SWD 2026.xls"
db_file = "database.db"

if not os.path.exists(excel_file):
    print(f"❌ File '{excel_file}' tidak ditemukan di folder project!")
    exit()

print("🔍 Membaca data dari sheet ASSET 2026...")
df_raw = pd.read_excel(excel_file, sheet_name="ASSET 2026")

# Kata kunci Aset IT (DITAMBAHKAN: XIOMI, XIAOMI, PAD, REDMI, TABLET)
keywords_it = [
    "LAPTOP", "PC", "COMPUTER", "KOMPUTER", "MONITOR", "PRINTER",
    "SCANNER", "SERVER", "SWITCH", "ROUTER", "UPS", "HARDDISK",
    "HDD", "SSD", "AKSESORIS IT", "HARDWARE", "KAMERA", "CAMERA",
    "XIOMI", "XIAOMI", "PAD", "REDMI", "TABLET", "Keyboard", "Mouse"
]

conn = sqlite3.connect(db_file)
cursor = conn.cursor()

# 1. KOSONGKAN TABEL ASSETS_GA AGAR DI-IMPORT ULANG
print("🧹 Mengosongkan data Aset GA lama...")
cursor.execute("DELETE FROM assets_ga")
cursor.execute("DELETE FROM sqlite_sequence WHERE name='assets_ga'")

# Pastikan struktur tabel assets_ga sudah siap
cursor.execute("""
    CREATE TABLE IF NOT EXISTS assets_ga (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        asset_tag TEXT NOT NULL,
        name TEXT NOT NULL,
        category TEXT,
        location TEXT,
        status TEXT DEFAULT 'In Use',
        current_user_id INTEGER,
        purchase_date TEXT,
        notes TEXT
    )
""")

current_category = "GENERAL"
imported_count = 0
damaged_count = 0
repair_count = 0
in_use_count = 0
skipped_it_count = 0

for idx, row in df_raw.iterrows():
    val4 = str(row.iloc[4]).strip() if pd.notna(row.iloc[4]) else ""
    val5 = str(row.iloc[5]).strip() if pd.notna(row.iloc[5]) else ""
    val7 = str(row.iloc[7]).strip() if pd.notna(row.iloc[7]) else ""

    # Deteksi Subkategori
    if val4 and not val5 and val4 != "NAME OF ASSET":
        current_category = val4
        continue

    # Baris data aset valid
    if val4 and val5 and val5 != "NO ASSET":
        name = val4
        asset_tag = val5

        # Format Tanggal Pembelian
        purchase_date = ""
        if val7 and val7.lower() != "nan":
            purchase_date = str(val7).split()[0]

        # Cek apakah Aset IT / Tablet / Kamera
        text_check = (current_category + " " + name).upper()
        is_it = any(k in text_check for k in keywords_it)

        if is_it:
            skipped_it_count += 1
            continue  # Disimpan untuk Aset IT

        # DETEKSI STATUS KONDISI & LOKASI DARI EXCEL
        status = "In Use"
        location = "Office PT SWD"
        notes = "Import Master 2026"

        for c_idx in range(9, len(row)):
            val_c = str(row.iloc[c_idx]).strip()
            
            # Cek Status Kondisi (Merah = Damaged, Kuning = Repair, Hijau = In Use)
            if val_c.upper() in ["RUSAK", "BROKEN", "DAMAGED", "DAMAGE"]:
                status = "Damaged"
            elif val_c.upper() in ["REPAIR", "PERBAIKAN", "SERVIS"]:
                status = "Repair"

            # Ambil Keterangan Lokasi
            if val_c and val_c.upper() not in ["V", "ADA", "TIDAK ADA", "BAIK", "RUSAK", "REPAIR", "NAN"]:
                if len(val_c) > 2 and not val_c.startswith("202"):
                    location = val_c

        # Insert Data Aset GA
        try:
            cursor.execute("""
                INSERT INTO assets_ga (asset_tag, name, category, location, status, purchase_date, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (asset_tag, name, current_category, location, status, purchase_date, notes))
            
            imported_count += 1
            if status == "Damaged":
                damaged_count += 1
            elif status == "Repair":
                repair_count += 1
            else:
                in_use_count += 1

        except Exception as e:
            pass

conn.commit()
conn.close()

print("\n==================================================")
print("🎉 IMPORT HASIL PEMISAHAN ASET GA & IT SELESAI!")
print("==================================================")
print(f"✅ Total Aset GA Ter-import  : {imported_count} unit")
print(f"   - Kondisi Baik (In Use)   : {in_use_count} unit")
print(f"   - Dalam Perbaikan (Repair): {repair_count} unit")
print(f"   - Kondisi Rusak (Damaged) : {damaged_count} unit")
print(f"ℹ️ Total Aset IT (Termasuk Tablet & Kamera): {skipped_it_count} unit (Dilewati untuk IT)")
print("==================================================")