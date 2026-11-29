from __future__ import annotations
import os, re, json, sqlite3, hashlib, secrets, hmac, shutil, base64, html
from pathlib import Path
from datetime import datetime
import streamlit as st
from PIL import Image, ImageOps

# ===================== KONFIGURASI =====================
APP_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get('KANTINKU_DB_PATH', str(APP_DIR / 'kantinku.db')))
UPLOAD_DIR = APP_DIR / 'uploads' / 'menu'
ASSET_DIR = APP_DIR / 'assets'
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
ASSET_DIR.mkdir(parents=True, exist_ok=True)

st.set_page_config(page_title='KantinKu | Pesan Tanpa Antre', page_icon='🍱', layout='wide', initial_sidebar_state='collapsed')

# ===================== DATABASE =====================
def db():
    con = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
    con.row_factory = sqlite3.Row
    return con

def columns(con, table):
    return {r['name'] for r in con.execute(f'PRAGMA table_info({table})').fetchall()}

def init_db():
    with db() as con:
        con.execute('''CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
            username TEXT UNIQUE NOT NULL, password TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'customer')''')
        con.execute('''CREATE TABLE IF NOT EXISTS menu (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
            category TEXT DEFAULT 'Makanan', description TEXT DEFAULT '',
            price INTEGER NOT NULL DEFAULT 0, stock INTEGER NOT NULL DEFAULT 0,
            image TEXT DEFAULT '', is_available INTEGER NOT NULL DEFAULT 1,
            image_path TEXT DEFAULT '')''')
        con.execute('''CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER,
            total INTEGER NOT NULL DEFAULT 0, payment_method TEXT DEFAULT 'Bayar di kasir',
            payment_status TEXT DEFAULT 'Belum dibayar', order_status TEXT DEFAULT 'Menunggu konfirmasi',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP, customer_name TEXT DEFAULT '',
            order_code TEXT DEFAULT '')''')
        con.execute('''CREATE TABLE IF NOT EXISTS order_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL,
            menu_id INTEGER, menu_name TEXT NOT NULL, price INTEGER NOT NULL,
            quantity INTEGER NOT NULL, subtotal INTEGER NOT NULL)''')
        con.execute('''CREATE TABLE IF NOT EXISTS reviews (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, menu_id INTEGER,
            rating INTEGER, comment TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP)''')
        con.execute('''CREATE TABLE IF NOT EXISTS recommendations (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, suggestion TEXT,
            description TEXT, status TEXT DEFAULT 'Menunggu', created_at TEXT DEFAULT CURRENT_TIMESTAMP)''')
        con.execute('''CREATE TABLE IF NOT EXISTS site_settings (
            key TEXT PRIMARY KEY, value TEXT DEFAULT '')''')
        con.execute('''CREATE TABLE IF NOT EXISTS hero_banners (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL DEFAULT '', subtitle TEXT DEFAULT '',
            image_path TEXT NOT NULL, is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP)''')
        con.execute('''CREATE TABLE IF NOT EXISTS promo_banners (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL DEFAULT '', description TEXT DEFAULT '',
            image_path TEXT NOT NULL, is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP)''')
        # Migrasi aman: hanya menambah kolom yang belum ada.
        for table, defs in {
            'menu': {'image_path': "TEXT DEFAULT ''", 'image': "TEXT DEFAULT ''", 'is_available': 'INTEGER DEFAULT 1'},
            'orders': {
                'customer_name': "TEXT DEFAULT ''", 'order_code': "TEXT DEFAULT ''",
                'payment_proof': "TEXT DEFAULT ''", 'payment_note': "TEXT DEFAULT ''"
            }
        }.items():
            existing = columns(con, table)
            for col, definition in defs.items():
                if col not in existing:
                    con.execute(f'ALTER TABLE {table} ADD COLUMN {col} {definition}')
        defaults = {
            'brand_name':'KantinKu', 'hero_title':'Lapar? Pesan Aja, Nggak Perlu Antre!',
            'hero_subtitle':'Pilih makanan favoritmu dari kelas. Pesan sekarang, ambil saat siap.',
            'about_title':'Kantin Sekolah, Lebih Praktis',
            'about_text':'KantinKu membantu siswa memesan makanan lebih mudah, mengurangi antrean, dan membuat waktu istirahat lebih nyaman.',
            'promo_title':'Waktu istirahat lebih menyenangkan!',
            'promo_text':'Pesan lebih awal agar makanan siap saat kamu datang.',
            'contact_text':'Kantin sekolah • Senin–Jumat • Jam istirahat',
            'primary_color':'#E87532', 'logo_path':'', 'hero_image':'', 'about_image':'', 'promo_image':'',
            'payment_instructions':'Transfer ke rekening/QRIS kantin. Unggah bukti pembayaran saat checkout.'
        }
        settings_cols = columns(con, 'site_settings')
        key_col = 'setting_key' if 'setting_key' in settings_cols else 'key'
        value_col = 'setting_value' if 'setting_value' in settings_cols else 'value'
        for k,v in defaults.items():
            con.execute(f'INSERT OR IGNORE INTO site_settings({key_col},{value_col}) VALUES(?,?)',(k,v))
        # Isi contoh menu hanya jika tabel menu kosong.
        count = con.execute('SELECT COUNT(*) FROM menu').fetchone()[0]
        if count == 0:
            samples = [
                ('Nasi Goreng','Makanan','Nasi goreng hangat dengan bumbu khas kantin.',15000,20),
                ('Mie Goreng','Makanan','Mie goreng gurih untuk teman istirahat.',12000,20),
                ('Roti Coklat','Camilan','Roti lembut dengan isian cokelat.',8000,15),
                ('Es Teh Manis','Minuman','Minuman segar favorit semua siswa.',5000,30),
                ('Jus Jeruk','Minuman','Jus jeruk segar.',10000,15),
            ]
            con.executemany('INSERT INTO menu(name,category,description,price,stock,is_available) VALUES(?,?,?,?,?,1)', samples)
        # Admin awal hanya dibuat bila belum ada akun admin.
        admin = con.execute("SELECT id FROM users WHERE role='admin' LIMIT 1").fetchone()
        if not admin:
            con.execute('INSERT OR IGNORE INTO users(name,username,password,role) VALUES(?,?,?,?)',
                        ('Administrator','admin',hash_password('admin123'),'admin'))
        # Normalize role labels from older versions without changing user accounts.
        con.execute("UPDATE users SET role='customer' WHERE lower(role) IN ('pelanggan','user','pengguna')")
        con.execute("UPDATE users SET role='admin' WHERE lower(role) IN ('administrator')")

def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode(), salt.encode(), 260000).hex()
    return f'{salt}${digest}'

def verify_password(password: str, stored: str) -> bool:
    # Mendukung format salt$hash dari aplikasi KantinKu sebelumnya.
    if '$' in (stored or ''):
        salt, expected = stored.split('$',1)
        for rounds in (260000, 240000, 200000, 100000):
            actual = hashlib.pbkdf2_hmac('sha256', password.encode(), salt.encode(), rounds).hex()
            if hmac.compare_digest(actual, expected):
                return True
        return False
    return hmac.compare_digest(str(stored), password)

def setting(key, default=''):
    with db() as con:
        sc = columns(con, 'site_settings')
        kc = 'setting_key' if 'setting_key' in sc else 'key'
        vc = 'setting_value' if 'setting_value' in sc else 'value'
        row = con.execute(f'SELECT {vc} AS setting_value FROM site_settings WHERE {kc}=?',(key,)).fetchone()
    return row['setting_value'] if row else default

def save_setting(key, value):
    with db() as con:
        sc = columns(con, 'site_settings')
        kc = 'setting_key' if 'setting_key' in sc else 'key'
        vc = 'setting_value' if 'setting_value' in sc else 'value'
        con.execute(
            f'INSERT INTO site_settings({kc},{vc}) VALUES(?,?) '
            f'ON CONFLICT({kc}) DO UPDATE SET {vc}=excluded.{vc}',
            (key, str(value))
        )

def rupiah(value):
    return 'Rp' + f'{int(value):,}'.replace(',', '.')

def image_for(path, fallback=None):
    p = Path(path) if path else None
    if p and not p.is_absolute(): p = APP_DIR / p
    if p and p.exists(): return str(p)
    return fallback

def show_menu_image(path, width=None):
    """Tampilkan foto produk dengan ukuran seragam agar menyatu dengan kartu menu."""
    resolved = image_for(path)
    if not resolved:
        return False
    try:
        with Image.open(resolved) as original:
            photo = ImageOps.fit(
                original.convert('RGB'),
                (900, 675),
                method=Image.Resampling.LANCZOS,
                centering=(0.5, 0.5)
            )
        st.image(photo, use_container_width=True)
        return True
    except Exception:
        st.warning('Foto produk tidak dapat dibaca. Admin perlu mengganti foto melalui Edit Menu.')
        return False

def save_upload(uploaded, folder, prefix):
    if not uploaded: return ''
    ext = Path(uploaded.name).suffix.lower()
    if ext not in ['.jpg','.jpeg','.png','.webp']: raise ValueError('Gunakan gambar JPG, PNG, atau WEBP.')
    filename = f'{prefix}_{secrets.token_hex(5)}{ext}'
    target = folder / filename
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(uploaded.getbuffer())
    try:
        with Image.open(target) as im: im.verify()
    except Exception:
        target.unlink(missing_ok=True)
        raise ValueError('File yang diunggah bukan gambar yang valid.')
    return str(target.relative_to(APP_DIR))

init_db()

