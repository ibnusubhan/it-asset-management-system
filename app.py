import base64
from datetime import datetime, timedelta
from functools import wraps
import io
import json
import math
import os
import sqlite3
import re

from flask import (
    Flask,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from flask_login import (
    LoginManager,
    UserMixin,
    current_user,
    login_required,
    login_user,
    logout_user,
)
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
import pandas as pd
import qrcode
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename


app = Flask(__name__)
app.secret_key = "super-secret-key-it-asset"

# Ganti dengan IP IPv4 laptop/server tempat aplikasi berjalan agar QR Code bisa di-scan HP
SERVER_IP = "http://192.168.93.25:5000"


def get_base_url():
  if "127.0.0.1" in request.host or "localhost" in request.host:
    return SERVER_IP
  return request.host_url.rstrip("/")


app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(minutes=15)

# Konfigurasi Upload Foto Fisik Perangkat IT
UPLOAD_FOLDER = os.path.join("static", "uploads", "assets")
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}


def allowed_file(filename):
  return (
      "." in filename
      and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS
  )


@app.before_request
def make_session_permanent():
  session.permanent = True
  session.modified = True


login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = "login"


# ---------------- USER CLASS & ROLE DECORATOR ----------------


class User(UserMixin):

  def __init__(self, id, username, password, role="IT"):
    self.id = id
    self.username = username
    self.password = password
    self.role = role


def get_dashboard_url_by_role(role):
  mapping = {
      "IT": "index",
      "GA": "index_ga",
      "DMS": "index_dms",
      "WH": "index_wh",
      "QC": "index_qc",
      "INJ": "index_inj",
      "Auditor": "audit_dashboard",
      "User": "all_assets",
      "Admin": "all_assets",
  }
  return url_for(mapping.get(role, "all_assets"))


def role_required(*roles):

  def decorator(f):

    @wraps(f)
    def decorated_function(*args, **kwargs):
      if not current_user.is_authenticated:
        return redirect(url_for("login"))
      if current_user.role not in roles and current_user.role != "Admin":
        flash("Anda tidak memiliki hak akses ke halaman tersebut!", "danger")
        return redirect(get_dashboard_url_by_role(current_user.role))
      return f(*args, **kwargs)

    return decorated_function

  return decorator


def get_db_connection():
  conn = sqlite3.connect("database.db")
  conn.row_factory = sqlite3.Row
  return conn


def get_audit_update_date():
  now = datetime.now()
  if now.month == 12:
    target_year = now.year + 1
  else:
    target_year = now.year
  return f"Desember_{target_year}"


@login_manager.user_loader
def load_user(user_id):
  conn = get_db_connection()
  user_data = conn.execute(
      "SELECT * FROM users WHERE id = ?", (user_id,)
  ).fetchone()
  conn.close()
  if user_data:
    keys = user_data.keys()
    role = user_data["role"] if "role" in keys else "IT"
    return User(
        user_data["id"], user_data["username"], user_data["password"], role
    )
  return None


