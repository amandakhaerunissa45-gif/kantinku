from __future__ import annotations
import os, re, json, sqlite3, hashlib, secrets, hmac, shutil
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
.brand{font-family:'Playfair Display',serif;font-size:29px;font-weight:800;color:var(--brown);line-height:1}.brand span{color:var(--caramel)}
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
footer{visibility:hidden}
@media(max-width:800px){
 [data-testid="stMainBlockContainer"],.main .block-container{width:100%!important;max-width:100%!important;padding:1rem .75rem 2.5rem!important}
 [data-testid="stHorizontalBlock"]{flex-wrap:wrap!important;gap:.65rem!important}
 [data-testid="stHorizontalBlock"]>[data-testid="column"]{min-width:100%!important;flex:1 1 100%!important;width:100%!important}
 .hero{padding:22px 20px!important;min-height:unset!important;margin:8px 0 16px!important;border-radius:19px!important}
 .hero h1{font-size:clamp(30px,8vw,38px)!important;line-height:1.12!important}
 .hero p{font-size:14px!important}
 .brand{font-size:23px!important}
 .section-title{font-size:25px!important}
 .promo{padding:20px!important}
 .promo h2{font-size:25px!important}
 [data-testid="stTabs"] [role="tablist"]{gap:4px;overflow-x:auto;flex-wrap:nowrap}
 [data-testid="stTabs"] button{white-space:nowrap;font-size:12px!important;padding:8px 10px!important}
 [data-testid="stImage"] img{max-width:100%!important;height:auto!important}
 div.stButton>button,div[data-testid="stFormSubmitButton"] button{width:100%;min-height:44px}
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
            if logo and image_for(logo): st.image(image_for(logo),width=48)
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
        if logo and image_for(logo): st.image(image_for(logo),width=54)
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
        if available_only: sql+=" WHERE is_available=1 AND stock>0 AND COALESCE(NULLIF(image_path,''),NULLIF(image,''))<>'' "
        sql+=' ORDER BY id DESC'
        rows=con.execute(sql).fetchall()
        return [r for r in rows if image_for(r['image_path'] or r['image'])]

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
                show_menu_image(img)
                st.markdown(f"<h4>{item['name']}</h4><p>{item['description'] or 'Menu favorit kantin sekolah.'}</p><span class='pill'>{item['category']}</span><br><br><span class='price'>{rupiah(item['price'])}</span> <span class='small-muted'>• Stok {item['stock']}</span>",unsafe_allow_html=True)
                if st.button('＋ Tambah ke keranjang',key=f'add_{item["id"]}',use_container_width=True):
                    add_cart(item['id']); st.toast(f"{item['name']} ditambahkan!")

def cart_panel():
    st.subheader('🛒 Keranjang Pesanan')
    cart=st.session_state.cart
    if not cart:
        st.info('Keranjangmu masih kosong. Pilih menu untuk mulai memesan.')
        return
    total=0
    rows=[]
    with db() as con:
        for mid,qty in list(cart.items()):
            item=con.execute('SELECT * FROM menu WHERE id=?',(mid,)).fetchone()
            if not item or not item['is_available']:
                continue
            subtotal=item['price']*qty
            total+=subtotal
            rows.append((item,qty,subtotal))
    for item,qty,subtotal in rows:
        a,b,c=st.columns([4,1,2])
        a.write(f"**{item['name']}**  \\n{rupiah(item['price'])}")
        b.write(f'× {qty}')
        c.write(rupiah(subtotal))
    st.markdown('---')
    st.markdown(f'### Total: {rupiah(total)}')
    if st.button('Kosongkan keranjang',key='clear_cart'):
        st.session_state.cart={}
        st.rerun()
    user=st.session_state.user
    if not user:
        st.warning('Masuk atau daftar akun sebelum checkout.')
        if st.button('Masuk sekarang'):
            st.session_state.page='Login'
            st.rerun()
        return

    st.markdown('#### Metode pembayaran')
    pay=st.radio('Pilih cara pembayaran',
        ['Cash — bayar saat mengambil pesanan','Online — QRIS / transfer'],
        key='checkout_payment')
    proof=None
    if pay.startswith('Online'):
        st.info(setting('payment_instructions',
            'Transfer ke rekening/QRIS kantin. Unggah bukti pembayaran.'))
        proof=st.file_uploader('Unggah bukti pembayaran',type=['jpg','jpeg','png','webp','pdf'],key='payment_proof_upload')
    with st.form('checkout_form'):
        note=st.text_input('Catatan pesanan (opsional)')
        submit=st.form_submit_button('Konfirmasi Pesanan',use_container_width=True)
    if submit:
        if not rows:
            st.error('Keranjang kosong atau menu tidak tersedia.')
        elif pay.startswith('Online') and proof is None:
            st.error('Untuk pembayaran online, unggah bukti pembayaran terlebih dahulu.')
        else:
            proof_path=''
            if proof is not None:
                if proof.name.lower().endswith('.pdf'):
                    proof_dir=APP_DIR/'uploads'/'payments'
                    proof_dir.mkdir(parents=True,exist_ok=True)
                    fname='payment_'+secrets.token_hex(5)+'.pdf'
                    (proof_dir/fname).write_bytes(proof.getbuffer())
                    proof_path=str((proof_dir/fname).relative_to(APP_DIR))
                else:
                    proof_path=save_upload(proof,APP_DIR/'uploads'/'payments','payment')
            with db() as con:
                for item,qty,_ in rows:
                    fresh=con.execute('SELECT stock,is_available FROM menu WHERE id=?',(item['id'],)).fetchone()
                    if not fresh or not fresh['is_available'] or fresh['stock']<qty:
                        st.error(f"Stok {item['name']} tidak cukup. Silakan ubah keranjang.")
                        st.stop()
                code='KK'+datetime.now().strftime('%y%m%d')+secrets.token_hex(2).upper()
                method='Cash saat pengambilan' if pay.startswith('Cash') else 'Online - QRIS/Transfer'
                pay_status='Belum dibayar' if pay.startswith('Cash') else 'Menunggu verifikasi'
                cur=con.execute(
                    'INSERT INTO orders(user_id,total,payment_method,payment_status,order_status,created_at,customer_name,order_code,payment_proof,payment_note) VALUES(?,?,?,?,?,?,?,?,?,?)',
                    (user['id'],total,method,pay_status,'Menunggu konfirmasi',
                     datetime.now().strftime('%Y-%m-%d %H:%M:%S'),user['name'],code,proof_path,note)
                )
                oid=cur.lastrowid
                for item,qty,subtotal in rows:
                    con.execute('INSERT INTO order_items(order_id,menu_id,menu_name,price,quantity,subtotal) VALUES(?,?,?,?,?,?)',
                        (oid,item['id'],item['name'],item['price'],qty,subtotal))
                    con.execute('UPDATE menu SET stock=stock-? WHERE id=?',(qty,item['id']))
            st.session_state.cart={}
            st.session_state.last_order=code
            st.success(f'Pesanan berhasil dibuat! Nomor pesananmu: {code}')
            st.session_state.page='Pesanan'
            st.rerun()


def page_home():
    # Banner Hero dan Promo dikelola langsung dari Admin > Tampilan Website.
    with db() as con:
        heroes = con.execute("SELECT * FROM hero_banners WHERE is_active=1 ORDER BY id DESC").fetchall()
        promos = con.execute("SELECT * FROM promo_banners WHERE is_active=1 ORDER BY id DESC").fetchall()

    st.markdown("""
    <style>
    .kk-hero{position:relative;overflow:hidden;border-radius:25px;margin:12px 0 28px;background:linear-gradient(100deg,#382318 0%,#68442e 55%,#b87542 100%);min-height:310px;display:flex;align-items:center;box-shadow:0 14px 36px rgba(67,43,27,.13)}
    .kk-hero img{width:100%;height:340px;object-fit:cover;display:block}
    .kk-hero-copy{padding:38px;color:#fffaf3;max-width:720px}
    .kk-hero-copy h1{font-family:'Playfair Display',serif;font-size:clamp(32px,5vw,58px);line-height:1.08;color:#fffaf3;margin:8px 0 14px}
    .kk-hero-copy p{font-size:15px;line-height:1.8;color:#fff0df}
    .kk-hero-tag{font-size:11px;letter-spacing:3px;font-weight:800;color:#ffd09c}
    .kk-promo-card{overflow:hidden;border-radius:20px;background:#5a3929;color:#fffaf3;border:1px solid #684631;margin-bottom:16px}
    .kk-promo-card img{width:100%;height:210px;object-fit:cover;display:block}
    .kk-promo-copy{padding:22px 25px}.kk-promo-copy h3{color:#fffaf3;font-family:'Playfair Display',serif;margin:5px 0 8px}.kk-promo-copy p{color:#f1dfcf;line-height:1.7}
    @media(max-width:700px){.kk-hero{min-height:unset}.kk-hero img{height:230px}.kk-hero-copy{padding:23px}.kk-promo-card img{height:175px}}
    </style>
    """, unsafe_allow_html=True)

    if heroes:
        for hero in heroes:
            img=image_for(hero['image_path'])
            if img:
                st.markdown('<div class="kk-hero">',unsafe_allow_html=True)
                st.image(img,use_container_width=True)
                st.markdown('</div>',unsafe_allow_html=True)
                st.markdown(
                    f'<div class="kk-hero-copy"><div class="kk-hero-tag">KANTIN SEKOLAH • FRESH & DELICIOUS</div>'
                    f'<h1>{hero["title"]}</h1><p>{hero["subtitle"] or "Pesan makanan favoritmu dengan mudah."}</p></div>',
                    unsafe_allow_html=True)
    else:
        hero=image_for(setting('hero_image'))
        thumb=image_for(setting('hero_thumb_image'))
        left,right=st.columns([1.15,0.85],gap='large')
        with left:
            if thumb: st.image(thumb,width=145)
            st.markdown(
                f'<div class="foodnet-wrap"><div class="foodnet-kicker">KANTIN SEKOLAH • FRESH & DELICIOUS</div>'
                f'<div class="foodnet-title">{setting("hero_title")}</div>'
                f'<div class="foodnet-copy">{setting("hero_subtitle")}</div>'
                f'<div class="foodnet-stats"><div><b>5k+</b>Menu lezat</div><div><b>200+</b>Pesanan mudah</div><div><b>3k+</b>Pelanggan senang</div></div></div>',unsafe_allow_html=True)
        with right:
            if hero: st.image(hero,use_container_width=True)
            else: st.markdown('<div style="height:300px;border-radius:24px;background:#f4e5d2;display:flex;align-items:center;justify-content:center;font-size:76px">🍜 🍱</div>',unsafe_allow_html=True)

    st.markdown('<div class="section-title">Pilihan Favorit KantinKu</div><div class="section-sub">Makanan enak, tinggal pesan tanpa antre.</div>',unsafe_allow_html=True)
    menu_grid(6)

    if promos:
        st.markdown('<div class="section-title">Promo KantinKu</div><div class="section-sub">Penawaran spesial yang sedang tersedia.</div>',unsafe_allow_html=True)
        promo_cols=st.columns(min(2,len(promos)),gap='large')
        for i,promo in enumerate(promos):
            with promo_cols[i % len(promo_cols)]:
                pimg=image_for(promo['image_path'])
                st.markdown('<div class="kk-promo-card">',unsafe_allow_html=True)
                if pimg: st.image(pimg,use_container_width=True)
                st.markdown(f'<div class="kk-promo-copy"><div class="kk-hero-tag">PROMO KANTINKU</div><h3>{promo["title"]}</h3><p>{promo["description"] or "Nikmati promo spesial dari KantinKu."}</p></div></div>',unsafe_allow_html=True)
    else:
        a,b=st.columns([1,1],gap='large')
        with a:
            promo_img=image_for(setting('promo_image'))
            if promo_img: st.image(promo_img,use_container_width=True)
            st.markdown(f'<div class="promo"><div class="eyebrow" style="color:#ffd1a9">PROMO KANTINKU</div><h2>{setting("promo_title")}</h2><p>{setting("promo_text")}</p></div>',unsafe_allow_html=True)
        with b:
            about_img=image_for(setting('about_image'))
            if about_img: st.image(about_img,use_container_width=True)
            st.markdown(f'<div class="info-card"><h3>{setting("about_title")}</h3><p>{setting("about_text")}</p></div>',unsafe_allow_html=True)

    if promos:
        about_img=image_for(setting('about_image'))
        st.markdown(f'<div class="info-card"><h3>{setting("about_title")}</h3><p>{setting("about_text")}</p></div>',unsafe_allow_html=True)
        if about_img: st.image(about_img,width=500)


def page_menu():
    st.markdown('<div class="section-title">Jelajahi Menu</div><div class="section-sub">Pilih menu, cek harga dan stok, lalu tambahkan ke keranjang.</div>',unsafe_allow_html=True)
    items=get_menu()
    if not items:
        st.info('Belum ada produk yang ditampilkan. Admin harus mengunggah foto produk terlebih dahulu.')
        return
    cats=['Semua']+sorted(set(i['category'] for i in items))
    category=st.selectbox('Kategori menu',cats)
    if category!='Semua': items=[i for i in items if i['category']==category]
    if not items: st.info('Belum ada menu di kategori ini.'); return
    cols=st.columns(3, gap='large')
    for i,item in enumerate(items):
        with cols[i%3]:
            with st.container(border=True):
                show_menu_image(item['image_path'] or item['image'])
                st.subheader(item['name']); st.caption(item['description']); st.markdown(f"**{rupiah(item['price'])}** · Stok {item['stock']}")
                if st.button('＋ Tambah',key=f'menuadd_{item["id"]}',use_container_width=True): add_cart(item['id']); st.toast('Ditambahkan ke keranjang')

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



def chatbot():
    with st.expander('🤖 Chatbot AI KantinKu', expanded=False):
        st.caption('Asisten virtual KantinKu — tanyakan menu, harga, stok, promo, atau cara pesan.')

        q = st.text_input(
            'Tulis pertanyaanmu',
            key='bot_question',
            placeholder='Contoh: berapa harga nasi goreng?'
        )

        if st.button('Kirim pertanyaan', key='bot_send'):
            text = q.lower().strip()

            if not text:
                st.warning('Tulis pertanyaan terlebih dahulu.')
                return

            tokens = set(re.findall(r'[a-z0-9]+', text))

            with db() as con:
                menus = con.execute(
                    "SELECT name,category,description,price,stock,is_available FROM menu"
                ).fetchall()

            matched = [
                m for m in menus
                if any(word in text for word in m['name'].lower().split())
            ]

            if matched:
                m = max(
                    matched,
                    key=lambda x: len(
                        tokens & set(re.findall(r'[a-z0-9]+', x['name'].lower()))
                    )
                )

                if any(x in text for x in ['harga', 'berapa', 'price']):
                    st.success(f"Harga {m['name']} adalah {rupiah(m['price'])}.")
                elif any(x in text for x in ['stok', 'tersedia', 'ada', 'habis']):
                    st.info(
                        f"{m['name']}: " +
                        (f"tersedia {m['stock']} porsi."
                         if m['is_available'] and m['stock'] > 0
                         else "sedang tidak tersedia.")
                    )
                else:
                    st.info(
                        f"{m['name']} — {rupiah(m['price'])}. "
                        f"Kategori: {m['category']}. "
                        f"{m['description']} "
                        + (f"Stok: {m['stock']}."
                           if m['is_available'] and m['stock'] > 0
                           else "Menu sedang tidak tersedia.")
                    )
                return

            dataset_path = APP_DIR / 'chatbot_dataset.json'
            faq = (
                json.loads(dataset_path.read_text(encoding='utf-8'))
                if dataset_path.exists() else []
            )

            best = None
            best_score = 0

            for item in faq:
                variants = [item.get('question', '')] + item.get('variants', [])
                for variant in variants:
                    words = set(re.findall(r'[a-z0-9]+', variant.lower()))
                    if not words:
                        continue
                    score = len(tokens & words) / len(tokens | words)
                    if score > best_score:
                        best_score = score
                        best = item

            if best and best_score >= 0.18:
                st.success(best.get('answer', 'Silakan hubungi admin kantin.'))
            elif any(x in text for x in ['halo', 'hai', 'hello', 'assalamualaikum']):
                st.info('Halo! 👋 Aku asisten KantinKu. Ada yang ingin kamu tanyakan?')
            elif any(x in text for x in ['menu', 'makanan', 'minuman', 'harga']):
                tersedia = [
                    m for m in menus
                    if m['is_available'] and m['stock'] > 0
                ]
                if tersedia:
                    st.info('Menu tersedia: ' + ', '.join(
                        f"{m['name']} ({rupiah(m['price'])})" for m in tersedia
                    ))
                else:
                    st.info('Saat ini belum ada menu yang tersedia.')
            else:
                st.info(
                    'Maaf, aku belum memahami pertanyaan itu. '
                    'Coba tanyakan menu, harga, stok, promo, pembayaran, atau cara pesan.'
                )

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