# ===================== DESAIN =====================
st.markdown(r'''
<style>
@import url('https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600;700;800&family=Playfair+Display:wght@600;700;800&display=swap');
:root{--cream:#f8f1e7;--paper:#fffaf3;--brown:#5b3928;--brown2:#754b35;--cocoa:#8b6047;--caramel:#b9825a;--peach:#ead6c3;--ink:#39291f;--muted:#786456;--line:#e8d9ca;--sage:#78816b}
html,body,[class*="css"]{font-family:'DM Sans',sans-serif;color:var(--ink)}
.stApp,[data-testid="stAppViewContainer"]{background:linear-gradient(180deg,#f7efe5 0%,#fffaf4 42%,#f8f1e7 100%);color:var(--ink)}
/* Keep Streamlit's header and content from clipping the top of the page */
header[data-testid="stHeader"]{height:3.2rem;background:rgba(248,241,231,.97);z-index:999}
[data-testid="stMainBlockContainer"],.main .block-container{max-width:1440px!important;width:96%!important;padding-top:2.6rem!important;padding-bottom:3.5rem!important;padding-left:2.2rem!important;padding-right:2.2rem!important;margin:0 auto!important}
[data-testid="stVerticalBlock"]{gap:1rem}
[data-testid="stMarkdownContainer"], [data-testid="stMarkdownContainer"] p, [data-testid="stMarkdownContainer"] li{color:var(--ink)}
.topline{display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap;padding:10px 4px;border-bottom:1px solid var(--line);color:var(--muted);font-size:12px}
.brand{font-family:'Playfair Display',serif;font-size:29px;font-weight:800;color:var(--brown);line-height:1;margin-top:5px}.brand span{color:var(--caramel)}
.hero{background:linear-gradient(125deg,#ead6c3 0%,#f4e7d8 52%,#f8eee2 100%);border-radius:26px;padding:clamp(28px,4vw,48px);margin:12px 0 26px;border:1px solid #dfc7b2;min-height:270px;display:flex;flex-direction:column;justify-content:center}
.eyebrow{color:#805238;font-size:12px;font-weight:800;letter-spacing:1.5px;text-transform:uppercase}
.hero h1{font-family:'Playfair Display',serif;font-size:clamp(34px,4.5vw,58px);line-height:1.08;color:#4b3022;margin:10px 0 14px}
.hero p{color:#624a3a;font-size:15px;line-height:1.8;max-width:530px}
.section-title{font-family:'Playfair Display',serif;font-size:clamp(25px,3vw,32px);font-weight:700;color:var(--brown);text-align:center;margin:14px 0 4px}
.section-sub{text-align:center;color:#796454;margin-bottom:22px;font-size:14px}
.menu-card{background:#fffdf9;border:1px solid var(--line);border-radius:18px;padding:13px;height:100%;box-shadow:0 8px 24px rgba(74,48,31,.08)}
.menu-card h4{font-family:'Playfair Display',serif;margin:8px 0 4px;color:var(--brown);font-size:19px}
.menu-card p{font-size:12px;color:#715d4e;min-height:34px}
.price{font-size:17px;color:#895638;font-weight:800}
.pill{display:inline-block;border-radius:30px;background:#eee3d6;color:#674630;padding:5px 10px;font-size:11px;font-weight:700}
.info-card{background:#f0e4d7;border-radius:18px;padding:20px;border:1px solid #e3d0bd;color:#4d3527}
.info-card p,.info-card .small-muted{color:#6d5545!important}
.promo{background:linear-gradient(135deg,#5a3929,#79533b);color:#fffaf3;border-radius:20px;padding:25px 28px;border:1px solid #684631}
.promo h2{font-family:'Playfair Display',serif;color:#fffaf3;font-size:29px}
.promo p{color:#f1dfcf}
.small-muted{font-size:12px;color:#745f50}
div.stButton>button,div[data-testid="stFormSubmitButton"] button{border-radius:11px;border:1px solid #754b35;background:#754b35;color:#fffaf3;font-weight:700;padding:.58rem 1rem;min-height:42px}
div.stButton>button:hover,div[data-testid="stFormSubmitButton"] button:hover{background:#5b3928;color:#fff;border-color:#5b3928}
[data-testid="stTextInput"] input,[data-testid="stTextArea"] textarea,[data-testid="stNumberInput"] input,[data-testid="stSelectbox"] div[data-baseweb="select"]{background:#fffdf9;color:#39291f;border-color:#d9c5b3}
label,[data-testid="stWidgetLabel"] p{color:#543a2a!important;font-weight:600}
[data-testid="stTabs"] button{color:#684a36;font-weight:700}
[data-testid="stTabs"] button[aria-selected="true"]{color:#5b3928;border-bottom-color:#a87854}
/* Foto produk tetap berada di dalam kartu, tidak terlihat seperti elemen terpisah */
[data-testid="stVerticalBlockBorderWrapper"]{
    background:#fffdf9!important;
    border:1px solid var(--line)!important;
    border-radius:18px!important;
    box-shadow:0 8px 24px rgba(74,48,31,.08)!important;
}
[data-testid="stVerticalBlockBorderWrapper"] > div[data-testid="stVerticalBlock"]{
    gap:.6rem!important;
}
/* Gambar umum (logo, hero, promo) tidak dipaksa menjadi rasio foto produk. */
[data-testid="stImage"]{max-width:100%;margin:0!important}
[data-testid="stImage"] img{max-width:100%;height:auto;border-radius:18px}
.foodnet-wrap [data-testid="stImage"] img{width:145px;height:90px;object-fit:cover;border-radius:70px}
/* Hanya foto menu di dalam kartu yang diseragamkan. */
[data-testid="stVerticalBlockBorderWrapper"] [data-testid="stImage"]{width:100%!important}
[data-testid="stVerticalBlockBorderWrapper"] [data-testid="stImage"] img{
    display:block!important;width:100%!important;aspect-ratio:4/3!important;
    object-fit:cover!important;border-radius:12px!important
}
hr{border-color:var(--line)!important}
[data-testid="stAlert"]{border-radius:12px}
/* Kontras tombol dan tipografi: semua label tetap terbaca di atas warna cokelat. */
div[data-testid="stButton"]>button, div[data-testid="stFormSubmitButton"]>button{color:#fffaf3!important;font-weight:750!important;letter-spacing:.1px!important;text-shadow:none!important}
div[data-testid="stButton"]>button p, div[data-testid="stFormSubmitButton"]>button p{color:#fffaf3!important}
div[data-testid="stButton"]>button:focus-visible, div[data-testid="stFormSubmitButton"]>button:focus-visible{outline:3px solid #e9a15f!important;outline-offset:2px!important}
[data-testid="stMarkdownContainer"] h1,[data-testid="stMarkdownContainer"] h2,[data-testid="stMarkdownContainer"] h3,[data-testid="stMarkdownContainer"] h4{color:#4b3022!important;letter-spacing:-.25px}
[data-testid="stCaptionContainer"], [data-testid="stCaptionContainer"] p{color:#665143!important}
[data-testid="stAlert"] p{color:#39291f!important}
.menu-card,.info-card,.promo{line-height:1.65}
/* Asisten robot KantinKu: tombol lebih besar, menonjol, tetap selaras dengan tema. */
div[data-testid="stPopover"]{position:fixed!important;right:26px!important;bottom:24px!important;z-index:999999!important;width:auto!important}
div[data-testid="stPopover"]>button{border-radius:999px!important;min-height:78px!important;min-width:246px!important;padding:0 27px!important;box-shadow:0 14px 38px rgba(55,35,22,.34)!important;background:linear-gradient(135deg,#8b6047,#4f3023)!important;color:#fffaf3!important;border:2px solid #fffaf3!important;font-size:17px!important;font-weight:800!important;transition:transform .18s ease,box-shadow .18s ease!important}
div[data-testid="stPopover"]>button:hover{transform:translateY(-3px)!important;box-shadow:0 18px 42px rgba(55,35,22,.40)!important}
div[data-testid="stPopover"]>button p{color:#fffaf3!important;font-size:17px!important;font-weight:800!important}
/* V5: tombol Kanti dibuat benar-benar besar dan mudah terlihat di desktop maupun ponsel. */
div[data-testid="stPopover"] button{
    width:292px!important;min-width:292px!important;max-width:calc(100vw - 28px)!important;
    min-height:88px!important;padding:10px 22px!important;border-radius:24px!important;
    display:flex!important;align-items:center!important;justify-content:center!important;gap:12px!important;
    background:linear-gradient(135deg,#9a6a4c 0%,#593727 100%)!important;
    border:2px solid #fff2e5!important;box-shadow:0 15px 40px rgba(55,35,22,.38)!important;
}
div[data-testid="stPopover"] button:before{content:"🤖";font-size:35px!important;line-height:1!important}
div[data-testid="stPopover"] button p,
div[data-testid="stPopover"] button span{
    color:#fffaf3!important;font-size:16px!important;font-weight:850!important;letter-spacing:.25px!important
}
div[data-testid="stPopover"] button:hover{transform:translateY(-3px)!important;filter:brightness(1.06)!important}
div[data-testid="stPopoverBody"]{width:min(480px,calc(100vw - 28px))!important;max-height:80vh!important;overflow-y:auto!important;border:1px solid #dfc7b2!important;border-radius:24px!important;box-shadow:0 22px 58px rgba(55,35,22,.30)!important;background:#fffaf3!important}
div[data-testid="stPopoverBody"] [data-testid="stMarkdownContainer"] p{font-size:15px!important;line-height:1.7!important;color:#39291f!important}
.kk-bot-head{display:flex;align-items:center;gap:14px;background:linear-gradient(120deg,#5b3928,#80563d);padding:18px;border-radius:18px;margin-bottom:12px;color:#fffaf3}
.kk-bot-avatar{width:66px;height:66px;min-width:66px;border-radius:21px;display:flex;align-items:center;justify-content:center;background:linear-gradient(145deg,#fff4e6,#e7c5a5);font-size:39px;box-shadow:inset 0 0 0 2px rgba(255,255,255,.65),0 7px 18px rgba(30,15,8,.20);position:relative}
.kk-bot-avatar:after{content:'';position:absolute;width:13px;height:13px;right:1px;bottom:1px;border-radius:50%;background:#8fbd79;border:3px solid #fff4e6}
.kk-bot-title{font-family:'Playfair Display',serif;font-size:23px;line-height:1.15;font-weight:800;color:#fffaf3}
.kk-bot-sub{font-size:12px;line-height:1.5;color:#f7e8d9;margin-top:5px}
div[data-testid="stChatMessage"]{background:#f7eee4!important;border:1px solid #ead9c8!important;border-radius:15px!important;padding:10px 12px!important}
div[data-testid="stChatMessage"] p{font-size:14px!important;line-height:1.6!important;color:#39291f!important}
/* Beri bagian bawah beranda struktur visual, bukan ruang kosong. */
.kk-benefit{height:100%;min-height:150px;padding:22px 20px;border-radius:18px;background:#fffaf3;border:1px solid #e8d9ca;box-shadow:0 8px 24px rgba(74,48,31,.06)}
.kk-benefit .icon{font-size:27px;margin-bottom:8px}
.kk-benefit h3{font-family:'Playfair Display',serif;color:#4b3022;font-size:20px;margin:4px 0 7px}
.kk-benefit p{color:#665143;font-size:13px;line-height:1.65;margin:0}
.kk-bottom-cta{background:linear-gradient(115deg,#4f3023,#80563d);border-radius:22px;padding:26px 30px;color:#fffaf3;display:flex;align-items:center;justify-content:space-between;gap:20px;margin:24px 0 10px}
.kk-bottom-cta h2{font-family:'Playfair Display',serif;color:#fffaf3;font-size:clamp(23px,3vw,30px);margin:0 0 6px}
.kk-bottom-cta p{color:#f4e5d7;margin:0;font-size:14px}
/* Kontras judul pada panel gelap: selector spesifik agar tidak ditimpa aturan heading global. */
div[data-testid="stMarkdownContainer"] .promo h2,
div[data-testid="stMarkdownContainer"] .kk-bottom-cta h2{
    color:#fffaf3!important;
    text-shadow:0 1px 2px rgba(35,20,12,.18)!important;
}
div[data-testid="stMarkdownContainer"] .promo p,
div[data-testid="stMarkdownContainer"] .kk-bottom-cta p{
    color:#fff1e3!important;
}
footer{visibility:hidden}
@media(max-width:800px){
 [data-testid="stMainBlockContainer"],.main .block-container{width:100%!important;max-width:100%!important;padding:1rem .75rem 2.5rem!important}
 [data-testid="stHorizontalBlock"]{flex-wrap:wrap!important;gap:.65rem!important}
 [data-testid="stHorizontalBlock"]>[data-testid="column"]{min-width:100%!important;flex:1 1 100%!important;width:100%!important}
 .hero{padding:22px 20px!important;min-height:unset!important;margin:8px 0 16px!important;border-radius:19px!important}
 .hero h1{font-size:clamp(30px,8vw,38px)!important;line-height:1.12!important}
 .hero p{font-size:14px!important}
 .brand{font-size:24px!important;margin-top:5px!important}
 .section-title{font-size:25px!important}
 .promo{padding:20px!important}
 .promo h2{font-size:25px!important}
 [data-testid="stTabs"] [role="tablist"]{gap:4px;overflow-x:auto;flex-wrap:nowrap}
 [data-testid="stTabs"] button{white-space:nowrap;font-size:12px!important;padding:8px 10px!important}
 [data-testid="stImage"] img{max-width:100%!important;height:auto!important}
 div.stButton>button,div[data-testid="stFormSubmitButton"] button{width:100%;min-height:46px}
 div[data-testid="stPopover"]{right:12px!important;bottom:12px!important}
 div[data-testid="stPopover"]>button{min-width:210px!important;min-height:68px!important;padding:0 18px!important;font-size:15px!important}
 div[data-testid="stPopover"]>button p{font-size:15px!important}
 div[data-testid="stPopover"] button{width:248px!important;min-width:248px!important;min-height:76px!important;padding:8px 14px!important;border-radius:21px!important}
 div[data-testid="stPopover"] button:before{font-size:30px!important}
 div[data-testid="stPopover"] button p,div[data-testid="stPopover"] button span{font-size:14px!important}
 div[data-testid="stPopoverBody"]{width:calc(100vw - 24px)!important;max-height:76vh!important}
 .kk-bot-avatar{width:58px;height:58px;min-width:58px;font-size:34px}
 .kk-bot-title{font-size:21px}
 .kk-bottom-cta{display:block;padding:22px!important}
 .kk-benefit{min-height:unset}
}
@media(min-width:801px) and (max-width:1100px){[data-testid="stMainBlockContainer"],.main .block-container{padding-left:1.2rem!important;padding-right:1.2rem!important}}

</style>
''',unsafe_allow_html=True)