def init_db():
  conn = get_db_connection()

  # 1. Tabel Users
  conn.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'IT'
        )
    """)

  try:
    conn.execute("ALTER TABLE users ADD COLUMN role TEXT DEFAULT 'IT'")
  except sqlite3.OperationalError:
    pass

  conn.execute("UPDATE users SET role = 'Admin' WHERE username = 'admin'")

  # 2. Tabel Assets (IT)
  conn.execute("""
        CREATE TABLE IF NOT EXISTS assets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            asset_tag TEXT UNIQUE NOT NULL,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            location TEXT,
            serial_number TEXT,
            status TEXT NOT NULL DEFAULT 'Available',
            purchase_date DATE,
            po_number TEXT,
            warranty_expiry DATE,
            processor TEXT,
            ram TEXT,
            storage TEXT,
            os TEXT,
            office TEXT,
            current_user_id INTEGER,
            notes TEXT,
            photo TEXT,
            FOREIGN KEY (current_user_id) REFERENCES employees (id)
        )
    """)

  for col in ["location", "photo"]:
    try:
      conn.execute(f"ALTER TABLE assets ADD COLUMN {col} TEXT")
    except sqlite3.OperationalError:
      pass

  # 3. Tabel Employees
  conn.execute("""
        CREATE TABLE IF NOT EXISTS employees (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            emp_code TEXT UNIQUE NOT NULL,
            full_name TEXT NOT NULL,
            department TEXT NOT NULL,
            phone TEXT
        )
    """)

  for col in ["phone", "nip", "nik"]:
    try:
      conn.execute(f"ALTER TABLE employees ADD COLUMN {col} TEXT")
    except sqlite3.OperationalError:
      pass

  # 4. Tabel Asset Logs (IT)
  conn.execute("""
        CREATE TABLE IF NOT EXISTS asset_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            asset_id INTEGER NOT NULL,
            employee_id INTEGER,
            action TEXT NOT NULL,
            action_date DATETIME DEFAULT CURRENT_TIMESTAMP,
            notes TEXT,
            FOREIGN KEY (asset_id) REFERENCES assets (id),
            FOREIGN KEY (employee_id) REFERENCES employees (id)
        )
    """)

  # 5. Buat Akun Default Admin jika belum ada
  admin_exist = conn.execute(
      "SELECT * FROM users WHERE username = ?", ("admin",)
  ).fetchone()
  if not admin_exist:
    hashed_password = generate_password_hash("admin123")
    conn.execute(
        "INSERT INTO users (username, password, role) VALUES (?, ?, ?)",
        ("admin", hashed_password, "Admin"),
    )

  # 6. Tabel General Assets (GA)
  conn.execute("""
        CREATE TABLE IF NOT EXISTS assets_ga (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            asset_tag TEXT UNIQUE NOT NULL,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            location TEXT,
            status TEXT NOT NULL DEFAULT 'Available',
            purchase_date DATE,
            purchase_cost REAL DEFAULT 0,
            current_user_id INTEGER,
            notes TEXT,
            FOREIGN KEY (current_user_id) REFERENCES employees (id)
        )
    """)
  for col in ["brand", "serial_number", "condition"]:
      try:
        conn.execute(f"ALTER TABLE assets_ga ADD COLUMN {col} TEXT")
      except sqlite3.OperationalError:
        pass

  # 7. Tabel Asset Logs GA
  conn.execute("""
        CREATE TABLE IF NOT EXISTS asset_logs_ga (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            asset_ga_id INTEGER NOT NULL,
            employee_id INTEGER,
            action TEXT NOT NULL,
            action_date DATETIME DEFAULT CURRENT_TIMESTAMP,
            notes TEXT,
            FOREIGN KEY (asset_ga_id) REFERENCES assets_ga (id),
            FOREIGN KEY (employee_id) REFERENCES employees (id)
        )
    """)

  # 8. Tabel Maintenance Logs IT
  conn.execute("""
        CREATE TABLE IF NOT EXISTS maintenance_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            asset_id INTEGER NOT NULL,
            issue_description TEXT NOT NULL,
            action_taken TEXT,
            vendor_name TEXT,
            cost REAL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'In Progress',
            start_date DATETIME DEFAULT CURRENT_TIMESTAMP,
            completion_date DATETIME,
            technician TEXT,
            FOREIGN KEY (asset_id) REFERENCES assets (id)
        )
    """)

  # 9. Tabel Asset DMS (Produksi / Assy DMS)
  conn.execute("""
        CREATE TABLE IF NOT EXISTS assets_dms (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            asset_tag TEXT UNIQUE NOT NULL,
            name TEXT NOT NULL,
            category TEXT,
            location TEXT,
            serial_number TEXT,
            model_spec TEXT,
            unit_qty INTEGER DEFAULT 1,
            purchase_date TEXT,
            maker TEXT,
            amount REAL DEFAULT 0,
            status TEXT DEFAULT 'OK',
            notes TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

  # 10. Tabel Asset Warehouse (W/H)
  conn.execute("""
      CREATE TABLE IF NOT EXISTS assets_wh (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          asset_tag TEXT UNIQUE NOT NULL,
          name TEXT NOT NULL,
          category TEXT,
          location TEXT DEFAULT 'W/H',
          serial_number TEXT,
          unit_qty INTEGER DEFAULT 1,
          ok_qty INTEGER DEFAULT 1,
          purchase_date TEXT,
          maker TEXT,
          amount REAL DEFAULT 0,
          status TEXT DEFAULT 'OK',
          notes TEXT,
          created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
      )
  """)

  # 11. Tabel Asset Quality Control (QC)
  conn.execute("""
        CREATE TABLE IF NOT EXISTS assets_qc (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            asset_tag TEXT UNIQUE NOT NULL,
            name TEXT NOT NULL,
            category TEXT,
            location TEXT,
            serial_number TEXT,
            model_spec TEXT,
            unit_qty INTEGER DEFAULT 1,
            purchase_date TEXT,
            maker TEXT,
            amount REAL DEFAULT 0,
            status TEXT DEFAULT 'OK',
            notes TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

  # 12. Tabel Asset Injection (INJ)
  conn.execute("""
        CREATE TABLE IF NOT EXISTS assets_injection (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            asset_tag TEXT UNIQUE NOT NULL,
            name TEXT NOT NULL,
            category TEXT,
            location TEXT,
            model_spec TEXT,
            unit_qty INTEGER DEFAULT 1,
            purchase_date TEXT,
            maker TEXT,
            amount REAL DEFAULT 0,
            status TEXT DEFAULT 'OK',
            notes TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
  inj_cols = [r[1] for r in conn.execute("PRAGMA table_info(assets_injection)").fetchall()]
  if "unit_qty" not in inj_cols:
    conn.execute("ALTER TABLE assets_injection ADD COLUMN unit_qty INTEGER DEFAULT 1")
  conn.execute("UPDATE assets_injection SET unit_qty = 1 WHERE unit_qty IS NULL OR unit_qty < 1")
  conn.execute("UPDATE assets_injection SET category = 'MAINTENANCE' WHERE UPPER(TRIM(category)) = 'MAINTENACE'")
  conn.execute("UPDATE assets_injection SET status = 'OK' WHERE UPPER(TRIM(status)) = '0K'")
  # 13. Tabel Audit Logs (Stock Opname QR Lintas Departemen)
  conn.execute("""
        CREATE TABLE IF NOT EXISTS audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            audit_period TEXT NOT NULL,
            domain TEXT NOT NULL,
            asset_id INTEGER NOT NULL,
            asset_tag TEXT NOT NULL,
            asset_name TEXT NOT NULL,
            audit_result TEXT NOT NULL,
            location_checked TEXT,
            notes TEXT,
            auditor_name TEXT NOT NULL,
            audited_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)

      # 14. Tabel Header PO Multi-Item (PT. Sangwan Dinasindo)
  conn.execute("""
        CREATE TABLE IF NOT EXISTS po_headers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            doc_no TEXT DEFAULT '002/FM/PC-PS/ALL',
            revisi TEXT DEFAULT '01/05-Mar09-',
            po_number TEXT UNIQUE NOT NULL,
            po_date TEXT NOT NULL,
            supplier_name TEXT NOT NULL,
            supplier_attn TEXT,
            supplier_telp TEXT,
            supplier_fax TEXT,
            from_name TEXT,
            cc_name TEXT DEFAULT 'Mr. KIM',
            currency TEXT DEFAULT 'IDR',
            payment_term TEXT,
            purpose TEXT,
            ppn_rate REAL DEFAULT 11,
            subtotal REAL DEFAULT 0,
            ppn_amount REAL DEFAULT 0,
            grand_total REAL DEFAULT 0,
            status TEXT DEFAULT 'Pending',
            received_date TEXT,
            created_by TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # 15. Tabel Detail Baris Item PO
  conn.execute("""
        CREATE TABLE IF NOT EXISTS po_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            po_id INTEGER NOT NULL,
            description TEXT NOT NULL,
            item_type TEXT NOT NULL DEFAULT 'Consumable', -- 'Consumable' atau 'Jasa / Sewa'
            category TEXT DEFAULT 'Tinta / Toner',
            qty INTEGER NOT NULL DEFAULT 1,
            unit TEXT DEFAULT 'Pcs',
            unit_price REAL DEFAULT 0,
            amount REAL DEFAULT 0,
            remarks TEXT,
            consumable_id INTEGER,
            FOREIGN KEY (po_id) REFERENCES po_headers (id) ON DELETE CASCADE,
            FOREIGN KEY (consumable_id) REFERENCES it_consumables (id)
        )
    """)
      # Tabel Master Stok IT Consumables
  conn.execute('''
        CREATE TABLE IF NOT EXISTS it_consumables (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_name TEXT NOT NULL,
            category TEXT NOT NULL,
            unit TEXT DEFAULT 'Pcs',
            current_stock INTEGER DEFAULT 0,
            min_stock INTEGER DEFAULT 2,
            notes TEXT,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    # Tabel Log Keluar/Masuk Stok Consumable
  conn.execute('''
        CREATE TABLE IF NOT EXISTS it_consumable_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            consumable_id INTEGER NOT NULL,
            log_type TEXT NOT NULL,
            qty INTEGER NOT NULL,
            user_or_dept TEXT,
            log_date TEXT NOT NULL,
            notes TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (consumable_id) REFERENCES it_consumables (id)
        )
    ''')



  conn.execute(
      "UPDATE assets SET category = 'Mouse' WHERE category LIKE '%Mouse%'"
  )
  conn.execute(
      "UPDATE assets SET category = 'Keyboard' WHERE category LIKE '%Keyboard%'"
  )

  # Auto-categorize Aset GA
  mapping_ga = [
      ("%TV%", "TV / SMART TV"),
      ("%LEMARI ES%", "LEMARI ES / KULKAS"),
      ("%KULKAS%", "LEMARI ES / KULKAS"),
      ("%DISPENSER%", "DISPENSER"),
      ("%KIPAS%", "KIPAS ANGIN"),
  ]

  for keyword, target_category in mapping_ga:
    conn.execute(
        """
            UPDATE assets_ga 
            SET category = ? 
            WHERE (category IS NULL OR LOWER(category) LIKE '%lain%' OR category = '') 
              AND UPPER(name) LIKE ?
        """,
        (target_category, keyword),
    )

  conn.commit()
  conn.close()


# === TEMPELKAN KODE BARU DI SINI ===
GA_DEFAULT_CATEGORIES = [
    "TV / SMART TV",
    "LEMARI ES / KULKAS",
    "DISPENSER",
    "KIPAS ANGIN",
    "AC / PENDINGIN RUANGAN",
    "FURNITURE / MEJA & KURSI",
    "ELEKTRONIK KANTOR",
    "KENDARAAN OPERASIONAL",
    "PERALATAN PANTRY / DAPUR",
    "GENERAL",
]


def get_ga_categories(conn):
  rows = conn.execute(
      "SELECT DISTINCT TRIM(category) as category FROM assets_ga WHERE"
      " category IS NOT NULL AND TRIM(category) != ''"
  ).fetchall()
  db_cats = [r["category"] for r in rows]
  return sorted(list(set(GA_DEFAULT_CATEGORIES + db_cats)))


# ==================================


# ---------------- ROUTE EXPORT DATA INJ, DMS, QC, WAREHOUSE ----------------

def _build_styled_excel_response(rows, columns_map, sheet_name, filename, header_hex="0F766E"):
  data = []
  for r in rows:
    keys = r.keys()
    row_dict = {}
    for col_header, db_key in columns_map:
      val = r[db_key] if db_key in keys and r[db_key] is not None else ""
      row_dict[col_header] = val if val != "" else "-"
    data.append(row_dict)

  df = pd.DataFrame(data, columns=[c[0] for c in columns_map])
  output = io.BytesIO()

  with pd.ExcelWriter(output, engine="openpyxl") as writer:
    df.to_excel(writer, index=False, sheet_name=sheet_name)
    ws = writer.sheets[sheet_name]
    ws.auto_filter.ref = ws.dimensions
    ws.freeze_panes = "A2"

    header_fill = PatternFill(
        start_color=header_hex, end_color=header_hex, fill_type="solid"
    )
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    border_thin = Side(border_style="thin", color="D3D3D3")
    cell_border = Border(
        left=border_thin, right=border_thin, top=border_thin, bottom=border_thin
    )

    ws.row_dimensions[1].height = 25
    for col_num in range(1, ws.max_column + 1):
      cell = ws.cell(row=1, column=col_num)
      cell.fill = header_fill
      cell.font = header_font
      cell.alignment = Alignment(horizontal="center", vertical="center")

    for col in ws.columns:
      max_len = 0
      col_letter = get_column_letter(col[0].column)
      for cell in col:
        cell.border = cell_border
        val_str = str(cell.value or "")
        if len(val_str) > max_len:
          max_len = len(val_str)
      ws.column_dimensions[col_letter].width = max(max_len + 4, 12)

  output.seek(0)
  return send_file(
      output,
      mimetype=(
          "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
      ),
      as_attachment=True,
      download_name=filename,
  )


@app.route("/injection/export")
@login_required
@role_required("INJ", "Admin", "User")
def export_inj():
  conn = get_db_connection()
  rows = conn.execute(
      "SELECT * FROM assets_injection ORDER BY id ASC"
  ).fetchall()
  conn.close()
  cols = [
      ("No Asset", "asset_tag"),
      ("Nama Asset", "name"),
      ("Kategori", "category"),
      ("Serial Number / Spek", "model_spec"),
      ("Maker", "maker"),
      ("Lokasi", "location"),
      ("Purch Order", "purchase_date"),
      ("Amount", "amount"),
      ("Kondisi", "status"),
      ("Status", "notes"),
      ("Unit", "unit_qty"),
  ]
  return _build_styled_excel_response(
      rows, cols, "Asset Injection", "Data_Asset_Injection_PT_SWD.xlsx", "0F766E"
  )


@app.route("/dms/export")
@login_required
@role_required("DMS", "Admin", "User")
def export_dms():
  conn = get_db_connection()
  rows = conn.execute("SELECT * FROM assets_dms ORDER BY id ASC").fetchall()
  conn.close()
  cols = [
      ("No Asset", "asset_tag"),
      ("Nama Asset", "name"),
      ("Kategori", "category"),
      ("Lokasi", "location"),
      ("Serial Number", "serial_number"),
      ("Model / Spek", "model_spec"),
      ("Unit", "unit_qty"),
      ("Tgl / PO Beli", "purchase_date"),
      ("Maker", "maker"),
      ("Amount", "amount"),
      ("Kondisi", "status"),
      ("Remark / Catatan", "notes"),
  ]
  return _build_styled_excel_response(
      rows, cols, "Asset DMS", "Data_Asset_DMS_PT_SWD.xlsx", "1E3C72"
  )


@app.route("/qc/export")
@login_required
@role_required("QC", "Admin", "User")
def export_qc():
  conn = get_db_connection()
  rows = conn.execute("SELECT * FROM assets_qc ORDER BY id ASC").fetchall()
  conn.close()
  cols = [
      ("No Asset", "asset_tag"),
      ("Nama Asset", "name"),
      ("Kategori", "category"),
      ("Lokasi", "location"),
      ("Serial Number", "serial_number"),
      ("Model / Spek", "model_spec"),
      ("Unit", "unit_qty"),
      ("Tgl / PO Beli", "purchase_date"),
      ("Maker", "maker"),
      ("Amount", "amount"),
      ("Kondisi", "status"),
      ("Remark / Catatan", "notes"),
  ]
  return _build_styled_excel_response(
      rows, cols, "Asset QC", "Data_Asset_QC_PT_SWD.xlsx", "B91C1C"
  )


@app.route("/warehouse/export")
@app.route("/wh/export")
@login_required
@role_required("WH", "Admin", "User")
def export_wh():
  conn = get_db_connection()
  rows = conn.execute("SELECT * FROM assets_wh ORDER BY id ASC").fetchall()
  conn.close()
  cols = [
      ("No Asset", "asset_tag"),
      ("Nama Barang / Rak / Box", "name"),
      ("Kategori", "category"),
      ("Lokasi", "location"),
      ("Dimensi / Serial Number", "serial_number"),
      ("Total Unit", "unit_qty"),
      ("Unit OK", "ok_qty"),
      ("Maker / Supplier", "maker"),
      ("Tgl / PO Beli", "purchase_date"),
      ("Amount", "amount"),
      ("Kondisi", "status"),
      ("Remark / Catatan", "notes"),
  ]
  return _build_styled_excel_response(
      rows, cols, "Asset Warehouse", "Data_Asset_Warehouse_PT_SWD.xlsx", "6B21A8"
  )


# ---------------- ROUTE GENERAL ASSETS (GA) ----------------


@app.route("/ga")
@login_required
@role_required("GA", "Admin", "User")
def index_ga():
  search = request.args.get("search", "").strip()
  category_filter = request.args.get("category", "").strip()
  status_filter = request.args.get("status", "").strip()

  conn = get_db_connection()

  categories = conn.execute(
      "SELECT DISTINCT category FROM assets_ga WHERE category IS NOT NULL AND"
      " category != '' ORDER BY category ASC"
  ).fetchall()

  category_counts = conn.execute("""
        SELECT category, COUNT(*) as total_unit 
        FROM assets_ga 
        WHERE category IS NOT NULL AND category != ''
        GROUP BY category 
        ORDER BY total_unit DESC
    """).fetchall()

  query_base = """
        FROM assets_ga g
        LEFT JOIN employees e ON g.current_user_id = e.id
        WHERE 1=1
    """
  params = []

  if search:
    query_base += (
        " AND (LOWER(g.asset_tag) LIKE LOWER(?) OR LOWER(g.name) LIKE LOWER(?)"
        " OR LOWER(g.location) LIKE LOWER(?))"
    )
    params.extend([f"%{search}%", f"%{search}%", f"%{search}%"])

  if category_filter:
    query_base += " AND g.category = ?"
    params.append(category_filter)

  if status_filter:
    if status_filter == "Damaged":
      query_base += " AND g.status IN ('Damaged', 'Broken', 'Rusak')"
    else:
      query_base += " AND g.status = ?"
      params.append(status_filter)

  stats = conn.execute("""
        SELECT 
            COUNT(*) as total,
            SUM(CASE WHEN status = 'In Use' THEN 1 ELSE 0 END) as in_use,
            SUM(CASE WHEN status = 'Available' THEN 1 ELSE 0 END) as available,
            SUM(CASE WHEN status = 'Repair' THEN 1 ELSE 0 END) as repair,
            SUM(CASE WHEN status IN ('Damaged', 'Broken', 'Rusak') THEN 1 ELSE 0 END) as damaged
        FROM assets_ga
    """).fetchone()

  # Tanpa LIMIT & OFFSET: kirim semua data agar DataTables bisa hitung total & pagination dengan benar
  query_full = (
      f"SELECT g.*, e.full_name as user_name, e.department as user_dept"
      f" {query_base} ORDER BY g.id DESC"
  )
  assets = conn.execute(query_full, params).fetchall()
  total_filtered = len(assets)
  conn.close()

  return render_template(
      "ga_index.html",
      assets=assets,
      categories=categories,
      category_counts=category_counts,
      total=stats["total"] or 0,
      in_use=stats["in_use"] or 0,
      available=stats["available"] or 0,
      repair=stats["repair"] or 0,
      damaged=stats["damaged"] or 0,
      search=search,
      selected_category=category_filter,
      selected_status=status_filter,
      total_filtered=total_filtered,
  )

# ---------------- ROUTE VIEW ALL ASSETS (DASHBOARD GABUNGAN ALL) ----------------
@app.route("/all-assets")
@login_required
def all_assets():
  search = request.args.get("search", "").strip()
  domain_filter = request.args.get("domain", "").strip()
  category_filter = request.args.get("category", "").strip()
  status_filter = request.args.get("status", "").strip()

  per_page_raw = request.args.get("per_page", "10").strip()
  page = request.args.get("page", 1, type=int)

  conn = get_db_connection()

  union_query = """
        SELECT 
            a.id, a.asset_tag, a.name, COALESCE(a.category, 'IT') as category, 'IT' as domain,
            COALESCE(a.location, '-') as location,
            COALESCE(a.status, 'Available') as status,
            COALESCE(e.full_name, 'Stock / -') as user_name,
            COALESCE(a.serial_number, '-') as serial_number
        FROM assets a
        LEFT JOIN employees e ON a.current_user_id = e.id

        UNION ALL

        SELECT 
            g.id, g.asset_tag, g.name, COALESCE(g.category, 'GA') as category, 'GA' as domain,
            COALESCE(g.location, 'Office PT SWD') as location,
            COALESCE(g.status, 'In Use') as status,
            COALESCE(e.full_name, 'General Asset') as user_name,
            '-' as serial_number
        FROM assets_ga g
        LEFT JOIN employees e ON g.current_user_id = e.id

        UNION ALL

        SELECT 
            d.id, d.asset_tag, d.name, COALESCE(d.category, 'DMS') as category, 'DMS' as domain,
            COALESCE(d.location, 'DMS ASSY') as location,
            CASE 
                WHEN UPPER(d.status) IN ('OK', '0K', 'PAKAI') THEN 'In Use'
                WHEN UPPER(d.status) IN ('NG', 'RUSAK', 'DISPOSAL') THEN 'Damaged'
                WHEN UPPER(d.status) IN ('REPAIR', 'OFF', 'PERBAIKAN') THEN 'Repair'
                ELSE d.status 
            END as status,
            'Produksi DMS' as user_name,
            COALESCE(d.serial_number, '-') as serial_number
        FROM assets_dms d

        UNION ALL

        SELECT 
            w.id, w.asset_tag, w.name, COALESCE(w.category, 'Warehouse') as category, 'WH' as domain,
            COALESCE(w.location, 'W/H') as location,
            CASE 
                WHEN UPPER(w.status) IN ('OK', '0K', 'PAKAI') THEN 'In Use'
                WHEN UPPER(w.status) IN ('NG', 'RUSAK', 'DISPOSAL') THEN 'Damaged'
                WHEN UPPER(w.status) IN ('REPAIR', 'OFF', 'PERBAIKAN') THEN 'Repair'
                ELSE w.status 
            END as status,
            'Warehouse (W/H)' as user_name,
            COALESCE(w.serial_number, '-') as serial_number
        FROM assets_wh w

        UNION ALL

        SELECT 
            q.id, q.asset_tag, q.name, COALESCE(q.category, 'Quality Control') as category, 'QC' as domain,
            COALESCE(q.location, 'QC') as location,
            CASE 
                WHEN UPPER(q.status) IN ('OK', '0K', 'PAKAI') THEN 'In Use'
                WHEN UPPER(q.status) IN ('NG', 'RUSAK', 'DISPOSAL') THEN 'Damaged'
                WHEN UPPER(q.status) IN ('REPAIR', 'OFF', 'PERBAIKAN') THEN 'Repair'
                ELSE q.status 
            END as status,
            'Quality Control (QC)' as user_name,
            COALESCE(q.serial_number, '-') as serial_number
        FROM assets_qc q

        UNION ALL

        SELECT 
            j.id, j.asset_tag, j.name, COALESCE(j.category, 'Injection') as category, 'INJ' as domain,
            COALESCE(j.location, 'INJECTION') as location,
            CASE 
                WHEN UPPER(j.status) IN ('OK', '0K', 'PAKAI') THEN 'In Use'
                WHEN UPPER(j.status) IN ('NG', 'RUSAK', 'DISPOSAL') THEN 'Damaged'
                WHEN UPPER(j.status) IN ('REPAIR', 'OFF', 'PERBAIKAN') THEN 'Repair'
                ELSE j.status 
            END as status,
            'Injection (INJ)' as user_name,
            COALESCE(j.model_spec, '-') as serial_number
        FROM assets_injection j
    """

  query_base = f"FROM ({union_query}) tbl WHERE 1=1"
  params = []

  if search:
    query_base += """
            AND (
                LOWER(tbl.asset_tag) LIKE LOWER(?) OR
                LOWER(tbl.name) LIKE LOWER(?) OR
                LOWER(tbl.serial_number) LIKE LOWER(?) OR
                LOWER(tbl.location) LIKE LOWER(?) OR
                LOWER(tbl.user_name) LIKE LOWER(?)
            )
        """
    params.extend([f"%{search}%"] * 5)

  if domain_filter:
    query_base += " AND tbl.domain = ?"
    params.append(domain_filter)

  if category_filter:
    query_base += " AND tbl.category = ?"
    params.append(category_filter)

  if status_filter:
    if status_filter == "Damaged":
      query_base += " AND tbl.status IN ('Damaged', 'Broken', 'Rusak', 'NG')"
    else:
      query_base += " AND tbl.status = ?"
      params.append(status_filter)

  total_filtered = conn.execute(
      f"SELECT COUNT(*) {query_base}", params
  ).fetchone()[0]

  stats = conn.execute(f"""
        SELECT 
            COUNT(*) as total,
            SUM(CASE WHEN tbl.status = 'In Use' THEN 1 ELSE 0 END) as in_use,
            SUM(CASE WHEN tbl.status = 'Available' THEN 1 ELSE 0 END) as available,
            SUM(CASE WHEN tbl.status = 'Repair' THEN 1 ELSE 0 END) as repair,
            SUM(CASE WHEN tbl.status IN ('Damaged', 'Broken', 'Rusak', 'NG') THEN 1 ELSE 0 END) as damaged,
            SUM(CASE WHEN tbl.domain = 'IT' THEN 1 ELSE 0 END) as cnt_it,
            SUM(CASE WHEN tbl.domain = 'GA' THEN 1 ELSE 0 END) as cnt_ga,
            SUM(CASE WHEN tbl.domain = 'DMS' THEN 1 ELSE 0 END) as cnt_dms,
            SUM(CASE WHEN tbl.domain = 'WH' THEN 1 ELSE 0 END) as cnt_wh,
            SUM(CASE WHEN tbl.domain = 'QC' THEN 1 ELSE 0 END) as cnt_qc,
            SUM(CASE WHEN tbl.domain = 'INJ' THEN 1 ELSE 0 END) as cnt_inj
        FROM ({union_query}) tbl
    """).fetchone()

  categories = conn.execute(f"""
        SELECT DISTINCT tbl.category 
        FROM ({union_query}) tbl 
        WHERE tbl.category IS NOT NULL AND tbl.category != '' 
        ORDER BY tbl.category ASC
    """).fetchall()

  if per_page_raw == "all":
    per_page = total_filtered if total_filtered > 0 else 1
    total_pages = 1
    page = 1
    query_full = (
        f"SELECT tbl.* {query_base} ORDER BY tbl.domain ASC, tbl.asset_tag ASC"
    )
  else:
    try:
      per_page = int(per_page_raw)
    except ValueError:
      per_page = 10

    total_pages = (
        math.ceil(total_filtered / per_page) if total_filtered > 0 else 1
    )
    if page < 1:
      page = 1
    if page > total_pages:
      page = total_pages
    offset = (page - 1) * per_page

    query_full = (
        f"SELECT tbl.* {query_base} ORDER BY tbl.domain ASC, tbl.asset_tag ASC"
        " LIMIT ? OFFSET ?"
    )
    params.extend([per_page, offset])

  assets = conn.execute(query_full, params).fetchall()
  conn.close()

  return render_template(
      "all_assets.html",
      assets=assets,
      categories=categories,
      total=stats["total"] or 0,
      in_use=stats["in_use"] or 0,
      available=stats["available"] or 0,
      repair=stats["repair"] or 0,
      damaged=stats["damaged"] or 0,
      cnt_it=stats["cnt_it"] or 0,
      cnt_ga=stats["cnt_ga"] or 0,
      cnt_dms=stats["cnt_dms"] or 0,
      cnt_wh=stats["cnt_wh"] or 0,
      cnt_qc=stats["cnt_qc"] or 0,
      cnt_inj=stats["cnt_inj"] or 0,
      search=search,
      selected_domain=domain_filter,
      selected_category=category_filter,
      selected_status=status_filter,
      per_page=per_page_raw,
      page=page,
      total_pages=total_pages,
      total_filtered=total_filtered,
  )


# ---------------- ROUTE EKSPOR EXCEL GABUNGAN (ALL ASSETS) ----------------


@app.route("/export/all-assets")
@app.route("/export/all-assets/excel")
@login_required
def export_all_assets_excel():
  conn = get_db_connection()

  query_it = """
        SELECT 
            a.asset_tag AS 'Tag Aset',
            a.name AS 'Nama Perangkat',
            a.category AS 'Kategori',
            'IT' AS 'Domain',
            COALESCE(a.location, '-') AS 'Lokasi / Area',
            a.status AS 'Status',
            COALESCE(e.full_name, 'Stock / -') AS 'Pengguna',
            COALESCE(a.serial_number, '-') AS 'Serial Number',
            COALESCE(a.po_number, '-') AS 'No PO',
            COALESCE(a.purchase_date, '-') AS 'Tgl Beli'
        FROM assets a
        LEFT JOIN employees e ON a.current_user_id = e.id
        ORDER BY a.id ASC
    """
  df_it = pd.read_sql_query(query_it, conn)

  query_ga = """
        SELECT 
            g.asset_tag AS 'Tag Aset',
            g.name AS 'Nama Perangkat',
            g.category AS 'Kategori',
            'General Asset (GA)' AS 'Domain',
            COALESCE(g.location, 'Office PT SWD') AS 'Lokasi / Area',
            g.status AS 'Status',
            COALESCE(e.full_name, 'General Asset') AS 'Pengguna',
            '-' AS 'Serial Number',
            '-' AS 'No PO',
            COALESCE(g.purchase_date, '-') AS 'Tgl Beli'
        FROM assets_ga g
        LEFT JOIN employees e ON g.current_user_id = e.id
        ORDER BY g.id ASC
    """
  df_ga = pd.read_sql_query(query_ga, conn)

  query_dms = """
        SELECT 
            d.asset_tag AS 'Tag Aset',
            d.name AS 'Nama Perangkat',
            COALESCE(d.category, 'DMS') AS 'Kategori',
            'Asset DMS' AS 'Domain',
            COALESCE(d.location, 'DMS ASSY') AS 'Lokasi / Area',
            d.status AS 'Status',
            'Produksi DMS' AS 'Pengguna',
            COALESCE(d.serial_number, '-') AS 'Serial Number',
            '-' AS 'No PO',
            COALESCE(d.purchase_date, '-') AS 'Tgl Beli'
        FROM assets_dms d
        ORDER BY d.id ASC
    """
  df_dms = pd.read_sql_query(query_dms, conn)

  query_wh = """
        SELECT 
            w.asset_tag AS 'Tag Aset',
            w.name AS 'Nama Perangkat',
            COALESCE(w.category, 'Warehouse') AS 'Kategori',
            'Asset Warehouse (W/H)' AS 'Domain',
            COALESCE(w.location, 'W/H') AS 'Lokasi / Area',
            w.status AS 'Status',
            'Warehouse (W/H)' AS 'Pengguna',
            COALESCE(w.serial_number, '-') AS 'Serial Number',
            '-' AS 'No PO',
            COALESCE(w.purchase_date, '-') AS 'Tgl Beli'
        FROM assets_wh w
        ORDER BY w.id ASC
    """
  df_wh = pd.read_sql_query(query_wh, conn)

  query_qc = """
        SELECT 
            q.asset_tag AS 'Tag Aset',
            q.name AS 'Nama Perangkat',
            COALESCE(q.category, 'Quality Control') AS 'Kategori',
            'Asset QC' AS 'Domain',
            COALESCE(q.location, 'QC') AS 'Lokasi / Area',
            q.status AS 'Status',
            'Quality Control (QC)' AS 'Pengguna',
            COALESCE(q.serial_number, '-') AS 'Serial Number',
            '-' AS 'No PO',
            COALESCE(q.purchase_date, '-') AS 'Tgl Beli'
        FROM assets_qc q
        ORDER BY q.id ASC
    """
  df_qc = pd.read_sql_query(query_qc, conn)

  query_inj = """
        SELECT 
            j.asset_tag AS 'Tag Aset',
            j.name AS 'Nama Perangkat',
            COALESCE(j.category, 'MAINTENANCE') AS 'Kategori',
            'Asset Injection' AS 'Domain',
            COALESCE(j.location, 'INJECTION') AS 'Lokasi / Area',
            j.status AS 'Status',
            COALESCE(j.notes, 'SWD') AS 'Pengguna',
            COALESCE(j.model_spec, '-') AS 'Serial Number',
            COALESCE(j.maker, '-') AS 'Maker',
            COALESCE(j.unit_qty, 1) AS 'Qty',
            COALESCE(j.purchase_date, '-') AS 'Tgl Beli'
        FROM assets_injection j
        ORDER BY j.id ASC
    """
  df_inj = pd.read_sql_query(query_inj, conn)
  conn.close()

  df_combined = pd.concat(
      [df_it, df_ga, df_dms, df_wh, df_qc, df_inj], ignore_index=True
  )

  output = io.BytesIO()

  with pd.ExcelWriter(output, engine="openpyxl") as writer:
    df_combined.to_excel(
        writer, sheet_name="Semua Aset (Gabungan)", index=False
    )
    df_it.to_excel(writer, sheet_name="Aset IT", index=False)
    df_ga.to_excel(writer, sheet_name="General Assets (GA)", index=False)
    df_dms.to_excel(writer, sheet_name="Asset DMS", index=False)
    df_wh.to_excel(writer, sheet_name="Asset Warehouse", index=False)
    df_qc.to_excel(writer, sheet_name="Asset QC", index=False)
    df_inj.to_excel(writer, sheet_name="Asset Injection", index=False)

    header_fill = PatternFill(
        start_color="1E3C72", end_color="1E3C72", fill_type="solid"
    )
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    border_thin = Side(border_style="thin", color="D3D3D3")
    cell_border = Border(
        left=border_thin, right=border_thin, top=border_thin, bottom=border_thin
    )

    for sheetname in writer.sheets:
      ws = writer.sheets[sheetname]
      ws.auto_filter.ref = ws.dimensions
      ws.freeze_panes = "A2"

      for col_num in range(1, ws.max_column + 1):
        cell = ws.cell(row=1, column=col_num)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

      for col in ws.columns:
        max_len = 0
        col_letter = get_column_letter(col[0].column)
        for cell in col:
          cell.border = cell_border
          val_str = str(cell.value or "")
          if len(val_str) > max_len:
            max_len = len(val_str)
        ws.column_dimensions[col_letter].width = max(max_len + 4, 12)

  output.seek(0)

  return send_file(
      output,
      mimetype=(
          "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
      ),
      as_attachment=True,
      download_name="Master_Inventaris_Seluruh_Aset_PT_SWD.xlsx",
  )

# --- ROUTE GA LAINNYA ---


@app.route("/ga/export/excel")
@login_required
@role_required("GA", "Admin", "User")
def export_ga_excel():
  conn = get_db_connection()

  query = """
        SELECT 
            g.asset_tag AS 'Tag Aset GA',
            g.name AS 'Nama Barang',
            g.category AS 'Kategori',
            COALESCE(g.location, 'Office PT SWD') AS 'Lokasi / Area',
            g.status AS 'Status',
            COALESCE(e.full_name, '-') AS 'Pengguna',
            COALESCE(g.purchase_date, '-') AS 'Tanggal Pembelian',
            COALESCE(g.notes, '-') AS 'Catatan'
        FROM assets_ga g
        LEFT JOIN employees e ON g.current_user_id = e.id
        ORDER BY g.id ASC
    """
  df = pd.read_sql_query(query, conn)
  conn.close()

  output = io.BytesIO()

  with pd.ExcelWriter(output, engine="openpyxl") as writer:
    df.to_excel(writer, sheet_name="Data Aset GA", index=False)
    ws = writer.sheets["Data Aset GA"]

    ws.auto_filter.ref = ws.dimensions
    ws.freeze_panes = "A2"

    header_fill = PatternFill(
        start_color="1E3C72", end_color="1E3C72", fill_type="solid"
    )
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    border_thin = Side(border_style="thin", color="D3D3D3")
    cell_border = Border(
        left=border_thin, right=border_thin, top=border_thin, bottom=border_thin
    )

    for col_num in range(1, ws.max_column + 1):
      cell = ws.cell(row=1, column=col_num)
      cell.fill = header_fill
      cell.font = header_font
      cell.alignment = Alignment(horizontal="center", vertical="center")

    for col in ws.columns:
      max_len = 0
      col_letter = get_column_letter(col[0].column)
      for cell in col:
        cell.border = cell_border
        val_str = str(cell.value or "")
        if len(val_str) > max_len:
          max_len = len(val_str)
      ws.column_dimensions[col_letter].width = max(max_len + 4, 12)

  output.seek(0)

  return send_file(
      output,
      mimetype=(
          "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
      ),
      as_attachment=True,
      download_name="Data_General_Assets_PT_SWD.xlsx",
  )


@app.route("/ga/edit/<int:id>", methods=["GET", "POST"])
@login_required
@role_required("GA", "Admin")
def edit_asset_ga(id):
  conn = get_db_connection()
  asset = conn.execute("SELECT * FROM assets_ga WHERE id = ?", (id,)).fetchone()

  if not asset:
    conn.close()
    flash("Aset GA tidak ditemukan!", "danger")
    return redirect(url_for("index_ga"))

  if request.method == "POST":
    asset_tag = request.form["asset_tag"].strip()
    name = request.form["name"].strip()
    category = (
        request.form.get("custom_category", "").strip().upper()
        or request.form["category"].strip()
    )
    brand = request.form.get("brand", "").strip()
    serial_number = request.form.get("serial_number", "").strip()
    condition = request.form.get("condition", "Baik").strip()
    location = request.form.get("location", "").strip()
    status = request.form["status"]
    purchase_date = request.form.get("purchase_date") or asset["purchase_date"]
    user_id = request.form.get("user_id") or None
    notes = request.form.get("notes", "").strip()

    try:
      conn.execute(
          """
                UPDATE assets_ga 
                SET asset_tag = ?, name = ?, category = ?, brand = ?, serial_number = ?, 
                    condition = ?, location = ?, status = ?, purchase_date = ?, 
                    current_user_id = ?, notes = ?
                WHERE id = ?
            """,
          (
              asset_tag,
              name,
              category,
              brand,
              serial_number,
              condition,
              location,
              status,
              purchase_date,
              user_id,
              notes,
              id,
          ),
      )

      conn.execute(
          """
                INSERT INTO asset_logs_ga (asset_ga_id, employee_id, action, notes)
                VALUES (?, ?, ?, ?)
            """,
          (id, user_id, "Updated", "Data General Asset diperbarui"),
      )

      conn.commit()
      flash("✏️ Data General Asset (GA) berhasil diperbarui!", "info")
      return redirect(url_for("asset_detail_ga", id=id))
    except sqlite3.IntegrityError:
      flash("⚠️ Tag Aset GA sudah digunakan oleh barang lain!", "danger")
      return redirect(request.url)
    finally:
      conn.close()

  employees = conn.execute(
      "SELECT * FROM employees ORDER BY full_name ASC"
  ).fetchall()
  categories = conn.execute(
      "SELECT DISTINCT category FROM assets_ga WHERE category IS NOT NULL AND"
      " category != '' ORDER BY category ASC"
  ).fetchall()
  conn.close()
  return render_template(
      "ga_edit.html", asset=asset, employees=employees, categories=categories
  )

@app.route("/ga/delete/<int:id>")
@login_required
@role_required("GA", "Admin")
def delete_asset_ga(id):
  conn = get_db_connection()
  try:
    conn.execute("DELETE FROM asset_logs_ga WHERE asset_ga_id = ?", (id,))
    conn.execute("DELETE FROM assets_ga WHERE id = ?", (id,))
    conn.commit()
    flash("🗑️ General Asset (GA) berhasil dihapus!", "danger")
  except Exception as e:
    conn.rollback()
    flash(f"⚠️ Gagal menghapus aset GA: {str(e)}", "danger")
  finally:
    conn.close()

  return redirect(url_for("index_ga"))


@app.route("/ga/labels/batch")
@login_required
@role_required("GA", "Admin")
def ga_labels_batch():
  category = request.args.get("category", "").strip()
  search = request.args.get("search", "").strip()

  conn = get_db_connection()

  categories = conn.execute("""
        SELECT DISTINCT TRIM(category) as category 
        FROM assets_ga 
        WHERE category IS NOT NULL AND TRIM(category) != '' 
        ORDER BY TRIM(category) ASC
    """).fetchall()

  query = "SELECT * FROM assets_ga WHERE 1=1"
  params = []

  if category:
    query += " AND LOWER(TRIM(category)) = LOWER(TRIM(?))"
    params.append(category)

  if search:
    query += (
        " AND (LOWER(name) LIKE LOWER(?) OR LOWER(asset_tag) LIKE LOWER(?))"
    )
    params.extend([f"%{search}%", f"%{search}%"])

  query += " ORDER BY id ASC"

  raw_assets = conn.execute(query, params).fetchall()
  conn.close()

  assets = []
  for row in raw_assets:
    item = dict(row)
    qr_data = f"{get_base_url()}/ga/asset/{item['id']}"
    img = qrcode.make(qr_data)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    item["qr_code"] = base64.b64encode(buf.getvalue()).decode("utf-8")
    assets.append(item)

  current_update_date = get_audit_update_date()

  return render_template(
      "ga_label_batch.html",
      assets=assets,
      categories=categories,
      selected_category=category,
      search_query=search,
      current_update_date=current_update_date,
  )


@app.route("/ga/add", methods=["GET", "POST"])
@login_required
@role_required("GA", "Admin")
def add_asset_ga():
  conn = get_db_connection()
  if request.method == "POST":
    asset_tag = request.form["asset_tag"].strip()
    name = request.form["name"].strip()
    category = (
        request.form.get("custom_category", "").strip().upper()
        or request.form["category"].strip()
    )
    brand = request.form.get("brand", "").strip()
    serial_number = request.form.get("serial_number", "").strip()
    condition = request.form.get("condition", "Baik").strip()
    location = request.form.get("location", "").strip()
    status = request.form["status"]
    purchase_date = request.form.get("purchase_date")
    purchase_cost = request.form.get("purchase_cost") or 0
    user_id = request.form.get("user_id") or None
    notes = request.form.get("notes", "").strip()

    try:
      cursor = conn.cursor()
      cursor.execute(
          """
                INSERT INTO assets_ga (
                    asset_tag, name, category, brand, serial_number, condition,
                    location, status, purchase_date, purchase_cost, current_user_id, notes
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
          (
              asset_tag,
              name,
              category,
              brand,
              serial_number,
              condition,
              location,
              status,
              purchase_date,
              purchase_cost,
              user_id,
              notes,
          ),
      )

      new_asset_id = cursor.lastrowid
      cursor.execute(
          """
                INSERT INTO asset_logs_ga (asset_ga_id, employee_id, action, notes)
                VALUES (?, ?, ?, ?)
            """,
          (
              new_asset_id,
              user_id,
              "Registered",
              "Aset GA baru didaftarkan ke sistem",
          ),
      )

      conn.commit()
      flash("✨ General Asset (GA) baru berhasil ditambahkan!", "success")
      return redirect(url_for("index_ga"))
    except sqlite3.IntegrityError:
      flash("⚠ Tag Aset GA sudah terdaftar!", "danger")
      return redirect(url_for("add_asset_ga"))
    finally:
      conn.close()

  employees = conn.execute(
      "SELECT * FROM employees ORDER BY full_name ASC"
  ).fetchall()
  categories = conn.execute(
      "SELECT DISTINCT category FROM assets_ga WHERE category IS NOT NULL AND"
      " category != '' ORDER BY category ASC"
  ).fetchall()
  conn.close()
  return render_template(
      "ga_add.html", employees=employees, categories=categories
  )

@app.route("/ga/import", methods=["GET", "POST"])
@login_required
@role_required("GA", "Admin")
def ga_import():
  if request.method == "POST":
    file = request.files.get("file")
    if not file or file.filename == "":
      flash("Silakan pilih file Excel terlebih dahulu!", "danger")
      return redirect(request.url)

    try:
      df_raw = pd.read_excel(file, sheet_name="ASSET 2026")

      keywords_it = [
          "LAPTOP",
          "PC",
          "COMPUTER",
          "KOMPUTER",
          "MONITOR",
          "PRINTER",
          "SCANNER",
          "SERVER",
          "SWITCH",
          "ROUTER",
          "UPS",
          "HARDDISK",
          "HDD",
          "SSD",
          "AKSESORIS IT",
          "HARDWARE",
          "KAMERA",
          "CAMERA",
          "XIOMI",
          "XIAOMI",
          "PAD",
          "REDMI",
          "TABLET",
      ]

      conn = get_db_connection()
      cursor = conn.cursor()

      cursor.execute("DELETE FROM assets_ga")
      cursor.execute("DELETE FROM sqlite_sequence WHERE name='assets_ga'")

      current_category = "GENERAL"
      imported_count = 0

      for idx, row in df_raw.iterrows():
        val4 = str(row.iloc[4]).strip() if pd.notna(row.iloc[4]) else ""
        val5 = str(row.iloc[5]).strip() if pd.notna(row.iloc[5]) else ""
        val7 = str(row.iloc[7]).strip() if pd.notna(row.iloc[7]) else ""

        if val4 and not val5 and val4 != "NAME OF ASSET":
          current_category = val4
          continue

        if val4 and val5 and val5 != "NO ASSET":
          name = val4
          asset_tag = val5

          purchase_date = ""
          if val7 and val7.lower() != "nan":
            purchase_date = str(val7).split()[0]

          text_check = (current_category + " " + name).upper()
          if any(k in text_check for k in keywords_it):
            continue

          status = "In Use"
          location = "Office PT SWD"

          for c_idx in range(9, len(row)):
            val_c = str(row.iloc[c_idx]).strip()
            if val_c.upper() in ["RUSAK", "BROKEN", "DAMAGED", "DAMAGE"]:
              status = "Damaged"
            elif val_c.upper() in ["REPAIR", "PERBAIKAN", "SERVIS"]:
              status = "Repair"

            if val_c and val_c.upper() not in [
                "V",
                "ADA",
                "TIDAK ADA",
                "BAIK",
                "RUSAK",
                "REPAIR",
                "NAN",
            ]:
              if len(val_c) > 2 and not val_c.startswith("202"):
                location = val_c

          try:
            cursor.execute(
                """
                                INSERT INTO assets_ga (asset_tag, name, category, location, status, purchase_date, notes)
                                VALUES (?, ?, ?, ?, ?, ?, ?)
                            """,
                (
                    asset_tag,
                    name,
                    current_category,
                    location,
                    status,
                    purchase_date,
                    "Import Web Master 2026",
                ),
            )
            imported_count += 1
          except Exception:
            pass

      mapping_ga = [
          ("%TV%", "TV / SMART TV"),
          ("%LEMARI ES%", "LEMARI ES / KULKAS"),
          ("%KULKAS%", "LEMARI ES / KULKAS"),
          ("%DISPENSER%", "DISPENSER"),
          ("%KIPAS%", "KIPAS ANGIN"),
      ]

      for keyword, target_category in mapping_ga:
        cursor.execute(
            """
                UPDATE assets_ga 
                SET category = ? 
                WHERE (category IS NULL OR LOWER(category) LIKE '%lain%' OR category = '') 
                  AND UPPER(name) LIKE ?
            """,
            (target_category, keyword),
        )

      conn.commit()
      conn.close()

      flash(
          f"🎉 Berhasil meng-import {imported_count} data Aset GA dari Master"
          " Excel & dikategorikan otomatis!",
          "success",
      )
      return redirect(url_for("index_ga"))

    except Exception as e:
      flash(f"❌ Terjadi kesalahan saat membaca file: {e}", "danger")
      return redirect(request.url)

  return render_template("ga_import.html")


@app.route("/ga/import/template")
@login_required
@role_required("GA", "Admin")
def download_template_ga():
  sample_data = {
      "asset_tag": ["GA-FUR-001", "GA-AC-001", "GA-KND-001"],
      "name": [
          "Meja Kerja Manager",
          "AC Split 1.5 PK",
          "Toyota Avanza Operasional",
      ],
      "category": [
          "Furniture",
          "Elektronik Kantor",
          "Kendaraan Operasional",
      ],
      "location": ["Ruang HRD Lt. 2", "Ruang Server Lt. 1", "Parkiran GA"],
      "status": ["Available", "In Use", "In Use"],
      "purchase_date": ["2026-02-10", "2026-02-10", "2026-01-20"],
      "purchase_cost": [2500000, 4500000, 220000000],
      "notes": [
          "Kondisi kayu bagus",
          "Servis teratur",
          "Plat Nomor B 1234 ABC",
      ],
  }
  df = pd.DataFrame(sample_data)

  output = io.BytesIO()
  with pd.ExcelWriter(output, engine="openpyxl") as writer:
    df.to_excel(writer, index=False, sheet_name="Template_Aset_GA")
    worksheet = writer.sheets["Template_Aset_GA"]

    header_font = Font(name="Segoe UI", size=11, bold=True, color="FFFFFF")
    header_fill = PatternFill(
        start_color="2E7D32", end_color="2E7D32", fill_type="solid"
    )
    body_font = Font(name="Segoe UI", size=10)

    align_center = Alignment(horizontal="center", vertical="center")
    align_left = Alignment(horizontal="left", vertical="center")

    thin_border = Border(
        left=Side(style="thin", color="D9D9D9"),
        right=Side(style="thin", color="D9D9D9"),
        top=Side(style="thin", color="D9D9D9"),
        bottom=Side(style="thin", color="D9D9D9"),
    )

    worksheet.row_dimensions[1].height = 25
    for col_num in range(1, len(df.columns) + 1):
      cell = worksheet.cell(row=1, column=col_num)
      cell.font = header_font
      cell.fill = header_fill
      cell.alignment = align_center
      cell.border = thin_border

    for row_num in range(2, len(df) + 2):
      worksheet.row_dimensions[row_num].height = 20
      for col_num in range(1, len(df.columns) + 1):
        cell = worksheet.cell(row=row_num, column=col_num)
        cell.font = body_font
        cell.border = thin_border

        col_name = df.columns[col_num - 1]
        if col_name in [
            "asset_tag",
            "status",
            "purchase_date",
            "purchase_cost",
        ]:
          cell.alignment = align_center
        else:
          cell.alignment = align_left

    for col in worksheet.columns:
      max_len = 0
      col_letter = get_column_letter(col[0].column)
      for cell in col:
        val = str(cell.value or "")
        if len(val) > max_len:
          max_len = len(val)
      worksheet.column_dimensions[col_letter].width = max(max_len + 4, 14)

  output.seek(0)
  return send_file(
      output,
      download_name="Template_Import_Aset_GA.xlsx",
      as_attachment=True,
  )


# ------------------------------------------------------------------
# ROUTE DETAIL SINGLE LABEL GA (PUBLIK TANPA LOGIN UNTUK SCAN QR)
# ------------------------------------------------------------------
@app.route("/ga/asset/<int:id>")
def asset_detail_ga(id):
  conn = get_db_connection()
  asset = conn.execute(
      """
        SELECT g.*, e.full_name as assigned_to 
        FROM assets_ga g 
        LEFT JOIN employees e ON g.current_user_id = e.id 
        WHERE g.id = ?
    """,
      (id,),
  ).fetchone()
  conn.close()

  if not asset:
    flash("Aset GA tidak ditemukan!", "danger")
    return redirect(url_for("index_ga"))

  qr_data = f"{get_base_url()}/ga/asset/{asset['id']}"

  img = qrcode.make(qr_data)
  buf = io.BytesIO()
  img.save(buf, format="PNG")
  qr_code_base64 = base64.b64encode(buf.getvalue()).decode("utf-8")

  current_update_date = get_audit_update_date()

  return render_template(
      "ga_asset_detail.html",
      asset=asset,
      qr_code=qr_code_base64,
      current_update_date=current_update_date,
  )
  
@app.route("/ga/asset/<int:id>/upload-photo", methods=["POST"])
@login_required
@role_required("GA", "IT", "Admin")
def upload_ga_photo(id):
  file = request.files.get("asset_photo")
  if not file or file.filename == "":
    flash("Pilih file foto terlebih dahulu!", "warning")
    return redirect(url_for("asset_detail_ga", id=id))

  if not allowed_file(file.filename):
    flash("Format foto harus JPG, PNG, atau WEBP!", "danger")
    return redirect(url_for("asset_detail_ga", id=id))

  conn = get_db_connection()
  asset = conn.execute(
      "SELECT asset_tag, photo FROM assets_ga WHERE id = ?", (id,)
  ).fetchone()
  if not asset:
    conn.close()
    flash("Aset GA tidak ditemukan!", "danger")
    return redirect(url_for("index_ga"))

  if asset["photo"]:
    old_path = os.path.join(UPLOAD_FOLDER, asset["photo"])
    if os.path.exists(old_path):
      os.remove(old_path)

  ext = file.filename.rsplit(".", 1)[1].lower()
  safe_tag = secure_filename(asset["asset_tag"])
  filename = f"GA_{safe_tag}_{int(datetime.now().timestamp())}.{ext}"
  file.save(os.path.join(UPLOAD_FOLDER, filename))

  conn.execute("UPDATE assets_ga SET photo = ? WHERE id = ?", (filename, id))
  conn.execute(
      """
        INSERT INTO asset_logs_ga (asset_ga_id, action, notes)
        VALUES (?, ?, ?)
    """,
      (id, "Updated", "Foto fisik aset GA diperbarui"),
  )
  conn.commit()
  conn.close()

  flash("📸 Foto fisik aset GA berhasil diunggah!", "success")
  return redirect(url_for("asset_detail_ga", id=id))


@app.route("/ga/asset/<int:id>/delete-photo", methods=["POST"])
@login_required
@role_required("GA", "IT", "Admin")
def delete_ga_photo(id):
  conn = get_db_connection()
  asset = conn.execute(
      "SELECT photo FROM assets_ga WHERE id = ?", (id,)
  ).fetchone()
  if asset and asset["photo"]:
    old_path = os.path.join(UPLOAD_FOLDER, asset["photo"])
    if os.path.exists(old_path):
      os.remove(old_path)
    conn.execute("UPDATE assets_ga SET photo = NULL WHERE id = ?", (id,))
    conn.execute(
        """
            INSERT INTO asset_logs_ga (asset_ga_id, action, notes)
            VALUES (?, ?, ?)
        """,
        (id, "Updated", "Foto fisik aset GA dihapus"),
    )
    conn.commit()
    flash("🗑️ Foto fisik aset GA berhasil dihapus.", "info")
  conn.close()
  return redirect(url_for("asset_detail_ga", id=id))




# ---------------- ROUTE AUTENTIKASI ----------------


@app.route("/login", methods=["GET", "POST"])
def login():
  if current_user.is_authenticated:
    return redirect(get_dashboard_url_by_role(current_user.role))

  if request.method == "POST":
    username = request.form["username"]
    password = request.form["password"]

    conn = get_db_connection()
    user_data = conn.execute(
        "SELECT * FROM users WHERE username = ?", (username,)
    ).fetchone()
    conn.close()

    if user_data and check_password_hash(user_data["password"], password):
      keys = user_data.keys()
      role = user_data["role"] if "role" in keys else "IT"
      user = User(
          user_data["id"], user_data["username"], user_data["password"], role
      )
      login_user(user)
      return redirect(get_dashboard_url_by_role(role))
    else:
      flash("Username atau Password salah!", "danger")

  return render_template("login.html")


@app.route("/logout")
@login_required
def logout():
  session.clear()
  logout_user()
  return redirect(url_for("login"))


# ---------------- ROUTE MANAJEMEN USER (ADMIN ONLY) ----------------

VALID_ROLES = ["IT", "GA", "DMS", "WH", "QC", "INJ", "Auditor", "Admin", "User"]


@app.route("/users/add", methods=["POST"])
@login_required
@role_required("Admin")
def add_user_account():
  username = request.form.get("username", "").strip()
  password = request.form.get("password", "").strip()
  role = request.form.get("role", "").strip()

  if not username or not password or not role:
    flash("Semua kolom wajib diisi!", "danger")
    return redirect(url_for("manage_users"))

  if role not in VALID_ROLES:
    flash("Role tidak valid!", "danger")
    return redirect(url_for("manage_users"))

  hashed_password = generate_password_hash(password)
  conn = get_db_connection()
  cursor = conn.cursor()

  try:
    cursor.execute(
        "INSERT INTO users (username, password, role) VALUES (?, ?, ?)",
        (username, hashed_password, role),
    )
    conn.commit()
    flash(
        f"User {username} dengan role {role} berhasil ditambahkan!", "success"
    )
  except Exception as e:
    conn.rollback()
    flash(
        f"Gagal menambahkan user (mungkin username sudah ada): {str(e)}",
        "danger",
    )
  finally:
    conn.close()

  return redirect(url_for("manage_users"))


@app.route("/users/edit/<int:user_id>", methods=["POST"])
@login_required
@role_required("Admin")
def edit_user(user_id):
  conn = get_db_connection()
  user = conn.execute(
      "SELECT * FROM users WHERE id = ?", (user_id,)
  ).fetchone()

  if not user:
    conn.close()
    flash("User tidak ditemukan!", "danger")
    return redirect(url_for("manage_users"))

  if user["username"].lower() == "admin" or user["id"] == 1:
    conn.close()
    flash("Role akun Utama Admin tidak dapat diubah!", "warning")
    return redirect(url_for("manage_users"))

  new_role = request.form.get("role", "").strip()
  new_password = request.form.get("password", "")

  if new_role not in VALID_ROLES:
    conn.close()
    flash("Role tidak valid!", "danger")
    return redirect(url_for("manage_users"))

  if new_password and new_password.strip():
    hashed_pw = generate_password_hash(new_password)
    conn.execute(
        "UPDATE users SET role = ?, password = ? WHERE id = ?",
        (new_role, hashed_pw, user_id),
    )
  else:
    conn.execute(
        "UPDATE users SET role = ? WHERE id = ?", (new_role, user_id)
    )

  conn.commit()
  conn.close()

  flash(f"✏️ Data user '{user['username']}' berhasil diperbarui!", "success")
  return redirect(url_for("manage_users"))


@app.route("/users", methods=["GET", "POST"])
@login_required
@role_required("Admin")
def manage_users():
  conn = get_db_connection()
  if request.method == "POST":
    username = request.form["username"].strip()
    password = request.form["password"].strip()
    role = request.form["role"].strip()

    if role not in VALID_ROLES:
      flash("Role tidak valid!", "danger")
      conn.close()
      return redirect(url_for("manage_users"))

    hashed_password = generate_password_hash(password)
    try:
      conn.execute(
          "INSERT INTO users (username, password, role) VALUES (?, ?, ?)",
          (username, hashed_password, role),
      )
      conn.commit()
      flash(f"User {username} ({role}) berhasil ditambahkan!", "success")
    except sqlite3.IntegrityError:
      flash("Username sudah digunakan!", "danger")

  users_list = conn.execute(
      "SELECT id, username, role FROM users ORDER BY id ASC"
  ).fetchall()
  conn.close()
  return render_template("users.html", users=users_list)


@app.route("/users/delete/<int:user_id>")
@login_required
@role_required("Admin")
def delete_user(user_id):
  if user_id == current_user.id:
    flash(
        "Anda tidak dapat menghapus akun sendiri yang sedang digunakan!",
        "danger",
    )
    return redirect(url_for("manage_users"))

  conn = get_db_connection()
  conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
  conn.commit()
  conn.close()
  flash("Akun pengguna berhasil dihapus!", "success")
  return redirect(url_for("manage_users"))


# ---------------- ROUTE VISUALISASI ANALYTICS ----------------


@app.route("/analytics")
@login_required
@role_required("IT", "Admin")
def analytics():
  conn = get_db_connection()

  stats_it = conn.execute("""
        SELECT 
            COUNT(*) as total,
            SUM(CASE WHEN status = 'In Use' THEN 1 ELSE 0 END) as in_use,
            SUM(CASE WHEN status = 'Available' THEN 1 ELSE 0 END) as available,
            SUM(CASE WHEN status = 'Repair' THEN 1 ELSE 0 END) as repair,
            SUM(CASE WHEN status IN ('Damaged', 'Broken', 'Rusak') THEN 1 ELSE 0 END) as damaged
        FROM assets
    """).fetchone()

  stats_ga = conn.execute("""
        SELECT 
            COUNT(*) as total,
            SUM(CASE WHEN status = 'In Use' THEN 1 ELSE 0 END) as in_use,
            SUM(CASE WHEN status = 'Available' THEN 1 ELSE 0 END) as available,
            SUM(CASE WHEN status = 'Repair' THEN 1 ELSE 0 END) as repair,
            SUM(CASE WHEN status IN ('Damaged', 'Broken', 'Rusak') THEN 1 ELSE 0 END) as damaged
        FROM assets_ga
    """).fetchone()

  stats_dms = conn.execute("""
        SELECT 
            COUNT(*) as total,
            SUM(CASE WHEN UPPER(status) IN ('OK', '0K', 'PAKAI', 'IN USE') THEN 1 ELSE 0 END) as ok_count,
            SUM(CASE WHEN UPPER(status) IN ('OFF', 'AVAILABLE') THEN 1 ELSE 0 END) as off_count,
            SUM(CASE WHEN UPPER(status) IN ('REPAIR', 'PERBAIKAN') THEN 1 ELSE 0 END) as repair,
            SUM(CASE WHEN UPPER(status) IN ('NG', 'RUSAK', 'DAMAGED', 'DISPOSAL') THEN 1 ELSE 0 END) as ng_count
        FROM assets_dms
    """).fetchone()

  stats_wh = conn.execute("""
        SELECT 
            COUNT(*) as total,
            SUM(CASE WHEN UPPER(status) IN ('OK', '0K', 'PAKAI', 'IN USE') THEN 1 ELSE 0 END) as ok_count,
            SUM(CASE WHEN UPPER(status) IN ('OFF', 'AVAILABLE') THEN 1 ELSE 0 END) as off_count,
            SUM(CASE WHEN UPPER(status) IN ('REPAIR', 'PERBAIKAN') THEN 1 ELSE 0 END) as repair,
            SUM(CASE WHEN UPPER(status) IN ('NG', 'RUSAK', 'DAMAGED', 'DISPOSAL') THEN 1 ELSE 0 END) as ng_count
        FROM assets_wh
    """).fetchone()

  stats_qc = conn.execute("""
        SELECT 
            COUNT(*) as total,
            SUM(CASE WHEN UPPER(status) IN ('OK', '0K', 'PAKAI', 'IN USE') THEN 1 ELSE 0 END) as ok_count,
            SUM(CASE WHEN UPPER(status) IN ('OFF', 'AVAILABLE') THEN 1 ELSE 0 END) as off_count,
            SUM(CASE WHEN UPPER(status) IN ('REPAIR', 'PERBAIKAN') THEN 1 ELSE 0 END) as repair,
            SUM(CASE WHEN UPPER(status) IN ('NG', 'RUSAK', 'DAMAGED', 'DISPOSAL') THEN 1 ELSE 0 END) as ng_count
        FROM assets_qc
    """).fetchone()

  stats_inj = conn.execute("""
        SELECT 
            COUNT(*) as total,
            SUM(CASE WHEN UPPER(status) IN ('OK', '0K', 'PAKAI', 'IN USE') THEN 1 ELSE 0 END) as ok_count,
            SUM(CASE WHEN UPPER(status) IN ('OFF', 'AVAILABLE') THEN 1 ELSE 0 END) as off_count,
            SUM(CASE WHEN UPPER(status) IN ('REPAIR', 'PERBAIKAN') THEN 1 ELSE 0 END) as repair,
            SUM(CASE WHEN UPPER(status) IN ('NG', 'RUSAK', 'DAMAGED', 'DISPOSAL') THEN 1 ELSE 0 END) as ng_count
        FROM assets_injection
    """).fetchone()

  it_categories = conn.execute("""
        SELECT COALESCE(category, 'Lainnya') as category, COUNT(*) as count 
        FROM assets 
        GROUP BY category 
        ORDER BY count DESC
    """).fetchall()

  dept_dist = conn.execute("""
        SELECT e.department, COUNT(a.id) as count 
        FROM assets a 
        JOIN employees e ON a.current_user_id = e.id 
        WHERE a.status IN ('In Use', 'Assigned') AND e.department IS NOT NULL AND e.department != '' 
        GROUP BY e.department 
        ORDER BY count DESC
    """).fetchall()

  ga_locations = conn.execute("""
        SELECT COALESCE(location, 'Kantor Utama') as location, COUNT(*) as count 
        FROM assets_ga 
        GROUP BY location 
        ORDER BY count DESC 
        LIMIT 7
    """).fetchall()

  dms_categories = conn.execute("""
        SELECT COALESCE(category, 'DMS') as category, COUNT(*) as count 
        FROM assets_dms 
        GROUP BY category 
        ORDER BY count DESC
    """).fetchall()

  wh_categories = conn.execute("""
        SELECT COALESCE(category, 'Warehouse') as category, COUNT(*) as count 
        FROM assets_wh 
        GROUP BY category 
        ORDER BY count DESC
    """).fetchall()

  qc_categories = conn.execute("""
        SELECT COALESCE(category, 'Quality Control') as category, COUNT(*) as count 
        FROM assets_qc 
        GROUP BY category 
        ORDER BY count DESC
    """).fetchall()

  inj_categories = conn.execute("""
        SELECT COALESCE(category, 'Injection') as category, COUNT(*) as count 
        FROM assets_injection 
        GROUP BY category 
        ORDER BY count DESC
    """).fetchall()

  conn.close()

  return render_template(
      "analytics.html",
      stats_it=stats_it,
      stats_ga=stats_ga,
      stats_dms=stats_dms,
      stats_wh=stats_wh,
      stats_qc=stats_qc,
      stats_inj=stats_inj,
      it_cat_labels=json.dumps([r["category"] for r in it_categories]),
      it_cat_data=json.dumps([r["count"] for r in it_categories]),
      dept_labels=json.dumps([r["department"] for r in dept_dist]),
      dept_data=json.dumps([r["count"] for r in dept_dist]),
      ga_loc_labels=json.dumps([r["location"] for r in ga_locations]),
      ga_loc_data=json.dumps([r["count"] for r in ga_locations]),
      dms_cat_labels=json.dumps([r["category"] for r in dms_categories]),
      dms_cat_data=json.dumps([r["count"] for r in dms_categories]),
      wh_cat_labels=json.dumps([r["category"] for r in wh_categories]),
      wh_cat_data=json.dumps([r["count"] for r in wh_categories]),
      qc_cat_labels=json.dumps([r["category"] for r in qc_categories]),
      qc_cat_data=json.dumps([r["count"] for r in qc_categories]),
      inj_cat_labels=json.dumps([r["category"] for r in inj_categories]),
      inj_cat_data=json.dumps([r["count"] for r in inj_categories]),
  )

# ---------------- ROUTE UTAMA & ASET IT ----------------


@app.route("/")
@login_required
@role_required("IT", "Admin", "User")
def index():
  selected_status = request.args.get("status", "").strip()
  selected_category = request.args.get("category", "").strip()
  search_query = request.args.get("search", "").strip()

  conn = get_db_connection()

  query_stats = """
        SELECT a.*, e.full_name as user_name, e.department as user_dept 
        FROM assets a 
        LEFT JOIN employees e ON a.current_user_id = e.id
    """
  all_assets = conn.execute(query_stats).fetchall()

  total = len(all_assets)
  in_use = len([a for a in all_assets if a["status"] == "In Use"])
  available = len([a for a in all_assets if a["status"] == "Available"])
  repair = len([a for a in all_assets if a["status"] == "Repair"])
  damaged = len(
      [a for a in all_assets if a["status"] in ["Damaged", "Broken", "Rusak"]]
  )

  category_counts = {}
  dept_counts = {}

  for asset in all_assets:
    cat = asset["category"] or "Lainnya"
    category_counts[cat] = category_counts.get(cat, 0) + 1

    if asset["status"] in ["In Use", "Assigned"] and asset["user_dept"]:
      dept = asset["user_dept"]
      dept_counts[dept] = dept_counts.get(dept, 0) + 1

  where_clauses = []
  params = []

  if selected_status:
    where_clauses.append("LOWER(a.status) = LOWER(?)")
    params.append(selected_status)

  if selected_category:
    where_clauses.append("LOWER(a.category) = LOWER(?)")
    params.append(selected_category)

  if search_query:
    where_clauses.append(
        "(LOWER(a.asset_tag) LIKE LOWER(?) OR LOWER(a.name) LIKE LOWER(?)"
        " OR LOWER(e.full_name) LIKE LOWER(?) OR LOWER(a.serial_number) LIKE"
        " LOWER(?))"
    )
    search_term = f"%{search_query}%"
    params.extend([search_term, search_term, search_term, search_term])

  base_query = """
        SELECT a.*, e.full_name as user_name, e.department as user_dept 
        FROM assets a 
        LEFT JOIN employees e ON a.current_user_id = e.id
    """

  if where_clauses:
    base_query += " WHERE " + " AND ".join(where_clauses)

  base_query += " ORDER BY a.id DESC"

  assets = conn.execute(base_query, params).fetchall()
  conn.close()

  return render_template(
      "index.html",
      assets=assets,
      total=total,
      in_use=in_use,
      available=available,
      repair=repair,
      damaged=damaged,
      category_counts=category_counts,
      dept_counts=dept_counts,
      selected_status=selected_status,
      selected_category=selected_category,
      search_query=search_query,
  )


@app.route("/add", methods=["GET", "POST"])
@login_required
@role_required("IT", "Admin")
def add_asset():
  conn = get_db_connection()
  if request.method == "POST":
    asset_tag = request.form["asset_tag"]
    name = request.form["name"]
    category = request.form["category"]
    location = request.form.get("location", "")
    serial_number = request.form.get("serial_number", "")
    status = request.form["status"]
    purchase_date = request.form.get("purchase_date")
    po_number = request.form.get("po_number")
    warranty_expiry = request.form.get("warranty_expiry")
    processor = request.form.get("processor", "-")
    ram = request.form.get("ram", "-")
    storage = request.form.get("storage", "-")
    os = request.form.get("os", "-")
    office = request.form.get("office", "-")
    user_id = request.form.get("user_id") or None
    notes = request.form.get("notes", "")

    try:
      cursor = conn.cursor()
      cursor.execute(
          """
                INSERT INTO assets (
                    asset_tag, name, category, location, serial_number, status, 
                    purchase_date, po_number, warranty_expiry, processor, ram, storage, os, office, 
                    current_user_id, notes
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
          (
              asset_tag,
              name,
              category,
              location,
              serial_number,
              status,
              purchase_date,
              po_number,
              warranty_expiry,
              processor,
              ram,
              storage,
              os,
              office,
              user_id,
              notes,
          ),
      )

      new_asset_id = cursor.lastrowid
      cursor.execute(
          """
                INSERT INTO asset_logs (asset_id, employee_id, action, notes)
                VALUES (?, ?, ?, ?)
            """,
          (
              new_asset_id,
              user_id,
              "Registered",
              "Aset baru didaftarkan ke sistem",
          ),
      )

      conn.commit()
      flash("✨ Aset IT baru berhasil ditambahkan!", "success")
      return redirect(url_for("index"))

    except sqlite3.IntegrityError:
      flash(
          "⚠️ Tag Aset IT sudah terdaftar! Gunakan Tag Aset lain.", "danger"
      )
      return redirect(url_for("add_asset"))
    finally:
      conn.close()

  employees = conn.execute(
      "SELECT * FROM employees ORDER BY full_name ASC"
  ).fetchall()
  conn.close()
  return render_template("add_asset.html", employees=employees)


@app.route("/add-batch", methods=["GET", "POST"])
@login_required
@role_required("IT", "Admin")
def add_batch():
  if request.method == "POST":
    prefix = request.form["prefix"].strip().upper()
    start_number = int(request.form["start_number"])
    quantity = int(request.form["quantity"])

    name = request.form["name"]
    category = request.form["category"]
    location = request.form.get("location", "")
    purchase_date = request.form.get("purchase_date")
    po_number = request.form.get("po_number")
    warranty_expiry = request.form.get("warranty_expiry")
    processor = request.form.get("processor", "-")
    ram = request.form.get("ram", "-")
    storage = request.form.get("storage", "-")
    notes = request.form.get("notes", "")

    conn = get_db_connection()
    cursor = conn.cursor()

    for i in range(quantity):
      current_num = start_number + i
      asset_tag = f"{prefix}-{current_num:03d}"

      cursor.execute(
          """
                INSERT INTO assets (
                    asset_tag, name, category, location, serial_number, status, 
                    purchase_date, po_number, warranty_expiry, processor, ram, storage, os, office, 
                    current_user_id, notes
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
          (
              asset_tag,
              name,
              category,
              location,
              "",
              "Available",
              purchase_date,
              po_number,
              warranty_expiry,
              processor,
              ram,
              storage,
              "-",
              "-",
              None,
              notes,
          ),
      )

      new_asset_id = cursor.lastrowid

      conn.execute(
          """
                INSERT INTO asset_logs (asset_id, employee_id, action, notes)
                VALUES (?, ?, ?, ?)
            """,
          (
              new_asset_id,
              None,
              "Registered (Batch)",
              f"Pengadaan batch PO: {po_number}",
          ),
      )

    conn.commit()
    conn.close()
    return redirect(url_for("index"))

  return render_template("add_batch.html")


@app.route("/edit/<int:id>", methods=["GET", "POST"])
@login_required
@role_required("IT", "Admin")
def edit_asset(id):
  conn = get_db_connection()
  asset = conn.execute(
      "SELECT * FROM assets WHERE id = ?", (id,)
  ).fetchone()

  if not asset:
    conn.close()
    flash("Aset IT tidak ditemukan!", "danger")
    return redirect(url_for("index"))

  if request.method == "POST":
    asset_tag = request.form["asset_tag"]
    name = request.form["name"]
    category = request.form["category"]
    location = request.form.get("location", "")
    serial_number = request.form.get("serial_number", "")
    status = request.form["status"]
    purchase_date = request.form.get("purchase_date")
    po_number = request.form.get("po_number")
    warranty_expiry = request.form.get("warranty_expiry")
    processor = request.form.get("processor", "-")
    ram = request.form.get("ram", "-")
    storage = request.form.get("storage", "-")
    os = request.form.get("os", "-")
    office = request.form.get("office", "-")
    user_id = request.form.get("user_id") or None
    notes = request.form.get("notes", "")

    try:
      conn.execute(
          """
                UPDATE assets 
                SET asset_tag = ?, name = ?, category = ?, location = ?, serial_number = ?, status = ?,
                    purchase_date = ?, po_number = ?, warranty_expiry = ?, processor = ?, ram = ?, storage = ?, 
                    os = ?, office = ?, current_user_id = ?, notes = ?
                WHERE id = ?
            """,
          (
              asset_tag,
              name,
              category,
              location,
              serial_number,
              status,
              purchase_date,
              po_number,
              warranty_expiry,
              processor,
              ram,
              storage,
              os,
              office,
              user_id,
              notes,
              id,
          ),
      )

      conn.execute(
          """
                INSERT INTO asset_logs (asset_id, employee_id, action, notes)
                VALUES (?, ?, ?, ?)
            """,
          (id, user_id, "Updated", "Informasi/spesifikasi aset diperbarui"),
      )

      conn.commit()
      flash("✏️ Data Aset IT berhasil diperbarui!", "info")
      return redirect(url_for("index"))

    except sqlite3.IntegrityError:
      flash("⚠️ Tag Aset sudah digunakan oleh perangkat lain!", "danger")
      return redirect(request.url)
    finally:
      conn.close()

  employees = conn.execute(
      "SELECT * FROM employees ORDER BY full_name ASC"
  ).fetchall()
  conn.close()
  return render_template("edit_asset.html", asset=asset, employees=employees)


# ---------------- ROUTE KARYAWAN ----------------


@app.route("/employees/detail/<int:emp_id>")
@login_required
@role_required("HRD", "GA", "IT", "Admin")
def employee_detail(emp_id):
  conn = get_db_connection()
  employee = conn.execute(
      "SELECT * FROM employees WHERE id = ?", (emp_id,)
  ).fetchone()
  if not employee:
    conn.close()
    flash("Data karyawan tidak ditemukan!", "danger")
    return redirect(url_for("employees"))

  current_assets = conn.execute(
      """
        SELECT * FROM assets 
        WHERE current_user_id = ?
        ORDER BY asset_tag ASC
    """,
      (emp_id,),
  ).fetchall()

  asset_history = conn.execute(
      """
        SELECT DISTINCT 
            a.id as asset_id,
            a.asset_tag,
            a.name as asset_name,
            a.category,
            a.serial_number,
            l.action,
            l.action_date,
            l.notes
        FROM asset_logs l
        JOIN assets a ON l.asset_id = a.id
        WHERE l.employee_id = ?
        ORDER BY l.action_date DESC
    """,
      (emp_id,),
  ).fetchall()

  conn.close()

  return render_template(
      "employee_detail.html",
      employee=employee,
      current_assets=current_assets,
      history=asset_history,
  )


@app.route("/employees", methods=["GET", "POST"])
@login_required
@role_required("HRD", "GA", "IT", "Admin")
def employees():
  conn = get_db_connection()
  employees_list = conn.execute(
      "SELECT * FROM employees ORDER BY id DESC"
  ).fetchall()
  conn.close()
  return render_template("employees.html", employees=employees_list)


@app.route("/employees/add", methods=["POST"])
@login_required
@role_required("HRD", "IT", "Admin")
def add_employee():
  emp_code = request.form.get("emp_code") or request.form.get("nip")
  full_name = request.form.get("full_name")
  department = request.form.get("department")
  phone = request.form.get("phone", "")

  conn = get_db_connection()
  try:
    conn.execute(
        """
            INSERT INTO employees (emp_code, full_name, department, phone)
            VALUES (?, ?, ?, ?)
        """,
        (emp_code, full_name, department, phone),
    )
    conn.commit()
  except sqlite3.IntegrityError:
    flash("NIP / ID Karyawan sudah terdaftar!", "danger")
  finally:
    conn.close()

  return redirect(url_for("employees"))


@app.route("/employees/edit/<int:emp_id>", methods=["GET", "POST"])
@login_required
@role_required("HRD", "IT", "Admin")
def edit_employee(emp_id):
  if request.method == "POST":
    emp_code = request.form.get("emp_code") or request.form.get("nip")
    full_name = request.form.get("full_name")
    department = request.form.get("department")
    phone = request.form.get("phone", "")

    conn = get_db_connection()
    conn.execute(
        """
            UPDATE employees
            SET emp_code = ?, full_name = ?, department = ?, phone = ?
            WHERE id = ?
        """,
        (emp_code, full_name, department, phone, emp_id),
    )
    conn.commit()
    conn.close()

    return redirect(url_for("employees"))

  return redirect(url_for("employees"))


@app.route("/employees/delete/<int:emp_id>")
@login_required
@role_required("HRD", "IT", "Admin")
def delete_employee(emp_id):
  conn = get_db_connection()
  conn.execute(
      "UPDATE assets SET current_user_id = NULL WHERE current_user_id = ?",
      (emp_id,),
  )
  conn.execute("DELETE FROM employees WHERE id = ?", (emp_id,))
  conn.commit()
  conn.close()
  return redirect(url_for("employees"))


@app.route("/employees/import", methods=["GET", "POST"])
@login_required
@role_required("HRD", "IT", "Admin")
def import_employees():
  if request.method == "POST":
    if "excel_file" not in request.files:
      flash("File tidak ditemukan!", "danger")
      return redirect(request.url)

    file = request.files["excel_file"]
    if file.filename == "":
      flash("Tidak ada file yang dipilih!", "danger")
      return redirect(request.url)

    if file and (
        file.filename.endswith(".xlsx") or file.filename.endswith(".xls")
    ):
      try:
        df = pd.read_excel(file)
        conn = get_db_connection()
        cursor = conn.cursor()

        inserted_count = 0
        updated_count = 0

        for index, row in df.iterrows():
          full_name = str(
              row.get("NAMA LENGKAP")
              or row.get("full_name")
              or row.get("Nama")
              or ""
          ).strip()
          if not full_name or full_name == "nan":
            continue

          excel_nik = str(
              row.get("NIK / NO. KTP") or row.get("NO. KTP (NIK)") or ""
          ).strip()
          if excel_nik == "nan":
            excel_nik = ""

          dob_raw = row.get("TANGGAL LAHIR") or row.get("TGL. LAHIR")
          dob_str = ""
          if pd.notna(dob_raw):
            if isinstance(dob_raw, datetime):
              dob_str = dob_raw.strftime("%d%m%y")
            else:
              try:
                dob_parsed = pd.to_datetime(dob_raw)
                dob_str = dob_parsed.strftime("%d%m%y")
              except Exception:
                dob_str = ""

          generated_nip = ""
          if excel_nik:
            generated_nip = excel_nik
          elif dob_str:
            generated_nip = f"EMP-{dob_str}-{inserted_count+1:03d}"
          else:
            generated_nip = ""

          first_word = full_name.split()[0]
          existing = None

          if excel_nik:
            existing = cursor.execute(
                "SELECT id, emp_code FROM employees WHERE emp_code = ?",
                (excel_nik,),
            ).fetchone()

          if not existing:
            existing = cursor.execute(
                "SELECT id, emp_code FROM employees WHERE LOWER(full_name) ="
                " LOWER(?) OR LOWER(full_name) LIKE LOWER(?)",
                (full_name, f"{first_word}%"),
            ).fetchone()

          if existing:
            final_nip = (
                generated_nip
                if (generated_nip and not existing["emp_code"])
                else existing["emp_code"]
            )
            cursor.execute(
                """
                            UPDATE employees 
                            SET emp_code = ?, full_name = ?
                            WHERE id = ?
                        """,
                (final_nip, full_name, existing["id"]),
            )
            updated_count += 1
          else:
            cursor.execute(
                """
                            INSERT INTO employees (emp_code, full_name, department, phone)
                            VALUES (?, ?, ?, ?)
                        """,
                (generated_nip, full_name, "", ""),
            )
            inserted_count += 1

        conn.commit()
        conn.close()

        flash(
            f"Berhasil! {updated_count} data diperbarui & {inserted_count} data"
            " baru ditambahkan.",
            "success",
        )
        return redirect(url_for("employees"))

      except Exception as e:
        flash(f"Terjadi kesalahan saat membaca file: {str(e)}", "danger")
        return redirect(request.url)

  return render_template("import_employees.html")


@app.route("/employees/merge", methods=["GET", "POST"])
@login_required
@role_required("HRD", "IT", "Admin")
def merge_employees():
  conn = get_db_connection()
  cursor = conn.cursor()

  if request.method == "POST":
    old_emp_id = request.form.get("old_emp_id")
    target_emp_id = request.form.get("target_emp_id")

    if not old_emp_id or not target_emp_id or old_emp_id == target_emp_id:
      flash("Pilihan karyawan tidak valid atau sama!", "danger")
      return redirect(url_for("merge_employees"))

    try:
      cursor.execute(
          "UPDATE assets SET current_user_id = ? WHERE current_user_id = ?",
          (target_emp_id, old_emp_id),
      )
      cursor.execute(
          "UPDATE asset_logs SET employee_id = ? WHERE employee_id = ?",
          (target_emp_id, old_emp_id),
      )
      cursor.execute("DELETE FROM employees WHERE id = ?", (old_emp_id,))

      conn.commit()
      conn.close()

      flash(
          "Berhasil menggabungkan data karyawan! Semua aset & riwayat telah"
          " dipindahkan.",
          "success",
      )
      return redirect(url_for("employees"))

    except Exception as e:
      conn.rollback()
      conn.close()
      flash(f"Gagal menggabungkan data: {str(e)}", "danger")
      return redirect(url_for("merge_employees"))

  employees_list = cursor.execute(
      "SELECT * FROM employees ORDER BY full_name ASC"
  ).fetchall()
  conn.close()
  return render_template("merge_employees.html", employees=employees_list)


@app.route("/employees/import/template")
@login_required
@role_required("HRD", "IT", "Admin")
def download_template_employees():
  sample_data = {
      "emp_code": ["EMP-001", "EMP-002", "EMP-003"],
      "full_name": ["Budi Santoso", "Siti Aminah", "Rudi Hermawan"],
      "department": ["IT", "HRD", "Production"],
      "phone": ["081234567890", "081987654321", "085678901234"],
  }
  df = pd.DataFrame(sample_data)

  output = io.BytesIO()
  with pd.ExcelWriter(output, engine="openpyxl") as writer:
    df.to_excel(writer, index=False, sheet_name="Template_Karyawan")

    worksheet = writer.sheets["Template_Karyawan"]
    header_font = Font(name="Segoe UI", size=11, bold=True, color="FFFFFF")
    header_fill = PatternFill(
        start_color="1F4E79", end_color="1F4E79", fill_type="solid"
    )

    for col_num in range(1, len(df.columns) + 1):
      cell = worksheet.cell(row=1, column=col_num)
      cell.font = header_font
      cell.fill = header_fill
      cell.alignment = Alignment(horizontal="center", vertical="center")

    for col in worksheet.columns:
      max_len = max(len(str(cell.value or "")) for cell in col)
      col_letter = get_column_letter(col[0].column)
      worksheet.column_dimensions[col_letter].width = max(max_len + 5, 14)

  output.seek(0)
  return send_file(
      output,
      download_name="Template_Import_Karyawan.xlsx",
      as_attachment=True,
  )


# ---------------- ROUTE IMPORT EXCEL ASET IT ----------------


@app.route("/import/it", methods=["GET", "POST"])
@login_required
@role_required("IT", "Admin")
def import_excel_it():
  if request.method == "POST":
    if "excel_file" not in request.files:
      flash("File tidak ditemukan!", "danger")
      return redirect(request.url)

    file = request.files["excel_file"]
    if file.filename == "":
      flash("Tidak ada file yang dipilih!", "danger")
      return redirect(request.url)

    if file and (
        file.filename.endswith(".xlsx") or file.filename.endswith(".xls")
    ):
      try:
        df = pd.read_excel(file)
        conn = get_db_connection()
        cursor = conn.cursor()

        inserted_count = 0
        for _, row in df.iterrows():
          asset_tag = str(row.get("asset_tag", "")).strip()
          name = str(row.get("name", "")).strip()

          if not asset_tag or asset_tag == "nan" or not name or name == "nan":
            continue

          category = str(row.get("category", "Lainnya")).strip()
          location = (
              None
              if pd.isna(row.get("location"))
              else str(row.get("location")).strip()
          )
          serial_number = (
              None
              if pd.isna(row.get("serial_number"))
              else str(row.get("serial_number")).strip()
          )
          status = str(row.get("status", "Available")).strip()
          purchase_date = (
              None
              if pd.isna(row.get("purchase_date"))
              else str(row.get("purchase_date")).strip()
          )
          po_number = (
              None
              if pd.isna(row.get("po_number"))
              else str(row.get("po_number")).strip()
          )
          processor = (
              None
              if pd.isna(row.get("processor"))
              else str(row.get("processor")).strip()
          )
          ram = (
              None
              if pd.isna(row.get("ram"))
              else str(row.get("ram")).strip()
          )
          storage = (
              None
              if pd.isna(row.get("storage"))
              else str(row.get("storage")).strip()
          )
          notes = (
              None
              if pd.isna(row.get("notes"))
              else str(row.get("notes")).strip()
          )

          try:
            cursor.execute(
                """
                            INSERT INTO assets (
                                asset_tag, name, category, location, serial_number, status,
                                purchase_date, po_number, processor, ram, storage, notes
                            )
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                (
                    asset_tag,
                    name,
                    category,
                    location,
                    serial_number,
                    status,
                    purchase_date,
                    po_number,
                    processor,
                    ram,
                    storage,
                    notes,
                ),
            )

            new_id = cursor.lastrowid
            cursor.execute(
                """
                            INSERT INTO asset_logs (asset_id, action, notes)
                            VALUES (?, ?, ?)
                        """,
                (new_id, "Imported", "Data di-import dari file Excel (IT Asset)"),
            )

            inserted_count += 1
          except sqlite3.IntegrityError:
            continue

        conn.commit()
        conn.close()

        flash(
            f"Berhasil meng-import {inserted_count} data aset IT!", "success"
        )
        return redirect(url_for("index"))

      except Exception as e:
        flash(f"Terjadi kesalahan saat membaca file: {str(e)}", "danger")
        return redirect(request.url)

  return render_template("import_it.html")


@app.route("/import/it/template")
@login_required
@role_required("IT", "Admin")
def download_template_it():
  sample_data = {
      "asset_tag": ["LPT-TES-001", "LPT-TES-002", "LPT-TES-003"],
      "name": [
          "ThinkPad X1 Carbon",
          "ThinkPad X1 Carbon",
          "ThinkPad X1 Carbon",
      ],
      "category": ["Laptop", "Laptop", "Laptop"],
      "location": ["Ruang IT", "Ruang R&D", "Stock Room"],
      "serial_number": ["Sntest01", "Sntest02", "Sntest03"],
      "status": ["Available", "Available", "Available"],
      "purchase_date": ["2026-01-15", "2026-01-15", "2026-01-15"],
      "po_number": ["PO-2026-001", "PO-2026-001", "PO-2026-001"],
      "processor": ["Intel Core i7", "Intel Core i7", "Intel Core i7"],
      "ram": ["16 GB", "16 GB", "16 GB"],
      "storage": ["512 GB SSD", "512 GB SSD", "512 GB SSD"],
      "notes": ["Kondisi mulus", "Kondisi mulus", "Kondisi mulus"],
  }
  df = pd.DataFrame(sample_data)

  output = io.BytesIO()
  with pd.ExcelWriter(output, engine="openpyxl") as writer:
    df.to_excel(writer, index=False, sheet_name="Template_Aset_IT")

    worksheet = writer.sheets["Template_Aset_IT"]
    header_font = Font(name="Segoe UI", size=11, bold=True, color="FFFFFF")
    header_fill = PatternFill(
        start_color="1F4E79", end_color="1F4E79", fill_type="solid"
    )
    body_font = Font(name="Segoe UI", size=10)

    align_center = Alignment(horizontal="center", vertical="center")
    align_left = Alignment(horizontal="left", vertical="center")

    thin_border = Border(
        left=Side(style="thin", color="D9D9D9"),
        right=Side(style="thin", color="D9D9D9"),
        top=Side(style="thin", color="D9D9D9"),
        bottom=Side(style="thin", color="D9D9D9"),
    )

    worksheet.row_dimensions[1].height = 25
    for col_num in range(1, len(df.columns) + 1):
      cell = worksheet.cell(row=1, column=col_num)
      cell.font = header_font
      cell.fill = header_fill
      cell.alignment = align_center
      cell.border = thin_border

    for row_num in range(2, len(df) + 2):
      worksheet.row_dimensions[row_num].height = 20
      for col_num in range(1, len(df.columns) + 1):
        cell = worksheet.cell(row=row_num, column=col_num)
        cell.font = body_font
        cell.border = thin_border

        col_name = df.columns[col_num - 1]
        if col_name in [
            "asset_tag",
            "status",
            "purchase_date",
            "po_number",
            "ram",
            "storage",
        ]:
          cell.alignment = align_center
        else:
          cell.alignment = align_left

    for col in worksheet.columns:
      max_len = 0
      col_letter = get_column_letter(col[0].column)
      for cell in col:
        val = str(cell.value or "")
        if len(val) > max_len:
          max_len = len(val)
      worksheet.column_dimensions[col_letter].width = max(max_len + 4, 12)

  output.seek(0)
  return send_file(
      output,
      download_name="Template_Import_Aset_IT.xlsx",
      as_attachment=True,
  )


# ---------------- ROUTE LOGS GABUNGAN (IT & GA) ----------------


@app.route("/logs")
@login_required
@role_required("IT", "Admin")
def logs():
  conn = get_db_connection()

  logs_data = conn.execute("""
        /* 1. System Logs IT */
        SELECT 
            l.action_date as log_date,
            'IT' as asset_type,
            a.asset_tag,
            a.name as asset_name,
            l.action as activity_type,
            COALESCE(e.full_name, 'System/Admin') as person_in_charge,
            l.notes as description,
            '-' as cost,
            'System Log' as status,
            NULL as maint_id
        FROM asset_logs l
        JOIN assets a ON l.asset_id = a.id
        LEFT JOIN employees e ON l.employee_id = e.id

        UNION ALL

        /* 2. Maintenance Logs IT */
        SELECT 
            m.start_date as log_date,
            'IT' as asset_type,
            a.asset_tag,
            a.name as asset_name,
            'Maintenance' as activity_type,
            COALESCE(m.technician, m.vendor_name, 'Teknisi IT') as person_in_charge,
            m.issue_description || ' | Action: ' || COALESCE(m.action_taken, '-') as description,
            CAST(m.cost AS TEXT) as cost,
            m.status,
            m.id as maint_id
        FROM maintenance_logs m
        JOIN assets a ON m.asset_id = a.id

        UNION ALL

        /* 3. System Logs GA */
        SELECT 
            lg.action_date as log_date,
            'GA' as asset_type,
            g.asset_tag,
            g.name as asset_name,
            lg.action as activity_type,
            COALESCE(e.full_name, 'System/Admin') as person_in_charge,
            lg.notes as description,
            '-' as cost,
            'System Log' as status,
            NULL as maint_id
        FROM asset_logs_ga lg
        JOIN assets_ga g ON lg.asset_ga_id = g.id
        LEFT JOIN employees e ON lg.employee_id = e.id

        ORDER BY log_date DESC
    """).fetchall()

  assets = conn.execute(
      "SELECT id, asset_tag, name FROM assets ORDER BY asset_tag ASC"
  ).fetchall()
  conn.close()

  return render_template("logs.html", logs=logs_data, assets=assets)


@app.route("/bast")
@login_required
@role_required("IT", "Admin")
def bast_page():
  conn = get_db_connection()
  assigned_assets = conn.execute("""
        SELECT a.id, a.asset_tag, a.name as asset_name, e.full_name as emp_name, e.department
        FROM assets a
        JOIN employees e ON a.current_user_id = e.id
        WHERE a.status IN ('In Use', 'Assigned') OR a.current_user_id IS NOT NULL
        ORDER BY a.asset_tag ASC
    """).fetchall()
  conn.close()
  return render_template("bast_form.html", assets=assigned_assets)


@app.route("/assets/bast/<int:asset_id>")
@login_required
@role_required("IT", "Admin")
def print_bast(asset_id):
  conn = get_db_connection()
  asset_data = conn.execute(
      """
        SELECT 
            a.*,
            e.full_name as emp_name,
            e.emp_code,
            e.department,
            e.phone as emp_phone
        FROM assets a
        LEFT JOIN employees e ON a.current_user_id = e.id
        WHERE a.id = ?
    """,
      (asset_id,),
  ).fetchone()
  conn.close()

  if not asset_data:
    flash("Data aset tidak ditemukan!", "danger")
    return redirect(url_for("index"))

  asset = dict(asset_data)

  doc_no = f"BAST/IT/{datetime.now().strftime('%Y%m')}/{asset['id']:04d}"
  today_date = datetime.now().strftime("%d %B %Y")

  return render_template(
      "bast_print.html", asset=asset, doc_no=doc_no, today_date=today_date
  )


# ---------------- ROUTE SERVIS & MAINTENANCE ----------------


@app.route("/maintenance/add", methods=["POST"])
@login_required
@role_required("IT", "Admin")
def add_maintenance():
  asset_id = request.form.get("asset_id")
  issue_description = request.form.get("issue_description", "").strip()
  action_taken = request.form.get("action_taken", "").strip()
  vendor_name = request.form.get("vendor_name", "").strip()
  cost = request.form.get("cost") or 0
  status = request.form.get("status", "In Progress")
  start_date = request.form.get("start_date")
  technician = request.form.get("technician", "").strip()

  conn = get_db_connection()
  cursor = conn.cursor()

  cursor.execute(
      """
        INSERT INTO maintenance_logs (asset_id, issue_description, action_taken, vendor_name, cost, status, start_date, technician)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """,
      (
          asset_id,
          issue_description,
          action_taken,
          vendor_name,
          cost,
          status,
          start_date,
          technician,
      ),
  )

  if status == "In Progress":
    cursor.execute(
        'UPDATE assets SET status = "Repair" WHERE id = ?', (asset_id,)
    )
  elif status == "Completed":
    cursor.execute(
        'UPDATE assets SET status = "Available" WHERE id = ?', (asset_id,)
    )

  cursor.execute(
      """
        INSERT INTO asset_logs (asset_id, employee_id, action, notes)
        VALUES (?, ?, ?, ?)
    """,
      (
          asset_id,
          None,
          "Maintenance",
          f"{issue_description} (Servis oleh:"
          f" {technician or vendor_name or 'IT'})",
      ),
  )

  conn.commit()
  conn.close()
  return redirect(url_for("logs"))


@app.route("/maintenance/edit/<int:log_id>", methods=["POST"])
@login_required
@role_required("IT", "Admin")
def edit_maintenance(log_id):
  issue_description = request.form.get("issue_description", "").strip()
  action_taken = request.form.get("action_taken", "").strip()
  technician = request.form.get("technician", "").strip()
  cost = request.form.get("cost") or 0
  status = request.form.get("status")
  completion_date = request.form.get("completion_date") or None

  conn = get_db_connection()
  old_log = conn.execute(
      "SELECT asset_id FROM maintenance_logs WHERE id = ?", (log_id,)
  ).fetchone()

  conn.execute(
      """
        UPDATE maintenance_logs
        SET issue_description = ?, action_taken = ?, technician = ?, cost = ?, status = ?, completion_date = ?
        WHERE id = ?
    """,
      (
          issue_description,
          action_taken,
          technician,
          cost,
          status,
          completion_date,
          log_id,
      ),
  )

  if old_log:
    if status == "Completed":
      conn.execute(
          'UPDATE assets SET status = "Available" WHERE id = ?',
          (old_log["asset_id"],),
      )
    elif status == "In Progress":
      conn.execute(
          'UPDATE assets SET status = "Repair" WHERE id = ?',
          (old_log["asset_id"],),
      )

  conn.commit()
  conn.close()
  return redirect(url_for("logs"))


# ---------------- ROUTE DETAIL ASET IT & FOTO PERANGKAT ----------------


@app.route("/asset/<int:id>")
def asset_detail(id):
  conn = get_db_connection()
  asset = conn.execute(
      """
        SELECT a.*, e.full_name as assigned_to 
        FROM assets a 
        LEFT JOIN employees e ON a.current_user_id = e.id 
        WHERE a.id = ?
    """,
      (id,),
  ).fetchone()
  conn.close()

  if not asset:
    return "Aset tidak ditemukan", 404

  qr_data = f"{get_base_url()}/asset/{asset['id']}"

  img = qrcode.make(qr_data)
  buf = io.BytesIO()
  img.save(buf, format="PNG")
  qr_code_base64 = base64.b64encode(buf.getvalue()).decode("utf-8")

  current_update_date = get_audit_update_date()

  return render_template(
      "asset_detail.html",
      asset=asset,
      qr_code=qr_code_base64,
      current_update_date=current_update_date,
  )


@app.route("/asset/<int:id>/upload-photo", methods=["POST"])
@login_required
@role_required("IT", "Admin")
def upload_asset_photo(id):
  file = request.files.get("asset_photo")
  if not file or file.filename == "":
    flash("Pilih file foto terlebih dahulu!", "warning")
    return redirect(url_for("asset_detail", id=id))

  if not allowed_file(file.filename):
    flash("Format foto harus JPG, PNG, atau WEBP!", "danger")
    return redirect(url_for("asset_detail", id=id))

  conn = get_db_connection()
  asset = conn.execute(
      "SELECT asset_tag, photo FROM assets WHERE id = ?", (id,)
  ).fetchone()
  if not asset:
    conn.close()
    return "Aset tidak ditemukan", 404

  if asset["photo"]:
    old_path = os.path.join(UPLOAD_FOLDER, asset["photo"])
    if os.path.exists(old_path):
      os.remove(old_path)

  ext = file.filename.rsplit(".", 1)[1].lower()
  safe_tag = secure_filename(asset["asset_tag"])
  filename = f"{safe_tag}_{int(datetime.now().timestamp())}.{ext}"
  file.save(os.path.join(UPLOAD_FOLDER, filename))

  conn.execute("UPDATE assets SET photo = ? WHERE id = ?", (filename, id))
  conn.execute(
      """
        INSERT INTO asset_logs (asset_id, action, notes)
        VALUES (?, ?, ?)
    """,
      (id, "Updated", "Foto fisik perangkat diperbarui"),
  )
  conn.commit()
  conn.close()

  flash("📸 Foto perangkat berhasil diunggah!", "success")
  return redirect(url_for("asset_detail", id=id))


@app.route("/asset/<int:id>/delete-photo", methods=["POST"])
@login_required
@role_required("IT", "Admin")
def delete_asset_photo(id):
  conn = get_db_connection()
  asset = conn.execute("SELECT photo FROM assets WHERE id = ?", (id,)).fetchone()
  if asset and asset["photo"]:
    old_path = os.path.join(UPLOAD_FOLDER, asset["photo"])
    if os.path.exists(old_path):
      os.remove(old_path)
    conn.execute("UPDATE assets SET photo = NULL WHERE id = ?", (id,))
    conn.execute(
        """
            INSERT INTO asset_logs (asset_id, action, notes)
            VALUES (?, ?, ?)
        """,
        (id, "Updated", "Foto fisik perangkat dihapus"),
    )
    conn.commit()
    flash("🗑️ Foto perangkat berhasil dihapus.", "info")
  conn.close()
  return redirect(url_for("asset_detail", id=id))


# ---------------- ROUTE EKSPOR EXCEL ASET IT ----------------


@app.route("/export/excel")
@login_required
@role_required("IT", "Admin", "User")
def export_excel():
  conn = get_db_connection()
  df = pd.read_sql_query(
      """
        SELECT 
            a.asset_tag as "Tag Aset", 
            a.name as "Nama Perangkat", 
            a.category as "Kategori", 
            a.location as "Lokasi",
            a.serial_number as "Serial Number", 
            a.status as "Status", 
            a.purchase_date as "Tgl Beli", 
            a.po_number as "No. PO", 
            a.warranty_expiry as "Garansi Berakhir",
            a.processor as "Processor", 
            a.ram as "RAM", 
            a.storage as "Storage", 
            a.os as "OS", 
            a.office as "Office",
            e.full_name as "Pengguna", 
            a.notes as "Catatan" 
        FROM assets a 
        LEFT JOIN employees e ON a.current_user_id = e.id
        ORDER BY a.asset_tag ASC
    """,
      conn,
  )
  conn.close()

  df = df.fillna("-")

  output = io.BytesIO()
  with pd.ExcelWriter(output, engine="openpyxl") as writer:
    df.to_excel(writer, index=False, sheet_name="Master Aset IT")

    worksheet = writer.sheets["Master Aset IT"]

    header_font = Font(name="Segoe UI", size=11, bold=True, color="FFFFFF")
    header_fill = PatternFill(
        start_color="1F4E79", end_color="1F4E79", fill_type="solid"
    )

    row_fill_even = PatternFill(
        start_color="F9FAFB", end_color="F9FAFB", fill_type="solid"
    )
    row_fill_odd = PatternFill(
        start_color="FFFFFF", end_color="FFFFFF", fill_type="solid"
    )

    body_font = Font(name="Segoe UI", size=10)
    align_center = Alignment(horizontal="center", vertical="center")
    align_left = Alignment(horizontal="left", vertical="center")

    thin_border = Border(
        left=Side(style="thin", color="D9D9D9"),
        right=Side(style="thin", color="D9D9D9"),
        top=Side(style="thin", color="D9D9D9"),
        bottom=Side(style="thin", color="D9D9D9"),
    )

    worksheet.row_dimensions[1].height = 26
    for col_num in range(1, len(df.columns) + 1):
      cell = worksheet.cell(row=1, column=col_num)
      cell.font = header_font
      cell.fill = header_fill
      cell.alignment = align_center
      cell.border = thin_border

    for row_num in range(2, len(df) + 2):
      worksheet.row_dimensions[row_num].height = 20
      fill = row_fill_even if row_num % 2 == 0 else row_fill_odd

      for col_num in range(1, len(df.columns) + 1):
        cell = worksheet.cell(row=row_num, column=col_num)
        cell.font = body_font
        cell.fill = fill
        cell.border = thin_border

        col_name = df.columns[col_num - 1]
        if col_name in [
            "Tag Aset",
            "Status",
            "Tgl Beli",
            "No. PO",
            "Garansi Berakhir",
            "RAM",
            "Storage",
        ]:
          cell.alignment = align_center
        else:
          cell.alignment = align_left

    for col in worksheet.columns:
      max_len = 0
      col_letter = get_column_letter(col[0].column)
      for cell in col:
        val = str(cell.value or "")
        if len(val) > max_len:
          max_len = len(val)
      worksheet.column_dimensions[col_letter].width = max(max_len + 5, 12)

  output.seek(0)
  return send_file(
      output,
      download_name="Master_Data_Aset_IT.xlsx",
      as_attachment=True,
  )


# ---------------- ROUTE API DUAL MATCHING (NIK & NAMA LENGKAP) ----------------


@app.route("/api/assets/employee/search", methods=["POST"])
def search_employee_assets_api():
  try:
    data = request.get_json() or {}
    nik = data.get("nik", "").strip()
    nama_lengkap = data.get("nama_lengkap", "").strip()

    conn = get_db_connection()
    employee = None

    if nik:
      employee = conn.execute(
          "SELECT * FROM employees WHERE emp_code = ?", (nik,)
      ).fetchone()

    if not employee and nama_lengkap:
      employee = conn.execute(
          "SELECT * FROM employees WHERE LOWER(full_name) = LOWER(?)",
          (nama_lengkap,),
      ).fetchone()

    if not employee:
      conn.close()
      return (
          jsonify({
              "success": False,
              "message": (
                  f"Karyawan ({nama_lengkap or nik}) tidak terdaftar di"
                  " database IT Asset."
              ),
              "data": [],
          }),
          404,
      )

    emp_id = employee["id"]

    it_assets = conn.execute(
        """
            SELECT id, asset_tag, name, category, location, serial_number, status, notes 
            FROM assets 
            WHERE current_user_id = ?
        """,
        (emp_id,),
    ).fetchall()

    ga_assets = conn.execute(
        """
            SELECT id, asset_tag, name, category, location, status, notes 
            FROM assets_ga 
            WHERE current_user_id = ?
        """,
        (emp_id,),
    ).fetchall()

    conn.close()

    assets_list = []
    for a in it_assets:
      assets_list.append({
          "tipe_asset": "IT",
          "asset_tag": a["asset_tag"],
          "nama_asset": a["name"],
          "kategori": a["category"],
          "location": a["location"] or "-",
          "serial_number": a["serial_number"] or "-",
          "status": a["status"],
          "notes": a["notes"] or "-",
      })

    for g in ga_assets:
      assets_list.append({
          "tipe_asset": "GA",
          "asset_tag": g["asset_tag"],
          "nama_asset": g["name"],
          "kategori": g["category"],
          "location": g["location"] or "-",
          "serial_number": f"Lokasi: {g['location'] or '-'}",
          "status": g["status"],
          "notes": g["notes"] or "-",
      })

    return jsonify({
        "success": True,
        "emp_code": employee["emp_code"],
        "nama_karyawan": employee["full_name"],
        "departemen": employee["department"],
        "total_aset": len(assets_list),
        "data": assets_list,
    })

  except Exception as e:
    return jsonify({"success": False, "message": str(e)}), 500


@app.route("/delete/<int:id>")
@login_required
@role_required("IT", "Admin")
def delete_asset(id):
  conn = get_db_connection()
  try:
    asset = conn.execute(
        "SELECT photo FROM assets WHERE id = ?", (id,)
    ).fetchone()
    if asset and asset["photo"]:
      photo_path = os.path.join(UPLOAD_FOLDER, asset["photo"])
      if os.path.exists(photo_path):
        os.remove(photo_path)

    conn.execute("DELETE FROM asset_logs WHERE asset_id = ?", (id,))
    conn.execute("DELETE FROM assets WHERE id = ?", (id,))
    conn.commit()
    flash("🗑️ Aset IT berhasil dihapus!", "danger")
  except Exception as e:
    conn.rollback()
    flash(f"⚠️ Gagal menghapus aset IT: {str(e)}", "danger")
  finally:
    conn.close()

  return redirect(url_for("index"))


# =========================================================================
# ROUTE CETAK MASSAL LABEL ASSET IT (A4 GRID - BIRU NAVY)
# =========================================================================
@app.route("/assets/labels/batch")
@login_required
@role_required("IT", "Admin")
def it_labels_batch():
  category = request.args.get("category", "").strip()
  search = request.args.get("search", "").strip()

  conn = get_db_connection()

  categories = conn.execute("""
        SELECT DISTINCT TRIM(category) as category 
        FROM assets 
        WHERE category IS NOT NULL AND TRIM(category) != '' 
        ORDER BY TRIM(category) ASC
    """).fetchall()

  query = "SELECT * FROM assets WHERE 1=1"
  params = []

  if category:
    query += " AND LOWER(TRIM(category)) = LOWER(TRIM(?))"
    params.append(category)

  if search:
    query += (
        " AND (LOWER(name) LIKE LOWER(?) OR LOWER(asset_tag) LIKE LOWER(?) OR"
        " LOWER(location) LIKE LOWER(?))"
    )
    params.extend([f"%{search}%", f"%{search}%", f"%{search}%"])

  query += " ORDER BY id ASC"

  raw_assets = conn.execute(query, params).fetchall()
  conn.close()

  assets = []
  for row in raw_assets:
    item = dict(row)
    qr_data = f"{get_base_url()}/asset/{item['id']}"
    img = qrcode.make(qr_data)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    item["qr_code"] = base64.b64encode(buf.getvalue()).decode("utf-8")
    assets.append(item)

  current_update_date = get_audit_update_date()

  return render_template(
      "it_label_batch.html",
      assets=assets,
      categories=categories,
      selected_category=category,
      search_query=search,
      current_update_date=current_update_date,
  )


# =========================================================================
# MODUL ASSET DMS (PRODUKSI / ASSY DMS)
# =========================================================================
@app.route("/dms")
@login_required
@role_required("DMS", "Admin", "User")
def index_dms():
  conn = get_db_connection()
  assets = conn.execute("SELECT * FROM assets_dms ORDER BY id ASC").fetchall()

  total_dms = len(assets)
  ok_count = sum(
      1 for a in assets if (a["status"] or "").upper() in ["OK", "PAKAI"]
  )
  ng_count = sum(
      1 for a in assets if (a["status"] or "").upper() in ["NG", "RUSAK"]
  )
  repair_count = sum(
      1
      for a in assets
      if (a["status"] or "").upper() in ["REPAIR", "OFF", "PERBAIKAN"]
  )

  categories = conn.execute("""
        SELECT DISTINCT TRIM(category) as category 
        FROM assets_dms 
        WHERE category IS NOT NULL AND TRIM(category) != '' 
        ORDER BY TRIM(category) ASC
    """).fetchall()
  conn.close()

  return render_template(
      "dms_index.html",
      assets=assets,
      total_dms=total_dms,
      ok_count=ok_count,
      ng_count=ng_count,
      repair_count=repair_count,
      categories=categories,
  )


@app.route("/dms/import-page")
@login_required
@role_required("DMS", "Admin")
def import_dms_page():
  return render_template("dms_import.html")


@app.route("/dms/import", methods=["POST"])
@login_required
@role_required("DMS", "Admin")
def import_dms_excel():
  file = request.files.get("excel_file")
  if not file or file.filename == "":
    flash("Pilih file Excel terlebih dahulu!", "warning")
    return redirect(url_for("index_dms"))

  try:
    df = pd.read_excel(
        file, sheet_name="LIST ASSET DMS 2025", header=None, skiprows=5
    )
    conn = get_db_connection()

    last_item = ""
    counter = 1
    imported_count = 0

    for _, row in df.iterrows():
      raw_item = str(row[1]).strip() if pd.notna(row[1]) else ""
      if raw_item.upper() == "TOTAL BOX":
        continue

      if raw_item and raw_item != "nan":
        last_item = raw_item
      item_name = last_item
      if not item_name:
        continue

      location = str(row[2]).strip() if pd.notna(row[2]) else "DMS ASSY"
      serial_no = str(row[3]).strip() if pd.notna(row[3]) else "-"
      model_spec = str(row[4]).strip() if pd.notna(row[4]) else "-"

      try:
        unit_qty = int(float(row[5])) if pd.notna(row[5]) else 1
      except Exception:
        unit_qty = 1

      purch_raw = row[6]
      if pd.notna(purch_raw) and str(purch_raw).strip() != "-":
        try:
          purch_date = pd.to_datetime(purch_raw).strftime("%Y-%m-%d")
        except Exception:
          purch_date = str(purch_raw).strip()
      else:
        purch_date = "-"

      maker = str(row[7]).strip() if pd.notna(row[7]) else "-"

      try:
        amount = (
            float(row[8])
            if pd.notna(row[8]) and str(row[8]).strip() != "-"
            else 0
        )
      except Exception:
        amount = 0

      remark = str(row[29]).strip() if pd.notna(row[29]) else ""
      k_ng = str(row[26]).strip().upper() if pd.notna(row[26]) else ""
      k_off = str(row[27]).strip().upper() if pd.notna(row[27]) else ""
      k_rep = str(row[28]).strip().upper() if pd.notna(row[28]) else ""

      if "RUSAK" in remark.upper() or k_ng == "NG":
        status = "NG"
      elif k_rep not in ["", "-", "NAN"]:
        status = "Repair"
      elif k_off not in ["", "-", "NAN"]:
        status = "OFF"
      else:
        status = "OK"

      upper_name = item_name.upper()
      if "BOX DAMPLA" in upper_name:
        category = "Box Dampla"
      elif "RAK" in upper_name:
        category = "Rak Komponen"
      elif "MESIN" in upper_name:
        category = "Mesin Produksi"
      else:
        category = "Peralatan & Elektronik DMS"

      if "RAK" in upper_name and unit_qty > 1:
        for i in range(1, unit_qty + 1):
          tag = f"DMS-RAK-{i:03d}"
          conn.execute(
              """
                        INSERT OR IGNORE INTO assets_dms 
                        (asset_tag, name, category, location, serial_number, model_spec, unit_qty, purchase_date, maker, amount, status, notes)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
              (
                  tag,
                  item_name,
                  category,
                  location,
                  serial_no,
                  "RAK BESI",
                  1,
                  purch_date,
                  maker,
                  0,
                  status,
                  remark,
              ),
          )
          imported_count += 1
      else:
        tag = f"DMS-{counter:03d}"
        counter += 1
        conn.execute(
            """
                    INSERT OR IGNORE INTO assets_dms 
                    (asset_tag, name, category, location, serial_number, model_spec, unit_qty, purchase_date, maker, amount, status, notes)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
            (
                tag,
                item_name,
                category,
                location,
                serial_no,
                model_spec,
                unit_qty,
                purch_date,
                maker,
                amount,
                status,
                remark,
            ),
        )
        imported_count += 1

    conn.commit()
    conn.close()
    flash(
        f"Berhasil mengimpor {imported_count} data Asset DMS dari Excel!",
        "success",
    )
  except Exception as e:
    flash(f"Gagal membaca Excel DMS: {str(e)}", "danger")

  return redirect(url_for("index_dms"))


@app.route("/dms/add", methods=["GET", "POST"])
@login_required
@role_required("DMS", "Admin")
def add_dms():
  if request.method == "POST":
    conn = get_db_connection()
    try:
      conn.execute(
          """
                INSERT INTO assets_dms 
                (asset_tag, name, category, location, serial_number, model_spec, unit_qty, purchase_date, maker, status, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
          (
              request.form["asset_tag"].strip(),
              request.form["name"].strip(),
              request.form["category"].strip(),
              request.form["location"].strip(),
              request.form.get("serial_number", "-").strip(),
              request.form.get("model_spec", "-").strip(),
              int(request.form.get("unit_qty", 1) or 1),
              request.form.get("purchase_date", "-").strip(),
              request.form.get("maker", "-").strip(),
              request.form.get("status", "OK"),
              request.form.get("notes", "").strip(),
          ),
      )
      conn.commit()
      flash("Data Asset DMS berhasil ditambahkan!", "success")
      return redirect(url_for("index_dms"))
    except sqlite3.IntegrityError:
      flash("No Asset / Tag DMS sudah terdaftar!", "danger")
    finally:
      conn.close()
  return render_template("dms_form.html", asset=None)


@app.route("/dms/edit/<int:id>", methods=["GET", "POST"])
@login_required
@role_required("DMS", "Admin")
def edit_dms(id):
  conn = get_db_connection()
  asset = conn.execute("SELECT * FROM assets_dms WHERE id = ?", (id,)).fetchone()
  if not asset:
    conn.close()
    flash("Asset DMS tidak ditemukan!", "danger")
    return redirect(url_for("index_dms"))

  if request.method == "POST":
    conn.execute(
        """
            UPDATE assets_dms SET
                asset_tag = ?, name = ?, category = ?, location = ?,
                serial_number = ?, model_spec = ?, unit_qty = ?,
                purchase_date = ?, maker = ?, status = ?, notes = ?
            WHERE id = ?
        """,
        (
            request.form["asset_tag"].strip(),
            request.form["name"].strip(),
            request.form["category"].strip(),
            request.form["location"].strip(),
            request.form.get("serial_number", "-").strip(),
            request.form.get("model_spec", "-").strip(),
            int(request.form.get("unit_qty", 1) or 1),
            request.form.get("purchase_date", "-").strip(),
            request.form.get("maker", "-").strip(),
            request.form.get("status", "OK"),
            request.form.get("notes", "").strip(),
            id,
        ),
    )
    conn.commit()
    conn.close()
    flash("Data Asset DMS berhasil diperbarui!", "success")
    return redirect(url_for("index_dms"))

  conn.close()
  return render_template("dms_form.html", asset=asset)


@app.route("/dms/delete/<int:id>", methods=["POST", "GET"])
@login_required
@role_required("DMS", "Admin")
def delete_dms(id):
  conn = get_db_connection()
  conn.execute("DELETE FROM assets_dms WHERE id = ?", (id,))
  conn.commit()
  conn.close()
  flash("Data Asset DMS berhasil dihapus.", "info")
  return redirect(url_for("index_dms"))


@app.route("/dms/asset/<int:id>")
def asset_detail_dms(id):
  conn = get_db_connection()
  asset = conn.execute("SELECT * FROM assets_dms WHERE id = ?", (id,)).fetchone()
  conn.close()

  if not asset:
    flash("Asset DMS tidak ditemukan!", "danger")
    return redirect(url_for("index_dms"))

  qr_data = f"{get_base_url()}/dms/asset/{asset['id']}"

  img = qrcode.make(qr_data)
  buf = io.BytesIO()
  img.save(buf, format="PNG")
  qr_code_base64 = base64.b64encode(buf.getvalue()).decode("utf-8")

  current_update_date = get_audit_update_date()

  return render_template(
      "dms_asset_detail.html",
      asset=asset,
      qr_code=qr_code_base64,
      current_update_date=current_update_date,
  )


@app.route("/dms/labels/batch")
@login_required
@role_required("DMS", "Admin")
def dms_labels_batch():
  category = request.args.get("category", "").strip()
  search = request.args.get("search", "").strip()

  conn = get_db_connection()
  categories = conn.execute("""
        SELECT DISTINCT TRIM(category) as category 
        FROM assets_dms 
        WHERE category IS NOT NULL AND TRIM(category) != '' 
        ORDER BY TRIM(category) ASC
    """).fetchall()

  query = "SELECT * FROM assets_dms WHERE 1=1"
  params = []

  if category:
    query += " AND LOWER(TRIM(category)) = LOWER(TRIM(?))"
    params.append(category)

  if search:
    query += (
        " AND (LOWER(name) LIKE LOWER(?) OR LOWER(asset_tag) LIKE LOWER(?) OR"
        " LOWER(location) LIKE LOWER(?))"
    )
    params.extend([f"%{search}%", f"%{search}%", f"%{search}%"])

  query += " ORDER BY id ASC"
  raw_assets = conn.execute(query, params).fetchall()
  conn.close()

  assets = []
  for row in raw_assets:
    item = dict(row)
    qr_data = f"{get_base_url()}/dms/asset/{item['id']}"
    img = qrcode.make(qr_data)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    item["qr_code"] = base64.b64encode(buf.getvalue()).decode("utf-8")
    assets.append(item)

  current_update_date = get_audit_update_date()

  return render_template(
      "dms_label_batch.html",
      assets=assets,
      categories=categories,
      selected_category=category,
      search_query=search,
      current_update_date=current_update_date,
  )


# =========================================================================
# MODUL ASSET WAREHOUSE (W/H)
# =========================================================================
@app.route("/wh")
@login_required
@role_required("WH", "Admin", "User")
def index_wh():
  conn = get_db_connection()
  assets = conn.execute("SELECT * FROM assets_wh ORDER BY id ASC").fetchall()

  total_wh = len(assets)
  ok_count = sum(
      1 for a in assets if (a["status"] or "").upper() in ["OK", "PAKAI"]
  )
  ng_count = sum(
      1 for a in assets if (a["status"] or "").upper() in ["NG", "RUSAK"]
  )
  repair_count = sum(
      1
      for a in assets
      if (a["status"] or "").upper() in ["REPAIR", "OFF", "PERBAIKAN"]
  )

  categories = conn.execute("""
        SELECT DISTINCT TRIM(category) as category 
        FROM assets_wh 
        WHERE category IS NOT NULL AND TRIM(category) != '' 
        ORDER BY TRIM(category) ASC
    """).fetchall()
  conn.close()

  return render_template(
      "wh_index.html",
      assets=assets,
      total_wh=total_wh,
      ok_count=ok_count,
      ng_count=ng_count,
      repair_count=repair_count,
      categories=categories,
  )


@app.route("/wh/import-page")
@login_required
@role_required("WH", "Admin")
def import_wh_page():
  return render_template("wh_import.html")


@app.route("/wh/import", methods=["POST"])
@login_required
@role_required("WH", "Admin")
def import_wh_excel():
  file = request.files.get("excel_file")
  if not file or file.filename == "":
    flash("Pilih file Excel Warehouse terlebih dahulu!", "warning")
    return redirect(url_for("index_wh"))

  try:
    xls = pd.ExcelFile(file)
    sheet_target = (
        "2026-2027" if "2026-2027" in xls.sheet_names else xls.sheet_names[0]
    )
    df = pd.read_excel(xls, sheet_name=sheet_target, header=None, skiprows=3)

    conn = get_db_connection()
    cursor = conn.cursor()

    # Reset data lama agar sinkron dengan file master Excel terbaru
    cursor.execute("DELETE FROM assets_wh")
    cursor.execute("DELETE FROM sqlite_sequence WHERE name='assets_wh'")

    counter = 1
    imported_count = 0

    for _, row in df.iterrows():
      item_name = str(row[1]).strip() if pd.notna(row[1]) else ""
      if not item_name or item_name.lower() in ["nan", "item number", "total"]:
        continue

      location = str(row[2]).strip() if pd.notna(row[2]) else "W/H"
      serial_no = str(row[3]).strip() if pd.notna(row[3]) else "-"

      try:
        unit_qty = int(float(row[4])) if pd.notna(row[4]) else 1
      except Exception:
        unit_qty = 1

      try:
        ok_qty = int(float(row[5])) if pd.notna(row[5]) else unit_qty
      except Exception:
        ok_qty = unit_qty

      purch_raw = row[6]
      if pd.notna(purch_raw) and str(purch_raw).strip() not in ["-", "nan"]:
        try:
          if isinstance(purch_raw, datetime):
            purch_date = purch_raw.strftime("%Y-%m-%d")
          else:
            purch_date = str(purch_raw).split()[0].strip()
        except Exception:
          purch_date = str(purch_raw).strip()
      else:
        purch_date = "-"

      maker = str(row[7]).strip() if pd.notna(row[7]) else "-"

      try:
        amount = (
            float(row[8])
            if pd.notna(row[8]) and str(row[8]).strip() not in ["-", "nan"]
            else 0
        )
      except Exception:
        amount = 0

      # Cek kolom Kondisi 2026 (kolom index 63..68)
      k_ng = (
          str(row[65]).strip().upper()
          if len(row) > 65 and pd.notna(row[65])
          else ""
      )
      k_off = (
          str(row[66]).strip().upper()
          if len(row) > 66 and pd.notna(row[66])
          else ""
      )
      k_rep = (
          str(row[67]).strip().upper()
          if len(row) > 67 and pd.notna(row[67])
          else ""
      )
      remark = (
          str(row[68]).strip() if len(row) > 68 and pd.notna(row[68]) else ""
      )

      if k_ng not in ["", "-", "NAN", "0"]:
        status = "NG"
      elif k_rep not in ["", "-", "NAN", "0"]:
        status = "Repair"
      elif k_off not in ["", "-", "NAN", "0"] and ok_qty == 0:
        status = "OFF"
      else:
        status = "OK"

      upper_name = item_name.upper()
      if "RAK" in upper_name:
        category = "Rak Warehouse"
      elif "BOX" in upper_name or "KERANJANG" in upper_name:
        category = "Box & Container"
      elif "PALLET" in upper_name:
        category = "Pallet"
      elif "TROLLEY" in upper_name or "HANDLIFT" in upper_name:
        category = "Material Handling"
      else:
        category = "Peralatan Warehouse"

      tag = f"WH-{counter:03d}"
      counter += 1

      cursor.execute(
          """
                INSERT INTO assets_wh 
                (asset_tag, name, category, location, serial_number, unit_qty, ok_qty, purchase_date, maker, amount, status, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
          (
              tag,
              item_name,
              category,
              location,
              serial_no,
              unit_qty,
              ok_qty,
              purch_date,
              maker,
              amount,
              status,
              remark,
          ),
      )
      imported_count += 1

    conn.commit()
    conn.close()
    flash(
        f"🎉 Berhasil mengimpor {imported_count} data Asset Warehouse (W/H)"
        " dari Excel!",
        "success",
    )
  except Exception as e:
    flash(f"❌ Gagal membaca Excel Warehouse: {str(e)}", "danger")

  return redirect(url_for("index_wh"))


@app.route("/wh/add", methods=["GET", "POST"])
@login_required
@role_required("WH", "Admin")
def add_wh():
  if request.method == "POST":
    conn = get_db_connection()
    try:
      unit_qty = int(request.form.get("unit_qty", 1) or 1)
      ok_qty = int(request.form.get("ok_qty", unit_qty) or 0)
      conn.execute(
          """
                INSERT INTO assets_wh 
                (asset_tag, name, category, location, serial_number, unit_qty, ok_qty, purchase_date, maker, status, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
          (
              request.form["asset_tag"].strip(),
              request.form["name"].strip(),
              request.form["category"].strip(),
              request.form.get("location", "W/H").strip(),
              request.form.get("serial_number", "-").strip(),
              unit_qty,
              ok_qty,
              request.form.get("purchase_date", "-").strip(),
              request.form.get("maker", "-").strip(),
              request.form.get("status", "OK"),
              request.form.get("notes", "").strip(),
          ),
      )
      conn.commit()
      flash("✨ Data Asset Warehouse berhasil ditambahkan!", "success")
      return redirect(url_for("index_wh"))
    except sqlite3.IntegrityError:
      flash("⚠️ No Asset / Tag Warehouse sudah terdaftar!", "danger")
    finally:
      conn.close()
  return render_template("wh_form.html", asset=None)


@app.route("/wh/edit/<int:id>", methods=["GET", "POST"])
@login_required
@role_required("WH", "Admin")
def edit_wh(id):
  conn = get_db_connection()
  asset = conn.execute("SELECT * FROM assets_wh WHERE id = ?", (id,)).fetchone()
  if not asset:
    conn.close()
    flash("Asset Warehouse tidak ditemukan!", "danger")
    return redirect(url_for("index_wh"))

  if request.method == "POST":
    unit_qty = int(request.form.get("unit_qty", 1) or 1)
    ok_qty = int(request.form.get("ok_qty", unit_qty) or 0)
    conn.execute(
        """
            UPDATE assets_wh SET
                asset_tag = ?, name = ?, category = ?, location = ?,
                serial_number = ?, unit_qty = ?, ok_qty = ?,
                purchase_date = ?, maker = ?, status = ?, notes = ?
            WHERE id = ?
        """,
        (
            request.form["asset_tag"].strip(),
            request.form["name"].strip(),
            request.form["category"].strip(),
            request.form.get("location", "W/H").strip(),
            request.form.get("serial_number", "-").strip(),
            unit_qty,
            ok_qty,
            request.form.get("purchase_date", "-").strip(),
            request.form.get("maker", "-").strip(),
            request.form.get("status", "OK"),
            request.form.get("notes", "").strip(),
            id,
        ),
    )
    conn.commit()
    conn.close()
    flash("✏️ Data Asset Warehouse berhasil diperbarui!", "success")
    return redirect(url_for("index_wh"))

  conn.close()
  return render_template("wh_form.html", asset=asset)


@app.route("/wh/delete/<int:id>", methods=["POST", "GET"])
@login_required
@role_required("WH", "Admin")
def delete_wh(id):
  conn = get_db_connection()
  conn.execute("DELETE FROM assets_wh WHERE id = ?", (id,))
  conn.commit()
  conn.close()
  flash("🗑️ Data Asset Warehouse berhasil dihapus.", "info")
  return redirect(url_for("index_wh"))


@app.route("/wh/asset/<int:id>")
def asset_detail_wh(id):
  conn = get_db_connection()
  asset = conn.execute("SELECT * FROM assets_wh WHERE id = ?", (id,)).fetchone()
  conn.close()

  if not asset:
    flash("Asset Warehouse tidak ditemukan!", "danger")
    return redirect(url_for("index_wh"))

  qr_data = f"{get_base_url()}/wh/asset/{asset['id']}"
  img = qrcode.make(qr_data)
  buf = io.BytesIO()
  img.save(buf, format="PNG")
  qr_code_base64 = base64.b64encode(buf.getvalue()).decode("utf-8")

  current_update_date = get_audit_update_date()

  return render_template(
      "wh_asset_detail.html",
      asset=asset,
      qr_code=qr_code_base64,
      current_update_date=current_update_date,
  )


@app.route("/wh/labels/batch")
@login_required
@role_required("WH", "Admin")
def wh_labels_batch():
  category = request.args.get("category", "").strip()
  search = request.args.get("search", "").strip()

  conn = get_db_connection()
  categories = conn.execute("""
        SELECT DISTINCT TRIM(category) as category 
        FROM assets_wh 
        WHERE category IS NOT NULL AND TRIM(category) != '' 
        ORDER BY TRIM(category) ASC
    """).fetchall()

  query = "SELECT * FROM assets_wh WHERE 1=1"
  params = []

  if category:
    query += " AND LOWER(TRIM(category)) = LOWER(TRIM(?))"
    params.append(category)

  if search:
    query += (
        " AND (LOWER(name) LIKE LOWER(?) OR LOWER(asset_tag) LIKE LOWER(?) OR"
        " LOWER(location) LIKE LOWER(?))"
    )
    params.extend([f"%{search}%", f"%{search}%", f"%{search}%"])

  query += " ORDER BY id ASC"
  raw_assets = conn.execute(query, params).fetchall()
  conn.close()

  assets = []
  for row in raw_assets:
    item = dict(row)
    qr_data = f"{get_base_url()}/wh/asset/{item['id']}"
    img = qrcode.make(qr_data)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    item["qr_code"] = base64.b64encode(buf.getvalue()).decode("utf-8")
    assets.append(item)

  current_update_date = get_audit_update_date()

  return render_template(
      "wh_label_batch.html",
      assets=assets,
      categories=categories,
      selected_category=category,
      search_query=search,
      current_update_date=current_update_date,
  )


@app.route("/wh/export/excel")
@login_required
@role_required("WH", "Admin", "User")
def export_wh_excel():
  conn = get_db_connection()
  df = pd.read_sql_query(
      """
        SELECT 
            asset_tag AS 'Tag Aset W/H',
            name AS 'Nama Barang / Rak / Box',
            category AS 'Kategori',
            location AS 'Lokasi',
            serial_number AS 'Dimensi / Serial Number',
            unit_qty AS 'Total Unit',
            ok_qty AS 'Unit OK',
            maker AS 'Maker / Supplier',
            purchase_date AS 'Tgl / PO Beli',
            status AS 'Status',
            notes AS 'Remark / Catatan'
        FROM assets_wh
        ORDER BY id ASC
    """,
      conn,
  )
  conn.close()

  output = io.BytesIO()
  with pd.ExcelWriter(output, engine="openpyxl") as writer:
    df.to_excel(writer, sheet_name="Data Asset Warehouse", index=False)
    ws = writer.sheets["Data Asset Warehouse"]
    ws.auto_filter.ref = ws.dimensions
    ws.freeze_panes = "A2"

    header_fill = PatternFill(
        start_color="6B21A8", end_color="6B21A8", fill_type="solid"
    )
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    for col_num in range(1, ws.max_column + 1):
      cell = ws.cell(row=1, column=col_num)
      cell.fill = header_fill
      cell.font = header_font
      cell.alignment = Alignment(horizontal="center", vertical="center")

    for col in ws.columns:
      max_len = max(len(str(cell.value or "")) for cell in col)
      ws.column_dimensions[get_column_letter(col[0].column)].width = max(
          max_len + 4, 12
      )

  output.seek(0)
  return send_file(
      output,
      mimetype=(
          "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
      ),
      as_attachment=True,
      download_name="Data_Asset_Warehouse_PT_SWD.xlsx",
  )


# =========================================================================
# MODUL ASSET QUALITY CONTROL (QC)
# =========================================================================
@app.route("/qc")
@login_required
@role_required("QC", "Admin", "User")
def index_qc():
  conn = get_db_connection()
  assets = conn.execute("SELECT * FROM assets_qc ORDER BY id ASC").fetchall()

  total_qc = len(assets)
  ok_count = sum(
      1 for a in assets if (a["status"] or "").upper() in ["OK", "PAKAI"]
  )
  ng_count = sum(
      1
      for a in assets
      if (a["status"] or "").upper() in ["NG", "RUSAK", "DISPOSAL"]
  )
  repair_count = sum(
      1
      for a in assets
      if (a["status"] or "").upper() in ["REPAIR", "OFF", "PERBAIKAN"]
  )
  total_amount = sum(float(a["amount"] or 0) for a in assets)

  categories = conn.execute("""
        SELECT DISTINCT TRIM(category) as category 
        FROM assets_qc 
        WHERE category IS NOT NULL AND TRIM(category) != '' 
        ORDER BY TRIM(category) ASC
    """).fetchall()
  conn.close()

  return render_template(
      "qc_index.html",
      assets=assets,
      total_qc=total_qc,
      ok_count=ok_count,
      ng_count=ng_count,
      repair_count=repair_count,
      total_amount=total_amount,
      categories=categories,
  )


@app.route("/qc/import", methods=["POST"])
@login_required
@role_required("QC", "Admin")
def import_qc_excel():
  file = request.files.get("excel_file")
  if not file or file.filename == "":
    flash("Pilih file Excel Asset QC terlebih dahulu!", "warning")
    return redirect(url_for("index_qc"))

  try:
    xls = pd.ExcelFile(file)
    sheet_target = (
        "Asset Quality Control Y2025"
        if "Asset Quality Control Y2025" in xls.sheet_names
        else xls.sheet_names[0]
    )
    df = pd.read_excel(xls, sheet_name=sheet_target, header=None, skiprows=5)

    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute("DELETE FROM assets_qc")
    cursor.execute("DELETE FROM sqlite_sequence WHERE name='assets_qc'")

    imported_count = 0

    for idx, row in df.iterrows():
      raw_no = str(row[0]).strip() if pd.notna(row[0]) else ""
      item_name = str(row[1]).strip() if pd.notna(row[1]) else ""

      if not item_name or item_name.lower() in [
          "nan",
          "item",
          "akan disposal",
          "disposal",
          "asset baru",
          "highlight remark :",
      ]:
        continue
      if not raw_no or not raw_no.replace(".", "").isdigit():
        continue

      no_urut = int(float(raw_no))
      tag = f"QC-{no_urut:03d}"

      location = (
          str(row[2]).strip()
          if pd.notna(row[2]) and str(row[2]).strip() != "nan"
          else "QC"
      )
      serial_no = (
          str(row[3]).strip()
          if pd.notna(row[3]) and str(row[3]).strip() != "nan"
          else "-"
      )
      if serial_no.endswith(".0"):
        serial_no = serial_no[:-2]

      model_spec = (
          str(row[4]).strip()
          if pd.notna(row[4]) and str(row[4]).strip() != "nan"
          else "-"
      )

      try:
        unit_qty = int(float(row[5])) if pd.notna(row[5]) else 1
      except Exception:
        unit_qty = 1

      purch_raw = row[6]
      if pd.notna(purch_raw) and str(purch_raw).strip() not in ["-", "nan"]:
        try:
          purch_date = pd.to_datetime(purch_raw).strftime("%Y-%m-%d")
        except Exception:
          purch_date = str(purch_raw).split()[0].strip()
      else:
        purch_date = "-"

      maker = (
          str(row[7]).strip()
          if pd.notna(row[7]) and str(row[7]).strip() != "nan"
          else "-"
      )

      try:
        amount = (
            float(row[8])
            if pd.notna(row[8]) and str(row[8]).strip() not in ["-", "nan"]
            else 0
        )
      except Exception:
        amount = 0

      # Deteksi otomatis posisi kolom Remark & blok bulan terakhir (kolom 57 di format 2026, kolom 29 di format 2025)
      remark_idx = (
          57 if len(row) > 57 else (29 if len(row) > 29 else len(row) - 1)
      )
      k_pakai_idx = remark_idx - 4
      k_ng_idx = remark_idx - 3
      k_off_idx = remark_idx - 2
      k_rep_idx = remark_idx - 1

      k_pakai = (
          str(row[k_pakai_idx]).strip().upper()
          if len(row) > k_pakai_idx and pd.notna(row[k_pakai_idx])
          else ""
      )
      k_ng = (
          str(row[k_ng_idx]).strip().upper()
          if len(row) > k_ng_idx and pd.notna(row[k_ng_idx])
          else ""
      )
      k_off = (
          str(row[k_off_idx]).strip().upper()
          if len(row) > k_off_idx and pd.notna(row[k_off_idx])
          else ""
      )
      k_rep = (
          str(row[k_rep_idx]).strip().upper()
          if len(row) > k_rep_idx and pd.notna(row[k_rep_idx])
          else ""
      )
      remark = (
          str(row[remark_idx]).strip()
          if len(row) > remark_idx
          and pd.notna(row[remark_idx])
          and str(row[remark_idx]).strip().lower() != "nan"
          else ""
      )

      remark_upper = remark.upper()
      if (
          k_ng not in ["", "-", "NAN"]
          or "DISPOSAL" in remark_upper
          or remark_upper.startswith("NG")
          or "MATI" in remark_upper
      ):
        status = "NG"
      elif k_rep not in ["", "-", "NAN"] or "REPAIR" in remark_upper:
        status = "Repair"
      elif k_off not in ["", "-", "NAN"] or "TIDAK DI PAKAI" in remark_upper:
        status = "OFF"
      else:
        status = "OK"

      upper_name = item_name.upper()
      if any(k in upper_name for k in ["TIMBANGAN", "WEIGHT", "BALANCE"]):
        category = "Timbangan & Digital Weight"
      elif any(
          k in upper_name
          for k in [
              "CALIPER",
              "GAUGE",
              "MICROMETER",
              "VMM",
              "SPECTRO",
              "THERMOMETER",
              "ANALYZER",
          ]
      ):
        category = "Alat Ukur & Kalibrasi"
      elif "JIG" in upper_name:
        category = "Jig Check QC"
      elif "SCANNER" in upper_name:
        category = "Barcode Scanner"
      else:
        category = "Peralatan QC"

      cursor.execute(
          """
                INSERT OR IGNORE INTO assets_qc 
                (asset_tag, name, category, location, serial_number, model_spec, unit_qty, purchase_date, maker, amount, status, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
          (
              tag,
              item_name,
              category,
              location,
              serial_no,
              model_spec,
              unit_qty,
              purch_date,
              maker,
              amount,
              status,
              remark,
          ),
      )
      imported_count += 1

    conn.commit()
    conn.close()
    flash(
        f"🎉 Berhasil mengimpor {imported_count} data Asset Quality Control"
        " (QC)!",
        "success",
    )
  except Exception as e:
    flash(f"❌ Gagal membaca Excel Asset QC: {str(e)}", "danger")

  return redirect(url_for("index_qc"))


@app.route("/qc/add", methods=["GET", "POST"])
@login_required
@role_required("QC", "Admin")
def add_qc():
  if request.method == "POST":
    conn = get_db_connection()
    try:
      conn.execute(
          """
                INSERT INTO assets_qc 
                (asset_tag, name, category, location, serial_number, model_spec, unit_qty, purchase_date, maker, amount, status, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
          (
              request.form["asset_tag"].strip(),
              request.form["name"].strip(),
              request.form["category"].strip(),
              request.form["location"].strip(),
              request.form.get("serial_number", "-").strip(),
              request.form.get("model_spec", "-").strip(),
              int(request.form.get("unit_qty", 1) or 1),
              request.form.get("purchase_date", "-").strip(),
              request.form.get("maker", "-").strip(),
              float(request.form.get("amount", 0) or 0),
              request.form.get("status", "OK"),
              request.form.get("notes", "").strip(),
          ),
      )
      conn.commit()
      flash("✨ Data Asset QC berhasil ditambahkan!", "success")
      return redirect(url_for("index_qc"))
    except sqlite3.IntegrityError:
      flash("⚠️ No Asset / Tag QC sudah terdaftar!", "danger")
    finally:
      conn.close()
  return render_template("qc_form.html", asset=None)


@app.route("/qc/edit/<int:id>", methods=["GET", "POST"])
@login_required
@role_required("QC", "Admin")
def edit_qc(id):
  conn = get_db_connection()
  asset = conn.execute("SELECT * FROM assets_qc WHERE id = ?", (id,)).fetchone()
  if not asset:
    conn.close()
    flash("Asset QC tidak ditemukan!", "danger")
    return redirect(url_for("index_qc"))

  if request.method == "POST":
    conn.execute(
        """
            UPDATE assets_qc SET
                asset_tag = ?, name = ?, category = ?, location = ?,
                serial_number = ?, model_spec = ?, unit_qty = ?,
                purchase_date = ?, maker = ?, amount = ?, status = ?, notes = ?
            WHERE id = ?
            """,
        (
            request.form["asset_tag"].strip(),
            request.form["name"].strip(),
            request.form["category"].strip(),
            request.form["location"].strip(),
            request.form.get("serial_number", "-").strip(),
            request.form.get("model_spec", "-").strip(),
            int(request.form.get("unit_qty", 1) or 1),
            request.form.get("purchase_date", "-").strip(),
            request.form.get("maker", "-").strip(),
            float(request.form.get("amount", 0) or 0),
            request.form.get("status", "OK"),
            request.form.get("notes", "").strip(),
            id,
        ),
    )
    conn.commit()
    conn.close()
    flash("✏️ Data Asset QC berhasil diperbarui!", "success")
    return redirect(url_for("index_qc"))

  conn.close()
  return render_template("qc_form.html", asset=asset)


@app.route("/qc/delete/<int:id>", methods=["POST", "GET"])
@login_required
@role_required("QC", "Admin")
def delete_qc(id):
  conn = get_db_connection()
  conn.execute("DELETE FROM assets_qc WHERE id = ?", (id,))
  conn.commit()
  conn.close()
  flash("🗑️ Data Asset QC berhasil dihapus.", "info")
  return redirect(url_for("index_qc"))


@app.route("/qc/asset/<int:id>")
def asset_detail_qc(id):
  conn = get_db_connection()
  asset = conn.execute("SELECT * FROM assets_qc WHERE id = ?", (id,)).fetchone()
  conn.close()

  if not asset:
    flash("Asset QC tidak ditemukan!", "danger")
    return redirect(url_for("index_qc"))

  qr_data = f"{get_base_url()}/qc/asset/{asset['id']}"
  img = qrcode.make(qr_data)
  buf = io.BytesIO()
  img.save(buf, format="PNG")
  qr_code_base64 = base64.b64encode(buf.getvalue()).decode("utf-8")

  current_update_date = get_audit_update_date()

  return render_template(
      "qc_asset_detail.html",
      asset=asset,
      qr_code=qr_code_base64,
      current_update_date=current_update_date,
  )


@app.route("/qc/labels/batch")
@login_required
@role_required("QC", "Admin")
def qc_labels_batch():
  category = request.args.get("category", "").strip()
  search = request.args.get("search", "").strip()

  conn = get_db_connection()
  categories = conn.execute("""
        SELECT DISTINCT TRIM(category) as category 
        FROM assets_qc 
        WHERE category IS NOT NULL AND TRIM(category) != '' 
        ORDER BY TRIM(category) ASC
    """).fetchall()

  query = "SELECT * FROM assets_qc WHERE 1=1"
  params = []

  if category:
    query += " AND LOWER(TRIM(category)) = LOWER(TRIM(?))"
    params.append(category)

  if search:
    query += (
        " AND (LOWER(name) LIKE LOWER(?) OR LOWER(asset_tag) LIKE LOWER(?) OR"
        " LOWER(location) LIKE LOWER(?))"
    )
    params.extend([f"%{search}%", f"%{search}%", f"%{search}%"])

  query += " ORDER BY id ASC"
  raw_assets = conn.execute(query, params).fetchall()
  conn.close()

  assets = []
  for row in raw_assets:
    item = dict(row)
    qr_data = f"{get_base_url()}/qc/asset/{item['id']}"
    img = qrcode.make(qr_data)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    item["qr_code"] = base64.b64encode(buf.getvalue()).decode("utf-8")
    assets.append(item)

  current_update_date = get_audit_update_date()

  return render_template(
      "qc_label_batch.html",
      assets=assets,
      categories=categories,
      selected_category=category,
      search_query=search,
      current_update_date=current_update_date,
  )


# =========================================================================
# MODUL ASSET INJECTION (INJ)
# =========================================================================
INJ_DEFAULT_CATEGORIES = [
    "MAINTENANCE",
    "WH RESIN",
    "Molding",
    "INJECTION",
    "ASSY",
    "OFFICE",
]


def get_inj_categories(conn):
  rows = conn.execute("""
        SELECT DISTINCT TRIM(category) as category
        FROM assets_injection
        WHERE category IS NOT NULL AND TRIM(category) != ''
        ORDER BY TRIM(category) ASC
    """).fetchall()
  db_cats = [
      "MAINTENANCE" if r["category"].strip().upper() == "MAINTENACE" else r["category"].strip()
      for r in rows
  ]
  merged = list(INJ_DEFAULT_CATEGORIES)
  for c in db_cats:
    if c not in merged:
      merged.append(c)
  return merged


def parse_inj_amount(val):
  if val is None or (isinstance(val, float) and pd.isna(val)):
    return 0.0
  s = str(val).strip()
  if s in ["", "-", "nan", "NaN", "None"]:
    return 0.0
  # Bersihkan format mata uang Indonesia seperti "Rp 27.500.000"
  if "rp" in s.lower():
    s = re.sub(r"[^0-9,]", "", s).replace(",", ".")
  else:
    s = re.sub(r"[^0-9.-]", "", s)
  try:
    return float(s) if s else 0.0
  except Exception:
    return 0.0


def parse_inj_purch_date(val):
  if val is None or (isinstance(val, float) and pd.isna(val)):
    return "-"
  s = str(val).strip()
  if s in ["", "-", "nan", "NaN", "None"]:
    return "-"
  if s.endswith(".0"):
    s = s[:-2]
  if " " in s:
    s = s.split()[0]
  if len(s) == 8 and s.isdigit():
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
  if len(s) == 6 and s.isdigit():
    return f"{s[:4]}-{s[4:6]}"
  return s


@app.route("/injection")
@login_required
@role_required("INJ", "Admin", "User")
def index_inj():
  conn = get_db_connection()
  assets = conn.execute(
      "SELECT * FROM assets_injection ORDER BY id ASC"
  ).fetchall()

  total_inj = len(assets)
  total_units = sum(int(a["unit_qty"] or 1) for a in assets)
  ok_count = sum(
      1 for a in assets if (a["status"] or "").upper() in ["OK", "0K", "PAKAI"]
  )
  ng_count = sum(
      1
      for a in assets
      if (a["status"] or "").upper() in ["NG", "RUSAK", "DISPOSAL"]
  )
  repair_count = sum(
      1
      for a in assets
      if (a["status"] or "").upper() in ["REPAIR", "OFF", "PERBAIKAN"]
  )
  total_amount = sum(float(a["amount"] or 0) for a in assets)

  categories = conn.execute("""
        SELECT DISTINCT TRIM(category) as category 
        FROM assets_injection 
        WHERE category IS NOT NULL AND TRIM(category) != '' 
        ORDER BY TRIM(category) ASC
    """).fetchall()
  conn.close()

  return render_template(
      "inj_index.html",
      assets=assets,
      total_inj=total_inj,
      total_units=total_units,
      ok_count=ok_count,
      ng_count=ng_count,
      repair_count=repair_count,
      total_amount=total_amount,
      categories=categories,
  )


@app.route("/injection/import", methods=["POST"])
@login_required
@role_required("INJ", "Admin")
def import_inj_excel():
  file = request.files.get("excel_file")
  if not file or file.filename == "":
    flash("Pilih file Excel Asset Injection terlebih dahulu!", "warning")
    return redirect(url_for("index_inj"))

  try:
    xls = pd.ExcelFile(file)
    sheet_target = next(
        (s for s in xls.sheet_names if "Fixed Asset Inventory" in s),
        xls.sheet_names[0],
    )
    # Header berada di baris ke-4 (index 3), data mulai baris ke-5 (skiprows=4)
    df = pd.read_excel(xls, sheet_name=sheet_target, header=None, skiprows=4)

    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute("DELETE FROM assets_injection")
    cursor.execute("DELETE FROM sqlite_sequence WHERE name='assets_injection'")

    used_tags = set()
    imported_count = 0
    total_unit_count = 0

    for idx, row in df.iterrows():
      col0 = str(row[0]).strip() if pd.notna(row[0]) else ""
      col1 = str(row[1]).strip() if pd.notna(row[1]) else ""

      if col0.lower() in ["note", "red", "yellow", "green", "no asset"]:
        if col0.lower() == "no asset":
          continue
        break
      if not col1 or col1.lower() == "nan":
        continue

      # Kolom 0: No asset -> INJ-001 .. INJ-149
      if col0.endswith(".0"):
        col0 = col0[:-2]
      clean_no = (
          col0.zfill(3)
          if col0.isdigit()
          else (col0 if col0 else f"{imported_count + 1:03d}")
      )
      base_tag = clean_no if clean_no.upper().startswith("INJ-") else f"INJ-{clean_no}"
      tag = base_tag
      suffix = 2
      while tag in used_tags:
        tag = f"{base_tag}-{suffix}"
        suffix += 1
      used_tags.add(tag)

      # Kolom 2: Kategori (MAINTENANCE, WH RESIN, Molding, INJECTION, ASSY, OFFICE)
      raw_cat = (
          str(row[2]).strip()
          if len(row) > 2 and pd.notna(row[2]) and str(row[2]).strip() != "nan"
          else "MAINTENANCE"
      )
      category = "MAINTENANCE" if raw_cat.upper() == "MAINTENACE" else raw_cat

      # Kolom 3: Serial number -> model_spec
      spek = (
          str(row[3]).strip()
          if len(row) > 3 and pd.notna(row[3]) and str(row[3]).strip() != "nan"
          else "-"
      )

      # Kolom 4: Maker
      maker = (
          str(row[4]).strip()
          if len(row) > 4 and pd.notna(row[4]) and str(row[4]).strip() != "nan"
          else "-"
      )

      # Kolom 5: Lokasi
      location = (
          str(row[5]).strip()
          if len(row) > 5 and pd.notna(row[5]) and str(row[5]).strip() != "nan"
          else "INJECTION"
      )

      # Kolom 6: Purch order -> purchase_date
      purch_date = parse_inj_purch_date(row[6] if len(row) > 6 else None)

      # Kolom 7: Amount
      amount = parse_inj_amount(row[7] if len(row) > 7 else 0)

      # Kolom 8: Kondisi 2026 (OK, 0K, NG, OFF)
      kondisi_raw = (
          str(row[8]).strip().upper()
          if len(row) > 8 and pd.notna(row[8]) and str(row[8]).strip() != "nan"
          else "OK"
      )
      if kondisi_raw in ["OK", "0K", "PAKAI"]:
        status = "OK"
      elif kondisi_raw in ["NG", "RUSAK", "DISPOSAL"]:
        status = "NG"
      elif kondisi_raw in ["OFF", "REPAIR", "PERBAIKAN"]:
        status = "OFF"
      else:
        status = kondisi_raw or "OK"

      # Kolom 9: STATUS kepemilikan/keterangan (SWD, DISPOSAL, SWD (SECOND), MODIFIKASI LINE MC 10)
      status_ket = (
          str(row[9]).strip()
          if len(row) > 9 and pd.notna(row[9]) and str(row[9]).strip() != "nan"
          else "SWD"
      )
      if "DISPOSAL" in status_ket.upper():
        status = "NG"

      # Kolom 10: Unit -> unit_qty
      try:
        unit_qty = int(float(row[10])) if len(row) > 10 and pd.notna(row[10]) else 1
        if unit_qty < 1:
          unit_qty = 1
      except Exception:
        unit_qty = 1

      cursor.execute(
          """
                INSERT OR IGNORE INTO assets_injection
                (asset_tag, name, category, location, model_spec, unit_qty, purchase_date, maker, amount, status, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
          (
              tag,
              col1,
              category,
              location,
              spek,
              unit_qty,
              purch_date,
              maker,
              amount,
              status,
              status_ket,
          ),
      )
      imported_count += 1
      total_unit_count += unit_qty

    conn.commit()
    conn.close()
    flash(
        f"🎉 Berhasil mengimpor {imported_count} master data ({total_unit_count} total unit) Asset Injection!",
        "success",
    )
  except Exception as e:
    flash(f"❌ Gagal membaca Excel Asset Injection: {str(e)}", "danger")

  return redirect(url_for("index_inj"))


@app.route("/injection/add", methods=["GET", "POST"])
@login_required
@role_required("INJ", "Admin")
def add_inj():
  conn = get_db_connection()
  categories = get_inj_categories(conn)

  if request.method == "POST":
    base_tag = request.form["asset_tag"].strip()
    name = request.form["name"].strip()
    category = request.form["category"].strip()
    if category.upper() == "MAINTENACE":
      category = "MAINTENANCE"
    location = request.form["location"].strip()
    model_spec = request.form.get("model_spec", "-").strip() or "-"
    try:
      unit_qty = max(1, int(request.form.get("unit_qty", 1) or 1))
    except Exception:
      unit_qty = 1
    split_qr = request.form.get("split_qr") == "1"
    purchase_date = request.form.get("purchase_date", "-").strip() or "-"
    maker = request.form.get("maker", "-").strip() or "-"
    amount = parse_inj_amount(request.form.get("amount", 0))
    status = request.form.get("status", "OK").strip()
    notes = request.form.get("notes", "SWD").strip() or "SWD"

    try:
      if unit_qty > 1 and split_qr:
        # Pecah otomatis menjadi tag unik per unit (misal INJ-RAK-001 .. INJ-RAK-010)
        pad = max(3, len(str(unit_qty)))
        for idx in range(1, unit_qty + 1):
          item_tag = f"{base_tag}-{str(idx).zfill(pad)}"
          item_note = f"{notes} | Unit {idx}/{unit_qty}" if notes else f"Unit {idx}/{unit_qty}"
          conn.execute(
              """
                    INSERT INTO assets_injection
                    (asset_tag, name, category, location, model_spec, unit_qty, purchase_date, maker, amount, status, notes)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
              (
                  item_tag,
                  name,
                  category,
                  location,
                  model_spec,
                  1,
                  purchase_date,
                  maker,
                  amount,
                  status,
                  item_note,
              ),
          )
        conn.commit()
        flash(
            f"✨ Berhasil menambahkan {unit_qty} unit terpisah ({base_tag}-{str(1).zfill(pad)} s/d {base_tag}-{str(unit_qty).zfill(pad)}) dengan QR unik masing-masing!",
            "success",
        )
      else:
        conn.execute(
            """
                  INSERT INTO assets_injection
                  (asset_tag, name, category, location, model_spec, unit_qty, purchase_date, maker, amount, status, notes)
                  VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                  """,
            (
                base_tag,
                name,
                category,
                location,
                model_spec,
                unit_qty,
                purchase_date,
                maker,
                amount,
                status,
                notes,
            ),
        )
        conn.commit()
        flash("✨ Data Asset Injection berhasil ditambahkan!", "success")
      conn.close()
      return redirect(url_for("index_inj"))
    except sqlite3.IntegrityError:
      conn.rollback()
      flash("⚠️ No Asset Injection sudah terdaftar (duplikat tag)!", "danger")

  conn.close()
  return render_template("inj_form.html", asset=None, categories=categories)


@app.route("/injection/edit/<int:id>", methods=["GET", "POST"])
@login_required
@role_required("INJ", "Admin")
def edit_inj(id):
  conn = get_db_connection()
  asset = conn.execute(
      "SELECT * FROM assets_injection WHERE id = ?", (id,)
  ).fetchone()
  if not asset:
    conn.close()
    flash("Asset Injection tidak ditemukan!", "danger")
    return redirect(url_for("index_inj"))

  categories = get_inj_categories(conn)

  if request.method == "POST":
    category = request.form["category"].strip()
    if category.upper() == "MAINTENACE":
      category = "MAINTENANCE"
    try:
      unit_qty = max(1, int(request.form.get("unit_qty", 1) or 1))
    except Exception:
      unit_qty = 1

    try:
      conn.execute(
          """
              UPDATE assets_injection SET
                  asset_tag = ?, name = ?, category = ?, location = ?,
                  model_spec = ?, unit_qty = ?, purchase_date = ?,
                  maker = ?, amount = ?, status = ?, notes = ?
              WHERE id = ?
              """,
          (
              request.form["asset_tag"].strip(),
              request.form["name"].strip(),
              category,
              request.form["location"].strip(),
              request.form.get("model_spec", "-").strip() or "-",
              unit_qty,
              request.form.get("purchase_date", "-").strip() or "-",
              request.form.get("maker", "-").strip() or "-",
              parse_inj_amount(request.form.get("amount", 0)),
              request.form.get("status", "OK").strip(),
              request.form.get("notes", "SWD").strip() or "SWD",
              id,
          ),
      )
      conn.commit()
      conn.close()
      flash("✏️ Data Asset Injection berhasil diperbarui!", "success")
      return redirect(url_for("index_inj"))
    except sqlite3.IntegrityError:
      conn.rollback()
      flash("⚠️ No Asset Injection sudah digunakan oleh aset lain!", "danger")

  conn.close()
  return render_template("inj_form.html", asset=asset, categories=categories)


@app.route("/injection/delete/<int:id>", methods=["POST", "GET"])
@login_required
@role_required("INJ", "Admin")
def delete_inj(id):
  conn = get_db_connection()
  conn.execute("DELETE FROM assets_injection WHERE id = ?", (id,))
  conn.commit()
  conn.close()
  flash("🗑️ Data Asset Injection berhasil dihapus.", "info")
  return redirect(url_for("index_inj"))


@app.route("/injection/asset/<int:id>")
def asset_detail_inj(id):
  conn = get_db_connection()
  asset = conn.execute(
      "SELECT * FROM assets_injection WHERE id = ?", (id,)
  ).fetchone()
  conn.close()

  if not asset:
    flash("Asset Injection tidak ditemukan!", "danger")
    return redirect(url_for("index_inj"))

  qr_data = f"{get_base_url()}/injection/asset/{asset['id']}"
  img = qrcode.make(qr_data)
  buf = io.BytesIO()
  img.save(buf, format="PNG")
  qr_code_base64 = base64.b64encode(buf.getvalue()).decode("utf-8")

  current_update_date = get_audit_update_date()

  return render_template(
      "inj_asset_detail.html",
      asset=asset,
      qr_code=qr_code_base64,
      current_update_date=current_update_date,
  )


@app.route("/injection/labels/batch")
@login_required
@role_required("INJ", "Admin")
def inj_labels_batch():
  category = request.args.get("category", "").strip()
  search = request.args.get("search", "").strip()

  conn = get_db_connection()
  categories = conn.execute("""
        SELECT DISTINCT TRIM(category) as category 
        FROM assets_injection 
        WHERE category IS NOT NULL AND TRIM(category) != '' 
        ORDER BY TRIM(category) ASC
    """).fetchall()

  query = "SELECT * FROM assets_injection WHERE 1=1"
  params = []

  if category:
    query += " AND LOWER(TRIM(category)) = LOWER(TRIM(?))"
    params.append(category)

  if search:
    query += (
        " AND (LOWER(name) LIKE LOWER(?) OR LOWER(asset_tag) LIKE LOWER(?) OR"
        " LOWER(model_spec) LIKE LOWER(?) OR LOWER(location) LIKE LOWER(?))"
    )
    params.extend([f"%{search}%", f"%{search}%", f"%{search}%", f"%{search}%"])

  query += " ORDER BY id ASC"
  raw_assets = conn.execute(query, params).fetchall()
  conn.close()

  assets = []
  for row in raw_assets:
    base_item = dict(row)
    qty = max(1, int(base_item.get("unit_qty") or 1))
    qr_data = f"{get_base_url()}/injection/asset/{base_item['id']}"
    img = qrcode.make(qr_data)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    qr_b64 = base64.b64encode(buf.getvalue()).decode("utf-8")

    # Jika unit_qty > 1, otomatis cetak stiker sejumlah Qty dengan penanda Unit 1/N .. N/N
    for u in range(1, qty + 1):
      item = dict(base_item)
      item["qr_code"] = qr_b64
      item["unit_seq"] = f"Unit {u}/{qty}" if qty > 1 else "Unit 1/1"
      assets.append(item)

  current_update_date = get_audit_update_date()

  return render_template(
      "inj_label_batch.html",
      assets=assets,
      categories=categories,
      selected_category=category,
      search_query=search,
      current_update_date=current_update_date,
  )

# =========================================================================
# MODUL AUDITOR & STOCK OPNAME QR (LINTAS 6 DEPARTEMEN)
# =========================================================================

DOMAIN_TABLE_MAP = {
    "IT": {
        "table": "assets",
        "detail_endpoint": "asset_detail",
        "used_status": "In Use",
        "avail_status": "Available",
        "disp_status": "Damaged",
    },
    "GA": {
        "table": "assets_ga",
        "detail_endpoint": "asset_detail_ga",
        "used_status": "In Use",
        "avail_status": "Available",
        "disp_status": "Damaged",
    },
    "DMS": {
        "table": "assets_dms",
        "detail_endpoint": "asset_detail_dms",
        "used_status": "OK",
        "avail_status": "OFF",
        "disp_status": "NG",
    },
    "WH": {
        "table": "assets_wh",
        "detail_endpoint": "asset_detail_wh",
        "used_status": "OK",
        "avail_status": "OFF",
        "disp_status": "NG",
    },
    "QC": {
        "table": "assets_qc",
        "detail_endpoint": "asset_detail_qc",
        "used_status": "OK",
        "avail_status": "OFF",
        "disp_status": "NG",
    },
    "INJ": {
        "table": "assets_injection",
        "detail_endpoint": "asset_detail_inj",
        "used_status": "OK",
        "avail_status": "OFF",
        "disp_status": "NG",
    },
}


@app.route("/audit/submit", methods=["POST"])
@login_required
@role_required("Auditor", "Admin")
def submit_quick_audit():
  domain = request.form.get("domain", "").strip().upper()
  asset_id = request.form.get("asset_id", type=int)
  audit_result = request.form.get(
      "audit_result", ""
  ).strip()  # Used / Available / Disposal
  location_checked = request.form.get("location_checked", "").strip()
  notes = request.form.get("notes", "").strip()
  sync_status = request.form.get("sync_status") == "1"

  if domain not in DOMAIN_TABLE_MAP or not asset_id:
    flash("Data aset audit tidak valid!", "danger")
    return redirect(url_for("audit_dashboard"))

  if audit_result not in ["Used", "Available", "Disposal"]:
    flash(
        "Pilih hasil audit (Used, Available, atau Disposal) terlebih dahulu!",
        "warning",
    )
    return redirect(
        url_for(DOMAIN_TABLE_MAP[domain]["detail_endpoint"], id=asset_id)
    )

  cfg = DOMAIN_TABLE_MAP[domain]
  table_name = cfg["table"]
  audit_period = get_audit_update_date()

  conn = get_db_connection()
  asset = conn.execute(
      f"SELECT * FROM {table_name} WHERE id = ?", (asset_id,)
  ).fetchone()

  if not asset:
    conn.close()
    flash("Aset tidak ditemukan di database!", "danger")
    return redirect(url_for("audit_dashboard"))

  # Cek apakah sudah pernah diaudit pada periode yang sama -> update jika sudah, insert jika baru
  existing = conn.execute(
      """
        SELECT id FROM audit_logs 
        WHERE audit_period = ? AND domain = ? AND asset_id = ?
        """,
      (audit_period, domain, asset_id),
  ).fetchone()

  now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
  loc_final = location_checked or (asset["location"] or "-")

  if existing:
    conn.execute(
        """
            UPDATE audit_logs
            SET audit_result = ?, location_checked = ?, notes = ?, auditor_name = ?, audited_at = ?
            WHERE id = ?
            """,
        (
            audit_result,
            loc_final,
            notes,
            current_user.username,
            now_str,
            existing["id"],
        ),
    )
  else:
    conn.execute(
        """
            INSERT INTO audit_logs (audit_period, domain, asset_id, asset_tag, asset_name, audit_result, location_checked, notes, auditor_name, audited_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
        (
            audit_period,
            domain,
            asset_id,
            asset["asset_tag"],
            asset["name"],
            audit_result,
            loc_final,
            notes,
            current_user.username,
            now_str,
        ),
    )

  # Sinkronkan status fisik ke tabel master aset departemen jika dicentang
  if sync_status:
    if audit_result == "Used":
      new_db_status = cfg["used_status"]
    elif audit_result == "Available":
      new_db_status = cfg["avail_status"]
    else:
      new_db_status = cfg["disp_status"]

    audit_tag_note = (
        f"[Audit {audit_period}: {audit_result} oleh {current_user.username}]"
    )
    if notes:
      audit_tag_note += f" {notes}"

    if location_checked:
      conn.execute(
          f"UPDATE {table_name} SET status = ?, location = ?, notes = ? WHERE"
          " id = ?",
          (new_db_status, location_checked, audit_tag_note, asset_id),
      )
    else:
      conn.execute(
          f"UPDATE {table_name} SET status = ?, notes = ? WHERE id = ?",
          (new_db_status, audit_tag_note, asset_id),
      )

    if domain == "IT":
      conn.execute(
          """
                INSERT INTO asset_logs (asset_id, action, notes)
                VALUES (?, ?, ?)
                """,
          (
              asset_id,
              f"Audit ({audit_result})",
              f"Stock Opname oleh {current_user.username}: {notes or audit_result}",
          ),
      )
    elif domain == "GA":
      conn.execute(
          """
                INSERT INTO asset_logs_ga (asset_ga_id, action, notes)
                VALUES (?, ?, ?)
                """,
          (
              asset_id,
              f"Audit ({audit_result})",
              f"Stock Opname oleh {current_user.username}: {notes or audit_result}",
          ),
      )

  conn.commit()
  conn.close()

  flash(
      f"✅ Hasil Audit [{asset['asset_tag']}] disimpan sebagai '{audit_result}'!",
      "success",
  )
  return redirect(url_for(cfg["detail_endpoint"], id=asset_id))


@app.route("/audit")
@login_required
@role_required("Auditor", "IT", "Admin")
def audit_dashboard():
  selected_period = request.args.get("period", get_audit_update_date()).strip()
  domain_filter = request.args.get("domain", "").strip().upper()
  result_filter = request.args.get("result", "").strip()
  search = request.args.get("search", "").strip()

  conn = get_db_connection()

  # Daftar periode audit yang tersedia
  periods_rows = conn.execute(
      "SELECT DISTINCT audit_period FROM audit_logs ORDER BY audit_period DESC"
  ).fetchall()
  periods = [r["audit_period"] for r in periods_rows]
  default_period = get_audit_update_date()
  if default_period not in periods:
    periods.insert(0, default_period)

  # Hitung progres audit per departemen
  dept_progress = []
  total_master_all = 0
  total_scanned_all = 0

  dept_labels_map = {
      "IT": "Asset IT",
      "GA": "General Asset (GA)",
      "DMS": "Asset DMS",
      "WH": "Warehouse (W/H)",
      "QC": "Quality Control (QC)",
      "INJ": "Injection (INJ)",
  }

  for dom, cfg in DOMAIN_TABLE_MAP.items():
    tot_master = conn.execute(
        f"SELECT COUNT(*) FROM {cfg['table']}"
    ).fetchone()[0]
    tot_scanned = conn.execute(
        "SELECT COUNT(*) FROM audit_logs WHERE audit_period = ? AND domain = ?",
        (selected_period, dom),
    ).fetchone()[0]
    pct = round((tot_scanned / tot_master * 100), 1) if tot_master > 0 else 0
    total_master_all += tot_master
    total_scanned_all += tot_scanned
    dept_progress.append({
        "domain": dom,
        "label": dept_labels_map[dom],
        "master": tot_master,
        "scanned": tot_scanned,
        "remaining": max(tot_master - tot_scanned, 0),
        "pct": pct,
    })

  overall_pct = (
      round((total_scanned_all / total_master_all * 100), 1)
      if total_master_all > 0
      else 0
  )

  # Statistik hasil audit pada periode terpilih
  stat_row = conn.execute(
      """
        SELECT 
            COUNT(*) as total,
            SUM(CASE WHEN audit_result = 'Used' THEN 1 ELSE 0 END) as used_cnt,
            SUM(CASE WHEN audit_result = 'Available' THEN 1 ELSE 0 END) as avail_cnt,
            SUM(CASE WHEN audit_result = 'Disposal' THEN 1 ELSE 0 END) as disp_cnt
        FROM audit_logs
        WHERE audit_period = ?
        """,
      (selected_period,),
  ).fetchone()

  # Query daftar hasil scan audit
  query = "SELECT * FROM audit_logs WHERE audit_period = ?"
  params = [selected_period]

  if domain_filter:
    query += " AND domain = ?"
    params.append(domain_filter)
  if result_filter and result_filter != "UNSCANNED":
    query += " AND audit_result = ?"
    params.append(result_filter)
  if search:
    query += (
        " AND (LOWER(asset_tag) LIKE LOWER(?) OR LOWER(asset_name) LIKE"
        " LOWER(?) OR LOWER(location_checked) LIKE LOWER(?))"
    )
    params.extend([f"%{search}%"] * 3)

  query += " ORDER BY audited_at DESC"
  audit_records = conn.execute(query, params).fetchall()

  # Daftar aset yang BELUM ter-scan (Unverified / Missing)
  unscanned_assets = []
  target_domains = [domain_filter] if domain_filter else list(DOMAIN_TABLE_MAP.keys())
  for dom in target_domains:
    cfg = DOMAIN_TABLE_MAP[dom]
    rows = conn.execute(
        f"""
            SELECT m.id, m.asset_tag, m.name, COALESCE(m.location, '-') as location, m.status
            FROM {cfg['table']} m
            WHERE m.id NOT IN (
                SELECT asset_id FROM audit_logs WHERE audit_period = ? AND domain = ?
            )
            ORDER BY m.asset_tag ASC
            """,
        (selected_period, dom),
    ).fetchall()
    for r in rows:
      if search:
        s_low = search.lower()
        if (
            s_low not in (r["asset_tag"] or "").lower()
            and s_low not in (r["name"] or "").lower()
            and s_low not in (r["location"] or "").lower()
        ):
          continue
      unscanned_assets.append({
          "id": r["id"],
          "domain": dom,
          "asset_tag": r["asset_tag"],
          "name": r["name"],
          "location": r["location"],
          "status": r["status"],
          "scan_url": url_for(cfg["detail_endpoint"], id=r["id"]),
      })

  conn.close()

  return render_template(
      "audit_dashboard.html",
      selected_period=selected_period,
      periods=periods,
      dept_progress=dept_progress,
      total_master_all=total_master_all,
      total_scanned_all=total_scanned_all,
      overall_pct=overall_pct,
      used_cnt=stat_row["used_cnt"] or 0,
      avail_cnt=stat_row["avail_cnt"] or 0,
      disp_cnt=stat_row["disp_cnt"] or 0,
      audit_records=audit_records,
      unscanned_assets=unscanned_assets,
      domain_filter=domain_filter,
      result_filter=result_filter,
      search=search,
  )


@app.route("/audit/export/excel")
@login_required
@role_required("Auditor", "IT", "Admin")
def export_audit_excel():
  selected_period = request.args.get("period", get_audit_update_date()).strip()
  conn = get_db_connection()

  df_scanned = pd.read_sql_query(
      """
        SELECT 
            audit_period AS 'Periode Audit',
            domain AS 'Departemen',
            asset_tag AS 'No / Tag Aset',
            asset_name AS 'Nama Barang',
            audit_result AS 'Hasil Audit Fisik',
            location_checked AS 'Lokasi Aktual',
            COALESCE(notes, '-') AS 'Catatan Temuan',
            auditor_name AS 'Nama Auditor',
            audited_at AS 'Waktu Scan'
        FROM audit_logs
        WHERE audit_period = ?
        ORDER BY domain ASC, asset_tag ASC
        """,
      conn,
      params=(selected_period,),
  )

  # Sheet 2: Aset yang belum ter-scan
  unscanned_rows = []
  for dom, cfg in DOMAIN_TABLE_MAP.items():
    rows = conn.execute(
        f"""
            SELECT m.asset_tag, m.name, COALESCE(m.location, '-') as location, m.status
            FROM {cfg['table']} m
            WHERE m.id NOT IN (
                SELECT asset_id FROM audit_logs WHERE audit_period = ? AND domain = ?
            )
            ORDER BY m.asset_tag ASC
            """,
        (selected_period, dom),
    ).fetchall()
    for r in rows:
      unscanned_rows.append({
          "Periode Audit": selected_period,
          "Departemen": dom,
          "No / Tag Aset": r["asset_tag"],
          "Nama Barang": r["name"],
          "Lokasi Terdaftar": r["location"],
          "Status Database": r["status"],
          "Keterangan": "BELUM TER-SCAN / PERLU DITELUSURI",
      })

  df_unscanned = pd.DataFrame(unscanned_rows)
  conn.close()

  output = io.BytesIO()
  with pd.ExcelWriter(output, engine="openpyxl") as writer:
    df_scanned.to_excel(writer, sheet_name="Hasil Audit Ter-Scan", index=False)
    df_unscanned.to_excel(writer, sheet_name="Belum Ter-Scan", index=False)

    header_fill = PatternFill(
        start_color="0F172A", end_color="0F172A", fill_type="solid"
    )
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    for sheetname in writer.sheets:
      ws = writer.sheets[sheetname]
      ws.auto_filter.ref = ws.dimensions
      ws.freeze_panes = "A2"
      for col_num in range(1, ws.max_column + 1):
        cell = ws.cell(row=1, column=col_num)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
      for col in ws.columns:
        max_len = max(len(str(cell.value or "")) for cell in col)
        ws.column_dimensions[get_column_letter(col[0].column)].width = max(
            max_len + 4, 14
        )

  output.seek(0)
  return send_file(
      output,
      mimetype=(
          "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
      ),
      as_attachment=True,
      download_name=f"Laporan_Stock_Opname_Audit_{selected_period}.xlsx",
  )

@app.route("/audit/reset", methods=["POST"])
@login_required
@role_required("Admin")
def reset_audit_period():
  selected_period = request.form.get("period", get_audit_update_date()).strip()
  domain_filter = request.form.get("domain", "").strip().upper()

  conn = get_db_connection()
  if domain_filter and domain_filter in DOMAIN_TABLE_MAP:
    deleted = conn.execute(
        "DELETE FROM audit_logs WHERE audit_period = ? AND domain = ?",
        (selected_period, domain_filter),
    ).rowcount
    msg = (
        f"🔄 Berhasil me-reset {deleted} data hasil scan divisi"
        f" {domain_filter} pada periode {selected_period}!"
    )
  else:
    deleted = conn.execute(
        "DELETE FROM audit_logs WHERE audit_period = ?",
        (selected_period,),
    ).rowcount
    msg = (
        f"🔄 Berhasil me-reset {deleted} data hasil scan simulasi pada"
        f" periode {selected_period}!"
    )

  conn.commit()
  conn.close()
  flash(msg, "warning")
  return redirect(
      url_for("audit_dashboard", period=selected_period, domain=domain_filter)
  )


@app.route("/audit/delete/<int:log_id>", methods=["POST"])
@login_required
@role_required("Admin")
def delete_audit_record(log_id):
  selected_period = request.form.get("period", get_audit_update_date()).strip()
  domain_filter = request.form.get("domain", "").strip().upper()

  conn = get_db_connection()
  conn.execute("DELETE FROM audit_logs WHERE id = ?", (log_id,))
  conn.commit()
  conn.close()

  flash("🗑️ 1 data hasil scan audit berhasil dihapus.", "info")
  return redirect(
      url_for("audit_dashboard", period=selected_period, domain=domain_filter)
  )

@app.context_processor
def inject_audit_checker():

  def get_asset_audit_info(domain, asset_id):
    if not current_user.is_authenticated or current_user.role not in [
        "Auditor",
        "Admin",
        "IT",
    ]:
      return None
    conn = get_db_connection()
    row = conn.execute(
        """
            SELECT audit_result, location_checked, notes, auditor_name, audited_at, audit_period
            FROM audit_logs
            WHERE audit_period = ? AND domain = ? AND asset_id = ?
            ORDER BY audited_at DESC LIMIT 1
            """,
        (get_audit_update_date(), domain.upper(), asset_id),
    ).fetchone()
    conn.close()
    return row

  return dict(get_asset_audit_info=get_asset_audit_info)

# ==================== PO MULTI-ITEM (FORMAT RESMI PT SWD) ====================
PO_CATEGORIES = [
    "Tinta / Toner", "Mouse", "SSD", "Hardisk", "RAM",
    "Kabel LAN", "Kabel / Charger", "Converter", "Sewa Printer", "Jasa / Servis", "Lainnya"
]


@app.route("/it/po")
@login_required
@role_required("IT", "Admin")
def it_po_list():
  month_filter = request.args.get("month", "").strip()  # YYYY-MM
  status_filter = request.args.get("status", "").strip()

  conn = get_db_connection()
  query = "SELECT * FROM po_headers WHERE 1=1"
  params = []

  if month_filter:
    query += " AND strftime('%Y-%m', po_date) = ?"
    params.append(month_filter)
  if status_filter:
    query += " AND status = ?"
    params.append(status_filter)

  query += " ORDER BY po_date DESC, id DESC"
  pos = conn.execute(query, params).fetchall()

  total_spend = sum((r["grand_total"] or 0) for r in pos if r["status"] == "Received")
  total_pending = sum((r["grand_total"] or 0) for r in pos if r["status"] == "Pending")

  # Hitung rekap per tipe item (Consumable vs Jasa / Sewa) dari PO yang sudah diterima
  type_totals = {"Consumable": 0, "Jasa / Sewa": 0}
  if pos:
    po_ids = [r["id"] for r in pos if r["status"] == "Received"]
    if po_ids:
      ph = ",".join("?" * len(po_ids))
      rows_t = conn.execute(
          f"SELECT item_type, SUM(amount) as total FROM po_items WHERE po_id IN ({ph}) GROUP BY item_type",
          po_ids,
      ).fetchall()
      for rt in rows_t:
        type_totals[rt["item_type"]] = rt["total"] or 0

  conn.close()
  return render_template(
      "it_po_list.html",
      pos=pos,
      month_filter=month_filter,
      status_filter=status_filter,
      total_spend=total_spend,
      total_pending=total_pending,
      total_consumable=type_totals.get("Consumable", 0),
      total_jasa=type_totals.get("Jasa / Sewa", 0),
      today_str=datetime.now().strftime("%Y-%m-%d"),
  )


ROMAN_MONTHS = {
    1: "I", 2: "II", 3: "III", 4: "IV", 5: "V", 6: "VI",
    7: "VII", 8: "VIII", 9: "IX", 10: "X", 11: "XI", 12: "XII"
}

def generate_po_number(po_date_str=None):
  """Auto-generate format: SWD-26/XII-001"""
  if po_date_str:
    try:
      dt = datetime.strptime(po_date_str, "%Y-%m-%d")
    except ValueError:
      dt = datetime.now()
  else:
    dt = datetime.now()

  yy = dt.strftime("%y")           # Contoh: 26
  roman_m = ROMAN_MONTHS[dt.month] # Contoh: XII
  prefix = f"SWD-{yy}/{roman_m}-"

  conn = get_db_connection()
  row = conn.execute(
      "SELECT po_number FROM po_headers WHERE po_number LIKE ? ORDER BY id DESC LIMIT 1",
      (f"{prefix}%",),
  ).fetchone()
  conn.close()

  if row and row["po_number"]:
    try:
      last_num = int(row["po_number"].split("-")[-1])
      next_num = last_num + 1
    except ValueError:
      next_num = 1
  else:
    next_num = 1

  return f"{prefix}{next_num:03d}"


@app.route("/it/po/new", methods=["GET", "POST"])
@login_required
@role_required("IT", "Admin")
def it_po_new():
  if request.method == "POST":
    po_date = request.form.get("po_date", "").strip()
    po_number = request.form.get("po_number", "").strip()
    if not po_number:
      po_number = generate_po_number(po_date)

    doc_no = request.form.get("doc_no", "002/FM/PC-PS/ALL").strip()
    revisi = request.form.get("revisi", "01/05-Mar09-").strip()
    supplier_name = request.form.get("supplier_name", "").strip()
    supplier_attn = request.form.get("supplier_attn", "").strip()
    supplier_telp = request.form.get("supplier_telp", "").strip()
    supplier_fax = request.form.get("supplier_fax", "").strip()
    from_name = request.form.get("from_name", "").strip()
    cc_name = request.form.get("cc_name", "Mr. KIM").strip()
    payment_term = request.form.get("payment_term", "").strip()
    purpose = request.form.get("purpose", "").strip()
    ppn_rate = float(request.form.get("ppn_rate", 11) or 0)

    descriptions = request.form.getlist("description[]")
    item_types = request.form.getlist("item_type[]")
    categories = request.form.getlist("category[]")
    qtys = request.form.getlist("qty[]")
    units = request.form.getlist("unit[]")
    unit_prices = request.form.getlist("unit_price[]")
    remarks_list = request.form.getlist("remarks[]")

    subtotal = 0.0
    parsed_items = []
    for i in range(len(descriptions)):
      desc = descriptions[i].strip()
      if not desc:
        continue
      qty = int(float(qtys[i] or 1))
      uprice = float(unit_prices[i] or 0)
      amount = qty * uprice
      subtotal += amount
      parsed_items.append((
          desc,
          item_types[i] if i < len(item_types) else "Consumable",
          categories[i] if i < len(categories) else "Lainnya",
          qty,
          units[i].strip() if i < len(units) and units[i].strip() else "Pcs",
          uprice,
          amount,
          remarks_list[i].strip() if i < len(remarks_list) else "",
      ))

    if not parsed_items:
      flash("Tambahkan minimal 1 baris barang/jasa!", "warning")
      return redirect(url_for("it_po_new"))

    ppn_amount = round(subtotal * (ppn_rate / 100.0))
    grand_total = subtotal + ppn_amount

    conn = get_db_connection()
    try:
      cur = conn.execute("""
          INSERT INTO po_headers (
              doc_no, revisi, po_number, po_date, supplier_name, supplier_attn,
              supplier_telp, supplier_fax, from_name, cc_name, payment_term,
              purpose, ppn_rate, subtotal, ppn_amount, grand_total, status, created_by
          ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Pending', ?)
      """, (
          doc_no, revisi, po_number, po_date, supplier_name, supplier_attn,
          supplier_telp, supplier_fax, from_name, cc_name, payment_term,
          purpose, ppn_rate, subtotal, ppn_amount, grand_total, current_user.username,
      ))
      po_id = cur.lastrowid

      for item in parsed_items:
        conn.execute("""
            INSERT INTO po_items (
                po_id, description, item_type, category, qty, unit, unit_price, amount, remarks
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (po_id, *item))

      conn.commit()
      flash(f"PO {po_number} berhasil dibuat!", "success")
      return redirect(url_for("it_po_list"))
    except sqlite3.IntegrityError:
      conn.rollback()
      flash(f"No. PO '{po_number}' sudah terdaftar!", "danger")
    finally:
      conn.close()

  today_str = datetime.now().strftime("%Y-%m-%d")
  auto_po_number = generate_po_number(today_str)

  return render_template(
      "it_po_form.html",
      categories=PO_CATEGORIES,
      today_str=today_str,
      auto_po_number=auto_po_number,
      default_from=current_user.username,
  )



@app.route("/it/po/receive/<int:po_id>", methods=["POST"])
@login_required
@role_required("IT", "Admin")
def it_po_receive(po_id):
  received_date = request.form.get("received_date", datetime.now().strftime("%Y-%m-%d")).strip()
  conn = get_db_connection()
  po = conn.execute("SELECT * FROM po_headers WHERE id = ?", (po_id,)).fetchone()

  if po and po["status"] != "Received":
    items = conn.execute("SELECT * FROM po_items WHERE po_id = ?", (po_id,)).fetchall()
    added_stock = 0

    for it in items:
      # Hanya item bertipe 'Consumable' yang otomatis masuk ke stok fisik gudang IT
      if it["item_type"] == "Consumable":
        clean_name = it["description"].splitlines()[0].strip()
        existing = conn.execute(
            "SELECT id FROM it_consumables WHERE LOWER(TRIM(item_name)) = LOWER(TRIM(?)) AND category = ?",
            (clean_name, it["category"]),
        ).fetchone()

        if existing:
          consumable_id = existing["id"]
          conn.execute(
              "UPDATE it_consumables SET current_stock = current_stock + ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
              (it["qty"], consumable_id),
          )
        else:
          cur = conn.execute(
              "INSERT INTO it_consumables (item_name, category, unit, current_stock) VALUES (?, ?, ?, ?)",
              (clean_name, it["category"], it["unit"], it["qty"]),
          )
          consumable_id = cur.lastrowid

        conn.execute("""
            INSERT INTO it_consumable_logs (consumable_id, log_type, qty, user_or_dept, log_date, notes)
            VALUES (?, 'IN', ?, ?, ?, ?)
        """, (consumable_id, it["qty"], po["supplier_name"], received_date, f"Terima PO: {po['po_number']}"))

        conn.execute("UPDATE po_items SET consumable_id = ? WHERE id = ?", (consumable_id, it["id"]))
        added_stock += 1

    conn.execute(
        "UPDATE po_headers SET status = 'Received', received_date = ? WHERE id = ?",
        (received_date, po_id),
    )
    conn.commit()
    flash(
        f"PO {po['po_number']} diterima! {added_stock} item Consumable otomatis masuk ke Stok Gudang IT (Jasa/Sewa tidak masuk stok).",
        "success",
    )

  conn.close()
  return redirect(url_for("it_po_list"))


@app.route("/it/po/print/<int:po_id>")
@login_required
@role_required("IT", "Admin", "User")
def it_po_print(po_id):
  conn = get_db_connection()
  po = conn.execute("SELECT * FROM po_headers WHERE id = ?", (po_id,)).fetchone()
  if not po:
    conn.close()
    flash("PO tidak ditemukan!", "danger")
    return redirect(url_for("it_po_list"))
  items = conn.execute("SELECT * FROM po_items WHERE po_id = ? ORDER BY id ASC", (po_id,)).fetchall()
  conn.close()
  return render_template("it_po_print.html", po=po, items=items)


@app.route("/it/po/delete/<int:po_id>", methods=["POST"])
@login_required
@role_required("IT", "Admin")
def it_po_delete(po_id):
  conn = get_db_connection()
  conn.execute("DELETE FROM po_items WHERE po_id = ?", (po_id,))
  conn.execute("DELETE FROM po_headers WHERE id = ?", (po_id,))
  conn.commit()
  conn.close()
  flash("PO berhasil dihapus.", "info")
  return redirect(url_for("it_po_list"))

@app.route("/it/consumables")
@login_required
@role_required("IT", "Admin", "User")
def it_consumables_list():
  conn = get_db_connection()
  items = conn.execute(
      "SELECT * FROM it_consumables ORDER BY category ASC, item_name ASC"
  ).fetchall()
  logs = conn.execute("""
        SELECT l.*, c.item_name, c.unit
        FROM it_consumable_logs l
        JOIN it_consumables c ON l.consumable_id = c.id
        ORDER BY l.log_date DESC, l.id DESC
        LIMIT 50
    """).fetchall()
  conn.close()
  return render_template(
      "it_consumables.html",
      items=items,
      logs=logs,
      categories=PO_CATEGORIES,
  )


@app.route("/it/consumables/out", methods=["POST"])
@login_required
@role_required("IT", "Admin")
def it_consumables_out():
  consumable_id = int(request.form.get("consumable_id"))
  qty = int(request.form.get("qty", 1) or 1)
  user_or_dept = request.form.get("user_or_dept", "").strip()
  log_date = request.form.get("log_date", "").strip()
  notes = request.form.get("notes", "").strip()

  conn = get_db_connection()
  item = conn.execute(
      "SELECT * FROM it_consumables WHERE id = ?", (consumable_id,)
  ).fetchone()
  if item:
    if item["current_stock"] < qty:
      flash(
          f'Stok {item["item_name"]} tidak cukup! Sisa stok:'
          f' {item["current_stock"]}.',
          "danger",
      )
    else:
      conn.execute(
          "UPDATE it_consumables SET current_stock = current_stock - ?,"
          " updated_at = CURRENT_TIMESTAMP WHERE id = ?",
          (qty, consumable_id),
      )
      conn.execute(
          """
                INSERT INTO it_consumable_logs (consumable_id, log_type, qty, user_or_dept, log_date, notes)
                VALUES (?, 'OUT', ?, ?, ?, ?)
            """,
          (consumable_id, qty, user_or_dept, log_date, notes),
      )
      conn.commit()
      flash(
          f'Stok keluar {qty} {item["unit"]} {item["item_name"]} berhasil'
          " dicatat.",
          "success",
      )
  conn.close()
  return redirect(url_for("it_consumables_list"))



init_db()

if __name__ == "__main__":
  app.run(host="0.0.0.0", port=5000, debug=True)