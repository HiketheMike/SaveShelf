"""SaveShelf - Ứng dụng báo giá sốc thực phẩm cận date cho người mua gần bạn.

Chạy:  python app.py   ->  http://127.0.0.1:5000
"""
import math
import os
import secrets
import sqlite3
from datetime import date, datetime, timedelta
from functools import wraps

from flask import (Flask, abort, flash, g, jsonify, make_response, redirect,
                   render_template, request, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("SAVESHELF_DB", os.path.join(BASE_DIR, "saveshelf.db"))

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "doi-khoa-bi-mat-nay-khi-trien-khai")
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024
MAX_IMAGE_BYTES = 3 * 1024 * 1024

CATEGORIES = ["Rau củ quả", "Thịt cá", "Sữa & trứng", "Bánh mì & bánh ngọt",
              "Đồ uống", "Đồ khô & đóng gói", "Đồ ăn chế biến sẵn", "Khác"]
CATEGORIES_EN = {
    "Rau củ quả": "Fruits & Veggies",
    "Thịt cá": "Meat & Seafood",
    "Sữa & trứng": "Dairy & Eggs",
    "Bánh mì & bánh ngọt": "Bakery & Pastries",
    "Đồ uống": "Beverages",
    "Đồ khô & đóng gói": "Pantry & Dry Goods",
    "Đồ ăn chế biến sẵn": "Ready-to-Eat",
    "Khác": "Other",
}
MAX_DAYS_WINDOW = 7          # "cận date" = còn tối đa 7 ngày
MIN_DISCOUNT = 10            # cửa hàng phải giảm tối thiểu 10%


def get_lang():
    lang = request.args.get("lang") or session.get("lang") or request.cookies.get("ss_lang") or "vi"
    return "en" if lang == "en" else "vi"


def msg(vi, en):
    return en if get_lang() == "en" else vi


@app.context_processor
def inject_i18n():
    lang = get_lang()
    cat_labels = {c: (CATEGORIES_EN.get(c, c) if lang == "en" else c) for c in CATEGORIES}
    return {"lang": lang, "cat_labels": cat_labels}


@app.route("/lang/<lang>")
def set_lang(lang):
    chosen = "en" if lang == "en" else "vi"
    session["lang"] = chosen
    target = request.referrer or url_for("index")
    if not target.startswith(request.host_url) and not target.startswith("/"):
        target = url_for("index")
    resp = make_response(redirect(target))
    resp.set_cookie("ss_lang", chosen, max_age=31536000, samesite="Lax")
    return resp


# ----------------------------------------------------------------- Database
def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH, timeout=10.0)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


SCHEMA = """
CREATE TABLE IF NOT EXISTS stores (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    address TEXT NOT NULL,
    phone TEXT,
    lat REAL NOT NULL,
    lng REAL NOT NULL,
    image_blob BLOB,
    image_mime TEXT
);
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    original_price INTEGER NOT NULL,
    discount_percent INTEGER NOT NULL,
    expiry_date TEXT NOT NULL,
    quantity INTEGER NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reservations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    store_id INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    buyer_name TEXT,
    buyer_phone TEXT,
    note TEXT,
    quantity INTEGER NOT NULL,
    unit_price INTEGER NOT NULL,
    total_price INTEGER NOT NULL,
    saved_amount INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'reserved',
    created_at TEXT NOT NULL
);
"""


def init_db():
    db = sqlite3.connect(DB_PATH)
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript(SCHEMA)
    cols = {r[1] for r in db.execute("PRAGMA table_info(stores)").fetchall()}
    if "image_blob" not in cols:
        db.execute("ALTER TABLE stores ADD COLUMN image_blob BLOB")
    if "image_mime" not in cols:
        db.execute("ALTER TABLE stores ADD COLUMN image_mime TEXT")
    db.commit()
    db.close()