# ===================== SESSION =====================
for key, default in [('user',None),('cart',{}),('page','Beranda')]:
    if key not in st.session_state: st.session_state[key]=default

# ===================== AUTH =====================
def login_box():
    st.markdown('<div class="section-title">Masuk ke KantinKu</div><div class="section-sub">Pilih halaman masuk sesuai akunmu.</div>',unsafe_allow_html=True)
    customer_tab, admin_tab = st.tabs(['👤 Pelanggan', '🔐 Admin'])
    with customer_tab:
        st.markdown('### Login pelanggan')
        st.caption('Belum punya akun? Buat akun pelanggan di bawah ini.')
        with st.form('customer_login_form'):
            username=st.text_input('Username pelanggan',key='customer_username')
            password=st.text_input('Password',type='password',key='customer_password')
            submit=st.form_submit_button('Masuk sebagai pelanggan',use_container_width=True)
        if submit:
            with db() as con:
                user=con.execute('SELECT * FROM users WHERE lower(username)=lower(?)',(username.strip(),)).fetchone()
            if user and verify_password(password,user['password']) and user['role'] in ('customer','pelanggan','user'):
                st.session_state.user=dict(user); st.session_state.page='Beranda'; st.success('Login pelanggan berhasil.'); st.rerun()
            else: st.error('Akun pelanggan tidak ditemukan atau username/password salah. Pastikan kamu masuk melalui tab Pelanggan.')
        st.divider()
        with st.form('customer_register_form'):
            st.markdown('#### Buat akun pelanggan')
            name=st.text_input('Nama lengkap',key='reg_name')
            username2=st.text_input('Buat username',key='reg_username')
            pass2=st.text_input('Buat password (minimal 6 karakter)',type='password',key='reg_password')
            pass3=st.text_input('Ulangi password',type='password',key='reg_password2')
            reg=st.form_submit_button('Daftar sebagai pelanggan',use_container_width=True)
        if reg:
            if not name.strip() or not username2.strip() or len(pass2)<6: st.error('Lengkapi nama dan username. Password minimal 6 karakter.')
            elif not re.fullmatch(r'[A-Za-z0-9_.-]{3,30}',username2.strip()): st.error('Username 3–30 karakter, gunakan huruf, angka, titik, garis bawah, atau tanda hubung.')
            elif pass2!=pass3: st.error('Konfirmasi password tidak sama.')
            else:
                try:
                    with db() as con: con.execute('INSERT INTO users(name,username,password,role) VALUES(?,?,?,?)',(name.strip(),username2.strip(),hash_password(pass2),'customer'))
                    st.success('Akun pelanggan berhasil dibuat. Sekarang masuk melalui tab Pelanggan.')
                except sqlite3.IntegrityError: st.error('Username sudah digunakan. Pilih username lain.')
    with admin_tab:
        st.markdown('### Login administrator')
        st.caption('Halaman ini hanya untuk akun yang memiliki peran admin.')
        with st.form('admin_login_form'):
            admin_user=st.text_input('Username admin',key='admin_username')
            admin_pass=st.text_input('Password admin',type='password',key='admin_password')
            admin_submit=st.form_submit_button('Masuk ke dashboard admin',use_container_width=True)
        if admin_submit:
            with db() as con:
                user=con.execute('SELECT * FROM users WHERE lower(username)=lower(?)',(admin_user.strip(),)).fetchone()
            if user and verify_password(admin_pass,user['password']) and user['role']=='admin':
                st.session_state.user=dict(user); st.session_state.page='Admin'; st.success('Login admin berhasil.'); st.rerun()
            else: st.error('Login admin gagal. Periksa username/password atau gunakan akun yang memiliki role admin.')
        st.info('Akun admin awal: username `admin`, password `admin123` jika belum pernah diganti.')

# ===================== NAVBAR =====================
def navbar():
    user=st.session_state.user
    if user and user.get('role')=='admin':
        c1,c2=st.columns([2,5])
        with c1:
            logo=setting('logo_path')
            if logo and image_for(logo): st.image(image_for(logo),width=72)
            st.markdown(f'<div class="brand">{setting("brand_name","KantinKu")}<span>.</span></div><div class="small-muted">ADMINISTRATOR</div>',unsafe_allow_html=True)
        with c2:
            a,b,c=st.columns([3,1.5,1])
            a.markdown('### ' + ('Website KantinKu' if st.session_state.get('admin_view_storefront') else 'Dashboard Admin'))
            if b.button('Dashboard Admin' if st.session_state.get('admin_view_storefront') else 'Lihat Website',key='admin_toggle_storefront',use_container_width=True):
                st.session_state.admin_view_storefront = not st.session_state.get('admin_view_storefront', False)
                st.session_state.page='Beranda'
                st.rerun()
            if c.button('Keluar',key='admin_logout',use_container_width=True):
                st.session_state.user=None; st.session_state.cart={}; st.session_state.page='Beranda'; st.session_state.admin_view_storefront=False; st.rerun()
        st.markdown('<div class="topline"><span>🔐 Area khusus administrator</span><span>Kelola menu, pesanan, akun, dan tampilan KantinKu</span></div>',unsafe_allow_html=True)
        return
    c1,c2=st.columns([2.2,5])
    with c1:
        logo=setting('logo_path')
        if logo and image_for(logo): st.image(image_for(logo),width=80)
        st.markdown(f'<div class="brand">{setting("brand_name","KantinKu")}<span>.</span></div><div class="small-muted">PESAN MUDAH • TANPA ANTRE</div>',unsafe_allow_html=True)
    with c2:
        nav=['Beranda','Menu','Cara Pesan','Pesanan','Tentang']
        cols=st.columns(len(nav)+1)
        for i,n in enumerate(nav):
            with cols[i]:
                if st.button(n,key='nav_'+n,use_container_width=True): st.session_state.page=n; st.rerun()
        with cols[-1]:
            if user:
                if st.button('Keluar',key='customer_logout',use_container_width=True):
                    st.session_state.user=None; st.session_state.cart={}; st.session_state.page='Beranda'; st.rerun()
            else:
                if st.button('Masuk',key='customer_login_nav',use_container_width=True): st.session_state.page='Login'; st.rerun()
    st.markdown('<div class="topline"><span>📍 Kantin sekolah</span><span>🕒 Senin–Jumat • Waktu istirahat</span><span>🍱 Pesan dulu, ambil saat siap</span></div>',unsafe_allow_html=True)

