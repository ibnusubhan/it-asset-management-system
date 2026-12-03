import sqlite3

# Hubungkan ke database SQLite
conn = sqlite3.connect('database.db')
cursor = conn.cursor()

# Pemetaan kata kunci nama barang ke Nama Kategori Spesifik
mapping = [
    ('%TV%', 'TV / SMART TV'),
    ('%LEMARI ES%', 'LEMARI ES / KULKAS'),
    ('%KULKAS%', 'LEMARI ES / KULKAS'),
    ('%DISPENSER%', 'DISPENSER'),
    ('%KIPAS%', 'KIPAS ANGIN'),
]

total_updated = 0

for keyword, target_category in mapping:
  cursor.execute(
      """
        UPDATE assets_ga 
        SET category = ? 
        WHERE LOWER(category) LIKE '%lain%' AND UPPER(name) LIKE ?
    """,
      (target_category, keyword),
  )
  total_updated += cursor.rowcount

conn.commit()
conn.close()

print(
    f'🎉 Berhasil memperbarui {total_updated} barang menjadi kategori spesifik'
    ' masing-masing!'
)