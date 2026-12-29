# 💻 IT Asset Management System (Flask & SQLite)

Sistem informasi manajemen aset berbasis web untuk mengelola inventaris perangkat **IT** maupun lintas divisi (**General Affairs, DMS, Warehouse, Quality Control, dan Injection**) secara efisien, transparan, dan terorganisir. Dilengkapi fitur penerimaan grosir (*Batch Receiving*), pembuatan QR Code, alur *Purchase Order* (PO) & *consumables*, impor data QC berbasis Excel, pelacakan riwayat (*Asset Logs*), manajemen periode *stock opname*, serta ekspor laporan ke Excel.

---

## ✨ Fitur Utama

* **📊 Dashboard Analytics & Categorization**
  * Monitoring status aset (*In Use*, *Available*, *Repair*).
  * *Breakdown* statistik total aset berdasarkan kategori (*Executive Summary Modal*).
* **🏢 Multi-Division Asset Management**
  * Pengelolaan aset lintas unit (IT, General Affairs / GA, DMS, Warehouse / WH, Quality Control / QC, dan Injection), termasuk filtering dashboard dan impor data QC berbasis Excel.
* **📦 Wholesale / Batch Receiving (Pengadaan Grosir)**
  * Mendaftarkan banyak unit perangkat sekaligus (misalnya 10 unit Mouse/Monitor) dengan pembuatan *Asset Tag* otomatis (contoh: `MNT-001`, `MNT-002`).
* **🧾 IT Procurement & Consumables**
  * Alur *Purchase Order* (PO) dengan penomoran otomatis, tata letak cetak, serta pencatatan barang habis pakai (*consumables*) dan servis.
* **📱 QR Code Generator & Asset Detail**
  * Pembuatan QR Code otomatis untuk setiap aset yang berisi detail spesifikasi, alamat/lokasi label, dan *Asset Tag*.
* **📜 Asset Audit, Stock Opname & Logs Tracking**
  * Mencatat riwayat setiap kali aset mengalami perubahan status, pendaftaran, atau perpindahan pengguna.
  * Dashboard audit untuk memantau dan membersihkan catatan *orphan log* serta dukungan periode *stock opname* (termasuk siklus `Desember_2026` dan `Desember_2027`).
* **👥 Employee & Assignment Management**
  * Penyerahan aset ke karyawan secara fleksibel.
* **📊 Export Reports**
  * Ekspor laporan aset ke format `.xlsx` (Microsoft Excel) dengan pengaturan *print scaling* agar tidak terpotong antar halaman.
* **🔒 Security & Session Timeout**
  * Autentikasi pengguna dengan hashing password (`pbkdf2:sha256`).
  * *Auto-timeout* sesi pengguna setelah 15 menit tanpa aktivitas untuk keamanan sistem internal.

---

## 🛠️ Tech Stack

* **Backend:** Python (Flask, Flask-Login)
* **Database:** SQLite3
* **Frontend:** HTML5, CSS3, Bootstrap 5, Jinja2
* **Data Processing & Export:** Pandas, OpenPyXL
* **QR Code Engine:** Python-qrcode

---

## 🚀 Cara Menjalankan Proyek di Lokal

### 1. Clone Repositori
```bash
git clone [https://github.com/ibnusubhan/it-asset-management-system.git](https://github.com/ibnusubhan/it-asset-management-system.git)
cd it-asset-management-system