# ===================== MENU & CART =====================
def get_menu(available_only=True):
    with db() as con:
        sql='SELECT * FROM menu'
        if available_only: sql+=" WHERE is_available=1 AND stock>0 "
        sql+=' ORDER BY id DESC'
        rows=con.execute(sql).fetchall()
        return rows

def add_cart(item_id):
    with db() as con:
        item=con.execute('SELECT name,stock,is_available FROM menu WHERE id=?',(item_id,)).fetchone()
    if not item or not item['is_available']:
        st.warning('Menu sedang tidak tersedia.')
        return
    cart=st.session_state.cart
    current=int(cart.get(item_id,0))
    if current >= int(item['stock']):
        st.warning(f"Stok {item['name']} hanya {item['stock']}.")
        return
    cart[item_id]=current+1
    st.session_state.cart=cart

def menu_grid(limit=None):
    items=get_menu()
    if limit: items=items[:limit]
    if not items:
        st.info('Belum ada produk yang memiliki foto dan stok tersedia. Admin perlu menambahkan foto produk terlebih dahulu.')
        return
    cols=st.columns(3, gap='large')
    for i,item in enumerate(items):
        with cols[i%3]:
            with st.container(border=True):
                img=item['image_path'] or item['image']
                if not show_menu_image(img): st.markdown("<div style='height:170px;border-radius:12px;background:#f2e6d9;display:flex;align-items:center;justify-content:center;font-size:48px'>🍽️</div>",unsafe_allow_html=True)
                st.markdown(f"<h4>{item['name']}</h4><p>{item['description'] or 'Menu favorit kantin sekolah.'}</p><span class='pill'>{item['category']}</span><br><br><span class='price'>{rupiah(item['price'])}</span> <span class='small-muted'>• Stok {item['stock']}</span>",unsafe_allow_html=True)
                if st.button('＋ Tambah ke keranjang',key=f'add_{item["id"]}',use_container_width=True):
                    add_cart(item['id']); st.toast(f"{item['name']} ditambahkan!")

def cart_panel():
    st.markdown("<div class='section-title'>Keranjang Belanja</div><div class='section-sub'>Periksa pesananmu sebelum checkout.</div>", unsafe_allow_html=True)
    cart = st.session_state.cart
    if not cart:
        st.info('Keranjangmu masih kosong. Yuk pilih menu favoritmu!')
        return
    rows, stale = [], []
    with db() as con:
        for mid, qty in list(cart.items()):
            item = con.execute('SELECT * FROM menu WHERE id=?', (mid,)).fetchone()
            if not item or not item['is_available'] or int(item['stock']) <= 0:
                stale.append(mid); continue
            qty = min(int(qty), int(item['stock']))
            if qty <= 0: stale.append(mid); continue
            if qty != int(cart[mid]): cart[mid] = qty
            rows.append((item, qty, int(item['price']) * qty))
    for mid in stale: cart.pop(mid, None)
    st.session_state.cart = cart
    if not rows:
        st.warning('Produk di keranjang sudah tidak tersedia. Silakan pilih produk lain.')
        return
    total = 0
    for item, qty, subtotal in rows:
        total += subtotal
        with st.container(border=True):
            c1, c2, c3 = st.columns([3.5, 1.8, 1.5])
            with c1:
                st.markdown(f"**{item['name']}**  ")
                st.caption(f"{rupiah(item['price'])} · Stok tersedia {item['stock']}")
            with c2:
                q1, q2, q3 = st.columns([1,1,1])
                with q1:
                    if st.button('−', key=f'cart_minus_{item["id"]}', disabled=qty <= 1):
                        cart[item['id']] = qty - 1; st.rerun()
                with q2: st.markdown(f"<div style='text-align:center;padding-top:7px;font-weight:800'>{qty}</div>", unsafe_allow_html=True)
                with q3:
                    if st.button('＋', key=f'cart_plus_{item["id"]}', disabled=qty >= int(item['stock'])):
                        cart[item['id']] = qty + 1; st.rerun()
            with c3:
                st.markdown(f"<div style='text-align:right;font-weight:800;color:#895638;padding-top:7px'>{rupiah(subtotal)}</div>", unsafe_allow_html=True)
    st.markdown(f"<div class='cart-total'><span>Total pembayaran</span><strong>{rupiah(total)}</strong></div>", unsafe_allow_html=True)
    if st.button('Kosongkan keranjang', key='clear_cart'):
        st.session_state.cart = {}; st.rerun()
    user = st.session_state.user
    if not user:
        st.warning('Masuk atau daftar akun sebelum checkout.')
        if st.button('Masuk sekarang'):
            st.session_state.page = 'Login'; st.rerun()
        return
    st.markdown('#### Pembayaran')
    pay = st.radio('Pilih metode pembayaran', ['Cash — bayar saat mengambil pesanan', 'Online — QRIS / transfer'], key='checkout_payment')
    proof = None
    if pay.startswith('Online'):
        st.info(setting('payment_instructions', 'Transfer ke rekening/QRIS kantin. Unggah bukti pembayaran.'))
        proof = st.file_uploader('Bukti pembayaran', type=['jpg','jpeg','png','webp','pdf'], key='payment_proof_upload')
    with st.form('checkout_form'):
        note = st.text_input('Catatan pesanan (opsional)')
        submit = st.form_submit_button('Buat Pesanan Sekarang', use_container_width=True, type='primary')
    if submit:
        if pay.startswith('Online') and proof is None:
            st.error('Unggah bukti pembayaran untuk melanjutkan pembayaran online.')
            return
        proof_path = ''
        if proof is not None:
            proof_dir = APP_DIR / 'uploads' / 'payments'; proof_dir.mkdir(parents=True, exist_ok=True)
            ext = Path(proof.name).suffix.lower()
            fname = 'payment_' + secrets.token_hex(5) + ext
            (proof_dir / fname).write_bytes(proof.getbuffer())
            proof_path = str((proof_dir / fname).relative_to(APP_DIR))
        try:
            with db() as con:
                con.execute('BEGIN IMMEDIATE')
                fresh_rows, fresh_total = [], 0
                for mid, qty in list(st.session_state.cart.items()):
                    item = con.execute('SELECT * FROM menu WHERE id=?', (mid,)).fetchone()
                    if not item or not item['is_available'] or int(item['stock']) < int(qty):
                        raise ValueError(f"Stok {item['name'] if item else 'produk'} berubah/tidak mencukupi. Periksa keranjang.")
                    sub = int(item['price']) * int(qty); fresh_total += sub
                    fresh_rows.append((item, int(qty), sub))
                if not fresh_rows: raise ValueError('Keranjang kosong atau produk tidak tersedia.')
                code = 'KK' + datetime.now().strftime('%y%m%d') + secrets.token_hex(2).upper()
                method = 'Cash saat pengambilan' if pay.startswith('Cash') else 'Online - QRIS/Transfer'
                pay_status = 'Belum dibayar' if pay.startswith('Cash') else 'Menunggu verifikasi'
                cur = con.execute('''INSERT INTO orders(user_id,total,payment_method,payment_status,order_status,created_at,customer_name,order_code,payment_proof,payment_note)
                    VALUES(?,?,?,?,?,?,?,?,?,?)''', (user['id'], fresh_total, method, pay_status, 'Menunggu konfirmasi', datetime.now().strftime('%Y-%m-%d %H:%M:%S'), user['name'], code, proof_path, note))
                oid = cur.lastrowid
                for item, qty, sub in fresh_rows:
                    con.execute('INSERT INTO order_items(order_id,menu_id,menu_name,price,quantity,subtotal) VALUES(?,?,?,?,?,?)', (oid,item['id'],item['name'],item['price'],qty,sub))
                    changed = con.execute('UPDATE menu SET stock=stock-? WHERE id=? AND stock>=?', (qty,item['id'],qty)).rowcount
                    if not changed: raise ValueError(f"Stok {item['name']} tidak mencukupi.")
            st.session_state.cart = {}; st.session_state.last_order = code
            st.session_state.page = 'Pesanan'; st.success(f'Pesanan berhasil dibuat! Nomor pesanan: {code}'); st.rerun()
        except ValueError as e:
            st.error(str(e))


