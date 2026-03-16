# =================================================================
#  SmartPark – College Parking Web App
#  PWA + QR Code + Public Deployment Ready
#
#  INSTALL (run once):
#    pip install flask flask-cors werkzeug opencv-python ultralytics qrcode pillow gunicorn
#
#  RUN LOCALLY:
#    python server.py
#
#  DEPLOY TO RENDER (free):
#    See README.txt for full deployment steps
# =================================================================

import os, socket, datetime, threading, time, functools
import random, secrets, re, sqlite3, smtplib, io
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

from flask import (Flask, Response, jsonify, request,
                   session, g, render_template, send_from_directory)
from flask_cors import CORS
from werkzeug.security import generate_password_hash, check_password_hash

# ── CONFIG ────────────────────────────────────────────────────
COLLEGE_NAME        = os.environ.get("COLLEGE_NAME",   "SmartPark University")
ADMIN_EMAIL         = os.environ.get("ADMIN_EMAIL",    "admin@gmail.com")
ADMIN_PASSWORD      = os.environ.get("ADMIN_PASSWORD", "Admin@123")
ADMIN_NAME          = os.environ.get("ADMIN_NAME",     "Admin")
SMTP_FROM           = os.environ.get("SMTP_FROM",      "yourgmail@gmail.com")
SMTP_PASS           = os.environ.get("SMTP_PASS",      "xxxx xxxx xxxx xxxx")
ALERTS_ON           = os.environ.get("ALERTS_ON",      "true").lower() == "true"
TOTAL_SLOTS         = int(os.environ.get("TOTAL_SLOTS", "10"))
EXPIRY_WARN_MINUTES = int(os.environ.get("EXPIRY_WARN_MINUTES", "30"))
PORT                = int(os.environ.get("PORT", "5000"))

# Public URL used in QR code (set this on Render/cloud, leave blank for auto-detect)
PUBLIC_URL = os.environ.get("PUBLIC_URL", "")
RENDER_EXTERNAL_URL = os.environ.get("RENDER_EXTERNAL_URL", "")

# ── OpenCV ────────────────────────────────────────────────────
try:
    import cv2
    CV2_OK = True
    print("[OK] OpenCV loaded")
except Exception:
    CV2_OK = False
    print("[INFO] No OpenCV – camera disabled")

# ── YOLO ─────────────────────────────────────────────────────
YOLO_OK = False
_model  = None
if CV2_OK:
    try:
        from ultralytics import YOLO
        _model  = YOLO("yolov8n.pt")
        YOLO_OK = True
        print("[OK] YOLO loaded")
    except Exception as e:
        print("[INFO] YOLO unavailable – " + str(e))

# ── Flask ─────────────────────────────────────────────────────
app = Flask(__name__, static_folder="static", template_folder="templates")
app.secret_key = os.environ.get("SECRET_KEY", "smartpark_secret_2025_xK9#mP")
app.config.update(
    SESSION_COOKIE_SAMESITE    = "Lax",
    SESSION_COOKIE_SECURE      = os.environ.get("HTTPS", "false") == "true",
    PERMANENT_SESSION_LIFETIME = datetime.timedelta(hours=24),
)
CORS(app, supports_credentials=True, origins="*",
     allow_headers=["Content-Type", "X-Token"],
     methods=["GET", "POST", "OPTIONS"])

DB      = os.environ.get("DB_PATH", "parking.db")
_TOKENS = {}

# ── Helpers ───────────────────────────────────────────────────
def get_local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80)); ip = s.getsockname()[0]; s.close()
        return ip
    except Exception:
        return "localhost"

def get_app_url():
    if PUBLIC_URL:
        return PUBLIC_URL.rstrip("/")
    if RENDER_EXTERNAL_URL:
        return RENDER_EXTERNAL_URL.rstrip("/")
    return "http://" + get_local_ip() + ":" + str(PORT)

# =================================================================
#  SERVE FRONTEND + PWA FILES
# =================================================================

@app.route("/")
def index():
    return render_template("index.html", college=COLLEGE_NAME)

@app.route("/sw.js")
def sw():
    """Service worker must be served from root scope."""
    response = send_from_directory("static", "sw.js")
    response.headers["Content-Type"]  = "application/javascript"
    response.headers["Cache-Control"] = "no-cache"
    response.headers["Service-Worker-Allowed"] = "/"
    return response

