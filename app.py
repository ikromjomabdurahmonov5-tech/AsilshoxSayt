# -*- coding: utf-8 -*-
"""
YT MARKET - ELON BOT sayti (backend).  Python 3.11 | FastAPI | SQLite

O'rnatish:   pip install fastapi uvicorn httpx python-multipart
Ishga tushirish (bot bilan BIR papkada, main.py ham ishlab turishi kerak):
    set BOT_TOKEN=123:ABC          (Windows)    yoki   export BOT_TOKEN=123:ABC
    python site.py                 -> http://localhost:8000

Sayt botning elon_bot.db bazasidan foydalanadi: saytdan berilgan e'lon adminlarga botga tushadi,
admin botda "Tasdiqlash" bossa e'lon kanalga joylanadi va saytda ko'rinadi.
"""
import html
import hashlib
import json
import os
import re
import secrets
import sqlite3
import time
from datetime import datetime
from pathlib import Path

import httpx
import uvicorn
from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse

BOT_TOKEN = os.getenv("BOT_TOKEN", "9007503618:AAFD9ZraizLtgo-nJm_ZcfexKf17GvIU23I")
DB_PATH = os.getenv("DB_PATH") or str(Path(__file__).resolve().parent / "elon_bot.db")  # botdagi bilan BIR XIL fayl!
ADMIN_ENV = [int(x) for x in os.getenv("ADMIN_ID", "8423569448,8540025252").replace(" ", "").split(",")
             if x.lstrip("-").isdigit()]
CHANNEL_ID = os.getenv("CHANNEL_ID", "-1002774314062")
ADMIN_CONTACT = os.getenv("ADMIN_CONTACT", "@asilshox_007")
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "")               # ixtiyoriy (Google orqali kirish)
SITE_ADMIN_LOGIN = os.getenv("SITE_ADMIN_LOGIN", "ikromjon")
SITE_ADMIN_PASS = os.getenv("SITE_ADMIN_PASS", "ikromjon2010")
BASE = Path(__file__).parent
UP = BASE / "uploads"
UP.mkdir(exist_ok=True)
MAX_IMG = 10 * 1024 * 1024

DEFAULT_POST = (
    "📽Kanal nomi: {name}\n☄️ Yo'nalish: {direction}\n\n📊 Obunachilar: {subscribers}\n"
    "💲Monetizatsiya: {monetization}\n\n📌Tarixi: {history}\n\n{strike}\n\n💵 Narxi: {price}\n"
    "Admin puli ichida✔️\n\n💥Murojat: {admin}😀\n\nDiqqat‼️ Savdoni Admin bilan qiling⚠️\n\n"
    "Elon joylash: {bot}🎥\n\n🛒 Kanal kodi: {code}\n➖➖➖➖➖➖➖\n@youtubekanalsavdosi24")

app = FastAPI(docs_url=None, redoc_url=None)


# ----------------------------------------------------------------- baza
def db():
    c = sqlite3.connect(DB_PATH, timeout=30)
    c.row_factory = sqlite3.Row
    return c


def q(sql, p=(), one=False, w=False):
    c = db()
    try:
        cur = c.execute(sql, p)
        if w:
            c.commit()
            return cur.lastrowid if sql.lstrip().upper().startswith("INSERT") else cur.rowcount
        if one:
            r = cur.fetchone()
            return dict(r) if r else None
        return [dict(r) for r in cur.fetchall()]
    finally:
        c.close()


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def hp(pw, salt=None):
    salt = salt or secrets.token_hex(8)
    return salt + "$" + hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 120_000).hex()


def check_pw(pw, stored):
    return bool(stored) and secrets.compare_digest(hp(pw, stored.split("$")[0]), stored)