def page_home():
    with db() as con:
        heroes=con.execute("SELECT * FROM hero_banners WHERE is_active=1 ORDER BY id ASC").fetchall()
        promos=con.execute("SELECT * FROM promo_banners WHERE is_active=1 ORDER BY id DESC").fetchall()
        featured=con.execute("SELECT name,description,image,image_path FROM menu WHERE is_available=1 AND stock>0 ORDER BY id DESC LIMIT 4").fetchall()
    slides=[]
    # Banner admin diprioritaskan. Jika belum ada, gunakan foto hero dan foto menu yang tersedia.
    for h in heroes:
        path=image_for(h['image_path'])
        if path and Path(path).exists(): slides.append((h['title'],h['subtitle'] or 'Pilih menu favoritmu dan pesan tanpa antre.',path))
    if len(slides)<2:
        hero_path=image_for(setting('hero_image'))
        if hero_path and Path(hero_path).exists() and not any(str(Path(x[2]).resolve())==str(Path(hero_path).resolve()) for x in slides):
            slides.insert(0,(setting('hero_title','Lapar? Pesan Aja, Nggak Perlu Antre!'),setting('hero_subtitle','Pilih makanan favoritmu dan pesan tanpa antre.'),hero_path))
        seen={str(Path(x[2]).resolve()) for x in slides}
        for item in featured:
            path=image_for(item['image_path'] or item['image'])
            if path and Path(path).exists() and str(Path(path).resolve()) not in seen:
                slides.append((f'Yuk coba {item["name"]}!',item['description'] or f"Nikmati {item['name']} dari KantinKu. Pesan sekarang, ambil saat siap.",path))
                seen.add(str(Path(path).resolve()))
            if len(slides)>=5: break
    if slides:
        n=len(slides)
        active=int(st.session_state.get('hero_active_index',0))%n
        def encode_image(path):
            raw=Path(path).read_bytes(); ext=Path(path).suffix.lower()
            mime='image/png' if ext=='.png' else ('image/webp' if ext=='.webp' else 'image/jpeg')
            return 'data:'+mime+';base64,'+base64.b64encode(raw).decode('ascii')
        cards=[]
        for i,(title,subtitle,path) in enumerate(slides):
            try:
                src=encode_image(path)
                delay=((i-active)%n)*5
                cards.append(f'''<div class="kk-slide" style="--slide-delay:{delay}s;background-image:linear-gradient(90deg,rgba(35,23,17,.88) 0%,rgba(35,23,17,.62) 48%,rgba(35,23,17,.08) 100%),url('{src}')"><div class="kk-slide-copy"><span class="kk-kicker">KANTINKU · KANTIN SEKOLAH</span><h1>{html.escape(str(title))}</h1><p>{html.escape(str(subtitle))}</p><span class="kk-slide-cta">PESAN MUDAH · TANPA ANTRE</span></div></div>''')
            except Exception:
                continue
        if cards:
            n=len(cards)
            st.markdown(f'''<style>
            .kk-slider{{position:relative;height:390px;overflow:hidden;border-radius:28px;margin:12px 0 12px;background:#493326;box-shadow:0 18px 48px rgba(55,35,22,.18)}}
            .kk-slide{{position:absolute;inset:0;background-size:cover;background-position:center;display:flex;align-items:center;opacity:0;animation:kkFade {max(5,n*5)}s infinite both;animation-delay:var(--slide-delay)}}
            .kk-slide-copy{{padding:clamp(24px,5vw,64px);max-width:760px;color:#fffaf3}}
            .kk-kicker{{font-size:11px;letter-spacing:3px;font-weight:800;color:#ffd29e}}
            .kk-slide h1{{font-family:'Playfair Display',serif!important;font-size:clamp(34px,5vw,62px)!important;line-height:1.06!important;color:#fffaf3!important;margin:13px 0!important;text-shadow:0 2px 18px rgba(0,0,0,.22)}}
            .kk-slide p{{font-size:clamp(14px,1.5vw,18px);line-height:1.7;color:#fff4e8;max-width:560px}}
            .kk-slide-cta{{display:inline-block;margin-top:12px;padding:11px 18px;border-radius:999px;background:#f0a45e;color:#38251b;font-size:13px;font-weight:800}}
            @keyframes kkFade{{0%{{opacity:0}} 2%{{opacity:1}} 18%{{opacity:1}} 20%{{opacity:0}} 100%{{opacity:0}}}}
            @media(max-width:700px){{.kk-slider{{height:340px;border-radius:20px}}.kk-slide{{background-position:62% center}}.kk-slide-copy{{padding:22px}}.kk-slide h1{{font-size:34px!important}}}}
            @media(prefers-reduced-motion:reduce){{.kk-slide{{animation:none!important;opacity:0}}.kk-slide:first-child{{opacity:1}}}}
            </style><div class="kk-slider">{"".join(cards)}</div>''',unsafe_allow_html=True)
            left,center,right=st.columns([1,4,1])
            with left:
                if st.button('← Sebelumnya',key='hero_prev',use_container_width=True):
                    st.session_state.hero_active_index=(active-1)%n; st.rerun()
            with center:
                st.markdown(f"<div style='text-align:center;color:#8b6047;font-size:12px;padding-top:12px'>Slide {active+1} dari {n} · Berganti otomatis setiap 5 detik</div>",unsafe_allow_html=True)
            with right:
                if st.button('Berikutnya →',key='hero_next',use_container_width=True):
                    st.session_state.hero_active_index=(active+1)%n; st.rerun()
            if st.button('🍱 Lihat semua menu',key='hero_to_menu',type='primary'):
                st.session_state.page='Menu'; st.rerun()
    else:
        st.markdown(f'''<div class="hero"><div class="eyebrow">KANTIN SEKOLAH · FRESH & DELICIOUS</div><h1>{html.escape(setting('hero_title','Lapar? Tinggal Pesan!'))}</h1><p>{html.escape(setting('hero_subtitle','Pesan makanan favoritmu dengan mudah.'))}</p></div>''',unsafe_allow_html=True)
        if st.button('🍱 Jelajahi Menu',key='hero_to_menu_fallback',type='primary'):
            st.session_state.page='Menu'; st.rerun()
    st.markdown('<div class="section-title">Pilihan Favorit KantinKu</div><div class="section-sub">Makanan enak, tinggal pesan tanpa antre.</div>',unsafe_allow_html=True)
    menu_grid(6)
    if promos:
        st.markdown('<div class="section-title">Promo KantinKu</div><div class="section-sub">Penawaran spesial yang sedang tersedia.</div>',unsafe_allow_html=True)
        cols=st.columns(min(3,len(promos)),gap='large')
        for i,promo in enumerate(promos):
            with cols[i%len(cols)]:
                with st.container(border=True):
                    pimg=image_for(promo['image_path'])
                    if pimg: st.image(pimg,use_container_width=True)
                    st.markdown(f"**{html.escape(promo['title'])}**")
                    st.write(promo['description'] or 'Nikmati promo spesial dari KantinKu.')
    else:
        a,b=st.columns([1,1],gap='large')
        with a:
            promo_img=image_for(setting('promo_image'))
            if promo_img: st.image(promo_img,use_container_width=True)
            st.markdown(f"<div class='promo'><div class='eyebrow' style='color:#ffd1a9'>PROMO KANTINKU</div><h2>{html.escape(setting('promo_title'))}</h2><p>{html.escape(setting('promo_text'))}</p></div>",unsafe_allow_html=True)
        with b:
            about_img=image_for(setting('about_image'))
            if about_img: st.image(about_img,use_container_width=True)
            st.markdown(f"<div class='info-card'><h3>{html.escape(setting('about_title'))}</h3><p>{html.escape(setting('about_text'))}</p></div>",unsafe_allow_html=True)

    # Bagian pengisi bawah beranda: manfaat nyata tanpa testimoni atau klaim palsu.
    st.markdown('<div class="section-title">Istirahat Lebih Praktis dengan KantinKu</div><div class="section-sub">Semua yang kamu butuhkan untuk pesan makanan dengan nyaman.</div>',unsafe_allow_html=True)
    benefits=[('🍱','Pesan dari mana saja','Pilih makanan favorit sebelum waktu istirahat dimulai.'),('⏱️','Hemat waktu antre','Pesanan bisa disiapkan lebih awal oleh pengelola kantin.'),('🧾','Pesanan lebih teratur','Lihat ringkasan belanja dan pantau status pesanan dari akunmu.')]
    bcols=st.columns(3,gap='large')
    for col,(ico,title,desc) in zip(bcols,benefits):
        with col:
            st.markdown(f"<div class='kk-benefit'><div class='icon'>{ico}</div><h3>{title}</h3><p>{desc}</p></div>",unsafe_allow_html=True)
    st.markdown("<div class='kk-bottom-cta'><div><h2>Sudah lapar? Yuk, pilih menu favoritmu!</h2><p>Pesan lebih awal, lalu ambil saat makanan siap.</p></div></div>",unsafe_allow_html=True)
    cta1,cta2=st.columns([1,4])
    with cta1:
        if st.button('🍽️ Mulai pesan',key='home_bottom_order',type='primary',use_container_width=True):
            st.session_state.page='Menu'; st.rerun()
    with cta2:
        st.caption('KantinKu • Pesan mudah, antre lebih singkat.')

def page_menu():
    st.markdown('<div class="section-title">Jelajahi Menu</div><div class="section-sub">Cari makanan favorit, pilih kategori, lalu tambahkan ke keranjang.</div>',unsafe_allow_html=True)
    items=get_menu()
    if not items:
        st.info('Belum ada produk tersedia. Admin dapat menambahkan menu melalui dashboard.')
        return
    c1,c2,c3=st.columns([2.4,1.3,1.3])
    with c1: query=st.text_input('Cari menu',placeholder='Contoh: nasi goreng, es teh...',key='menu_search')
    categories=['Semua']+sorted(set(str(i['category'] or 'Lainnya') for i in items))
    with c2: category=st.selectbox('Kategori',categories,key='menu_category_filter')
    with c3: sort=st.selectbox('Urutkan',['Terbaru','Harga terendah','Harga tertinggi','Nama A–Z'],key='menu_sort')
    if category!='Semua': items=[i for i in items if (i['category'] or 'Lainnya')==category]
    if query.strip():
        q=query.strip().lower()
        items=[i for i in items if q in (str(i['name'])+' '+str(i['description'] or '')+' '+str(i['category'] or '')).lower()]
    if sort=='Harga terendah': items=sorted(items,key=lambda x:int(x['price']))
    elif sort=='Harga tertinggi': items=sorted(items,key=lambda x:int(x['price']),reverse=True)
    elif sort=='Nama A–Z': items=sorted(items,key=lambda x:str(x['name']).lower())
    if not items:
        st.info('Menu tidak ditemukan. Coba kata kunci atau kategori lain.')
        return
    st.caption(f'{len(items)} menu ditemukan')
    cols=st.columns(3,gap='large')
    for i,item in enumerate(items):
        with cols[i%3]:
            with st.container(border=True):
                if not show_menu_image(item['image_path'] or item['image']): st.markdown("<div style='height:170px;border-radius:12px;background:#f2e6d9;display:flex;align-items:center;justify-content:center;font-size:48px'>🍽️</div>",unsafe_allow_html=True)
                st.subheader(item['name'])
                st.caption(item['description'] or 'Menu favorit kantin sekolah.')
                st.markdown(f"**{rupiah(item['price'])}** · Stok {item['stock']}")
                if st.button('＋ Tambah ke keranjang',key=f'menuadd_{item["id"]}',use_container_width=True,disabled=int(item['stock'])<=0):
                    add_cart(item['id']); st.toast(f"{item['name']} ditambahkan ke keranjang!")