def seed_demo():
    """Dữ liệu mẫu quanh Quận 1 (TP.HCM) và Thới Hòa (Bến Cát, Bình Dương)."""
    db = sqlite3.connect(DB_PATH)
    today = date.today()
    now = datetime.now().isoformat(timespec="seconds")
    pw = generate_password_hash("123456")

    demo_catalog = [
        {
            "store": ("Tiệm Bánh Hoa Sữa", "hoasua@demo.vn", "12 Nguyễn Huệ, Quận 1", "0901234567", 10.7742, 106.7030),
            "items": [
                ("Whole Wheat Sandwich Bread", "Bánh mì & bánh ngọt", 32000, 50, 0, 15),
                ("Cream Puffs (6-Pack)", "Bánh mì & bánh ngọt", 60000, 40, 1, 10),
            ],
        },
        {
            "store": ("Siêu thị mini Bình An", "binhan@demo.vn", "45 Lê Lợi, Quận 1", "0902345678", 10.7731, 106.6988),
            "items": [
                ("UHT Fresh Milk 1L", "Sữa & trứng", 35000, 30, 3, 40),
                ("Pork Sausages (500g Pack)", "Thịt cá", 78000, 35, 2, 20),
                ("Barilla Pasta 500g", "Đồ khô & đóng gói", 52000, 25, 6, 30),
            ],
        },
        {
            "store": ("Cửa hàng Rau Sạch Xanh", "rauxanh@demo.vn", "88 Pasteur, Quận 3", "0903456789", 10.7835, 106.6951),
            "items": [
                ("Fresh Spinach (500g)", "Rau củ quả", 40000, 45, 1, 12),
                ("Cherry Tomatoes (300g Box)", "Rau củ quả", 30000, 30, 2, 25),
            ],
        },
        {
            "store": ("Sữa & Trứng Gia Đình", "suatrung@demo.vn", "20 Hai Bà Trưng, Quận 1", "0904567890", 10.7889, 106.7007),
            "items": [
                ("Free-Range Chicken Eggs (10-Pack)", "Sữa & trứng", 48000, 20, 5, 18),
                ("Probiotic Yogurt Drink (4-Pack)", "Sữa & trứng", 28000, 40, 2, 35),
            ],
        },
        {
            "store": ("Bách Hóa Thới Hòa", "bachhoathoihoa@demo.vn", "102 Đường NE8, P. Thới Hòa, Bến Cát, Bình Dương", "02743551122", 11.0962, 106.6345),
            "items": [
                ("Aloe Vera Yogurt (4-Pack)", "Sữa & trứng", 32000, 40, 2, 20),
                ("Sweet Red Bean Bun", "Bánh mì & bánh ngọt", 25000, 50, 0, 12),
                ("Fresh Orange Juice 1L", "Đồ uống", 45000, 35, 1, 14),
            ],
        },
        {
            "store": ("Nông Sản Sạch Mỹ Phước", "nongsanmp@demo.vn", "48 Đường DJ5, Mỹ Phước 3, P. Thới Hòa, Bình Dương", "02743553344", 11.0924, 106.6295),
            "items": [
                ("Hydroponic Lettuce (400g)", "Rau củ quả", 36000, 45, 1, 15),
                ("Chicken Breast Fillet (500g)", "Thịt cá", 68000, 30, 2, 10),
                ("Assorted Kimbap Roll", "Đồ ăn chế biến sẵn", 42000, 50, 0, 8),
            ],
        },
        {
            "store": ("Tạp Hóa Cổng Xanh QL13", "congxanh@demo.vn", "Quốc lộ 13, P. Thới Hòa, Bến Cát, Bình Dương", "02743556677", 11.0948, 106.6202),
            "items": [
                ("Fresh Duck Eggs (10-Pack)", "Sữa & trứng", 42000, 25, 4, 22),
                ("Butter Cookies Tin (200g)", "Đồ khô & đóng gói", 65000, 30, 5, 16),
            ],
        },
    ]

    vi_to_en_demo = {
        "Bánh mì sandwich nguyên cám": "Whole Wheat Sandwich Bread",
        "Bánh su kem (hộp 6)": "Cream Puffs (6-Pack)",
        "Sữa tươi tiệt trùng 1L": "UHT Fresh Milk 1L",
        "Xúc xích heo (gói 500g)": "Pork Sausages (500g Pack)",
        "Mì ý Barilla 500g": "Barilla Pasta 500g",
        "Cải bó xôi (500g)": "Fresh Spinach (500g)",
        "Cà chua bi hộp 300g": "Cherry Tomatoes (300g Box)",
        "Trứng gà ta (vỉ 10)": "Free-Range Chicken Eggs (10-Pack)",
        "Sữa chua uống men sống (lốc 4)": "Probiotic Yogurt Drink (4-Pack)",
        "Sữa chua Nha Đam (lốc 4)": "Aloe Vera Yogurt (4-Pack)",
        "Bánh mì ngọt nhân đậu đỏ": "Sweet Red Bean Bun",
        "Nước cam ép tươi 1L": "Fresh Orange Juice 1L",
        "Xà lách thủy canh (400g)": "Hydroponic Lettuce (400g)",
        "Thịt ức gà phi lê (500g)": "Chicken Breast Fillet (500g)",
        "Cơm cuộn kimbap thập cẩm": "Assorted Kimbap Roll",
        "Trứng vịt tươi (vỉ 10)": "Fresh Duck Eggs (10-Pack)",
        "Bánh quy bơ hộp thiếc 200g": "Butter Cookies Tin (200g)",
    }

    for entry in demo_catalog:
        s = entry["store"]
        existing = db.execute("SELECT id FROM stores WHERE email=?", (s[1],)).fetchone()
        if existing is None:
            cur = db.execute(
                "INSERT INTO stores(name,email,password_hash,address,phone,lat,lng) VALUES(?,?,?,?,?,?,?)",
                (s[0], s[1], pw, s[2], s[3], s[4], s[5]),
            )
            sid = cur.lastrowid
            for name, cat, price, disc, days, qty in entry["items"]:
                db.execute(
                    """INSERT INTO items(store_id,name,category,original_price,discount_percent,
                                         expiry_date,quantity,created_at) VALUES(?,?,?,?,?,?,?,?)""",
                    (sid, name, cat, price, disc, (today + timedelta(days=days)).isoformat(), qty, now),
                )
        else:
            for old_name, new_name in vi_to_en_demo.items():
                db.execute(
                    "UPDATE items SET name=? WHERE store_id=? AND name=?",
                    (new_name, existing[0], old_name),
                )

    # Nếu tất cả món của các cửa hàng mẫu (@demo.vn) đều đã qua hạn, làm mới lại ngày để demo luôn hoạt động
    active_demo = db.execute(
        """SELECT COUNT(*) FROM items i JOIN stores s ON s.id = i.store_id
           WHERE s.email LIKE '%@demo.vn' AND i.expiry_date >= ?""",
        (today.isoformat(),),
    ).fetchone()[0]
    if active_demo == 0:
        demo_rows = db.execute(
            """SELECT i.id, i.quantity FROM items i JOIN stores s ON s.id = i.store_id
               WHERE s.email LIKE '%@demo.vn' ORDER BY i.id"""
        ).fetchall()
        offsets = [0, 1, 3, 2, 6, 1, 2, 5, 2, 2, 0, 1, 1, 2, 0, 4, 5]
        default_qtys = [15, 10, 40, 20, 30, 12, 25, 18, 35, 20, 12, 14, 15, 10, 8, 22, 16]
        for idx, (item_id, qty) in enumerate(demo_rows):
            off = offsets[idx % len(offsets)]
            new_qty = qty if qty > 0 else default_qtys[idx % len(default_qtys)]
            db.execute(
                "UPDATE items SET expiry_date=?, quantity=? WHERE id=?",
                ((today + timedelta(days=off)).isoformat(), new_qty, item_id),
            )
    db.commit()
    db.close()