@app.route("/manifest.json")
def manifest():
    url = get_app_url()
    return jsonify({
        "name":             COLLEGE_NAME + " – Smart Parking",
        "short_name":       "SmartPark",
        "description":      "Smart Parking System for " + COLLEGE_NAME + ". Book slots, track availability, and manage parking in real time.",
        "start_url":        "/",
        "display":          "standalone",
        "orientation":      "portrait-primary",
        "background_color": "#070d19",
        "theme_color":      "#00d68f",
        "lang":             "en",
        "scope":            "/",
        "categories":       ["productivity", "utilities"],
        "screenshots": [
            {"src": url + "/static/icons/screenshot.png",
             "sizes": "540x720", "type": "image/png"}
        ],
        "icons": [
            {"src": url + "/static/icons/icon-72.png",  "sizes": "72x72",   "type": "image/png", "purpose": "any maskable"},
            {"src": url + "/static/icons/icon-96.png",  "sizes": "96x96",   "type": "image/png", "purpose": "any maskable"},
            {"src": url + "/static/icons/icon-128.png", "sizes": "128x128", "type": "image/png", "purpose": "any maskable"},
            {"src": url + "/static/icons/icon-144.png", "sizes": "144x144", "type": "image/png", "purpose": "any maskable"},
            {"src": url + "/static/icons/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"},
            {"src": url + "/static/icons/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"},
        ],
        "shortcuts": [
            {"name": "Book a Slot", "url": "/?open=book",   "description": "Book a parking slot"},
            {"name": "My Bookings", "url": "/?open=mybookings", "description": "View my bookings"},
        ]
    })

# ── QR Code Endpoint ──────────────────────────────────────────
@app.route("/qr")
def qr_page():
    """Returns an HTML page with QR code for sharing."""
    url = get_app_url()
    return render_template("qr.html", url=url, college=COLLEGE_NAME)

@app.route("/api/qr.png")
def qr_image():
    """Returns QR code as PNG image."""
    try:
        import qrcode
        url = request.args.get("url", get_app_url())
        qr  = qrcode.QRCode(version=1, error_correction=qrcode.constants.ERROR_CORRECT_H,
                             box_size=10, border=4)
        qr.add_data(url)
        qr.make(fit=True)
        img = qr.make_image(fill_color="#00d68f", back_color="#070d19")
        buf = io.BytesIO()
        img.save(buf, "PNG")
        buf.seek(0)
        return Response(buf.read(), mimetype="image/png")
    except Exception as e:
        return jsonify({"error": str(e)}), 500