def page_orders():
    user=st.session_state.user
    if not user: st.info('Masuk terlebih dahulu untuk melihat pesanan.'); login_box(); return
    st.markdown('<div class="section-title">Pesanan Saya</div><div class="section-sub">Pantau proses pesananmu sampai siap diambil.</div>',unsafe_allow_html=True)
    with db() as con:
        rows=con.execute('SELECT * FROM orders WHERE user_id=? ORDER BY id DESC',(user['id'],)).fetchall()
    if not rows: st.info('Kamu belum memiliki pesanan.'); return
    for order in rows:
        with st.container(border=True):
            a,b=st.columns([3,1]); a.markdown(f"**{order['order_code'] or ('Pesanan #'+str(order['id']))}** · {order['created_at']}"); b.markdown(f'### {rupiah(order["total"])}')
            st.markdown(f"Status: **{order['order_status']}**  ·  Pembayaran: {order['payment_status']}")
            with db() as con: details=con.execute('SELECT * FROM order_items WHERE order_id=?',(order['id'],)).fetchall()
            for d in details: st.caption(f"{d['quantity']} × {d['menu_name']} — {rupiah(d['subtotal'])}")

def page_about():
    st.markdown('<div class="section-title">Tentang KantinKu</div>',unsafe_allow_html=True)
    pic=setting('about_image')
    if pic and image_for(pic): st.image(image_for(pic),use_container_width=True)
    st.subheader(setting('about_title')); st.write(setting('about_text'))
    st.markdown(f'<div class="info-card">📍 {setting("contact_text")}</div>',unsafe_allow_html=True)

def page_howto():
    st.markdown('<div class="section-title">Pesan dalam 4 Langkah</div><div class="section-sub">Lebih praktis saat waktu istirahat terbatas.</div>',unsafe_allow_html=True)
    steps=[('01','Pilih menu','Lihat foto, harga, kategori, dan stok.'),('02','Masukkan keranjang','Atur jumlah makanan atau minuman.'),('03','Checkout','Konfirmasi pesanan dan metode pembayaran.'),('04','Ambil pesanan','Pantau status dan datang saat pesanan siap.')]
    cols=st.columns(4)
    for col,(n,t,d) in zip(cols,steps):
        with col: st.markdown(f'<div class="info-card"><div class="eyebrow">LANGKAH {n}</div><h3>{t}</h3><p class="small-muted">{d}</p></div>',unsafe_allow_html=True)

def _kantinku_chat_reply(question):
    text=re.sub(r'\s+',' ',(question or '').strip().lower())
    if not text: return 'Tulis pertanyaanmu dulu, ya. Aku siap bantu.'
    words=set(re.findall(r'[a-z0-9]+',text))
    with db() as con:
        menus=con.execute('SELECT id,name,category,description,price,stock,is_available FROM menu ORDER BY name').fetchall()
        active_promos=[]
        for table in ('promo_banners','promos','kantinku_promos'):
            try:
                cols=columns(con,table)
                if {'title','is_active'}.issubset(cols):
                    rows=con.execute(f'SELECT * FROM {table} WHERE is_active=1').fetchall()
                    for row in rows:
                        d=dict(row)
                        if table=='promos' and d.get('end_date') and str(d['end_date']) < datetime.now().strftime('%Y-%m-%d'): continue
                        active_promos.append(d)
            except sqlite3.Error: pass
    available=[m for m in menus if int(m['is_available'] or 0)==1 and int(m['stock'] or 0)>0]
    matched=None
    for m in menus:
        name=str(m['name']).lower().strip()
        name_words=set(re.findall(r'[a-z0-9]+',name))
        if name and (name in text or (len(name_words)>=2 and name_words.issubset(words))):
            matched=m; break
    greetings={'halo','hai','hello','hi','assalamualaikum','pagi','siang','sore','malam'}
    if words & greetings and len(words)<=3:
        return 'Halo! 👋 Aku asisten KantinKu. Kamu bisa tanya menu, harga, stok, promo, cara pesan, pembayaran, atau status pesanan.'
    if matched:
        if any(w in words for w in ('stok','tersedia','habis','ready','ada')):
            if matched['is_available'] and matched['stock']>0: return f"{matched['name']} tersedia. Stok saat ini {matched['stock']} porsi."
            return f"Maaf, {matched['name']} sedang tidak tersedia saat ini."
        if any(w in words for w in ('harga','berapa','price','biaya')):
            return f"Harga {matched['name']} adalah {rupiah(matched['price'])}. {'Menu tersedia.' if matched['is_available'] and matched['stock']>0 else 'Menu sedang tidak tersedia.'}"
        return f"{matched['name']} ({matched['category']}) — {rupiah(matched['price'])}. {'Stok tersedia '+str(matched['stock'])+'.' if matched['is_available'] and matched['stock']>0 else 'Saat ini tidak tersedia.'} {matched['description'] or ''}".strip()
    if any(w in words for w in ('menu','makanan','minuman','jajanan','produk')) and any(w in words for w in ('apa','daftar','ada','tersedia','lihat','list','semua','rekomendasi')):
        if not available: return 'Saat ini belum ada menu yang tersedia. Silakan cek kembali nanti.'
        return 'Menu yang tersedia saat ini:\n'+'\n'.join(f"• {m['name']} — {rupiah(m['price'])} (stok {m['stock']})" for m in available)
    if any(w in words for w in ('harga','berapa','price','biaya')):
        if available: return 'Harga menu yang tersedia:\n'+'\n'.join(f"• {m['name']}: {rupiah(m['price'])}" for m in available)
        return 'Belum ada menu yang tersedia untuk ditampilkan.'
    if any(w in words for w in ('stok','tersedia','habis','ready')):
        if available: return 'Ketersediaan menu saat ini:\n'+'\n'.join(f"• {m['name']}: {m['stock']} stok" for m in available)
        return 'Saat ini tidak ada menu yang tersedia.'
    if any(w in words for w in ('promo','diskon','voucher','potongan')):
        if active_promos: return 'Promo aktif KantinKu:\n'+'\n'.join('• '+str(x.get('title','Promo'))+' — '+str(x.get('description') or 'Lihat detail promo di halaman utama.') for x in active_promos)
        return 'Saat ini belum ada promo aktif yang tercatat. Cek kembali halaman utama karena promo dapat diperbarui admin.'
    if any(w in words for w in ('pesan','order','beli','checkout','keranjang','memesan','pemesanan')) and any(w in words for w in ('cara','bagaimana','gimana','langkah','mulai','order','pesan')):
        return 'Cara pesan di KantinKu:\n1. Buka Menu dan pilih makanan.\n2. Tekan Tambah ke Keranjang.\n3. Buka Keranjang, atur jumlah, lalu masuk/daftar.\n4. Pilih pembayaran dan tekan Buat Pesanan Sekarang.\n5. Pantau status di halaman Pesanan.'
    if any(w in words for w in ('bayar','pembayaran','qris','transfer','cash','tunai')):
        return 'Metode pembayaran yang tersedia di checkout adalah Cash saat mengambil pesanan atau Online melalui QRIS/transfer. Untuk pembayaran online, ikuti instruksi kantin dan unggah bukti pembayaran.'
    if any(w in words for w in ('status','riwayat','pesanan','orderan')):
        user=st.session_state.get('user')
        if not user: return 'Untuk melihat status pesanan, masuk ke akun pelanggan terlebih dahulu, lalu buka halaman Pesanan.'
        with db() as con:
            rows=con.execute('SELECT order_code,order_status,payment_status,total,created_at FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 5',(user['id'],)).fetchall()
        if not rows: return 'Aku belum menemukan pesanan pada akunmu. Setelah checkout berhasil, pesanan akan muncul di halaman Pesanan.'
        return 'Pesanan terakhirmu:\n'+'\n'.join(f"• {r['order_code'] or 'Pesanan'} — {r['order_status']} | {r['payment_status']} | {rupiah(r['total'])}" for r in rows)
    if any(w in words for w in ('daftar','registrasi','akun','login','masuk','password','sandi')):
        return 'Untuk membuat akun, tekan Masuk di navigasi lalu pilih tab Pelanggan dan isi formulir Buat akun pelanggan. Jika sudah punya akun, gunakan formulir Login Pelanggan.'
    if any(w in words for w in ('jam','buka','tutup','lokasi','alamat','kontak','hubungi','kantin')):
        return str(setting('contact_text','Kantin sekolah'))+' Untuk bantuan lebih lanjut, silakan hubungi pengelola kantin.'
    if any(w in words for w in ('terima','kasih','makasih','thanks')): return 'Sama-sama! 😊 Selamat menikmati pesanan dari KantinKu.'
    return 'Maaf, aku belum yakin dengan maksud pertanyaan itu. Aku bisa bantu soal daftar menu, harga, stok, promo, cara memesan, pembayaran, akun, dan status pesanan. Coba tanyakan dengan lebih spesifik, ya.'

def chatbot():
    if 'kantinku_chat_history' not in st.session_state:
        st.session_state.kantinku_chat_history=[('assistant',setting('chatbot_greeting','Halo! Aku asisten KantinKu. Ada yang ingin kamu tanyakan?'))]
    with st.popover('CHAT DENGAN KANTI',help='Asisten robot menu dan pemesanan KantinKu'):
        st.markdown('''<div class="kk-bot-head"><div class="kk-bot-avatar">🤖</div><div><div style="font-size:10px;letter-spacing:1.5px;color:#ffd4a8;font-weight:800">KANTINKU AI ASSISTANT</div><div class="kk-bot-title">Halo, aku Kanti!</div><div class="kk-bot-sub">Asisten KantinKu · Siap bantu kamu pesan makanan</div></div></div><div style="font-size:13px;color:#624a3a;margin:4px 2px 12px">Tanya menu, harga, stok, promo, cara pesan, pembayaran, atau status pesanan.</div>''',unsafe_allow_html=True)
        st.caption('Contoh: “Es teh masih ada?”, “Berapa harga nasi goreng?”, atau “Bagaimana cara pesan?”')
        for role,message in st.session_state.kantinku_chat_history[-12:]:
            with st.chat_message(role): st.markdown(message)
        with st.form('kantinku_chat_form',clear_on_submit=True):
            question=st.text_input('Pesan',placeholder='Contoh: harga nasi goreng berapa?',label_visibility='collapsed')
            send=st.form_submit_button('Kirim',use_container_width=True)
        if send:
            if not question.strip(): st.warning('Tulis pertanyaan dulu, ya.')
            else:
                st.session_state.kantinku_chat_history.append(('user',question.strip()))
                answer=_kantinku_chat_reply(question)
                st.session_state.kantinku_chat_history.append(('assistant',answer))
                st.rerun()
        if st.button('Hapus percakapan',key='clear_kantinku_chat'):
            st.session_state.kantinku_chat_history=[('assistant','Percakapan direset. Ada yang bisa aku bantu?')]
            st.rerun()