@app.on_event("startup")
def init():
    c = db()
    c.executescript("""
    PRAGMA journal_mode=WAL;
    CREATE TABLE IF NOT EXISTS admins(user_id INTEGER PRIMARY KEY, is_super INTEGER DEFAULT 0, added_at TEXT);
    CREATE TABLE IF NOT EXISTS ads(
        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, photo1 TEXT, photo2 TEXT, photo3 TEXT,
        has_history INTEGER, channel_name TEXT, direction TEXT, subscribers TEXT, monetization INTEGER,
        strike INTEGER, price INTEGER, markup INTEGER, final_price INTEGER, status TEXT DEFAULT 'draft',
        created_at TEXT, admin_id INTEGER, decided_at TEXT);
    CREATE TABLE IF NOT EXISTS ad_notifications(ad_id INTEGER, admin_id INTEGER, message_id INTEGER);
    CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
    CREATE TABLE IF NOT EXISTS custom_texts(key TEXT PRIMARY KEY, value TEXT);
    CREATE TABLE IF NOT EXISTS web_users(
        id INTEGER PRIMARY KEY AUTOINCREMENT, login TEXT UNIQUE, pw TEXT, role TEXT DEFAULT 'user',
        name TEXT, phone TEXT, tg TEXT, age INTEGER, email TEXT UNIQUE, created_at TEXT);
    CREATE TABLE IF NOT EXISTS web_sessions(token TEXT PRIMARY KEY, uid INTEGER, created REAL);
    CREATE TABLE IF NOT EXISTS web_favs(uid INTEGER, ad_id INTEGER, PRIMARY KEY(uid, ad_id));
    CREATE TABLE IF NOT EXISTS web_orders(id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER, ad_id INTEGER, created_at TEXT);
    """)
    cols = {r[1] for r in c.execute("PRAGMA table_info(ads)")}
    for col, typ in (("subscribers", "TEXT"), ("monetization", "INTEGER"), ("strike", "INTEGER"), ("web_uid", "INTEGER")):
        if col not in cols:
            c.execute(f"ALTER TABLE ads ADD COLUMN {col} {typ}")
    c.commit()
    c.close()
    # sayt admini (login/parol har ishga tushganda yangilanadi)
    if q("SELECT 1 FROM web_users WHERE login=?", (SITE_ADMIN_LOGIN,), one=True):
        q("UPDATE web_users SET pw=?, role='admin' WHERE login=?", (hp(SITE_ADMIN_PASS), SITE_ADMIN_LOGIN), w=True)
    else:
        q("INSERT INTO web_users(login,pw,role,name,created_at) VALUES(?,?,'admin','Admin',?)",
          (SITE_ADMIN_LOGIN, hp(SITE_ADMIN_PASS), now()), w=True)
    q("DELETE FROM web_sessions WHERE created<?", (time.time() - 30 * 86400,), w=True)


# ----------------------------------------------------------------- telegram
def tg(method, data=None, files=None):
    r = httpx.post(f"https://api.telegram.org/bot{BOT_TOKEN}/{method}", data=data, files=files, timeout=60).json()
    if not r.get("ok"):
        raise RuntimeError(r.get("description", "telegram error"))
    return r["result"]


_BOT = {}


def bot_username():
    if "u" not in _BOT:
        try:
            _BOT["u"] = tg("getMe").get("username", "")
        except Exception:  # noqa: BLE001
            return ""
    return _BOT["u"]


def admin_ids():
    return sorted({r["user_id"] for r in q("SELECT user_id FROM admins")} | set(ADMIN_ENV))


def esc(s):
    return html.escape(str(s if s is not None else ""))


def price_label(n):
    n = int(n)
    mln, rest = divmod(n, 1_000_000)
    if rest == 0 and mln:
        return f"{mln} million"
    if n % 1000 == 0:
        return (f"{mln} million " if mln else "") + f"{rest // 1000} ming"
    return f"{n:,}".replace(",", " ") + " so'm"


def post_text(ad):
    row = q("SELECT value FROM custom_texts WHERE key='channel_post'", one=True)
    tpl = row["value"] if row else DEFAULT_POST
    f = dict(name=esc(ad["channel_name"]), direction=esc(ad["direction"]), subscribers=esc(ad["subscribers"] or "—"),
             monetization="bor ✅" if ad["monetization"] else "yo'q ❌", history="bor" if ad["has_history"] else "yo'q",
             strike="⛔ Strike: bor" if ad["strike"] else "✅ Strike: yo'q", price=price_label(ad["final_price"] or 0),
             admin=ADMIN_CONTACT, bot=("@" + bot_username()) if bot_username() else "", code=f"#{ad['id']}")
    for k, v in f.items():
        tpl = tpl.replace("{" + k + "}", str(v))
    return tpl