# ------------------------------------------------------------------ Helpers
def haversine_km(lat1, lng1, lat2, lng2):
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = p2 - p1
    dl = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def suggest_discount(days_left):
    """Gợi ý mức giảm giá dựa trên số ngày còn lại."""
    if days_left <= 0:
        return 60
    if days_left == 1:
        return 50
    if days_left <= 3:
        return 30
    return 20


def sale_price(original, percent):
    # làm tròn xuống hàng trăm đồng cho dễ thanh toán
    return max(0, int(original * (100 - percent) / 100) // 100 * 100)


@app.template_filter("vnd")
def vnd(value):
    return f"{int(value):,}".replace(",", ".") + "₫"


@app.template_filter("ngay")
def ngay(iso):
    return datetime.strptime(iso, "%Y-%m-%d").strftime("%d/%m/%Y")


def days_left_label(d, lang="vi"):
    if lang == "en":
        if d < 0:
            return "Expired"
        if d == 0:
            return "Expires today"
        if d == 1:
            return "1 day left"
        return f"{d} days left"
    if d < 0:
        return "Đã hết hạn"
    if d == 0:
        return "Hết hạn hôm nay"
    if d == 1:
        return "Còn 1 ngày"
    return f"Còn {d} ngày"


def detect_image_mime(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def parse_uploaded_image(file_storage):
    """Đọc & kiểm tra ảnh tải lên. Trả về (bytes_or_none, mime_or_none, error_msg_or_none)."""
    if not file_storage or not file_storage.filename:
        return None, None, None
    data = file_storage.read(MAX_IMAGE_BYTES + 1)
    if not data:
        return None, None, None
    if len(data) > MAX_IMAGE_BYTES:
        return None, None, msg("Ảnh cửa hàng quá lớn (tối đa 3 MB).", "Store image is too large (max 3 MB).")
    mime = detect_image_mime(data)
    if mime is None:
        return None, None, msg("Chỉ hỗ trợ ảnh JPG, PNG, WEBP hoặc GIF.", "Only JPG, PNG, WEBP, or GIF images are supported.")
    return data, mime, None


@app.errorhandler(413)
def too_large(_err):
    flash(msg("Ảnh tải lên quá lớn (tối đa 3 MB).", "Uploaded image is too large (max 3 MB)."), "error")
    return redirect(request.referrer or url_for("index"))


@app.route("/stores/<int:store_id>/image")
def store_image(store_id):
    row = get_db().execute("SELECT image_blob, image_mime FROM stores WHERE id=?", (store_id,)).fetchone()
    if not row or not row["image_blob"]:
        abort(404)
    resp = make_response(row["image_blob"])
    resp.headers["Content-Type"] = row["image_mime"] or "image/jpeg"
    resp.headers["Cache-Control"] = "public, max-age=300"
    return resp


def row_to_deal(row, lat=None, lng=None, lang=None):
    if lang is None:
        lang = get_lang()
    exp = datetime.strptime(row["expiry_date"], "%Y-%m-%d").date()
    left = (exp - date.today()).days
    cat = row["category"]
    has_img = bool(row["has_image"]) if "has_image" in row.keys() else False
    deal = {
        "id": row["id"],
        "name": row["name"],
        "category": cat,
        "category_label": CATEGORIES_EN.get(cat, cat) if lang == "en" else cat,
        "store_id": row["store_id"],
        "store_name": row["store_name"],
        "store_image": url_for("store_image", store_id=row["store_id"]) if has_img else None,
        "address": row["address"],
        "phone": row["phone"],
        "lat": row["lat"],
        "lng": row["lng"],
        "original_price": row["original_price"],
        "discount_percent": row["discount_percent"],
        "sale_price": sale_price(row["original_price"], row["discount_percent"]),
        "expiry_date": row["expiry_date"],
        "days_left": left,
        "days_label": days_left_label(left, lang),
        "quantity": row["quantity"],
    }
    if lat is not None and lng is not None:
        deal["distance_km"] = round(haversine_km(lat, lng, row["lat"], row["lng"]), 2)
    return deal


def login_required(view):
    @wraps(view)
    def wrapped(*a, **kw):
        if not session.get("store_id"):
            flash(msg("Vui lòng đăng nhập cửa hàng.", "Please sign in as a store first."), "warn")
            return redirect(url_for("store_login"))
        return view(*a, **kw)
    return wrapped


def parse_float(name):
    try:
        return float(request.args.get(name, ""))
    except ValueError:
        return None


# ------------------------------------------------------------ Shopper views
@app.route("/")
def index():
    return render_template("index.html", categories=CATEGORIES, max_days=MAX_DAYS_WINDOW)


@app.route("/api/deals")
def api_deals():
    """Danh sách ưu đãi quanh vị trí người mua.

    Tham số: lat, lng, radius (km, mặc định 3), days (tối đa ngày còn lại),
             category (tùy chọn), sort = distance | discount | expiry
    """
    lat, lng = parse_float("lat"), parse_float("lng")
    if lat is None or lng is None or not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return jsonify(error=msg("Thiếu hoặc sai tọa độ (lat, lng).", "Missing or invalid coordinates (lat, lng).")), 400
    try:
        radius = min(max(float(request.args.get("radius", 3)), 0.2), 50)
        days = min(max(int(request.args.get("days", MAX_DAYS_WINDOW)), 0), 30)
    except ValueError:
        return jsonify(error=msg("Tham số không hợp lệ.", "Invalid parameters.")), 400
    category = request.args.get("category", "").strip()
    sort = request.args.get("sort", "distance")

    rows = get_db().execute(
        """SELECT i.*, s.name AS store_name, s.address, s.phone, s.lat, s.lng,
                  (s.image_mime IS NOT NULL) AS has_image
           FROM items i JOIN stores s ON s.id = i.store_id
           WHERE i.quantity > 0 AND i.expiry_date >= ? AND i.expiry_date <= ?""",
        (date.today().isoformat(), (date.today() + timedelta(days=days)).isoformat()),
    ).fetchall()

    lang = get_lang()
    deals = [row_to_deal(r, lat, lng, lang=lang) for r in rows]
    deals = [d for d in deals if d["distance_km"] <= radius
             and (not category or d["category"] == category)]
    keys = {
        "distance": lambda d: (d["distance_km"], d["days_left"]),
        "discount": lambda d: (-d["discount_percent"], d["distance_km"]),
        "expiry": lambda d: (d["days_left"], d["distance_km"]),
    }
    deals.sort(key=keys.get(sort, keys["distance"]))
    return jsonify(deals=deals, radius=radius, count=len(deals),
                   generated_at=datetime.now().isoformat(timespec="seconds"))


@app.route("/api/suggest-discount")
def api_suggest():
    try:
        d = datetime.strptime(request.args.get("expiry", ""), "%Y-%m-%d").date()
    except ValueError:
        return jsonify(error=msg("Ngày không hợp lệ", "Invalid date")), 400
    return jsonify(percent=suggest_discount((d - date.today()).days))


def generate_reservation_code():
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "SS-" + "".join(secrets.choice(alphabet) for _ in range(6))


def reservation_to_dict(row, lang=None):
    if lang is None:
        lang = get_lang()
    cat = row["category"]
    return {
        "id": row["id"],
        "code": row["code"],
        "item_id": row["item_id"],
        "item_name": row["item_name"],
        "category": cat,
        "category_label": CATEGORIES_EN.get(cat, cat) if lang == "en" else cat,
        "store_id": row["store_id"],
        "store_name": row["store_name"],
        "address": row["address"],
        "phone": row["phone"],
        "lat": row["lat"],
        "lng": row["lng"],
        "buyer_name": row["buyer_name"] or msg("Khách hàng SaveShelf", "SaveShelf Shopper"),
        "buyer_phone": row["buyer_phone"] or "",
        "note": row["note"] or "",
        "quantity": row["quantity"],
        "unit_price": row["unit_price"],
        "total_price": row["total_price"],
        "saved_amount": row["saved_amount"],
        "expiry_date": row["expiry_date"],
        "status": row["status"],
        "created_at": row["created_at"],
    }


@app.route("/api/deals/<int:item_id>/reserve", methods=["POST"])
def api_reserve_deal(item_id):
    """Đặt giữ (mô phỏng mua) một ưu đãi cận date."""
    data = request.get_json(silent=True) or {}
    try:
        qty = int(data.get("quantity", 1))
    except (TypeError, ValueError):
        return jsonify(error=msg("Số lượng đặt giữ không hợp lệ.", "Invalid reservation quantity.")), 400
    if qty < 1 or qty > 99:
        return jsonify(error=msg("Số lượng đặt giữ phải từ 1 đến 99.", "Quantity must be between 1 and 99.")), 400

    buyer_name = str(data.get("buyer_name", "")).strip()[:80] or msg("Bạn thân SaveShelf", "SaveShelf Friend")
    buyer_phone = str(data.get("buyer_phone", "")).strip()[:25]
    note = str(data.get("note", "")).strip()[:200]

    db = get_db()
    try:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            """SELECT i.*, s.name AS store_name, s.address, s.phone, s.lat, s.lng
               FROM items i JOIN stores s ON s.id = i.store_id
               WHERE i.id = ?""",
            (item_id,),
        ).fetchone()
        if row is None:
            db.rollback()
            return jsonify(error=msg("Không tìm thấy ưu đãi này.", "Deal not found.")), 404
        if row["expiry_date"] < date.today().isoformat():
            db.rollback()
            return jsonify(error=msg("Rất tiếc, sản phẩm này đã hết hạn sử dụng.", "Sorry, this item has already expired.")), 400
        if row["quantity"] <= 0:
            db.rollback()
            return jsonify(error=msg("Rất tiếc, món này vừa có người đặt giữ hết rồi!", "Sorry, this deal was just claimed!")), 409
        if qty > row["quantity"]:
            db.rollback()
            return jsonify(error=msg(
                f"Hiện chỉ còn {row['quantity']} phần tại cửa hàng.",
                f"Only {row['quantity']} left in stock at the store."
            )), 409

        unit_price = sale_price(row["original_price"], row["discount_percent"])
        total_price = unit_price * qty
        saved_amount = max(0, (row["original_price"] - unit_price) * qty)
        now = datetime.now().isoformat(timespec="seconds")

        cur = db.execute(
            "UPDATE items SET quantity = quantity - ? WHERE id = ? AND quantity >= ?",
            (qty, item_id, qty),
        )
        if cur.rowcount != 1:
            db.rollback()
            return jsonify(error=msg("Số lượng vừa thay đổi, vui lòng thử lại.", "Stock just changed, please try again.")), 409

        code = None
        for _ in range(5):
            candidate = generate_reservation_code()
            try:
                res_cur = db.execute(
                    """INSERT INTO reservations
                       (code, item_id, store_id, buyer_name, buyer_phone, note,
                        quantity, unit_price, total_price, saved_amount, status, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'reserved', ?)""",
                    (candidate, item_id, row["store_id"], buyer_name, buyer_phone, note,
                     qty, unit_price, total_price, saved_amount, now),
                )
                code = candidate
                break
            except sqlite3.IntegrityError:
                continue
        if code is None:
            db.rollback()
            return jsonify(error=msg("Không thể tạo mã đặt giữ, vui lòng thử lại.", "Could not create reservation code, please retry.")), 500

        remaining = row["quantity"] - qty
        db.commit()
    except Exception:
        db.rollback()
        raise

    lang = get_lang()
    cat = row["category"]
    return jsonify(
        reservation={
            "id": res_cur.lastrowid,
            "code": code,
            "item_id": item_id,
            "item_name": row["name"],
            "category": cat,
            "category_label": CATEGORIES_EN.get(cat, cat) if lang == "en" else cat,
            "store_id": row["store_id"],
            "store_name": row["store_name"],
            "address": row["address"],
            "phone": row["phone"],
            "lat": row["lat"],
            "lng": row["lng"],
            "buyer_name": buyer_name,
            "buyer_phone": buyer_phone,
            "note": note,
            "quantity": qty,
            "unit_price": unit_price,
            "original_price": row["original_price"],
            "discount_percent": row["discount_percent"],
            "total_price": total_price,
            "saved_amount": saved_amount,
            "expiry_date": row["expiry_date"],
            "remaining_quantity": remaining,
            "status": "reserved",
            "created_at": now,
        }
    ), 201


@app.route("/api/reservations")
def api_reservations():
    """Tra cứu trạng thái các mã đặt giữ của người mua."""
    raw = request.args.get("codes", "")
    codes = [c.strip().upper() for c in raw.split(",") if c.strip()][:50]
    if not codes:
        return jsonify(reservations=[])
    placeholders = ",".join("?" for _ in codes)
    rows = get_db().execute(
        f"""SELECT r.*, i.name AS item_name, i.category, i.expiry_date,
                   s.name AS store_name, s.address, s.phone, s.lat, s.lng
            FROM reservations r
            JOIN items i ON i.id = r.item_id
            JOIN stores s ON s.id = r.store_id
            WHERE r.code IN ({placeholders})
            ORDER BY r.id DESC""",
        codes,
    ).fetchall()
    lang = get_lang()
    return jsonify(reservations=[reservation_to_dict(r, lang=lang) for r in rows])


@app.route("/api/reservations/<code>/cancel", methods=["POST"])
def api_cancel_reservation(code):
    """Hủy đơn đặt giữ (hoàn lại số lượng vào kệ)."""
    norm_code = code.strip().upper()
    db = get_db()
    try:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM reservations WHERE code = ?", (norm_code,)).fetchone()
        if row is None:
            db.rollback()
            return jsonify(error=msg("Không tìm thấy mã đặt giữ.", "Reservation code not found.")), 404
        if row["status"] != "reserved":
            db.rollback()
            return jsonify(error=msg("Đơn này đã được xử lý hoặc hủy trước đó.", "This reservation was already processed or cancelled.")), 400
        db.execute("UPDATE reservations SET status = 'cancelled' WHERE id = ?", (row["id"],))
        db.execute("UPDATE items SET quantity = quantity + ? WHERE id = ?", (row["quantity"], row["item_id"]))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return jsonify(ok=True, code=norm_code, status="cancelled")


# ------------------------------------------------------------- Store views
@app.route("/cua-hang/dang-ky", methods=["GET", "POST"])
def store_register():
    if request.method == "POST":
        f = request.form
        name, email = f.get("name", "").strip(), f.get("email", "").strip().lower()
        address, phone = f.get("address", "").strip(), f.get("phone", "").strip()
        password = f.get("password", "")
        try:
            lat, lng = float(f.get("lat", "")), float(f.get("lng", ""))
        except ValueError:
            lat = lng = None
        img_blob, img_mime, img_err = parse_uploaded_image(request.files.get("image"))
        if not (name and email and address and len(password) >= 6):
            flash(msg("Vui lòng điền đủ thông tin (mật khẩu tối thiểu 6 ký tự).",
                      "Please complete all required fields (password at least 6 characters)."), "error")
        elif lat is None or not (-90 <= lat <= 90 and -180 <= lng <= 180):
            flash(msg("Hãy chọn vị trí cửa hàng trên bản đồ.", "Please pin your store location on the map."), "error")
        elif img_err:
            flash(img_err, "error")
        else:
            try:
                db = get_db()
                cur = db.execute(
                    """INSERT INTO stores(name,email,password_hash,address,phone,lat,lng,image_blob,image_mime)
                       VALUES(?,?,?,?,?,?,?,?,?)""",
                    (name, email, generate_password_hash(password), address, phone, lat, lng, img_blob, img_mime))
                db.commit()
                session["store_id"] = cur.lastrowid
                flash(msg("Đăng ký thành công! Hãy đăng sản phẩm cận date đầu tiên.",
                          "Registration successful! Add your first near-expiry product."), "ok")
                return redirect(url_for("dashboard"))
            except sqlite3.IntegrityError:
                flash(msg("Email này đã được đăng ký.", "This email is already registered."), "error")
    return render_template("register.html")


@app.route("/cua-hang/dang-nhap", methods=["GET", "POST"])
def store_login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        row = get_db().execute("SELECT * FROM stores WHERE email=?", (email,)).fetchone()
        if row and check_password_hash(row["password_hash"], request.form.get("password", "")):
            session["store_id"] = row["id"]
            return redirect(url_for("dashboard"))
        flash(msg("Email hoặc mật khẩu không đúng.", "Incorrect email or password."), "error")
    return render_template("login.html")


@app.route("/cua-hang/dang-xuat")
def store_logout():
    lang = session.get("lang")
    session.clear()
    if lang:
        session["lang"] = lang
    return redirect(url_for("index"))


@app.route("/cua-hang", methods=["GET", "POST"])
@login_required
def dashboard():
    db = get_db()
    store = db.execute("SELECT * FROM stores WHERE id=?", (session["store_id"],)).fetchone()
    if store is None:
        session.clear()
        return redirect(url_for("store_login"))

    if request.method == "POST":
        f = request.form
        name, category = f.get("name", "").strip(), f.get("category", "")
        try:
            price = int(f.get("original_price", ""))
            qty = int(f.get("quantity", ""))
            expiry = datetime.strptime(f.get("expiry_date", ""), "%Y-%m-%d").date()
            left = (expiry - date.today()).days
            percent = int(f.get("discount_percent") or suggest_discount(left))
        except ValueError:
            flash(msg("Dữ liệu không hợp lệ, vui lòng kiểm tra lại.", "Invalid input, please check again."), "error")
            return redirect(url_for("dashboard"))
        if not name or category not in CATEGORIES or price <= 0 or qty <= 0:
            flash(msg("Vui lòng nhập đủ tên, nhóm hàng, giá và số lượng hợp lệ.",
                      "Please provide a valid name, category, price, and quantity."), "error")
        elif left < 0:
            flash(msg("Không thể đăng sản phẩm đã hết hạn.", "Cannot list an already expired product."), "error")
        elif left > MAX_DAYS_WINDOW:
            flash(msg(f"Chỉ đăng sản phẩm còn tối đa {MAX_DAYS_WINDOW} ngày hạn sử dụng.",
                      f"Only products within {MAX_DAYS_WINDOW} days of expiry can be listed."), "error")
        elif not (MIN_DISCOUNT <= percent <= 90):
            flash(msg(f"Mức giảm giá phải từ {MIN_DISCOUNT}% đến 90%.",
                      f"Discount must be between {MIN_DISCOUNT}% and 90%."), "error")
        else:
            db.execute("""INSERT INTO items(store_id,name,category,original_price,discount_percent,
                          expiry_date,quantity,created_at) VALUES(?,?,?,?,?,?,?,?)""",
                       (store["id"], name, category, price, percent, expiry.isoformat(), qty,
                        datetime.now().isoformat(timespec="seconds")))
            db.commit()
            flash(msg(f"Đã đăng “{name}” giảm {percent}%. Người mua quanh đây sẽ nhận thông báo.",
                      f"Listed “{name}” at {percent}% off. Nearby shoppers will be notified."), "ok")
        return redirect(url_for("dashboard"))

    lang = get_lang()
    rows = db.execute(
        """SELECT i.*, s.name AS store_name, s.address, s.phone, s.lat, s.lng
           FROM items i JOIN stores s ON s.id = i.store_id
           WHERE i.store_id=? ORDER BY i.expiry_date""", (store["id"],)).fetchall()
    items = [row_to_deal(r, lang=lang) for r in rows]
    res_rows = db.execute(
        """SELECT r.*, i.name AS item_name, i.category, i.expiry_date,
                  s.name AS store_name, s.address, s.phone, s.lat, s.lng
           FROM reservations r
           JOIN items i ON i.id = r.item_id
           JOIN stores s ON s.id = r.store_id
           WHERE r.store_id=? ORDER BY r.id DESC LIMIT 30""",
        (store["id"],),
    ).fetchall()
    reservations = [reservation_to_dict(r, lang=lang) for r in res_rows]
    return render_template("dashboard.html", store=store, items=items, reservations=reservations,
                           categories=CATEGORIES,
                           is_demo=store["email"].endswith("@demo.vn"),
                           has_image=bool(store["image_mime"]),
                           max_days=MAX_DAYS_WINDOW, min_discount=MIN_DISCOUNT,
                           today=date.today().isoformat(),
                           max_date=(date.today() + timedelta(days=MAX_DAYS_WINDOW)).isoformat())


@app.route("/cua-hang/anh", methods=["POST"])
@login_required
def store_update_image():
    db = get_db()
    store = db.execute("SELECT id, email FROM stores WHERE id=?", (session["store_id"],)).fetchone()
    if store is None or store["email"].endswith("@demo.vn"):
        flash(msg("Tài khoản mẫu không hỗ trợ đổi ảnh.", "Demo stores cannot change store images."), "warn")
        return redirect(url_for("dashboard"))
    if request.form.get("action") == "remove":
        db.execute("UPDATE stores SET image_blob=NULL, image_mime=NULL WHERE id=?", (store["id"],))
        db.commit()
        flash(msg("Đã gỡ ảnh cửa hàng.", "Store picture removed."), "ok")
        return redirect(url_for("dashboard"))
    img_blob, img_mime, img_err = parse_uploaded_image(request.files.get("image"))
    if img_err:
        flash(img_err, "error")
    elif not img_blob:
        flash(msg("Vui lòng chọn một file ảnh trước khi lưu.", "Please select an image file first."), "warn")
    else:
        db.execute("UPDATE stores SET image_blob=?, image_mime=? WHERE id=?", (img_blob, img_mime, store["id"]))
        db.commit()
        flash(msg("Đã cập nhật ảnh cửa hàng!", "Store picture updated!"), "ok")
    return redirect(url_for("dashboard"))


@app.route("/cua-hang/dat-giu/<int:res_id>/cap-nhat", methods=["POST"])
@login_required
def reservation_update(res_id):
    db = get_db()
    action = request.form.get("action")
    row = db.execute("SELECT * FROM reservations WHERE id=? AND store_id=?", (res_id, session["store_id"])).fetchone()
    if row is None:
        flash(msg("Không tìm thấy đơn đặt giữ.", "Reservation not found."), "error")
        return redirect(url_for("dashboard"))
    if action == "complete" and row["status"] == "reserved":
        db.execute("UPDATE reservations SET status='completed' WHERE id=?", (res_id,))
        flash(msg(f"Đã xác nhận khách nhận đơn {row['code']}!", f"Marked order {row['code']} as picked up!"), "ok")
    elif action == "cancel" and row["status"] == "reserved":
        db.execute("UPDATE reservations SET status='cancelled' WHERE id=?", (res_id,))
        db.execute("UPDATE items SET quantity = quantity + ? WHERE id=?", (row["quantity"], row["item_id"]))
        flash(msg(f"Đã hủy đơn {row['code']} và hoàn lại {row['quantity']} phần lên kệ.",
                  f"Cancelled order {row['code']} and restored {row['quantity']} to stock."), "ok")
    db.commit()
    return redirect(url_for("dashboard"))


@app.route("/cua-hang/san-pham/<int:item_id>/cap-nhat", methods=["POST"])
@login_required
def item_update(item_id):
    db = get_db()
    action = request.form.get("action")
    if action == "soldout":
        db.execute("UPDATE items SET quantity=0 WHERE id=? AND store_id=?", (item_id, session["store_id"]))
        flash(msg("Đã đánh dấu hết hàng.", "Marked as sold out."), "ok")
    elif action == "delete":
        db.execute("DELETE FROM items WHERE id=? AND store_id=?", (item_id, session["store_id"]))
        flash(msg("Đã xóa sản phẩm.", "Product deleted."), "ok")
    db.commit()
    return redirect(url_for("dashboard"))


# --------------------------------------------------------------------- Main
init_db()
seed_demo()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=bool(os.environ.get("DEBUG")))