# ===================== ADMIN =====================
def admin_page():
    if not st.session_state.user or st.session_state.user.get('role')!='admin': st.error('Halaman ini khusus admin.'); return
    st.markdown('<div class="section-title">Dashboard Admin</div><div class="section-sub">Kelola menu, pesanan, dan tampilan website KantinKu.</div>',unsafe_allow_html=True)
    t1,t2,t3,t4=st.tabs(['Ringkasan & Pesanan','Kelola Menu','Tampilan Website','Akun & Saran'])
    with t1:
        with db() as con:
            nmenu=con.execute('SELECT COUNT(*) FROM menu').fetchone()[0]
            norder=con.execute("SELECT COUNT(*) FROM orders WHERE order_status NOT IN ('Selesai','Dibatalkan')").fetchone()[0]
            sales=con.execute("SELECT COALESCE(SUM(total),0) FROM orders WHERE order_status='Selesai'").fetchone()[0]
        a,b,c=st.columns(3); a.metric('Jumlah menu',nmenu); b.metric('Pesanan aktif',norder); c.metric('Penjualan selesai',rupiah(sales))
        with db() as con: orders=con.execute('SELECT * FROM orders ORDER BY id DESC LIMIT 100').fetchall()
        st.subheader('Pesanan masuk')
        statuses=['Menunggu konfirmasi','Diproses','Siap diambil','Selesai','Dibatalkan']
        for order in orders:
            with st.container(border=True):
                st.markdown(f"**{order['order_code'] or ('Pesanan #'+str(order['id']))}** · {order['customer_name'] or 'Pelanggan'} · **{rupiah(order['total'])}**")
                st.caption(f"{order['created_at']} · {order['payment_method']} · Pembayaran: {order['payment_status']}")
                proof_path = order['payment_proof'] if 'payment_proof' in order.keys() else ''
                if proof_path:
                    proof_file = image_for(proof_path)
                    if proof_file and proof_file.lower().endswith(('.jpg','.jpeg','.png','.webp')):
                        st.image(proof_file, caption='Bukti pembayaran', width=220)
                    elif proof_file:
                        st.caption('Bukti pembayaran PDF: ' + proof_path)
                if str(order['payment_method']).lower().startswith('online') and order['payment_status'] != 'Terverifikasi':
                    if st.button('Verifikasi pembayaran', key=f'verify_payment_{order["id"]}'):
                        with db() as con:
                            con.execute("UPDATE orders SET payment_status='Terverifikasi' WHERE id=?",(order['id'],))
                        st.success('Pembayaran diverifikasi.')
                        st.rerun()
                current=order['order_status'] if order['order_status'] in statuses else statuses[0]
                new=st.selectbox('Status pesanan',statuses,index=statuses.index(current),key=f"status_{order['id']}")
                if st.button('Simpan status',key=f"save_status_{order['id']}"):
                    with db() as con: con.execute('UPDATE orders SET order_status=? WHERE id=?',(new,order['id']))
                    st.success('Status diperbarui.'); st.rerun()
    with t2:
        st.subheader('Tambah menu baru')
        with st.form('add_menu',clear_on_submit=True):
            name=st.text_input('Nama menu'); category=st.selectbox('Kategori',['Makanan','Minuman','Camilan','Paket','Lainnya']); desc=st.text_area('Deskripsi'); price=st.number_input('Harga (rupiah)',min_value=0,step=500); stock=st.number_input('Stok',min_value=0,step=1); photo=st.file_uploader('Foto menu',type=['jpg','jpeg','png','webp'],key='new_photo'); add=st.form_submit_button('Tambah menu')
        if add:
            if not name.strip() or price<=0: st.error('Nama dan harga harus diisi.')
            elif not photo: st.error('📸 Foto produk wajib ditambahkan sebelum produk dapat disimpan dan ditampilkan.')
            else:
                photo_path=save_upload(photo,UPLOAD_DIR,'menu') if photo else ''
                with db() as con: con.execute('INSERT INTO menu(name,category,description,price,stock,image_path,is_available) VALUES(?,?,?,?,?,?,1)',(name.strip(),category,desc,int(price),int(stock),photo_path))
                st.success('Menu berhasil ditambahkan.'); st.rerun()
        st.divider(); st.subheader('Edit atau hapus menu')
        with db() as con: allitems=con.execute('SELECT * FROM menu ORDER BY id DESC').fetchall()
        missing_photos=[x for x in allitems if not image_for(x['image_path'] or x['image'])]
        if missing_photos:
            st.warning(f'⚠️ Ada {len(missing_photos)} produk lama tanpa foto. Produk tersebut disembunyikan dari katalog sampai fotonya ditambahkan melalui Edit menu.')
        if allitems:
            choices={f"{x['name']} (ID {x['id']})":x['id'] for x in allitems}
            chosen=st.selectbox('Pilih menu',list(choices)); item=next(x for x in allitems if x['id']==choices[chosen])
            with st.form('edit_menu'):
                ename=st.text_input('Nama menu',value=item['name']); ecat=st.selectbox('Kategori',['Makanan','Minuman','Camilan','Paket','Lainnya'],index=(['Makanan','Minuman','Camilan','Paket','Lainnya'].index(item['category']) if item['category'] in ['Makanan','Minuman','Camilan','Paket','Lainnya'] else 0)); edesc=st.text_area('Deskripsi',value=item['description'] or ''); eprice=st.number_input('Harga',min_value=0,step=500,value=int(item['price'])); estock=st.number_input('Stok',min_value=0,step=1,value=int(item['stock'])); available=st.checkbox('Menu tersedia',value=bool(item['is_available'])); newphoto=st.file_uploader('Ganti foto (kosongkan jika tidak diganti)',type=['jpg','jpeg','png','webp'],key='edit_photo'); save=st.form_submit_button('Simpan perubahan')
            if save:
                p=item['image_path'] or item['image'] or ''
                if newphoto: p=save_upload(newphoto,UPLOAD_DIR,'menu')
                if not image_for(p):
                    st.error('📸 Produk belum memiliki foto. Unggah foto sebelum menyimpan agar produk dapat ditampilkan.')
                    st.stop()
                with db() as con: con.execute('UPDATE menu SET name=?,category=?,description=?,price=?,stock=?,is_available=?,image_path=? WHERE id=?',(ename.strip(),ecat,edesc,int(eprice),int(estock),int(available),p,item['id']))
                st.success('Perubahan menu disimpan.'); st.rerun()
            if st.button('Hapus menu terpilih',key='delete_menu'):
                with db() as con:
                    used=con.execute('SELECT COUNT(*) FROM order_items WHERE menu_id=?',(item['id'],)).fetchone()[0]
                    if used: con.execute('UPDATE menu SET is_available=0 WHERE id=?',(item['id'],)); st.warning('Menu pernah dipesan, jadi dinonaktifkan agar riwayat tetap aman.')
                    else: con.execute('DELETE FROM menu WHERE id=?',(item['id'],)); st.success('Menu dihapus.')
                st.rerun()
    with t3:
        st.subheader('Ubah identitas dan konten beranda')
        with st.form('site_text'):
            brand=st.text_input('Nama website',setting('brand_name')); hero_title=st.text_input('Judul utama',setting('hero_title')); hero_sub=st.text_area('Deskripsi utama',setting('hero_subtitle')); about_title=st.text_input('Judul tentang kantin',setting('about_title')); about_text=st.text_area('Deskripsi tentang kantin',setting('about_text')); promo_title=st.text_input('Judul promo',setting('promo_title')); promo_text=st.text_area('Deskripsi promo',setting('promo_text')); contact=st.text_input('Informasi kontak/jam kantin',setting('contact_text')); color=st.color_picker('Warna aksen',setting('primary_color','#E87532')); payment_info=st.text_area('Instruksi pembayaran online (QRIS / transfer)',setting('payment_instructions')); save_text=st.form_submit_button('Simpan tulisan')
        if save_text:
            for k,v in [('brand_name',brand),('hero_title',hero_title),('hero_subtitle',hero_sub),('about_title',about_title),('about_text',about_text),('promo_title',promo_title),('promo_text',promo_text),('contact_text',contact),('primary_color',color),('payment_instructions',payment_info)]: save_setting(k,v)
            st.success('Tulisan website diperbarui.'); st.rerun()
        st.divider(); st.subheader('Ganti gambar website')
        st.caption('Pilih gambar, lihat pratinjau, lalu tekan tombol Simpan pada bagian yang ingin diganti. Perubahan langsung tampil di beranda.')
        st.info('Unggah foto milikmu sendiri kapan saja. Foto akan tersimpan di folder assets dan langsung dipakai di beranda.')
        for label,key,prefix in [
            ('Logo KantinKu','logo_path','logo'),
            ('Foto utama besar (Hero)','hero_image','hero'),
            ('Foto kecil di dekat judul','hero_thumb_image','hero_thumb'),
            ('Foto pendamping kiri','hero_left_image','hero_left'),
            ('Foto tentang kantin','about_image','about'),
            ('Foto promo','promo_image','promo')
        ]:
            with st.container(border=True):
                st.markdown(f'**{label}**')
                existing=setting(key)
                if existing and image_for(existing):
                    st.image(image_for(existing),width=220,caption='Gambar saat ini')
                else:
                    st.info('Belum ada gambar. Silakan unggah gambar baru.')
                uploaded=st.file_uploader('Pilih gambar baru (JPG, PNG, WEBP)',type=['jpg','jpeg','png','webp'],key='upload_'+key)
                if uploaded:
                    st.image(uploaded,width=220,caption='Pratinjau gambar baru')
                    if st.button('Simpan '+label,key='save_'+key,use_container_width=True):
                        try:
                            path=save_upload(uploaded,ASSET_DIR,prefix)
                            save_setting(key,path)
                            st.success(label+' berhasil diganti!')
                            st.rerun()
                        except ValueError as e:
                            st.error(str(e))

        st.divider()
        st.subheader('Kelola Banner Hero')
        st.caption('Tambah beberapa banner, aktifkan yang ingin ditampilkan di beranda, atau hapus banner yang tidak dipakai.')
        with st.form('add_hero_banner_form',clear_on_submit=True):
            htitle=st.text_input('Judul hero')
            hsubtitle=st.text_area('Deskripsi hero')
            himage=st.file_uploader('Upload gambar hero (JPG/PNG/WEBP)',type=['jpg','jpeg','png','webp'],key='hero_banner_file')
            hadd=st.form_submit_button('＋ Tambah Hero',use_container_width=True)
        if hadd:
            if not htitle.strip() or not himage: st.error('Judul dan gambar hero wajib diisi.')
            else:
                hp=save_upload(himage,ASSET_DIR,'hero_banner')
                with db() as con: con.execute('INSERT INTO hero_banners(title,subtitle,image_path,is_active) VALUES(?,?,?,1)',(htitle.strip(),hsubtitle.strip(),hp))
                st.success('Banner hero berhasil ditambahkan.'); st.rerun()
        with db() as con: hero_rows=con.execute('SELECT * FROM hero_banners ORDER BY id DESC').fetchall()
        if hero_rows:
            for hb in hero_rows:
                with st.container(border=True):
                    st.markdown(f'**{hb["title"]}** · ' + ('🟢 Aktif' if hb['is_active'] else '⚪ Nonaktif'))
                    hprev=image_for(hb['image_path'])
                    if hprev: st.image(hprev,width=360)
                    hc1,hc2=st.columns(2)
                    if hc1.button('Nonaktifkan' if hb['is_active'] else 'Aktifkan',key=f'toggle_hero_{hb["id"]}',use_container_width=True):
                        with db() as con: con.execute('UPDATE hero_banners SET is_active=? WHERE id=?',(0 if hb['is_active'] else 1,hb['id']))
                        st.rerun()
                    if hc2.button('Hapus Hero',key=f'del_hero_{hb["id"]}',use_container_width=True):
                        with db() as con: con.execute('DELETE FROM hero_banners WHERE id=?',(hb['id'],))
                        st.rerun()
        else: st.info('Belum ada banner hero tambahan. Hero lama tetap tampil sampai kamu menambahkan banner baru.')

        st.divider()
        st.subheader('Kelola Promo')
        st.caption('Upload promo baru, aktif/nonaktifkan, dan hapus promo kapan saja.')
        with st.form('add_promo_banner_form',clear_on_submit=True):
            ptitle=st.text_input('Nama/judul promo')
            pdesc=st.text_area('Deskripsi promo')
            pimage=st.file_uploader('Upload gambar promo (JPG/PNG/WEBP)',type=['jpg','jpeg','png','webp'],key='promo_banner_file')
            padd=st.form_submit_button('＋ Tambah Promo',use_container_width=True)
        if padd:
            if not ptitle.strip() or not pimage: st.error('Judul dan gambar promo wajib diisi.')
            else:
                pp=save_upload(pimage,ASSET_DIR,'promo_banner')
                with db() as con: con.execute('INSERT INTO promo_banners(title,description,image_path,is_active) VALUES(?,?,?,1)',(ptitle.strip(),pdesc.strip(),pp))
                st.success('Promo berhasil ditambahkan.'); st.rerun()
        with db() as con: promo_rows=con.execute('SELECT * FROM promo_banners ORDER BY id DESC').fetchall()
        if promo_rows:
            for pb in promo_rows:
                with st.container(border=True):
                    st.markdown(f'**{pb["title"]}** · ' + ('🟢 Aktif' if pb['is_active'] else '⚪ Nonaktif'))
                    pprev=image_for(pb['image_path'])
                    if pprev: st.image(pprev,width=360)
                    pc1,pc2=st.columns(2)
                    if pc1.button('Nonaktifkan' if pb['is_active'] else 'Aktifkan',key=f'toggle_promo_{pb["id"]}',use_container_width=True):
                        with db() as con: con.execute('UPDATE promo_banners SET is_active=? WHERE id=?',(0 if pb['is_active'] else 1,pb['id']))
                        st.rerun()
                    if pc2.button('Hapus Promo',key=f'del_promo_{pb["id"]}',use_container_width=True):
                        with db() as con: con.execute('DELETE FROM promo_banners WHERE id=?',(pb['id'],))
                        st.rerun()
    with t4:
        st.subheader('Akun pelanggan')
        st.caption('Admin dapat membuat akun pelanggan dan menghapus akun yang belum memiliki riwayat pesanan.')
        with st.expander('＋ Tambah akun pelanggan', expanded=False):
            with st.form('admin_create_customer', clear_on_submit=True):
                new_name=st.text_input('Nama pelanggan',key='admin_new_customer_name')
                new_username=st.text_input('Username pelanggan',key='admin_new_customer_username')
                new_password=st.text_input('Password (minimal 6 karakter)',type='password',key='admin_new_customer_password')
                create_customer=st.form_submit_button('Buat akun pelanggan',use_container_width=True)
            if create_customer:
                if not new_name.strip() or not re.fullmatch(r'[A-Za-z0-9_.-]{3,30}',new_username.strip()) or len(new_password)<6:
                    st.error('Isi nama, username 3–30 karakter (huruf/angka/._-), dan password minimal 6 karakter.')
                else:
                    try:
                        with db() as con:
                            con.execute('INSERT INTO users(name,username,password,role) VALUES(?,?,?,?)', (new_name.strip(),new_username.strip(),hash_password(new_password),'customer'))
                        st.success('Akun pelanggan berhasil dibuat.')
                        st.rerun()
                    except sqlite3.IntegrityError:
                        st.error('Username sudah dipakai. Gunakan username lain.')
        with db() as con:
            users=con.execute("SELECT id,name,username,role FROM users WHERE lower(role) IN ('customer','pelanggan','user','pengguna') ORDER BY id DESC").fetchall()
        if users:
            st.dataframe([dict(x) for x in users],use_container_width=True,hide_index=True)
            account_options={f"{x['name']} — @{x['username']} (ID {x['id']})":x['id'] for x in users}
            selected_label=st.selectbox('Pilih akun pelanggan yang akan dihapus',list(account_options),key='admin_delete_customer_select')
            selected_id=account_options[selected_label]
            with db() as con:
                linked_orders=con.execute('SELECT COUNT(*) FROM orders WHERE user_id=?',(selected_id,)).fetchone()[0]
            if linked_orders:
                st.warning(f'Akun ini memiliki {linked_orders} riwayat pesanan. Akun tidak bisa dihapus agar riwayat pesanan tetap aman.')
            else:
                confirm_delete=st.checkbox('Saya yakin ingin menghapus akun pelanggan ini.',key='confirm_delete_customer')
                if st.button('Hapus akun pelanggan terpilih',key='delete_customer_button',type='secondary',disabled=not confirm_delete):
                    with db() as con:
                        # Bersihkan data pendukung yang tidak menjadi riwayat pesanan.
                        con.execute('DELETE FROM reviews WHERE user_id=?',(selected_id,))
                        con.execute('DELETE FROM recommendations WHERE user_id=?',(selected_id,))
                        con.execute("DELETE FROM users WHERE id=? AND lower(role) IN ('customer','pelanggan','user','pengguna')",(selected_id,))
                    st.success('Akun pelanggan berhasil dihapus.')
                    st.rerun()
        else:
            st.info('Belum ada akun pelanggan.')
        st.subheader('Saran pelanggan')
        with db() as con: recs=con.execute('SELECT * FROM recommendations ORDER BY id DESC').fetchall()
        if recs:
            for r in recs: st.write(f"**{r['suggestion']}** — {r['description']} · {r['status']}")
        else: st.caption('Belum ada saran pelanggan.')