def post_channel(ad):
    row = q("SELECT value FROM settings WHERE key='channel_id'", one=True)
    ch = ((row or {}).get("value") or CHANNEL_ID).strip()
    if not ch:
        raise RuntimeError("channel not set")
    media = [{"type": "photo", "media": ad[f"photo{i}"],
              **({"caption": post_text(ad), "parse_mode": "HTML"} if i == 1 else {})} for i in (1, 2, 3)]
    tg("sendMediaGroup", {"chat_id": int(ch) if ch.lstrip("-").isdigit() else ch, "media": json.dumps(media)})


def drop_buttons(ad_id):
    for n in q("SELECT * FROM ad_notifications WHERE ad_id=?", (ad_id,)):
        try:
            tg("editMessageReplyMarkup", {"chat_id": n["admin_id"], "message_id": n["message_id"],
                                         "reply_markup": json.dumps({"inline_keyboard": []})})
        except Exception:  # noqa: BLE001
            pass


def notify_admins(text, markup=None):
    out = []
    for aid in admin_ids():
        try:
            d = {"chat_id": aid, "text": text, "parse_mode": "HTML", "disable_web_page_preview": "true"}
            if markup:
                d["reply_markup"] = json.dumps(markup)
            out.append((aid, tg("sendMessage", d)["message_id"]))
        except Exception:  # noqa: BLE001
            pass
    return out


# ----------------------------------------------------------------- foydalanuvchi / sessiya
ATT = {}


def throttle(request: Request):
    ip, t0 = request.client.host if request.client else "?", time.time()
    lst = [x for x in ATT.get(ip, []) if t0 - x < 300]
    if len(lst) >= 12:
        raise HTTPException(429, "err_rate")
    ATT[ip] = lst + [t0]


def cur_user(request: Request):
    tok = request.cookies.get("sid")
    if not tok:
        return None
    return q("SELECT u.* FROM web_sessions s JOIN web_users u ON u.id=s.uid WHERE s.token=? AND s.created>?",
             (tok, time.time() - 30 * 86400), one=True)


def user_req(u=Depends(cur_user)):
    if not u:
        raise HTTPException(401, "err_auth")
    return u


def admin_req(u=Depends(user_req)):
    if u["role"] != "admin":
        raise HTTPException(403, "err_forbidden")
    return u


def pub_user(u):
    d = {k: u[k] for k in ("id", "name", "role", "login", "phone", "tg", "age", "email")}
    d["complete"] = bool(u["name"] and u["phone"] and u["tg"] and u["age"])
    return d


def start_session(resp: Response, uid):
    tok = secrets.token_urlsafe(32)
    q("INSERT INTO web_sessions(token,uid,created) VALUES(?,?,?)", (tok, uid, time.time()), w=True)
    resp.set_cookie("sid", tok, httponly=True, samesite="lax", max_age=30 * 86400)


def clean_profile(name, phone, tg_user, age):
    name, phone, tg_user = (name or "").strip(), (phone or "").strip(), (tg_user or "").strip().lstrip("@")
    if not 2 <= len(name) <= 60:
        raise HTTPException(400, "err_name")
    if not re.fullmatch(r"\+?[0-9 ()\-]{7,20}", phone):
        raise HTTPException(400, "err_phone")
    if not re.fullmatch(r"[A-Za-z0-9_]{4,32}", tg_user):
        raise HTTPException(400, "err_tg")
    try:
        age = int(age)
    except (TypeError, ValueError):
        raise HTTPException(400, "err_age")
    if not 12 <= age <= 100:
        raise HTTPException(400, "err_age")
    return name, phone, tg_user, age


def new_credentials():
    while True:
        login = "user" + "".join(secrets.choice("0123456789") for _ in range(6))
        if not q("SELECT 1 FROM web_users WHERE login=?", (login,), one=True):
            return login, "".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(8))


@app.get("/")
def index():
    return FileResponse(BASE / "index.html")


@app.get("/api/config")
def config():
    return {"google": GOOGLE_CLIENT_ID, "contact": ADMIN_CONTACT}


@app.get("/api/me")
def me(u=Depends(cur_user)):
    return pub_user(u) if u else None


@app.post("/api/register")
def register(body: dict, request: Request):
    throttle(request)
    name, phone, tgu, age = clean_profile(body.get("name"), body.get("phone"), body.get("tg"), body.get("age"))
    login, pw = new_credentials()
    q("INSERT INTO web_users(login,pw,name,phone,tg,age,created_at) VALUES(?,?,?,?,?,?,?)",
      (login, hp(pw), name, phone, tgu, age, now()), w=True)
    return {"login": login, "password": pw}