# ── Icons (auto-generated if PIL available) ───────────────────
@app.route("/static/icons/<filename>")
def icon(filename):
    # Serve from disk if exists
    path = os.path.join("static", "icons", filename)
    if os.path.exists(path):
        return send_from_directory(os.path.join("static", "icons"), filename)
    # Generate on-the-fly
    try:
        from PIL import Image, ImageDraw, ImageFont
        size_map = {"icon-72.png":72,"icon-96.png":96,"icon-128.png":128,
                    "icon-144.png":144,"icon-192.png":192,"icon-512.png":512,
                    "screenshot.png":192}
        size = size_map.get(filename, 192)
        img  = Image.new("RGB", (size, size), "#070d19")
        d    = ImageDraw.Draw(img)
        d.rounded_rectangle([size//8, size//8, size-size//8, size-size//8],
                             radius=size//5, fill="#00d68f")
        font_size = int(size * 0.45)
        try:
            fnt = ImageFont.truetype("arial.ttf", font_size)
        except Exception:
            fnt = ImageFont.load_default()
        d.text((size//2, size//2), "P", fill="#000000", anchor="mm", font=fnt)
        buf = io.BytesIO()
        img.save(buf, "PNG")
        buf.seek(0)
        return Response(buf.read(), mimetype="image/png")
    except Exception:
        return Response(b"", mimetype="image/png")

# =================================================================
#  DATABASE
# =================================================================

def get_db():
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    return c

def init_db():
    c = get_db()
    c.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            name         TEXT    NOT NULL,
            email        TEXT    UNIQUE NOT NULL,
            password     TEXT    NOT NULL,
            phone        TEXT    DEFAULT '',
            role         TEXT    DEFAULT 'user',
            last_login   TEXT    DEFAULT '',
            created_at   TEXT    DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS slots (
            id     INTEGER PRIMARY KEY AUTOINCREMENT,
            name   TEXT    UNIQUE NOT NULL,
            status TEXT    DEFAULT 'empty',
            cam_x  REAL    DEFAULT 0, cam_y REAL DEFAULT 0,
            cam_w  REAL    DEFAULT 0, cam_h REAL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS bookings (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id       INTEGER NOT NULL,
            slot_id       INTEGER NOT NULL,
            vehicle_no    TEXT    NOT NULL,
            date          TEXT    NOT NULL,
            time_in       TEXT    NOT NULL,
            time_out      TEXT    DEFAULT '',
            status        TEXT    DEFAULT 'active',
            cancel_by     TEXT    DEFAULT '',
            expiry_warned INTEGER DEFAULT 0,
            created_at    TEXT    DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(user_id) REFERENCES users(id),
            FOREIGN KEY(slot_id) REFERENCES slots(id)
        );
        CREATE TABLE IF NOT EXISTS cam_log (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            slot_id      INTEGER NOT NULL,
            event        TEXT    NOT NULL,
            vehicle_hint TEXT    DEFAULT '',
            confidence   REAL    DEFAULT 0,
            logged_at    TEXT    DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS login_history (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            email     TEXT NOT NULL,
            logged_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
    """)
    c.execute("INSERT OR IGNORE INTO users(name,email,password,role) VALUES(?,?,?,?)",
              (ADMIN_NAME, ADMIN_EMAIL, generate_password_hash(ADMIN_PASSWORD), "admin"))
    for n in range(1, TOTAL_SLOTS + 1):
        c.execute("INSERT OR IGNORE INTO slots(name) VALUES(?)", ("S" + str(n).zfill(2),))
    c.commit(); c.close()
    print("[DB] Ready – " + str(TOTAL_SLOTS) + " slots (S01–S" + str(TOTAL_SLOTS).zfill(2) + ")")

# Gunicorn imports `server:app` and does not execute `__main__`.
# Initialize the database on import so the service boots reliably.
try:
    init_db()
except Exception as _e:
    print("[DB-ERR] " + str(_e))

# =================================================================
#  EMAIL
# =================================================================

def _send_email(to, subject, html):
    if not ALERTS_ON or "yourgmail" in SMTP_FROM or "xxxx" in SMTP_PASS:
        print("[EMAIL-SKIP] → " + to); return
    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"]    = COLLEGE_NAME + " Parking <" + SMTP_FROM + ">"
        msg["To"]      = to
        msg.attach(MIMEText(html, "html"))
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=20) as s:
            s.login(SMTP_FROM, SMTP_PASS); s.sendmail(SMTP_FROM, to, msg.as_string())
        print("[EMAIL-OK] → " + to)
    except Exception as e:
        print("[EMAIL-ERR] " + str(e))

def send_email(to, subject, html):
    threading.Thread(target=_send_email, args=(to, subject, html), daemon=True).start()

def _card(accent, icon, title, body):
    return (f'<div style="font-family:Arial,sans-serif;max-width:560px;margin:auto">'
            f'<div style="background:#0f172a;padding:22px;border-radius:10px 10px 0 0">'
            f'<h2 style="color:{accent};margin:0">{icon} {title}</h2>'
            f'<p style="color:#94a3b8;font-size:11px;margin:4px 0 0">{COLLEGE_NAME} · Smart Parking</p></div>'
            f'<div style="background:#fff;border:1px solid #e2e8f0;border-radius:0 0 10px 10px;padding:26px">'
            f'{body}<p style="color:#94a3b8;font-size:11px;margin-top:20px">© {COLLEGE_NAME}</p></div></div>')

def _tbl(*rows): return '<table style="width:100%;border-collapse:collapse;font-size:13px;margin:14px 0">' + "".join(rows) + "</table>"
def _tr(l, v, bg="#fff"): return f'<tr style="background:{bg}"><td style="padding:9px 12px;border:1px solid #e2e8f0;color:#64748b;width:35%">{l}</td><td style="padding:9px 12px;border:1px solid #e2e8f0"><strong>{v}</strong></td></tr>'

def email_login(name, to, when):
    send_email(to, "SmartPark – Login Alert", _card("#22c55e", "🔐", "Login Detected",
        f"<p>Hello <strong>{name}</strong>, a login was detected.</p>" +
        _tbl(_tr("Time", when, "#f8fafc"), _tr("Account", to)) +
        "<p style='color:#ef4444;font-size:13px'>Not you? Change your password.</p>"))

def email_booking(name, to, slot, vno, date, tin, tout):
    send_email(to, f"SmartPark – Slot {slot} Confirmed", _card("#22c55e", "✅", "Booking Confirmed",
        f"<p>Hello <strong>{name}</strong>!</p>" +
        _tbl(_tr("Slot", slot, "#f0fdf4"), _tr("Vehicle", vno), _tr("Date", date, "#f8fafc"),
             _tr("Entry", tin), _tr("Exit", tout or "Open", "#f8fafc"))))

def email_expiry(name, to, slot, vno, tout):
    send_email(to, f"SmartPark – Slot {slot} Expiring ⚠",
        _card("#f59e0b", "⏰", "Parking Expiring Soon",
        f"<p>Hello <strong>{name}</strong>, slot <strong>{slot}</strong> expires at <strong style='color:#ef4444'>{tout}</strong>.</p>" +
        _tbl(_tr("Slot", slot), _tr("Vehicle", vno), _tr("Expires", tout, "#fff7ed")) +
        "<p>Please return or extend your booking.</p>"))

def email_unauthorized(admin_to, slot):
    send_email(admin_to, f"SmartPark – Unauthorized Parking in {slot} 🚨",
        _card("#ef4444", "🚨", "Unauthorized Parking",
        f"<p>Unauthorized vehicle detected in <strong>{slot}</strong>.</p>" +
        _tbl(_tr("Slot", slot), _tr("Status", "UNAUTHORIZED", "#fff1f2")) +
        "<p>Please check the camera and take action.</p>"))

def email_cancel(name, to, slot, vno, date, by):
    send_email(to, f"SmartPark – Booking Cancelled",
        _card("#ef4444", "❌", "Booking Cancelled",
        f"<p>Hello <strong>{name}</strong>, your booking was cancelled by {by}.</p>" +
        _tbl(_tr("Slot", slot), _tr("Vehicle", vno), _tr("Date", date, "#f8fafc"))))

# =================================================================
#  AUTH HELPERS
# =================================================================

def get_current_user():
    tok = request.headers.get("X-Token", "")
    if tok and tok in _TOKENS: return _TOKENS[tok]
    if "uid" in session: return {k: session[k] for k in ("uid","role","name","email")}
    return None

def login_required(f):
    @functools.wraps(f)
    def w(*a, **k):
        u = get_current_user()
        if not u: return jsonify({"ok":False,"error":"Login required","need_auth":True}), 401
        g.user = u; return f(*a, **k)
    return w

def admin_required(f):
    @functools.wraps(f)
    def w(*a, **k):
        u = getattr(g,"user",None) or get_current_user()
        if not u: return jsonify({"ok":False,"error":"Login required","need_auth":True}), 401
        if u["role"] != "admin": return jsonify({"ok":False,"error":"Admin only"}), 403
        g.user = u; return f(*a, **k)
    return w

# =================================================================
#  AUTH ROUTES
# =================================================================

@app.route("/api/register", methods=["POST"])
def register():
    d = request.json or {}
    name  = (d.get("name") or "").strip()
    email = (d.get("email") or "").strip().lower()
    pw    = d.get("password") or ""
    phone = (d.get("phone") or "").strip()
    if not name:    return jsonify({"ok":False,"error":"Name required"}), 400
    if not email:   return jsonify({"ok":False,"error":"Email required"}), 400
    if len(pw) < 6: return jsonify({"ok":False,"error":"Password min 6 chars"}), 400
    if not re.match(r"[^@]+@[^@]+\.[^@]+", email):
        return jsonify({"ok":False,"error":"Invalid email"}), 400
    try:
        c = get_db()
        c.execute("INSERT INTO users(name,email,password,phone) VALUES(?,?,?,?)",
                  (name, email, generate_password_hash(pw), phone))
        c.commit(); c.close()
        return jsonify({"ok":True,"message":"Account created! Please login."})
    except sqlite3.IntegrityError:
        return jsonify({"ok":False,"error":"Email already registered"}), 409

@app.route("/api/login", methods=["POST"])
def login():
    d     = request.json or {}
    email = (d.get("email") or "").strip().lower()
    pw    = d.get("password") or ""
    if not email or not pw:
        return jsonify({"ok":False,"error":"Email and password required"}), 400
    c    = get_db()
    user = c.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
    if not user or not check_password_hash(user["password"], pw):
        c.close(); return jsonify({"ok":False,"error":"Incorrect email or password"}), 401
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    c.execute("UPDATE users SET last_login=? WHERE id=?", (now, user["id"]))
    c.execute("INSERT INTO login_history(email) VALUES(?)", (email,))
    c.commit(); c.close()
    session.permanent = True
    session.update({"uid":user["id"],"role":user["role"],"name":user["name"],"email":user["email"]})
    tok = secrets.token_hex(32)
    _TOKENS[tok] = {"uid":user["id"],"role":user["role"],"name":user["name"],"email":user["email"]}
    email_login(user["name"], user["email"], datetime.datetime.now().strftime("%d %b %Y at %I:%M %p"))
    return jsonify({"ok":True,"token":tok,"id":user["id"],
                    "name":user["name"],"role":user["role"],"email":user["email"]})

@app.route("/api/logout", methods=["POST"])
def logout():
    _TOKENS.pop(request.headers.get("X-Token",""), None)
    session.clear()
    return jsonify({"ok":True})

@app.route("/api/whoami")
def whoami():
    u = get_current_user()
    if not u: return jsonify({"loggedIn":False})
    return jsonify({"loggedIn":True, **u})

@app.route("/api/email-suggestions")
def email_suggestions():
    q   = (request.args.get("q") or "").strip().lower()
    c   = get_db()
    sql = ("SELECT DISTINCT email FROM login_history WHERE lower(email) LIKE ? ORDER BY logged_at DESC LIMIT 8"
           if q else "SELECT DISTINCT email FROM login_history ORDER BY logged_at DESC LIMIT 8")
    rows = c.execute(sql, (q+"%",) if q else ()).fetchall()
    c.close()
    return jsonify({"emails": [r["email"] for r in rows]})

# =================================================================
#  SLOTS
# =================================================================

@app.route("/api/slots")
def get_slots():
    c=get_db(); rows=c.execute("SELECT * FROM slots ORDER BY name").fetchall(); c.close()
    return jsonify([dict(r) for r in rows])

@app.route("/api/slots/stats")
def slot_stats():
    c=get_db()
    def n(sql): return c.execute(sql).fetchone()[0]
    out={"total":n("SELECT COUNT(*) FROM slots"),
         "empty":n("SELECT COUNT(*) FROM slots WHERE status='empty'"),
         "booked":n("SELECT COUNT(*) FROM slots WHERE status='booked'"),
         "occupied":n("SELECT COUNT(*) FROM slots WHERE status='occupied'"),
         "unauthorized":n("SELECT COUNT(*) FROM slots WHERE status='unauthorized'")}
    c.close(); return jsonify(out)

# =================================================================
#  BOOKINGS
# =================================================================

@app.route("/api/book", methods=["POST"])
@login_required
def book():
    u=g.user; d=request.json or {}
    sid=d.get("slot_id"); vno=(d.get("vehicle_no") or "").strip().upper()
    date=d.get("date") or datetime.date.today().isoformat()
    tin=d.get("time_in") or datetime.datetime.now().strftime("%H:%M")
    tout=d.get("time_out") or ""
    if not sid: return jsonify({"ok":False,"error":"Select a slot"}), 400
    if not vno: return jsonify({"ok":False,"error":"Vehicle number required"}), 400
    c=get_db()
    slot=c.execute("SELECT * FROM slots WHERE id=?", (sid,)).fetchone()
    if not slot: c.close(); return jsonify({"ok":False,"error":"Slot not found"}), 404
    if slot["status"] != "empty": c.close(); return jsonify({"ok":False,"error":slot["name"]+" is not available"}), 409
    dup=c.execute("SELECT id FROM bookings WHERE user_id=? AND date=? AND status='active'", (u["uid"],date)).fetchone()
    if dup: c.close(); return jsonify({"ok":False,"error":"You already have a booking for this date"}), 409
    c.execute("INSERT INTO bookings(user_id,slot_id,vehicle_no,date,time_in,time_out) VALUES(?,?,?,?,?,?)",
              (u["uid"],sid,vno,date,tin,tout))
    c.execute("UPDATE slots SET status='booked' WHERE id=?", (sid,))
    c.commit(); c.close()
    email_booking(u["name"],u["email"],slot["name"],vno,date,tin,tout)
    return jsonify({"ok":True,"message":"Slot "+slot["name"]+" booked!"})

@app.route("/api/bookings/mine")
@login_required
def my_bookings():
    u=g.user; c=get_db()
    rows=c.execute("""SELECT b.*,s.name AS slot_name,s.status AS slot_status
        FROM bookings b JOIN slots s ON b.slot_id=s.id WHERE b.user_id=?
        ORDER BY b.created_at DESC""", (u["uid"],)).fetchall()
    c.close(); return jsonify([dict(r) for r in rows])

@app.route("/api/bookings/<int:bid>/cancel", methods=["POST"])
@login_required
def cancel_own(bid):
    u=g.user; c=get_db()
    b=c.execute("SELECT b.*,s.name AS sname FROM bookings b JOIN slots s ON b.slot_id=s.id WHERE b.id=? AND b.user_id=?", (bid,u["uid"])).fetchone()
    if not b: c.close(); return jsonify({"ok":False,"error":"Not found"}), 404
    if b["status"] != "active": c.close(); return jsonify({"ok":False,"error":"Cannot cancel"}), 400
    c.execute("UPDATE bookings SET status='cancelled',cancel_by='user' WHERE id=?", (bid,))
    c.execute("UPDATE slots SET status='empty' WHERE id=?", (b["slot_id"],))
    c.commit(); c.close()
    return jsonify({"ok":True,"message":"Booking cancelled"})

# =================================================================
#  ADMIN
# =================================================================

@app.route("/api/admin/stats")
@login_required
@admin_required
def admin_stats():
    today=datetime.date.today().isoformat(); c=get_db()
    def n(sql,*a): return c.execute(sql,a).fetchone()[0]
    out={"users":n("SELECT COUNT(*) FROM users WHERE role='user'"),
         "bookings":n("SELECT COUNT(*) FROM bookings"),
         "active":n("SELECT COUNT(*) FROM bookings WHERE status='active'"),
         "today":n("SELECT COUNT(*) FROM bookings WHERE date=? AND status='active'",today),
         "total":n("SELECT COUNT(*) FROM slots"),
         "empty":n("SELECT COUNT(*) FROM slots WHERE status='empty'"),
         "booked":n("SELECT COUNT(*) FROM slots WHERE status='booked'"),
         "occupied":n("SELECT COUNT(*) FROM slots WHERE status='occupied'"),
         "unauthorized":n("SELECT COUNT(*) FROM slots WHERE status='unauthorized'")}
    c.close(); return jsonify(out)

@app.route("/api/admin/slots-detail")
@login_required
@admin_required
def admin_slots_detail():
    c=get_db()
    rows=c.execute("""SELECT s.id,s.name,s.status,b.id AS bid,b.vehicle_no,b.date,b.time_in,b.time_out,
        u.name AS uname,u.email AS uemail,u.phone AS uphone
        FROM slots s LEFT JOIN bookings b ON b.slot_id=s.id AND b.status='active'
        LEFT JOIN users u ON b.user_id=u.id ORDER BY s.name""").fetchall()
    c.close(); return jsonify([dict(r) for r in rows])

@app.route("/api/admin/cancel/<int:bid>", methods=["POST"])
@login_required
@admin_required
def admin_cancel(bid):
    c=get_db()
    b=c.execute("""SELECT b.*,s.name AS sname,u.name AS uname,u.email AS uemail
        FROM bookings b JOIN slots s ON b.slot_id=s.id JOIN users u ON b.user_id=u.id WHERE b.id=?""", (bid,)).fetchone()
    if not b: c.close(); return jsonify({"ok":False,"error":"Not found"}), 404
    if b["status"] != "active": c.close(); return jsonify({"ok":False,"error":"Not active"}), 400
    c.execute("UPDATE bookings SET status='cancelled',cancel_by='admin' WHERE id=?", (bid,))
    c.execute("UPDATE slots SET status='empty' WHERE id=?", (b["slot_id"],))
    c.commit(); c.close()
    email_cancel(b["uname"],b["uemail"],b["sname"],b["vehicle_no"],b["date"],"admin")
    return jsonify({"ok":True,"message":"Cancelled and user notified"})

@app.route("/api/admin/bookings")
@login_required
@admin_required
def admin_bookings():
    c=get_db()
    rows=c.execute("""SELECT b.id,b.vehicle_no,b.date,b.time_in,b.time_out,b.status,b.cancel_by,b.created_at,
        u.name AS uname,u.email AS uemail,u.phone AS uphone,s.name AS sname
        FROM bookings b JOIN users u ON b.user_id=u.id JOIN slots s ON b.slot_id=s.id
        ORDER BY b.status='active' DESC,b.created_at DESC LIMIT 500""").fetchall()
    c.close(); return jsonify([dict(r) for r in rows])

@app.route("/api/admin/users")
@login_required
@admin_required
def admin_users():
    c=get_db()
    rows=c.execute("SELECT id,name,email,phone,role,last_login,created_at FROM users ORDER BY created_at DESC").fetchall()
    c.close(); return jsonify([dict(r) for r in rows])

@app.route("/api/admin/clear-unauthorized/<int:sid>", methods=["POST"])
@login_required
@admin_required
def clear_unauth(sid):
    c=get_db(); c.execute("UPDATE slots SET status='empty' WHERE id=? AND status='unauthorized'", (sid,))
    c.commit(); c.close(); return jsonify({"ok":True})

# =================================================================
#  CAMERA + YOLO
# =================================================================

_cam_on=False; _frame=None; _frame_lk=threading.Lock()

def _sim_loop():
    while _cam_on:
        time.sleep(8)
        c=get_db(); rows=c.execute("SELECT id FROM slots WHERE status!='booked'").fetchall()
        for p in random.sample(list(rows), min(3, len(rows))):
            st=random.choice(["empty","empty","empty","occupied"])
            if c.execute("SELECT status FROM slots WHERE id=?", (p["id"],)).fetchone()["status"] != st:
                c.execute("UPDATE slots SET status=? WHERE id=?", (st,p["id"]))
                c.execute("INSERT INTO cam_log(slot_id,event,confidence) VALUES(?,?,?)",
                          (p["id"],st,round(random.uniform(0.82,0.97),2)))
        c.commit(); c.close()

def _camera_loop():
    global _cam_on, _frame
    if not CV2_OK: _sim_loop(); return
    cap=None
    for dev in range(3):
        t=cv2.VideoCapture(dev)
        if t.isOpened(): cap=t; break
        t.release()
    if cap is None: _sim_loop(); return
    cap.set(cv2.CAP_PROP_FRAME_WIDTH,1280); cap.set(cv2.CAP_PROP_FRAME_HEIGHT,720)
    while _cam_on:
        ok,frame=cap.read()
        if not ok: time.sleep(0.05); continue
        results=[]
        if YOLO_OK and _model:
            try:
                results=_model(frame,conf=0.35,classes=[2,5,7],verbose=False)
                for r in results:
                    for box in r.boxes:
                        x1,y1,x2,y2=map(int,box.xyxy[0]); conf=float(box.conf)
                        lbl=_model.names[int(box.cls)]+" "+str(round(conf*100))+"%"
                        cv2.rectangle(frame,(x1,y1),(x2,y2),(0,214,143),2)
                        cv2.rectangle(frame,(x1,y1-22),(x1+len(lbl)*9,y1),(0,214,143),-1)
                        cv2.putText(frame,lbl,(x1+2,y1-5),cv2.FONT_HERSHEY_SIMPLEX,0.5,(0,0,0),1)
            except Exception: pass
        c=get_db(); dslots=c.execute("SELECT * FROM slots WHERE cam_w>0").fetchall()
        for s in dslots:
            sx1,sy1=int(s["cam_x"]),int(s["cam_y"]); sx2,sy2=sx1+int(s["cam_w"]),sy1+int(s["cam_h"])
            col={"empty":(0,200,100),"booked":(64,179,255),"occupied":(0,200,100),"unauthorized":(60,60,255)}.get(s["status"],(150,150,150))
            cv2.rectangle(frame,(sx1,sy1),(sx2,sy2),col,2)
            cv2.putText(frame,s["name"],(sx1+4,sy1+16),cv2.FONT_HERSHEY_SIMPLEX,0.42,(255,255,255),1)
            is_occ=bool(results) and any(
                not(int(box.xyxy[0][2])<sx1 or int(box.xyxy[0][0])>sx2 or int(box.xyxy[0][3])<sy1 or int(box.xyxy[0][1])>sy2)
                for r in results for box in r.boxes)
            booking=c.execute("SELECT b.*,u.name AS uname,u.email AS uemail FROM bookings b JOIN users u ON b.user_id=u.id WHERE b.slot_id=? AND b.status='active' AND b.date=?",
                (s["id"],datetime.date.today().isoformat())).fetchone()
            if is_occ:
                if booking and s["status"]!="occupied":
                    c.execute("UPDATE slots SET status='occupied' WHERE id=?", (s["id"],))
                    c.execute("INSERT INTO cam_log(slot_id,event,vehicle_hint,confidence) VALUES(?,?,?,?)",
                              (s["id"],"occupied",booking["vehicle_no"],0.92)); c.commit()
                elif not booking and s["status"]!="unauthorized":
                    c.execute("UPDATE slots SET status='unauthorized' WHERE id=?", (s["id"],))
                    c.execute("INSERT INTO cam_log(slot_id,event,vehicle_hint,confidence) VALUES(?,?,?,?)",
                              (s["id"],"unauthorized","No booking",0.88)); c.commit()
                    adm=c.execute("SELECT email FROM users WHERE role='admin' LIMIT 1").fetchone()
                    if adm: email_unauthorized(adm["email"],s["name"])
            else:
                if s["status"] in ("occupied","unauthorized"):
                    ns="booked" if booking else "empty"
                    c.execute("UPDATE slots SET status=? WHERE id=?", (ns,s["id"]))
                    c.execute("INSERT INTO cam_log(slot_id,event,confidence) VALUES(?,?,?)",
                              (s["id"],"empty",0.90)); c.commit()
        c.close()
        ts=datetime.datetime.now().strftime("%d-%b-%Y %H:%M:%S")
        cv2.putText(frame,COLLEGE_NAME+" | "+ts,(8,frame.shape[0]-10),cv2.FONT_HERSHEY_SIMPLEX,0.42,(200,200,200),1)
        with _frame_lk: _frame=frame.copy()
    cap.release()

def _gen_frames():
    while _cam_on:
        with _frame_lk: f=_frame.copy() if _frame is not None else None
        if f is None: time.sleep(0.05); continue
        ok,buf=cv2.imencode(".jpg",f,[cv2.IMWRITE_JPEG_QUALITY,75])
        if ok: yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n"+buf.tobytes()+b"\r\n"
        time.sleep(0.033)

@app.route("/api/camera/start", methods=["POST"])
@login_required
@admin_required
def cam_start():
    global _cam_on
    if _cam_on: return jsonify({"ok":True,"message":"Already running"})
    _cam_on=True
    threading.Thread(target=_camera_loop,daemon=True).start()
    mode="YOLO+camera" if YOLO_OK else ("camera" if CV2_OK else "simulation")
    return jsonify({"ok":True,"message":"Started ("+mode+")","yolo":YOLO_OK,"cv2":CV2_OK,"has_stream":CV2_OK})

@app.route("/api/camera/stop", methods=["POST"])
@login_required
@admin_required
def cam_stop():
    global _cam_on; _cam_on=False
    return jsonify({"ok":True,"message":"Stopped"})

@app.route("/api/camera/stream")
def cam_stream():
    if not CV2_OK: return Response("No OpenCV",status=503,mimetype="text/plain")
    if _cam_on:
        w=0
        while _frame is None and w<8: time.sleep(0.25); w+=0.25
    if _frame is None: return Response("Not ready",status=503,mimetype="text/plain")
    resp=Response(_gen_frames(),mimetype="multipart/x-mixed-replace; boundary=frame")
    resp.headers["Access-Control-Allow-Origin"]="*"; resp.headers["Cache-Control"]="no-cache"
    resp.headers["X-Accel-Buffering"]="no"; return resp

@app.route("/api/camera/status")
def cam_status():
    return jsonify({"running":_cam_on,"has_frame":_frame is not None,"yolo":YOLO_OK,"cv2":CV2_OK,"has_stream":CV2_OK})

@app.route("/api/camera/log")
@login_required
def cam_log():
    c=get_db()
    rows=c.execute("""SELECT cl.id,cl.event,cl.vehicle_hint,cl.confidence,cl.logged_at,s.name AS sname
        FROM cam_log cl JOIN slots s ON cl.slot_id=s.id ORDER BY cl.logged_at DESC LIMIT 100""").fetchall()
    c.close(); return jsonify([dict(r) for r in rows])

# =================================================================
#  BACKGROUND JOBS
# =================================================================

def _expiry_checker():
    while True:
        time.sleep(300)
        try:
            now=datetime.datetime.now(); c=get_db()
            rows=c.execute("""SELECT b.*,s.name AS sname,u.name AS uname,u.email AS uemail
                FROM bookings b JOIN slots s ON b.slot_id=s.id JOIN users u ON b.user_id=u.id
                WHERE b.status='active' AND b.date=? AND b.time_out!='' AND b.expiry_warned=0""",
                (now.date().isoformat(),)).fetchall()
            for b in rows:
                try:
                    tout_dt=datetime.datetime.strptime(b["date"]+" "+b["time_out"],"%Y-%m-%d %H:%M")
                    diff=(tout_dt-now).total_seconds()/60
                    if 0<diff<=EXPIRY_WARN_MINUTES:
                        email_expiry(b["uname"],b["uemail"],b["sname"],b["vehicle_no"],b["time_out"])
                        c.execute("UPDATE bookings SET expiry_warned=1 WHERE id=?", (b["id"],)); c.commit()
                except Exception: pass
            c.close()
        except Exception as ex: print("[EXPIRY-ERR]",ex)

# =================================================================
#  MAIN
# =================================================================

if __name__ == "__main__":
    threading.Thread(target=_expiry_checker, daemon=True).start()
    url = get_app_url()
    print("="*60)
    print("  " + COLLEGE_NAME + " – Smart Parking System")
    print("="*60)
    print("  🌐  Local URL :  " + url)
    print("  📱  QR Page   :  " + url + "/qr")
    print("  👤  Admin     :  " + ADMIN_EMAIL + " / " + ADMIN_PASSWORD)
    print("  📧  Email     :  " + ("ON → "+SMTP_FROM if ALERTS_ON and "yourgmail" not in SMTP_FROM else "OFF"))
    print("  📷  Camera    :  " + ("YOLO+camera" if YOLO_OK else "camera" if CV2_OK else "simulation"))
    print("="*60)
    try:
        import qrcode
        qr=qrcode.QRCode(border=1); qr.add_data(url+"/qr"); qr.make(fit=True)
        print("\n  Scan to open QR share page:\n")
        qr.print_ascii(invert=True)
    except Exception: print("  (install qrcode for terminal QR: pip install qrcode)")
    print()
    app.run(debug=False, host="0.0.0.0", port=PORT, threaded=True)