# ===================== APLIKASI UTAMA =====================
user=st.session_state.user
if user and user.get('role')=='admin' and not st.session_state.get('admin_view_storefront', False):
    st.session_state.page='Admin'
    navbar()
    admin_page()
elif user and user.get('role')=='admin' and st.session_state.get('admin_view_storefront', False):
    navbar()
    page=st.session_state.page
    if page=='Menu': page_menu()
    elif page=='Cara Pesan': page_howto()
    elif page=='Pesanan': page_orders()
    elif page=='Tentang': page_about()
    else: page_home()
elif user:
    if st.session_state.page in ('Admin',): st.session_state.page='Beranda'
    navbar()
    page=st.session_state.page
    if page=='Login': page='Beranda'
    if page=='Menu': page_menu()
    elif page=='Cara Pesan': page_howto()
    elif page=='Pesanan': page_orders()
    elif page=='Tentang': page_about()
    else: page_home()
else:
    # Visitors see only the customer storefront and customer login; no admin navigation.
    if st.session_state.page=='Login':
        st.markdown(f'<div class="brand">{setting("brand_name","KantinKu")}<span>.</span></div>',unsafe_allow_html=True)
        login_box()
    else:
        navbar()
        page=st.session_state.page
        if page=='Menu': page_menu()
        elif page=='Cara Pesan': page_howto()
        elif page=='Tentang': page_about()
        elif page=='Pesanan': page_orders()
        else: page_home()

st.markdown('---')
col1,col2=st.columns([3,1])
with col1: st.caption(f"© {datetime.now().year} {setting('brand_name','KantinKu')} • Pesan mudah, antre lebih singkat.")
with col2:
    if st.session_state.user and st.session_state.user.get('role')!='admin':
        if st.button(f"🛒 Keranjang ({sum(st.session_state.cart.values())})",key='open_cart',use_container_width=True): st.session_state.show_cart=not st.session_state.get('show_cart',False)
if st.session_state.get('show_cart',False) and st.session_state.user and st.session_state.user.get('role')!='admin': cart_panel()
if not (st.session_state.user and st.session_state.user.get('role')=='admin'):
    chatbot()