@app.post("/api/login")
def login(body: dict, request: Request, resp: Response):
    throttle(request)
    u = q("SELECT * FROM web_users WHERE login=?", (str(body.get("login", "")).strip().lower(),), one=True)
    if not u or not check_pw(str(body.get("password", "")), u["pw"]):
        raise HTTPException(401, "err_creds")
    start_session(resp, u["id"])
    return pub_user(u)


@app.post("/api/logout")
def logout(request: Request, resp: Response):
    q("DELETE FROM web_sessions WHERE token=?", (request.cookies.get("sid", ""),), w=True)
    resp.delete_cookie("sid")
    return {"ok": True}


@app.post("/api/google")
def google(body: dict, request: Request, resp: Response):
    throttle(request)
    if not GOOGLE_CLIENT_ID:
        raise HTTPException(400, "err_google")
    try:
        g = httpx.get("https://oauth2.googleapis.com/tokeninfo", params={"id_token": body.get("credential", "")},
                      timeout=15).json()
    except Exception:  # noqa: BLE001
        raise HTTPException(502, "err_google")
    if g.get("aud") != GOOGLE_CLIENT_ID or str(g.get("email_verified")).lower() != "true" or not g.get("email"):
        raise HTTPException(400, "err_google")
    u = q("SELECT * FROM web_users WHERE email=?", (g["email"].lower(),), one=True)
    if not u:
        uid = q("INSERT INTO web_users(email,name,created_at) VALUES(?,?,?)",
                (g["email"].lower(), (g.get("name") or "")[:60], now()), w=True)
        u = q("SELECT * FROM web_users WHERE id=?", (uid,), one=True)
    start_session(resp, u["id"])
    return pub_user(u)


@app.post("/api/profile")
def profile(body: dict, u=Depends(user_req)):
    name, phone, tgu, age = clean_profile(body.get("name"), body.get("phone"), body.get("tg"), body.get("age"))
    out = {"ok": True}
    if not u["login"]:                       # Google orqali kirganlarga ham login/parol beriladi
        login_, pw = new_credentials()
        q("UPDATE web_users SET login=?, pw=? WHERE id=?", (login_, hp(pw), u["id"]), w=True)
        out.update(login=login_, password=pw)
    q("UPDATE web_users SET name=?, phone=?, tg=?, age=? WHERE id=?", (name, phone, tgu, age, u["id"]), w=True)
    return out


# ----------------------------------------------------------------- e'lonlar (ommaviy)
def subs_num(s):
    m = re.match(r"([\d.,]+)\s*([kKmMкК]?)", (s or "").replace(" ", ""))
    if not m:
        return 0
    try:
        n = float(m.group(1).replace(",", "."))
    except ValueError:
        return 0
    return int(n * {"k": 1e3, "к": 1e3, "m": 1e6}.get(m.group(2).lower(), 1))


def pub_ad(a):
    return {"id": a["id"], "name": a["channel_name"], "direction": a["direction"], "subs": a["subscribers"],
            "monet": bool(a["monetization"]), "hist": bool(a["has_history"]), "strike": bool(a["strike"]),
            "price": a["final_price"], "date": (a["created_at"] or "")[:10], "status": a["status"]}


@app.get("/api/ads")
def ads(query: str = Query("", alias="q"), sort: str = "new", monet: int = 0):
    rows = q("SELECT * FROM ads WHERE status='approved' ORDER BY id DESC")
    s = query.strip().lower()
    if s:
        rows = [a for a in rows if s in (a["channel_name"] or "").lower() or s in (a["direction"] or "").lower()]
    if monet:
        rows = [a for a in rows if a["monetization"]]
    if sort == "pa":
        rows.sort(key=lambda a: a["final_price"] or 0)
    elif sort == "pd":
        rows.sort(key=lambda a: -(a["final_price"] or 0))
    elif sort == "subs":
        rows.sort(key=lambda a: -subs_num(a["subscribers"]))
    return [pub_ad(a) for a in rows]


@app.get("/api/ads/{ad_id}")
def ad_one(ad_id: int, u=Depends(cur_user)):
    a = q("SELECT * FROM ads WHERE id=? AND status='approved'", (ad_id,), one=True)
    if not a:
        raise HTTPException(404, "err_notfound")
    d = pub_ad(a)
    d["fav"] = bool(u and q("SELECT 1 FROM web_favs WHERE uid=? AND ad_id=?", (u["id"], ad_id), one=True))
    return d


