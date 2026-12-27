"""Local-first retail and pharmacy operations starter. Python 3.10+, no dependencies."""
from __future__ import annotations

import argparse
from contextlib import closing
import csv
import hashlib
import hmac
import io
import json
import os
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent
DB = ROOT / "data" / "pharmacy.db"
STATIC = ROOT / "static"
UTC = timezone.utc


def now():
    return datetime.now(UTC).isoformat(timespec="seconds")


def cents(value):
    try:
        amount = Decimal(str(value).strip())
        if not amount.is_finite() or amount < 0:
            raise ValueError()
        return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    except (InvalidOperation, ValueError):
        raise AppError(422, "Enter a valid non-negative amount.")


def positive_int(value, label="Quantity"):
    try:
        n = int(value)
        if str(value).strip() != str(n) or n <= 0:
            raise ValueError()
        return n
    except (TypeError, ValueError):
        raise AppError(422, f"{label} must be a positive whole number.")


class AppError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def connect(path=DB):
    db = sqlite3.connect(path, timeout=30, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA busy_timeout=30000")
    return db


SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS users (
 id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE, display_name TEXT NOT NULL,
 role TEXT NOT NULL CHECK(role IN ('admin','cashier','inventory')),
 password_hash TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
 token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
 csrf TEXT NOT NULL, expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS failed_logins (
 username TEXT NOT NULL, attempted_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_failed_logins ON failed_logins(username,attempted_at);
CREATE TABLE IF NOT EXISTS departments (
 id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS categories (
 id INTEGER PRIMARY KEY, department_id INTEGER NOT NULL REFERENCES departments(id),
 name TEXT NOT NULL, UNIQUE(department_id,name)
);
CREATE TABLE IF NOT EXISTS manufacturers (
 id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS suppliers (
 id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, phone TEXT, email TEXT,
 active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS locations (
 id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
 sellable INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS products (
 id INTEGER PRIMARY KEY, sku TEXT NOT NULL UNIQUE, barcode TEXT UNIQUE, name TEXT NOT NULL,
 department_id INTEGER NOT NULL REFERENCES departments(id),
 category_id INTEGER REFERENCES categories(id), manufacturer_id INTEGER REFERENCES manufacturers(id),
 last_supplier_id INTEGER REFERENCES suppliers(id),
 unit TEXT NOT NULL DEFAULT 'PIECE', price_cents INTEGER NOT NULL CHECK(price_cents>=0),
 cost_cents INTEGER CHECK(cost_cents>=0), expiry_tracked INTEGER NOT NULL DEFAULT 0,
 reorder_min INTEGER NOT NULL DEFAULT 0 CHECK(reorder_min>=0), active INTEGER NOT NULL DEFAULT 1,
 source TEXT NOT NULL DEFAULT 'manual', source_row INTEGER, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_products_name ON products(name);
CREATE TABLE IF NOT EXISTS movements (
 id INTEGER PRIMARY KEY, product_id INTEGER NOT NULL REFERENCES products(id),
 location_id INTEGER NOT NULL REFERENCES locations(id), qty INTEGER NOT NULL CHECK(qty!=0),
 batch TEXT NOT NULL DEFAULT '', expiry TEXT, unit_cost_cents INTEGER NOT NULL CHECK(unit_cost_cents>=0),
 kind TEXT NOT NULL, source_type TEXT NOT NULL, source_id TEXT NOT NULL,
 actor_id INTEGER REFERENCES users(id), created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_movements_stock ON movements(product_id,location_id,batch,expiry,unit_cost_cents);
CREATE TABLE IF NOT EXISTS purchases (
 id INTEGER PRIMARY KEY, supplier_id INTEGER NOT NULL REFERENCES suppliers(id),
 invoice_no TEXT NOT NULL, location_id INTEGER NOT NULL REFERENCES locations(id),
 total_cents INTEGER NOT NULL, actor_id INTEGER NOT NULL REFERENCES users(id),
 created_at TEXT NOT NULL, UNIQUE(supplier_id,invoice_no)
);
CREATE TABLE IF NOT EXISTS purchase_lines (
 id INTEGER PRIMARY KEY, purchase_id INTEGER NOT NULL REFERENCES purchases(id),
 product_id INTEGER NOT NULL REFERENCES products(id), qty INTEGER NOT NULL,
 unit_cost_cents INTEGER NOT NULL, batch TEXT NOT NULL, expiry TEXT
);
CREATE TABLE IF NOT EXISTS sales (
 id INTEGER PRIMARY KEY, receipt_no TEXT UNIQUE, idempotency_key TEXT NOT NULL UNIQUE,
 payment_method TEXT NOT NULL, payment_ref TEXT, total_cents INTEGER NOT NULL,
 actor_id INTEGER NOT NULL REFERENCES users(id), created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sale_lines (
 id INTEGER PRIMARY KEY, sale_id INTEGER NOT NULL REFERENCES sales(id),
 product_id INTEGER NOT NULL REFERENCES products(id), sku TEXT NOT NULL, name TEXT NOT NULL,
 qty INTEGER NOT NULL, unit_price_cents INTEGER NOT NULL, total_cents INTEGER NOT NULL,
 cost_cents INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS journals (
 id INTEGER PRIMARY KEY, source_type TEXT NOT NULL, source_id INTEGER NOT NULL,
 actor_id INTEGER REFERENCES users(id), created_at TEXT NOT NULL,
 UNIQUE(source_type,source_id)
);
CREATE TABLE IF NOT EXISTS journal_lines (
 id INTEGER PRIMARY KEY, journal_id INTEGER NOT NULL REFERENCES journals(id),
 account TEXT NOT NULL, debit_cents INTEGER NOT NULL DEFAULT 0,
 credit_cents INTEGER NOT NULL DEFAULT 0,
 CHECK((debit_cents>0 AND credit_cents=0) OR (credit_cents>0 AND debit_cents=0))
);
CREATE TABLE IF NOT EXISTS audit (
 id INTEGER PRIMARY KEY, actor_id INTEGER REFERENCES users(id), action TEXT NOT NULL,
 entity TEXT NOT NULL, entity_id TEXT NOT NULL, detail TEXT, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS import_issues (
 id INTEGER PRIMARY KEY, source TEXT NOT NULL, source_row INTEGER NOT NULL,
 code TEXT NOT NULL, detail TEXT NOT NULL, resolved INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS staged_stock (
 id INTEGER PRIMARY KEY, source TEXT NOT NULL, source_row INTEGER NOT NULL,
 product_id INTEGER NOT NULL REFERENCES products(id), shop_qty INTEGER NOT NULL,
 warehouse_qty INTEGER NOT NULL, unit_cost_cents INTEGER NOT NULL,
 source_price_cents INTEGER NOT NULL, raw_json TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved')),
 approved_by INTEGER REFERENCES users(id), approved_at TEXT, approval_reason TEXT,
 price_decision TEXT CHECK(price_decision IN ('catalog','source')),
 approved_price_cents INTEGER,
 UNIQUE(source,source_row)
);
"""


def password_hash(password):
    salt = secrets.token_bytes(16)
    key = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 300_000)
    return salt.hex() + ":" + key.hex()


def verify_password(password, stored):
    salt, key = stored.split(":", 1)
    got = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 300_000)
    return hmac.compare_digest(got, bytes.fromhex(key))


def audit(db, actor, action, entity, entity_id, detail=None):
    db.execute("INSERT INTO audit(actor_id,action,entity,entity_id,detail,created_at) VALUES(?,?,?,?,?,?)",
               (actor, action, entity, str(entity_id), detail, now()))


def issue(db, source, row, code, detail):
    db.execute("INSERT INTO import_issues(source,source_row,code,detail) VALUES(?,?,?,?)",
               (source, row, code, detail))


def named_id(db, table, name, department_id=None):
    name = name.strip()
    if table == "categories":
        db.execute("INSERT OR IGNORE INTO categories(department_id,name) VALUES(?,?)", (department_id, name))
        return db.execute("SELECT id FROM categories WHERE department_id=? AND name=?", (department_id, name)).fetchone()[0]
    db.execute(f"INSERT OR IGNORE INTO {table}(name) VALUES(?)", (name,))
    return db.execute(f"SELECT id FROM {table} WHERE name=?", (name,)).fetchone()[0]


def initialize(path=DB, password=None, product_csv=None, stock_csv=None):
    if not password or len(password) < 12:
        raise AppError(422, "Set PHARMACY_ADMIN_PASSWORD to at least 12 characters for setup.")
    path.parent.mkdir(parents=True, exist_ok=True)
    db = connect(path)
    db.executescript(SCHEMA)
    db.execute("BEGIN IMMEDIATE")
    try:
        if db.execute("SELECT COUNT(*) FROM users").fetchone()[0]:
            raise AppError(409, "Database is already initialized.")
        db.execute("INSERT INTO users(username,display_name,role,password_hash,created_at) VALUES(?,?,?,?,?)",
                   ("admin", "Owner", "admin", password_hash(password), now()))
        named_id(db, "departments", "Unclassified")
        db.execute("INSERT INTO locations(code,name,sellable) VALUES('SHOP','Shop',1),('WAREHOUSE','Warehouse',0)")
        if product_csv:
            import_products(db, Path(product_csv))
        if stock_csv:
            import_stocks(db, Path(stock_csv))
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def import_products(db, path):
    unclassified = named_id(db, "departments", "Unclassified")
    seen = {}
    with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as f:
        for row_no, row in enumerate(csv.reader(f), 1):
            if len(row) != 2 or not row[0].strip():
                issue(db, path.name, row_no, "invalid_row", json.dumps(row))
                continue
            name = row[0].strip()
            try:
                price = cents(row[1])
            except AppError:
                issue(db, path.name, row_no, "invalid_price", json.dumps(row))
                continue
            key = name.casefold()
            if key in seen:
                issue(db, path.name, row_no, "duplicate_name", f"Same name as row {seen[key]}: {name}")
            else:
                seen[key] = row_no
            db.execute("""INSERT INTO products(sku,name,department_id,price_cents,source,source_row,created_at)
                          VALUES(?,?,?,?,?,?,?)""",
                       (f"LEGACY-P-{row_no:06d}", name, unclassified, price, path.name, row_no, now()))


def import_stocks(db, path):
    rows = csv.reader(path.open("r", encoding="utf-8-sig", errors="replace", newline=""))
    header = next(rows)
    if len(header) != 17:
        issue(db, path.name, 1, "unexpected_header", json.dumps(header))
    for row_no, row in enumerate(rows, 2):
        if not row:
            continue
        if len(row) != 18:
            issue(db, path.name, row_no, "unexpected_columns", json.dumps(row))
            continue
        name, barcode = row[1].strip(), row[0].strip().strip("[]")
        matches = db.execute("SELECT id,price_cents FROM products WHERE name=? COLLATE NOCASE", (name,)).fetchall()
        if len(matches) > 1:
            issue(db, path.name, row_no, "ambiguous_product", name)
            continue
        try:
            cost, price = cents(row[6]), cents(row[8])
            shop, warehouse = int(row[2]), int(row[3])
            if shop < 0 or warehouse < 0 or shop + warehouse != int(row[4]):
                raise ValueError()
        except (AppError, ValueError):
            issue(db, path.name, row_no, "invalid_quantity_or_amount", json.dumps(row))
            continue
        department = named_id(db, "departments", row[15] or "Unclassified")
        category = named_id(db, "categories", row[14], department) if row[14].strip() else None
        manufacturer = named_id(db, "manufacturers", row[16]) if row[16].strip() else None
        supplier = named_id(db, "suppliers", row[17]) if row[17].strip() else None
        if matches:
            product_id = matches[0]["id"]
            if matches[0]["price_cents"] != price:
                issue(db, path.name, row_no, "price_conflict", f"{name}: catalog {matches[0]['price_cents']/100:.2f}, stock export {price/100:.2f}")
            db.execute("""UPDATE products SET barcode=?,department_id=?,category_id=?,manufacturer_id=?,last_supplier_id=?,
                          unit=?,cost_cents=? WHERE id=?""",
                       (barcode or None, department, category, manufacturer, supplier, row[5].strip() or "PIECE", cost, product_id))
        else:
            cur = db.execute("""INSERT INTO products(sku,barcode,name,department_id,category_id,manufacturer_id,last_supplier_id,
                                unit,price_cents,cost_cents,source,source_row,created_at)
                                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                             (f"LEGACY-S-{row_no:06d}", barcode or None, name, department, category,
                              manufacturer, supplier, row[5].strip() or "PIECE", price, cost, path.name, row_no, now()))
            product_id = cur.lastrowid
            issue(db, path.name, row_no, "missing_from_price_catalog", name)
        issue(db, path.name, row_no, "header_shift", f"18 values but 17 headers; mapped final four as category, department, manufacturer, supplier. Extra field 14={row[13]!r} requires review.")
        db.execute("""INSERT INTO staged_stock(source,source_row,product_id,shop_qty,warehouse_qty,
                      unit_cost_cents,source_price_cents,raw_json) VALUES(?,?,?,?,?,?,?,?)""",
                   (path.name, row_no, product_id, shop, warehouse, cost, price, json.dumps(row)))


def approve_staged_stock(db, actor, staged_id, reason, price_choice=None):
    reason = str(reason or "").strip()
    if len(reason) < 8:
        raise AppError(422, "Enter a review reason of at least 8 characters.")
    db.execute("BEGIN IMMEDIATE")
    try:
        staged = db.execute("SELECT * FROM staged_stock WHERE id=?", (staged_id,)).fetchone()
        if not staged:
            raise AppError(404, "Staged row not found.")
        if staged["status"] == "approved":
            db.commit()
            return {"id": staged_id, "status": "approved"}
        product = db.execute("SELECT price_cents FROM products WHERE id=? AND active=1", (staged["product_id"],)).fetchone()
        if not product:
            raise AppError(409, "Product is inactive or missing.")
        conflict = product["price_cents"] != staged["source_price_cents"]
        if conflict and price_choice not in {"catalog", "source"}:
            raise AppError(422, "Choose which price to keep before approving this row.")
        price_choice = price_choice if conflict else "catalog"
        approved_price = staged["source_price_cents"] if price_choice == "source" else product["price_cents"]
        if approved_price != product["price_cents"]:
            db.execute("UPDATE products SET price_cents=? WHERE id=?", (approved_price, staged["product_id"]))
            audit(db, actor, "approve_source_price", "product", staged["product_id"],
                  f"{product['price_cents']} -> {approved_price}; {reason}")
        for code, qty in (("SHOP", staged["shop_qty"]), ("WAREHOUSE", staged["warehouse_qty"])):
            if qty:
                location = db.execute("SELECT id FROM locations WHERE code=?", (code,)).fetchone()[0]
                db.execute("""INSERT INTO movements(product_id,location_id,qty,batch,unit_cost_cents,kind,source_type,source_id,actor_id,created_at)
                              VALUES(?,?,?,?,?,'opening','staged_stock',?,?,?)""",
                           (staged["product_id"], location, qty, "LEGACY-UNVERIFIED", staged["unit_cost_cents"],
                            f"{staged_id}:{code}", actor, now()))
        valuation = (staged["shop_qty"] + staged["warehouse_qty"]) * staged["unit_cost_cents"]
        if valuation:
            post_journal(db, "opening_stock", staged_id, actor,
                         [("1200 Inventory", valuation, 0), ("3000 Opening balance clearing", 0, valuation)])
        db.execute("""UPDATE staged_stock SET status='approved',approved_by=?,approved_at=?,approval_reason=?,
                      price_decision=?,approved_price_cents=? WHERE id=?""",
                   (actor, now(), reason, price_choice, approved_price, staged_id))
        db.execute("""UPDATE import_issues SET resolved=1 WHERE source=? AND source_row=?
                      AND code IN ('header_shift','price_conflict')""",
                   (staged["source"], staged["source_row"]))
        audit(db, actor, "approve_opening_stock", "staged_stock", staged_id, reason)
        db.commit()
        return {"id": staged_id, "status": "approved", "valuation_cents": valuation}
    except Exception:
        db.rollback()
        raise


def add_user(db, username, display_name, role, password):
    if role not in {"admin", "cashier", "inventory"} or len(password) < 12 or not username.strip() or not display_name.strip():
        raise AppError(422, "Enter a username, display name, valid role and password of at least 12 characters.")
    db.execute("INSERT INTO users(username,display_name,role,password_hash,created_at) VALUES(?,?,?,?,?)",
               (username.strip(), display_name.strip(), role, password_hash(password), now()))


def stock_rows(db, q=""):
    today = datetime.now(UTC).date().isoformat()
    return [dict(r) for r in db.execute("""
      SELECT p.id,p.sku,p.barcode,p.name,p.unit,p.price_cents,p.cost_cents,p.reorder_min,
             p.expiry_tracked,p.active,p.source,d.name AS department,
             COALESCE(SUM(CASE WHEN l.sellable=1 AND (m.expiry IS NULL OR m.expiry>=?)
                AND (p.expiry_tracked=0 OR m.expiry IS NOT NULL) THEN m.qty ELSE 0 END),0) AS sellable_qty,
             COALESCE(SUM(m.qty),0) AS total_qty
      FROM products p JOIN departments d ON d.id=p.department_id
      LEFT JOIN movements m ON m.product_id=p.id LEFT JOIN locations l ON l.id=m.location_id
      WHERE (?='' OR p.name LIKE ? OR p.sku LIKE ? OR p.barcode LIKE ?)
      GROUP BY p.id ORDER BY p.name LIMIT 80
    """, (today, q, f"%{q}%", f"%{q}%", f"%{q}%"))]


def post_journal(db, source_type, source_id, actor, lines):
    if sum(d for _, d, _ in lines) != sum(c for _, _, c in lines):
        raise AppError(500, "Journal is unbalanced.")
    j = db.execute("INSERT INTO journals(source_type,source_id,actor_id,created_at) VALUES(?,?,?,?)",
                   (source_type, source_id, actor, now())).lastrowid
    for account, debit, credit in lines:
        if debit or credit:
            db.execute("INSERT INTO journal_lines(journal_id,account,debit_cents,credit_cents) VALUES(?,?,?,?)",
                       (j, account, debit, credit))


def receive(db, actor, data):
    supplier = positive_int(data.get("supplier_id"), "Supplier")
    product = positive_int(data.get("product_id"), "Product")
    location = positive_int(data.get("location_id"), "Location")
    qty = positive_int(data.get("qty"))
    unit_cost = cents(data.get("unit_cost"))
    invoice = str(data.get("invoice_no", "")).strip()
    batch = str(data.get("batch", "")).strip()
    expiry = str(data.get("expiry", "")).strip() or None
    if not invoice:
        raise AppError(422, "Supplier invoice number is required.")
    db.execute("BEGIN IMMEDIATE")
    try:
        p = db.execute("SELECT expiry_tracked FROM products WHERE id=? AND active=1", (product,)).fetchone()
        if not p or not db.execute("SELECT id FROM suppliers WHERE id=? AND active=1", (supplier,)).fetchone() or not db.execute("SELECT id FROM locations WHERE id=?", (location,)).fetchone():
            raise AppError(422, "Select an active product, supplier, and location.")
        if p[0] and (not batch or not expiry):
            raise AppError(422, "Batch and expiry are required for this product.")
        if expiry:
            try:
                datetime.strptime(expiry, "%Y-%m-%d")
            except ValueError:
                raise AppError(422, "Expiry must be YYYY-MM-DD.")
        total = qty * unit_cost
        try:
            purchase_id = db.execute("""INSERT INTO purchases(supplier_id,invoice_no,location_id,total_cents,actor_id,created_at)
                                         VALUES(?,?,?,?,?,?)""", (supplier, invoice, location, total, actor, now())).lastrowid
        except sqlite3.IntegrityError:
            raise AppError(409, "That supplier invoice number has already been posted.")
        db.execute("INSERT INTO purchase_lines(purchase_id,product_id,qty,unit_cost_cents,batch,expiry) VALUES(?,?,?,?,?,?)",
                   (purchase_id, product, qty, unit_cost, batch, expiry))
        db.execute("""INSERT INTO movements(product_id,location_id,qty,batch,expiry,unit_cost_cents,kind,source_type,source_id,actor_id,created_at)
                      VALUES(?,?,?,?,?,?,'receive','purchase',?,?,?)""",
                   (product, location, qty, batch, expiry, unit_cost, str(purchase_id), actor, now()))
        db.execute("UPDATE products SET cost_cents=? WHERE id=?", (unit_cost, product))
        post_journal(db, "purchase", purchase_id, actor, [("1200 Inventory", total, 0), ("2100 Trade payables", 0, total)])
        audit(db, actor, "post_purchase", "purchase", purchase_id)
        db.commit()
        return {"id": purchase_id, "total_cents": total}
    except Exception:
        db.rollback()
        raise


def checkout(db, actor, data):
    key = str(data.get("idempotency_key", "")).strip()
    if len(key) < 12 or len(key) > 100:
        raise AppError(422, "A unique checkout key is required.")
    method = data.get("payment_method")
    if method not in {"cash", "transfer", "card"}:
        raise AppError(422, "Choose cash, transfer, or card.")
    reference = str(data.get("payment_ref", "")).strip()
    if method != "cash" and not reference:
        raise AppError(422, "Payment reference is required for transfer or card.")
    items = data.get("items")
    if not isinstance(items, list) or not items or len(items) > 100:
        raise AppError(422, "Add at least one item.")
    db.execute("BEGIN IMMEDIATE")
    try:
        prior = db.execute("SELECT id FROM sales WHERE idempotency_key=?", (key,)).fetchone()
        if prior:
            db.commit()
            return receipt(db, prior[0])
        merged = {}
        for item in items:
            product_id = positive_int(item.get("product_id"), "Product")
            merged[product_id] = merged.get(product_id, 0) + positive_int(item.get("qty"))
        sale_id = db.execute("""INSERT INTO sales(idempotency_key,payment_method,payment_ref,total_cents,actor_id,created_at)
                                VALUES(?,?,?,?,?,?)""", (key, method, reference or None, 0, actor, now())).lastrowid
        total, total_cost = 0, 0
        shop = db.execute("SELECT id FROM locations WHERE code='SHOP' AND sellable=1").fetchone()[0]
        today = datetime.now(UTC).date().isoformat()
        for product_id, qty in merged.items():
            p = db.execute("SELECT * FROM products WHERE id=? AND active=1", (product_id,)).fetchone()
            if not p:
                raise AppError(422, f"Product {product_id} is inactive or missing.")
            lots = db.execute("""SELECT batch,expiry,unit_cost_cents,SUM(qty) AS available
                                 FROM movements WHERE product_id=? AND location_id=?
                                 GROUP BY batch,expiry,unit_cost_cents HAVING SUM(qty)>0
                                 ORDER BY CASE WHEN expiry IS NULL THEN 1 ELSE 0 END,expiry""",
                              (product_id, shop)).fetchall()
            eligible = [lot for lot in lots if (not lot["expiry"] or lot["expiry"] >= today)
                        and (not p["expiry_tracked"] or lot["expiry"])]
            if sum(lot["available"] for lot in eligible) < qty:
                raise AppError(409, f"Insufficient sellable stock for {p['name']}.")
            remaining, line_cost = qty, 0
            for lot in eligible:
                taken = min(remaining, lot["available"])
                if not taken:
                    continue
                db.execute("""INSERT INTO movements(product_id,location_id,qty,batch,expiry,unit_cost_cents,kind,source_type,source_id,actor_id,created_at)
                              VALUES(?,?,?,?,?,?,'sale','sale',?,?,?)""",
                           (product_id, shop, -taken, lot["batch"], lot["expiry"], lot["unit_cost_cents"], str(sale_id), actor, now()))
                line_cost += taken * lot["unit_cost_cents"]
                remaining -= taken
                if not remaining:
                    break
            line_total = qty * p["price_cents"]
            db.execute("""INSERT INTO sale_lines(sale_id,product_id,sku,name,qty,unit_price_cents,total_cents,cost_cents)
                          VALUES(?,?,?,?,?,?,?,?)""",
                       (sale_id, product_id, p["sku"], p["name"], qty, p["price_cents"], line_total, line_cost))
            total += line_total
            total_cost += line_cost
        if not total:
            raise AppError(422, "Zero-value checkout is not supported.")
        receipt_no = f"GO-{sale_id:08d}"
        db.execute("UPDATE sales SET total_cents=?,receipt_no=? WHERE id=?", (total, receipt_no, sale_id))
        asset = "1000 Register cash" if method == "cash" else "1100 Bank clearing"
        post_journal(db, "sale", sale_id, actor,
                     [(asset, total, 0), ("4000 Sales", 0, total), ("5000 Cost of goods sold", total_cost, 0), ("1200 Inventory", 0, total_cost)])
        audit(db, actor, "checkout", "sale", sale_id)
        db.commit()
        return receipt(db, sale_id)
    except Exception:
        db.rollback()
        raise


def receipt(db, sale_id):
    s = db.execute("""SELECT s.*,u.display_name AS cashier FROM sales s JOIN users u ON u.id=s.actor_id WHERE s.id=?""", (sale_id,)).fetchone()
    if not s:
        raise AppError(404, "Receipt not found.")
    result = dict(s)
    result["lines"] = [dict(r) for r in db.execute("SELECT sku,name,qty,unit_price_cents,total_cents FROM sale_lines WHERE sale_id=?", (sale_id,))]
    return result


def summary(db):
    return {
        "products": db.execute("SELECT COUNT(*) FROM products WHERE active=1").fetchone()[0],
        "on_hand": db.execute("SELECT COALESCE(SUM(qty),0) FROM movements").fetchone()[0],
        "sales_cents": db.execute("SELECT COALESCE(SUM(total_cents),0) FROM sales").fetchone()[0],
        "transactions": db.execute("SELECT COUNT(*) FROM sales").fetchone()[0],
        "issues": db.execute("SELECT COUNT(*) FROM import_issues WHERE resolved=0").fetchone()[0],
        "staged_units": db.execute("SELECT COALESCE(SUM(shop_qty+warehouse_qty),0) FROM staged_stock WHERE status='pending'").fetchone()[0],
        "staged_rows": db.execute("SELECT COUNT(*) FROM staged_stock WHERE status='pending'").fetchone()[0],
        "departments": [dict(r) for r in db.execute("""SELECT d.name,COUNT(p.id) AS products FROM departments d
                                                      LEFT JOIN products p ON p.department_id=d.id GROUP BY d.id ORDER BY products DESC""")],
        "recent": [dict(r) for r in db.execute("SELECT id,receipt_no,total_cents,created_at FROM sales ORDER BY id DESC LIMIT 8")],
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "GardenOps/0.1"

    def db(self):
        return connect(self.server.db_path)

    def json(self, status, data, extra_headers=None):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def body(self):
        n = int(self.headers.get("Content-Length", "0"))
        if n > 1_000_000:
            raise AppError(413, "Request is too large.")
        try:
            return json.loads(self.rfile.read(n))
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise AppError(400, "Invalid JSON.")

    def user(self, db, mutate=False):
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
        except Exception:
            pass
        raw = cookie.get("session")
        if not raw:
            raise AppError(401, "Please sign in.")
        token_hash = hashlib.sha256(raw.value.encode()).hexdigest()
        u = db.execute("""SELECT u.id,u.username,u.display_name,u.role,s.csrf FROM sessions s
                          JOIN users u ON u.id=s.user_id WHERE s.token_hash=? AND s.expires_at>? AND u.active=1""",
                       (token_hash, now())).fetchone()
        if not u:
            raise AppError(401, "Session expired. Please sign in.")
        if mutate and not hmac.compare_digest(self.headers.get("X-CSRF-Token", ""), u["csrf"]):
            raise AppError(403, "Invalid request token.")
        return dict(u)

    def role(self, user, allowed):
        if user["role"] not in allowed:
            raise AppError(403, "Your role cannot perform this action.")

    def dispatch(self):
        parsed = urlparse(self.path)
        path = parsed.path
        params = parse_qs(parsed.query)
        if not path.startswith("/api/"):
            return self.static(path)
        if self.command == "POST":
            origin = self.headers.get("Origin")
            host = self.headers.get("Host", "")
            if origin and origin not in {f"http://{host}", f"https://{host}"}:
                raise AppError(403, "Cross-origin request blocked.")
        with closing(self.db()) as db:
            if path == "/api/login" and self.command == "POST":
                data = self.body()
                username = str(data.get("username", "")).strip()[:80]
                cutoff = (datetime.now(UTC)-timedelta(minutes=15)).isoformat(timespec="seconds")
                db.execute("DELETE FROM failed_logins WHERE attempted_at<?", (cutoff,))
                attempts = db.execute("SELECT COUNT(*) FROM failed_logins WHERE username=?", (username,)).fetchone()[0]
                if attempts >= 8:
                    raise AppError(429, "Too many sign-in attempts. Try again in 15 minutes.")
                u = db.execute("SELECT * FROM users WHERE username=? AND active=1", (username,)).fetchone()
                if not u or not verify_password(str(data.get("password", "")), u["password_hash"]):
                    db.execute("INSERT INTO failed_logins(username,attempted_at) VALUES(?,?)", (username, now()))
                    raise AppError(401, "Invalid username or password.")
                db.execute("DELETE FROM failed_logins WHERE username=?", (username,))
                raw, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
                db.execute("INSERT INTO sessions(token_hash,user_id,csrf,expires_at) VALUES(?,?,?,?)",
                           (hashlib.sha256(raw.encode()).hexdigest(), u["id"], csrf, (datetime.now(UTC)+timedelta(hours=8)).isoformat(timespec="seconds")))
                secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
                self.json(200, {"username": u["username"], "display_name": u["display_name"], "role": u["role"], "csrf": csrf},
                          {"Set-Cookie": f"session={raw}; HttpOnly; SameSite=Strict; Path=/; Max-Age=28800{secure}"})
                return
            user = self.user(db, self.command != "GET")
            if path == "/api/me" and self.command == "GET":
                return self.json(200, user)
            if path == "/api/logout" and self.command == "POST":
                cookie = SimpleCookie(); cookie.load(self.headers.get("Cookie", ""))
                if cookie.get("session"):
                    db.execute("DELETE FROM sessions WHERE token_hash=?", (hashlib.sha256(cookie["session"].value.encode()).hexdigest(),))
                secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
                return self.json(200, {"ok": True}, {"Set-Cookie": f"session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0{secure}"})
            if path == "/api/summary" and self.command == "GET":
                return self.json(200, summary(db))
            if path == "/api/products" and self.command == "GET":
                q = params.get("q", [""])[0].strip()[:100]
                rows = stock_rows(db, q)
                if user["role"] == "cashier":
                    for row in rows:
                        row.pop("cost_cents", None)
                return self.json(200, rows)
            if path == "/api/products" and self.command == "POST":
                self.role(user, {"admin", "inventory"})
                data = self.body()
                sku, name = str(data.get("sku", "")).strip(), str(data.get("name", "")).strip()
                if not sku or not name:
                    raise AppError(422, "SKU and name are required.")
                dept = positive_int(data.get("department_id"), "Department")
                if not db.execute("SELECT id FROM departments WHERE id=?", (dept,)).fetchone():
                    raise AppError(422, "Choose a department.")
                reorder_min = data.get("reorder_min", 0)
                if str(reorder_min).strip() == "0":
                    reorder_min = 0
                else:
                    reorder_min = positive_int(reorder_min, "Reorder minimum")
                try:
                    pid = db.execute("""INSERT INTO products(sku,barcode,name,department_id,unit,price_cents,expiry_tracked,reorder_min,created_at)
                                        VALUES(?,?,?,?,?,?,?,?,?)""",
                                     (sku, str(data.get("barcode", "")).strip() or None, name, dept,
                                      str(data.get("unit", "PIECE")).strip() or "PIECE", cents(data.get("price")),
                                      1 if data.get("expiry_tracked") else 0, reorder_min, now())).lastrowid
                except sqlite3.IntegrityError:
                    raise AppError(409, "SKU or barcode already exists.")
                audit(db, user["id"], "create", "product", pid)
                return self.json(201, {"id": pid})
            if path == "/api/departments" and self.command == "GET":
                return self.json(200, [dict(r) for r in db.execute("SELECT * FROM departments ORDER BY name")])
            if path == "/api/suppliers" and self.command == "GET":
                self.role(user, {"admin", "inventory"})
                return self.json(200, [dict(r) for r in db.execute("SELECT * FROM suppliers WHERE active=1 ORDER BY name")])
            if path == "/api/suppliers" and self.command == "POST":
                self.role(user, {"admin", "inventory"})
                data = self.body(); name = str(data.get("name", "")).strip()
                if not name:
                    raise AppError(422, "Supplier name is required.")
                try:
                    sid = db.execute("INSERT INTO suppliers(name,phone,email) VALUES(?,?,?)",
                                     (name, str(data.get("phone", "")).strip(), str(data.get("email", "")).strip())).lastrowid
                except sqlite3.IntegrityError:
                    raise AppError(409, "Supplier already exists.")
                audit(db, user["id"], "create", "supplier", sid)
                return self.json(201, {"id": sid})
            if path == "/api/locations" and self.command == "GET":
                return self.json(200, [dict(r) for r in db.execute("SELECT * FROM locations ORDER BY id")])
            if path == "/api/receive" and self.command == "POST":
                self.role(user, {"admin", "inventory"})
                return self.json(201, receive(db, user["id"], self.body()))
            if path == "/api/checkout" and self.command == "POST":
                self.role(user, {"admin", "cashier"})
                return self.json(201, checkout(db, user["id"], self.body()))
            if path == "/api/sales" and self.command == "GET":
                return self.json(200, [dict(r) for r in db.execute("""SELECT s.id,s.receipt_no,s.total_cents,s.payment_method,s.created_at,
                    u.display_name AS cashier FROM sales s JOIN users u ON u.id=s.actor_id ORDER BY s.id DESC LIMIT 100""")])
            if path.startswith("/api/receipt/") and self.command == "GET":
                return self.json(200, receipt(db, positive_int(path.rsplit("/", 1)[1], "Receipt")))
            if path == "/api/issues" and self.command == "GET":
                self.role(user, {"admin", "inventory"})
                return self.json(200, [dict(r) for r in db.execute("SELECT * FROM import_issues WHERE resolved=0 ORDER BY id DESC LIMIT 100")])
            if path == "/api/staged-stock" and self.command == "GET":
                self.role(user, {"admin", "inventory"})
                return self.json(200, [dict(r) for r in db.execute("""SELECT s.id,s.source,s.source_row,s.shop_qty,s.warehouse_qty,
                    s.unit_cost_cents,s.source_price_cents,s.raw_json,s.status,s.approved_at,s.approval_reason,p.name,p.sku,
                    p.price_cents AS catalog_price_cents FROM staged_stock s JOIN products p ON p.id=s.product_id
                    ORDER BY CASE s.status WHEN 'pending' THEN 0 ELSE 1 END,s.id LIMIT 100""")])
            if path.startswith("/api/staged-stock/") and path.endswith("/approve") and self.command == "POST":
                self.role(user, {"admin"})
                staged_id = positive_int(path.split("/")[3], "Staged row")
                data = self.body()
                return self.json(200, approve_staged_stock(db, user["id"], staged_id,
                                                         data.get("reason"), data.get("price_choice")))
            if path == "/api/journals" and self.command == "GET":
                self.role(user, {"admin"})
                return self.json(200, [dict(r) for r in db.execute("""SELECT j.id,j.source_type,j.source_id,j.created_at,
                    SUM(l.debit_cents) AS debits_cents,SUM(l.credit_cents) AS credits_cents FROM journals j
                    JOIN journal_lines l ON l.journal_id=j.id GROUP BY j.id ORDER BY j.id DESC LIMIT 100""")])
            raise AppError(404, "Not found.")

    def static(self, path):
        if self.command != "GET":
            raise AppError(405, "Method not allowed.")
        name = "index.html" if path in {"/", "/index.html"} else path.lstrip("/")
        if name not in {"index.html", "app.js", "style.css"}:
            raise AppError(404, "Not found.")
        content = (STATIC / name).read_bytes()
        mime = {"index.html": "text/html; charset=utf-8", "app.js": "text/javascript; charset=utf-8", "style.css": "text/css; charset=utf-8"}[name]
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self):
        self.handle_request()

    def do_POST(self):
        self.handle_request()

    def handle_request(self):
        try:
            self.dispatch()
        except AppError as e:
            self.json(e.status, {"error": e.message})
        except Exception:
            self.json(500, {"error": "Unexpected server error."})
            raise


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init", help="Create database and first admin")
    init.add_argument("--products", type=Path)
    init.add_argument("--stocks", type=Path)
    serve = sub.add_parser("serve", help="Run local server")
    serve.add_argument("--port", type=int, default=8765)
    user_cmd = sub.add_parser("add-user", help="Add a staff login")
    user_cmd.add_argument("username")
    user_cmd.add_argument("display_name")
    user_cmd.add_argument("role", choices=["admin", "cashier", "inventory"])
    sub.add_parser("backup", help="Create a local SQLite snapshot")
    args = parser.parse_args()
    try:
        if args.command == "init":
            initialize(password=os.environ.get("PHARMACY_ADMIN_PASSWORD"), product_csv=args.products, stock_csv=args.stocks)
            print(f"Initialized {DB}. Sign in as admin.")
        elif args.command == "serve":
            if not DB.exists():
                raise AppError(400, "Run init first.")
            server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
            server.db_path = DB
            print(f"Open http://127.0.0.1:{args.port}", flush=True)
            server.serve_forever()
        elif args.command == "add-user":
            password = os.environ.get("PHARMACY_NEW_USER_PASSWORD", "")
            with connect() as db:
                add_user(db, args.username, args.display_name, args.role, password)
            print("User created.")
        elif args.command == "backup":
            if not DB.exists():
                raise AppError(400, "Database does not exist.")
            folder = ROOT / "data" / "backups"; folder.mkdir(parents=True, exist_ok=True)
            target = folder / f"pharmacy-{datetime.now(UTC).strftime('%Y%m%d-%H%M%S')}.db"
            with connect() as src, sqlite3.connect(target) as dest:
                src.backup(dest)
            print(f"Local backup: {target}")
    except AppError as e:
        parser.exit(1, e.message + "\n")


if __name__ == "__main__":
    main()