@app.get("/img/{ad_id}/{n}")
def img(ad_id: int, n: int, u=Depends(cur_user)):
    a = q("SELECT * FROM ads WHERE id=? AND status!='draft'", (ad_id,), one=True)
    if n not in (1, 2, 3) or not a or not a[f"photo{n}"]:
        raise HTTPException(404, "err_notfound")
    if a["status"] != "approved" and not (u and (u["role"] == "admin" or a["web_uid"] == u["id"])):
        raise HTTPException(404, "err_notfound")
    f = UP / f"{ad_id}_{n}"
    if not f.exists():                       # botdan kelgan e'lon: rasmni Telegramdan olib keshlaymiz
        try:
            info = tg("getFile", {"file_id": a[f"photo{n}"]})
            f.write_bytes(httpx.get(f"https://api.telegram.org/file/bot{BOT_TOKEN}/{info['file_path']}", timeout=30).content)
        except Exception:  # noqa: BLE001
            raise HTTPException(404, "err_notfound")
    return FileResponse(f, media_type=sniff(f.read_bytes()[:12]) or "image/jpeg",
                        headers={"Cache-Control": "private, max-age=86400"})


def sniff(b):
    if b[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if b[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return "image/webp"
    return None


# ----------------------------------------------------------------- e'lon berish
@app.post("/api/ads")
def create_ad(name: str = Form(...), direction: str = Form(...), subscribers: str = Form(...), price: str = Form(...),
              history: int = Form(...), monetization: int = Form(...), strike: int = Form(...),
              photo1: UploadFile = File(...), photo2: UploadFile = File(...), photo3: UploadFile = File(...),
              u=Depends(user_req)):
    if not (u["name"] and u["phone"] and u["tg"] and u["age"]):
        raise HTTPException(400, "err_profile")
    name, direction, subscribers = name.strip(), direction.strip(), subscribers.strip()
    raw = price.replace(" ", "").replace(",", "")
    if not 2 <= len(name) <= 100:
        raise HTTPException(400, "err_name")
    if not 2 <= len(direction) <= 200:
        raise HTTPException(400, "err_dir")
    if not any(c.isdigit() for c in subscribers) or len(subscribers) > 20:
        raise HTTPException(400, "err_subs")
    if not raw.isdigit() or int(raw) <= 0 or len(raw) > 12 or {history, monetization, strike} - {0, 1}:
        raise HTTPException(400, "err_price")
    if q("SELECT COUNT(*) c FROM ads WHERE web_uid=? AND status='pending'", (u["id"],), one=True)["c"] >= 5:
        raise HTTPException(429, "err_limit")
    imgs = []
    for f in (photo1, photo2, photo3):
        data = f.file.read(MAX_IMG + 1)
        if len(data) > MAX_IMG or not sniff(data[:12]):
            raise HTTPException(400, "err_photos")
        imgs.append(data)
    admins = admin_ids()
    if not admins:
        raise HTTPException(500, "err_noadmin")
    # 1) rasmlarni birinchi adminga yuboramiz va file_id olamiz
    try:
        media = [{"type": "photo", "media": f"attach://p{i}"} for i in range(3)]
        res = tg("sendMediaGroup", {"chat_id": admins[0], "media": json.dumps(media)},
                 {f"p{i}": (f"{i}.jpg", imgs[i], sniff(imgs[i][:12])) for i in range(3)})
        fids = [m["photo"][-1]["file_id"] for m in res]
    except Exception:  # noqa: BLE001
        raise HTTPException(502, "err_tg_send")
    p = int(raw)
    final = int(round(p * 1.20))
    ad_id = q("INSERT INTO ads(user_id,web_uid,photo1,photo2,photo3,has_history,channel_name,direction,subscribers,"
              "monetization,strike,price,markup,final_price,status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,'pending',?)",
              (-u["id"], u["id"], *fids, history, name, direction, subscribers, monetization, strike, p, final - p, final, now()),
              w=True)
    for i, data in enumerate(imgs, 1):
        (UP / f"{ad_id}_{i}").write_bytes(data)
    # 2) har bir adminga matn + tugmalar (bot shu tugmalarni o'zi qayta ishlaydi: ad:ok / ad:no)
    text = (f"🌐 <b>SAYTDAN YANGI E'LON!</b> (#{ad_id})\n\n"
            f"👤 {esc(u['name'])}, {u['age']} yosh\n📞 {esc(u['phone'])}\n✈️ @{esc(u['tg'])}\n\n"
            f"📺 Kanal: {esc(name)}\n🎯 Yo'nalish: {esc(direction)}\n👥 Obunachilar: {esc(subscribers)}\n"
            f"💲 Monetizatsiya: {'bor' if monetization else 'yoq'}\n📊 Tarix: {'bor' if history else 'yoq'}\n"
            f"⚠️ Strike: {'bor' if strike else 'yoq'}\n\n💰 Asl narx: {p:,} so'm\n💳 Admin xizmati: {final - p:,} so'm\n"
            f"💵 Yakuniy narx: {final:,} so'm")
    markup = {"inline_keyboard": [[{"text": "✅ Tasdiqlash", "callback_data": f"ad:ok:{ad_id}"},
                                   {"text": "❌ Rad etish", "callback_data": f"ad:no:{ad_id}"}]]}
    for k, aid in enumerate(admins):
        try:
            if k:
                tg("sendMediaGroup", {"chat_id": aid, "media": json.dumps([{"type": "photo", "media": x} for x in fids])})
            m = tg("sendMessage", {"chat_id": aid, "text": text, "parse_mode": "HTML", "reply_markup": json.dumps(markup)})
            q("INSERT INTO ad_notifications(ad_id,admin_id,message_id) VALUES(?,?,?)", (ad_id, aid, m["message_id"]), w=True)
        except Exception:  # noqa: BLE001
            pass
    return {"ok": True, "id": ad_id}


@app.get("/api/my/ads")
def my_ads(u=Depends(user_req)):
    return [pub_ad(a) for a in q("SELECT * FROM ads WHERE web_uid=? AND status!='draft' ORDER BY id DESC", (u["id"],))]


@app.get("/api/favs")
def favs(u=Depends(user_req)):
    return [pub_ad(a) for a in q("SELECT a.* FROM ads a JOIN web_favs f ON f.ad_id=a.id WHERE f.uid=? AND a.status='approved' "
                                 "ORDER BY a.id DESC", (u["id"],))]


@app.post("/api/fav/{ad_id}")
def fav(ad_id: int, u=Depends(user_req)):
    if not q("SELECT 1 FROM ads WHERE id=? AND status='approved'", (ad_id,), one=True):
        raise HTTPException(404, "err_notfound")
    if q("DELETE FROM web_favs WHERE uid=? AND ad_id=?", (u["id"], ad_id), w=True):
        return {"fav": False}
    q("INSERT INTO web_favs(uid,ad_id) VALUES(?,?)", (u["id"], ad_id), w=True)
    return {"fav": True}


@app.post("/api/buy/{ad_id}")
def buy(ad_id: int, u=Depends(user_req)):
    a = q("SELECT a.*, o.name oname, o.phone ophone, o.tg otg FROM ads a LEFT JOIN web_users o ON o.id=a.web_uid "
          "WHERE a.id=? AND a.status='approved'", (ad_id,), one=True)
    if not a:
        raise HTTPException(404, "err_notfound")
    if not (u["name"] and u["phone"] and u["tg"]):
        raise HTTPException(400, "err_profile")
    if q("SELECT 1 FROM web_orders WHERE uid=? AND ad_id=?", (u["id"], ad_id), one=True):
        return {"ok": True, "dup": True}
    q("INSERT INTO web_orders(uid,ad_id,created_at) VALUES(?,?,?)", (u["id"], ad_id, now()), w=True)
    seller = (f"\n\n🏷 <b>Sotuvchi:</b> {esc(a['oname'])}, {esc(a['ophone'])}, @{esc(a['otg'])}" if a["oname"]
              else f"\n\n🏷 Sotuvchi: Telegram bot foydalanuvchisi (ID: <code>{a['user_id']}</code>)")
    notify_admins(f"🛒 <b>SOTIB OLISH SO'ROVI</b>\n\n📺 Kanal: <b>{esc(a['channel_name'])}</b> (#{ad_id})\n"
                  f"💵 Narx: {a['final_price']:,} so'm\n\n👤 <b>Xaridor:</b> {esc(u['name'])}, {u['age']} yosh\n"
                  f"📞 {esc(u['phone'])}\n✈️ @{esc(u['tg'])}{seller}\n\n"
                  f"ℹ️ Xaridor shu kanalni olmoqchi. Savdoni o'zingiz ortada turib yurgizing.")
    return {"ok": True}


# ----------------------------------------------------------------- admin
def full_ad(a):
    d = pub_ad(a)
    d.update(base=a["price"], markup=a["markup"])
    d["owner"] = ({"name": a["uname"], "phone": a["phone"], "tg": a["tg"], "age": a["age"], "login": a["login"]}
                  if a.get("uname") else {"name": "Telegram bot", "tgid": a["user_id"]})
    return d


@app.get("/api/admin/ads")
def admin_ads(status: str = "all", u=Depends(admin_req)):
    sql = ("SELECT a.*, o.name uname, o.phone, o.tg, o.age, o.login FROM ads a LEFT JOIN web_users o ON o.id=a.web_uid "
           "WHERE a.status!='draft'")
    p = ()
    if status in ("pending", "approved", "rejected"):
        sql, p = sql + " AND a.status=?", (status,)
    return [full_ad(a) for a in q(sql + " ORDER BY a.id DESC LIMIT 300", p)]


@app.post("/api/admin/ads/{ad_id}/{action}")
def admin_decide(ad_id: int, action: str, u=Depends(admin_req)):
    if action == "approve":
        if not q("UPDATE ads SET status='processing', decided_at=? WHERE id=? AND status='pending'", (now(), ad_id), w=True):
            raise HTTPException(409, "err_done")
        ad = q("SELECT * FROM ads WHERE id=?", (ad_id,), one=True)
        try:
            post_channel(ad)
        except Exception:  # noqa: BLE001
            q("UPDATE ads SET status='pending', decided_at=NULL WHERE id=?", (ad_id,), w=True)
            raise HTTPException(502, "err_channel")
        q("UPDATE ads SET status='approved' WHERE id=?", (ad_id,), w=True)
    elif action == "reject":
        if not q("UPDATE ads SET status='rejected', decided_at=? WHERE id=? AND status='pending'", (now(), ad_id), w=True):
            raise HTTPException(409, "err_done")
    elif action == "delete":
        q("DELETE FROM ads WHERE id=?", (ad_id,), w=True)
        q("DELETE FROM web_favs WHERE ad_id=?", (ad_id,), w=True)
        return {"ok": True}
    else:
        raise HTTPException(404, "err_notfound")
    drop_buttons(ad_id)
    return {"ok": True}


@app.get("/api/admin/users")
def admin_users(u=Depends(admin_req)):
    return q("SELECT u.id,u.login,u.role,u.name,u.phone,u.tg,u.age,u.email,u.created_at,"
             "(SELECT COUNT(*) FROM ads WHERE web_uid=u.id AND status!='draft') ads FROM web_users u ORDER BY u.id DESC")


@app.get("/api/admin/orders")
def admin_orders(u=Depends(admin_req)):
    return q("SELECT o.id,o.created_at,o.ad_id,a.channel_name,a.final_price,u.name,u.phone,u.tg FROM web_orders o "
             "JOIN web_users u ON u.id=o.uid LEFT JOIN ads a ON a.id=o.ad_id ORDER BY o.id DESC LIMIT 300")


@app.get("/api/admin/stats")
def admin_stats(u=Depends(admin_req)):
    c = lambda s, p=(): q(s, p, one=True)["c"]  # noqa: E731
    return {"users": c("SELECT COUNT(*) c FROM web_users WHERE role='user'"),
            "pending": c("SELECT COUNT(*) c FROM ads WHERE status IN ('pending','processing')"),
            "approved": c("SELECT COUNT(*) c FROM ads WHERE status='approved'"),
            "rejected": c("SELECT COUNT(*) c FROM ads WHERE status='rejected'"),
            "orders": c("SELECT COUNT(*) c FROM web_orders"), "favs": c("SELECT COUNT(*) c FROM web_favs"),
            "revenue": c("SELECT COALESCE(SUM(final_price),0) c FROM ads WHERE status='approved'"),
            "fee": c("SELECT COALESCE(SUM(markup),0) c FROM ads WHERE status='approved'")}


if __name__ == "__main__":
    if not BOT_TOKEN:
        raise SystemExit("BOT_TOKEN o'rnatilmagan! (set BOT_TOKEN=... )")
    print("SAYT BAZASI:", DB_PATH)
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8000")))