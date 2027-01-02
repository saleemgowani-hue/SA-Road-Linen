"""S.A Road Linen Logistic and Transport - bolkar LR (Goods Consignment Note) bharein.
SSG Softech Solution"""
import io, json, re, sqlite3, difflib, datetime as dt
import pandas as pd
import re
import streamlit as st
from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfgen import canvas

st.set_page_config(page_title="S.A Road Linen LR", page_icon="🚚", layout="centered")
try:
    S = dict(st.secrets)
except Exception:
    S = {}
import os
# LR par chhapne wali details (Company Details page ya secrets.toml se badal sakte hain)
DEFAULTS = {
    "COMPANY_NAME": "S.A ROAD LINEN", "TAGLINE": "LOGISTIC AND TRANSPORT",
    "COMPANY_ADDRESS": "S H ROAD GOVERNMENT HOSPITAL OPPOSITE MALEBENNURU -577530",
    "MOBILES": "9844534164, 9964534164, 9483924164, 9480814164", "EMAIL": "dvgImran702@gmail.com",
    "LR_START": "45013", "BILL_PREFIX": "SA/", "BILL_START": "1",
}
TABLE = str(S.get("LR_TABLE") or "lr_saroadlinen")   # Supabase table: har company ki alag
FTYPES = ["To Pay", "Prepaid", "TBB"]
HOME_STATE = "29"   # Karnataka
PW_ROW = "__APP_PASSWORD__"   # Supabase mein password ka hash isi naam ki row mein (LR list mein nahi dikhti)
DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lr.db")

# ---------- database ----------
def db():
    c = sqlite3.connect(DB)
    c.execute("create table if not exists parties(name text primary key)")
    c.execute("create table if not exists settings(k text primary key, v text)")
    c.execute("""create table if not exists lr(id integer primary key autoincrement,
        lr_no text, date text, consignor text, consignee text, frm text, to_ text,
        truck text, packages text, packing text, descr text, weight text, cweight text,
        ftype text, freight text, advance text, created text)""")
    have = [r[1] for r in c.execute("pragma table_info(lr)")]
    for col in ("rate", "stch", "gench", "value", "invoice", "items", "data", "updated"):
        if col not in have:
            c.execute(f"alter table lr add column {col} text")
    return c

def parties():
    with db() as c:
        return [r[0] for r in c.execute("select name from parties order by name")]

def cfg(key, default=""):
    """Pehle app ki Company Details (database), phir secrets.toml, phir default."""
    if _sb():
        v = company_kv().get(key)
    else:
        with db() as c:
            r = c.execute("select v from settings where k=?", (key,)).fetchone()
        v = r[0] if r else ""
    return str(v or S.get(key) or DEFAULTS.get(key) or default)

@st.cache_data(ttl=300, show_spinner=False)
def company_kv():
    """Online: Company Details Supabase mein rehti hain, taaki app restart hone par na mitein."""
    try:
        return json.loads(kv_get("__COMPANY__") or "{}")
    except Exception:
        return {}

def comp_full():
    return (cfg("COMPANY_NAME") + " " + cfg("TAGLINE")).strip()

def truck_key(t):
    """KA-17 A 1234 = ka17a1234 (space, dash, chhote-bade akshar ka farak nahi)."""
    return re.sub(r"[^A-Z0-9]", "", str(t or "").upper())

def lr_money(d):
    """(freight, hamali, total, advance, to pay). Prepaid mein baaki kuch nahi."""
    fr, ham, adv = num(d.get("freight")), num(d.get("hamali")), num(d.get("advance"))
    tot = round(fr + ham, 2)
    return fr, ham, tot, adv, (0.0 if d.get("ftype") == "Prepaid" else round(tot - adv, 2))

def lr_kg(d):
    """Weight kilo mein (MT ho to x1000). Number na ho to 0."""
    t = wtxt(d, "weight")
    m = re.search(r"\d[\d,]*(?:\.\d+)?", t)
    if not m:
        return 0.0
    v = float(m.group(0).replace(",", ""))
    return round(v * 1000, 3) if re.search(r"\bMT\b", t.upper()) else v

# ---------- LR storage (laptop: SQLite file | online: Supabase, taaki restart par LR na mitein) ----------
def _sb():
    u, k = str(S.get("SUPABASE_URL", "")).strip().rstrip("/"), str(S.get("SUPABASE_KEY", "")).strip()
    if not (u and k):
        return None
    h = {"apikey": k, "Content-Type": "application/json"}
    if not k.startswith("sb_"):   # purani (JWT) keys ko Authorization bhi chahiye; naye sb_secret_/sb_publishable_ keys ko nahi
        h["Authorization"] = "Bearer " + k
    return u, h

def storage_mode():
    return "Supabase (online, surakshit)" if _sb() else "Is computer ki file (lr.db)"

def _chk(r):
    if r.status_code >= 400:
        raise RuntimeError(f"Supabase {r.status_code}: {r.text[:300]}")

def lr_pack(d):
    o = {k: d.get(k, "") for k in KEYS + ["cweight", "date", "ftype", "wunit", "cunit", "consignor_gst", "consignee_gst", "consignor_addr", "consignee_addr", "po_no", "rate", "runit", "art"]}
    o["sign"] = bool(d.get("sign", True)); o["items"] = d.get("items") or []
    if d.get("bill"):
        o["bill"] = d["bill"]
    if d.get("billed_in"):   # ye LR kisi doosri LR ke bill mein juda hai
        o["billed_in"] = d["billed_in"]
    if d.get("no_lr"):       # bina LR ka bill (sirf invoice)
        o["no_lr"] = True
    return o

def _from_row(r):
    if r.get("data"):
        d = json.loads(r["data"])
    else:   # purane LR (jo naye format se pehle save hue)
        d = {k: r.get(k) or "" for k in KEYS + ["date", "ftype"]}
        d["frm"], d["to"] = r.get("frm") or "", r.get("to_") or ""
        d["items"] = json.loads(r["items"]) if r.get("items") else [{"packages": r.get("packages") or "", "packing": r.get("packing") or "", "descr": r.get("descr") or ""}]
        d["sign"] = True
    d.setdefault("wunit", "KG"); d.setdefault("cunit", "KG")
    for k in KEYS + ["date", "ftype"]:
        d.setdefault(k, "")
    d["packages"], d["packing"], d["descr"] = items_summary(d["items"])
    d["_updated"] = r.get("updated") or r.get("created") or ""
    return d

@st.cache_resource(show_spinner=False)
def _lr_cache():
    return {}

def _sb_rows(sb):
    """Supabase se SAARI rows. Supabase ek baar mein max 1000 row deta hai, isliye tukdon mein laate hain.
    Pehle chhota sa check (kitni row + aakhri save); kuch badla na ho to pichhli list hi use hoti hai."""
    import requests
    url = sb[0] + "/rest/v1/" + TABLE
    h = dict(sb[1]); h["Prefer"] = "count=exact"
    r = requests.get(url + "?select=updated&order=updated.desc&limit=1", headers=h, timeout=20)
    _chk(r)
    total = int(r.headers["Content-Range"].split("/")[-1])
    top = r.json()
    last = str(top[0].get("updated") or "") if top else ""
    cache, key = _lr_cache(), (url, total, last)
    if cache.get("key") == key:
        return cache["rows"]
    rows, seen, off = [], set(), 0
    while True:
        r = requests.get(url + f"?select=lr_no,data,updated&order=updated.desc,lr_no.asc&limit=1000&offset={off}", headers=sb[1], timeout=30)
        _chk(r)
        part = r.json()
        for x in part:
            if x["lr_no"] not in seen:
                seen.add(x["lr_no"]); rows.append(x)
        off += len(part)
        if not part or off >= total:
            break
    try:   # abhi-abhi save hua ho to yaad mat rakho (usi second mein doosra save chhoot sakta hai)
        old = (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(last.replace("Z", "+00:00"))).total_seconds() > 5
    except (ValueError, TypeError):
        old = False
    if old:
        cache.update(key=key, rows=rows)
    return rows

def _lr_all_raw():
    """Saare saved LR, sabse naya pehle."""
    sb = _sb()
    if sb:
        return [_from_row({"data": x["data"], "updated": x.get("updated")}) for x in _sb_rows(sb) if not str(x.get("lr_no", "")).startswith("__")]
    with db() as c:
        c.row_factory = sqlite3.Row
        rows = [dict(x) for x in c.execute("select * from lr order by coalesce(updated, created) desc, id desc")]
    return [_from_row(x) for x in rows]

NOLR_PRE = "BINA-LR-"   # bina LR wale bill ki andar ki entry (LR list / register mein nahi dikhti)

def is_nolr(x):
    return bool((x or {}).get("no_lr")) or str((x or {}).get("lr_no", "")).startswith(NOLR_PRE)

def lr_show(no):
    """Bill / PDF par LR number; bina LR wale bill mein khaali."""
    return "" if str(no or "").startswith(NOLR_PRE) else str(no or "")

def lr_all(with_nolr=False):
    """Saare saved LR, sabse naya pehle. with_nolr=True: bina LR wale bill bhi."""
    out = _lr_all_raw()
    return out if with_nolr else [x for x in out if not is_nolr(x)]

def _norm_no(no):
    return str(no or "").strip().upper()

def lr_exists(no):
    n = _norm_no(no)
    return bool(n) and any(_norm_no(x["lr_no"]) == n for x in lr_all(True))

@st.cache_data(ttl=60, show_spinner=False)
def lr_numbers():
    """Live duplicate warning ke liye saved LR numbers (1 min cache, save par turant refresh)."""
    try:
        return {_norm_no(x["lr_no"]) for x in lr_all()}
    except Exception:
        return set()

def lr_get(no):
    """Ek saved LR (ya None)."""
    n = _norm_no(no)
    try:
        return next((x for x in lr_all(True) if _norm_no(x["lr_no"]) == n), None)
    except Exception:
        return None

def lr_save(d):
    """Naya LR jodta hai ya wahi LR number ho to usi ko update karta hai."""
    if "bill" not in d or "billed_in" not in d:   # LR edit karne par uska bill / bill ka link na mite
        old = lr_get(d.get("lr_no")) or {}
        d = dict(d)
        if "bill" not in d and old.get("bill"):
            d["bill"] = old["bill"]
        if "billed_in" not in d and old.get("billed_in"):
            d["billed_in"] = old["billed_in"]
    data = json.dumps(lr_pack(d), ensure_ascii=False)
    now = dt.datetime.now().isoformat(timespec="seconds")
    with db() as c:
        for p in (d["consignor"], d["consignee"]):
            c.execute("insert or ignore into parties values(?)", (p,))
    sb = _sb()
    if sb:
        import requests
        h = dict(sb[1]); h["Prefer"] = "resolution=merge-duplicates"
        r = requests.post(sb[0] + "/rest/v1/" + TABLE + "?on_conflict=lr_no", headers=h, timeout=20,
                          json={"lr_no": d["lr_no"], "data": data, "updated": dt.datetime.utcnow().isoformat(timespec="seconds") + "Z"})
        _chk(r)
        lr_numbers.clear()
        party_names.clear(); place_names.clear(); truck_names.clear()
        remember_gst(d)
        return
    cols = ["lr_no", "date", "consignor", "consignee", "frm", "to_", "truck", "packages", "packing", "descr",
            "weight", "cweight", "ftype", "freight", "advance", "value", "invoice"]
    vals = [wtxt(d, "weight") if c_ == "weight" else wtxt(d, "cweight") if c_ == "cweight" else d.get("to" if c_ == "to_" else c_, "") for c_ in cols]
    vals += [json.dumps(d.get("items") or [], ensure_ascii=False), data, now]
    with db() as c:
        row = c.execute("select id from lr where lr_no=?", (d["lr_no"],)).fetchone()
        if row:
            c.execute("update lr set " + ",".join(f"{x}=?" for x in cols + ["items", "data", "updated"]) + " where id=?", vals + [row[0]])
        else:
            c.execute(f"insert into lr({','.join(cols)},items,data,updated,created) values({','.join('?' * (len(cols) + 4))})", vals + [now])
    lr_numbers.clear()
    party_names.clear(); place_names.clear(); truck_names.clear()
    remember_gst(d)

def next_lr_no():
    """Agla G.C. No.: sabse bade number ke baad. Pehla number Company Details > LR_START (45013)."""
    pre = cfg("LR_PREFIX", "")
    try:
        start = int(cfg("LR_START", "1"))
    except ValueError:
        start = 1
    try:
        nums = [int(m.group(1)) for x in lr_all() if (m := re.fullmatch(re.escape(pre) + r"(\d+)", str(x["lr_no"]).strip()))]
    except Exception:
        nums = []
    return f"{pre}{max(nums + [start - 1]) + 1}"

def match_party(name):
    if not name:
        return name
    p = parties()
    low = {x.lower(): x for x in p}
    m = difflib.get_close_matches(name.lower(), list(low), n=1, cutoff=0.75)
    return low[m[0]] if m else name

# ---------- voice + AI ----------
# Model band ho jaaye (404) to agle model par apne aap chala jaata hai
GEM_MODELS = [m for m in [S.get("GEMINI_MODEL"), "gemini-3.5-flash-lite", "gemini-flash-latest"] if m]

@st.cache_resource
def _gem():
    # client ko cache mein sambhal ke rakhte hain, warna request ke beech band ho jaata hai
    from google import genai
    return genai.Client(api_key=S["GEMINI_API_KEY"])

def _gen(**kw):
    last = None
    for m in GEM_MODELS:
        try:
            return _gem().models.generate_content(model=m, **kw)
        except Exception as e:
            last = e
            if "404" in str(e) or "NOT_FOUND" in str(e):
                continue
            raise
    raise last

def transcribe(audio_bytes, mime="audio/wav", name="voice.wav"):
    if S.get("GEMINI_API_KEY"):
        from google.genai import types
        r = _gen(contents=[
            "Transcribe this Hindi/Hinglish/Kannada/English transport LR dictation exactly. "
            "Write names in English letters, numbers as digits. Return only the text.",
            types.Part.from_bytes(data=audio_bytes, mime_type=mime)])
        return r.text.strip()
    from openai import OpenAI
    cl = OpenAI(api_key=S["OPENAI_API_KEY"])
    r = cl.audio.transcriptions.create(
        model="whisper-1", file=(name, audio_bytes), language="hi",
        prompt="Transport LR bilty: from, to, consignor, consignee, packages, wooden box, "
               "weight kg, freight, hamali, rate per ton, E-Sugam, TBB, To Pay, Prepaid, truck number, advance")
    return r.text

PROMPT = """Extract transport LR (consignment note) fields from the spoken text (Hindi/Hinglish/Kannada/English).
Return ONLY a JSON object with these keys; use "" if not said, never guess:
lr_no, date (YYYY-MM-DD or ""), consignor, consignee, frm, to, truck (uppercase, no spaces, e.g. KA17A1234),
items (LIST, one entry per different goods/item mentioned; each entry is an object with: packages (number), packing (e.g. wooden box, bori, drum), descr (goods name); example: "2 wooden box copper rod aur 5 bori chawal" gives two entries), weight (actual weight, number exactly as said, do NOT convert), wunit (unit of actual weight: "KG", "QTL" (quintal), "MT" (ton/tonne/metric ton) or "Fixed" if the weight is said to be fixed; "" if not said), cweight (charged weight, number exactly as said), cunit (unit of charged weight: "KG", "MT" or "Fixed"; "" if not said),
consignor_addr, consignee_addr (address of each party if said), ftype (one of "To Pay", "Prepaid", "TBB", or ""; paid means Prepaid), rate (rupees number, rate per ton/kg if said), runit ("MT" if rate is per ton, "KG" if per kg, "" if not said), freight (total freight in rupees, number, only if said), hamali (hamali / loading labour charge, rupees number), esugam (E-Sugam number or e-way bill number, as said), advance (rupees number), value (declared value of goods as said, text, e.g. "As per challan" or an amount), invoice (INVOICE NUMBER(S) / bill number as text, exactly as said, e.g. INV-2456; several invoices separated by comma).
Charged weight is not needed: put the weight in weight and leave cweight empty. If a weight has no unit said, leave its unit "". Write names in English letters. Text: """

def extract(text):
    if S.get("GEMINI_API_KEY"):
        from google.genai import types
        r = _gen(contents=PROMPT + text,
            config=types.GenerateContentConfig(response_mime_type="application/json"))
        raw = r.text
    else:
        import anthropic
        cl = anthropic.Anthropic(api_key=S["ANTHROPIC_API_KEY"])
        m = cl.messages.create(model=S.get("CLAUDE_MODEL", "claude-haiku-5-5"), max_tokens=500,
                               messages=[{"role": "user", "content": PROMPT + text}])
        raw = m.content[0].text
    raw = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.M).strip()
    return json.loads(raw)

# ---------- Party GST (ek baar daala to yaad rehta hai) ----------
GSTIN_RE = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")

def _pkey(name):
    return re.sub(r"\s+", " ", str(name or "")).strip().upper()

def gst_master():
    """{PARTY NAAM: GSTIN} - bill wali party list se."""
    try:
        return {k: v.get("gstin", "") for k, v in bill_parties().items() if v.get("gstin")}
    except Exception:
        return {}

def remember_gst(d):
    """LR save hone par Consignor/Consignee ka GSTIN party list mein yaad rakho (address/GST type wahi rehte hain)."""
    try:
        p = bill_parties(); changed = False
        for who in ("consignor", "consignee"):
            nm, g = str(d.get(who, "") or "").strip(), str(d.get(who + "_gst", "") or "").strip().upper()
            a = str(d.get(who + "_addr", "") or "").strip()
            if not nm or not (g or a):
                continue
            rec = p.get(_pkey(nm), {"name": nm, "addr": "", "tax": "NONE"})
            if a and rec.get("addr") != a:
                rec["addr"] = a; p[_pkey(nm)] = rec; changed = True
            if g and rec.get("gstin") != g:
                rec["gstin"] = g
                code = state_of(g)[0]
                if code in GST_STATES:
                    rec["state"] = code
                p[_pkey(nm)] = rec; changed = True
        if changed:
            kv_set(PARTY_KEY, json.dumps(p, ensure_ascii=False)); party_names.clear(); place_names.clear(); truck_names.clear()
    except Exception:
        pass   # GST yaad na rahe to bhi LR save ho jaana chahiye

ADDR_K = {"consignor": "f_cnor_addr", "consignee": "f_cnee_addr"}

def _party_gst_cb(who):
    """Consignor/Consignee ka naam badla to uska saved GSTIN bhar do (na mile to khaali)."""
    ss = st.session_state
    k = "f_cnor_gst" if who == "consignor" else "f_cnee_gst"
    gm = gst_master()
    g = gm.get(_pkey(ss.get("f_" + who)), "")
    cur = str(ss.get(k, "")).strip().upper()
    if g:
        ss[k] = g
    elif cur and cur in set(gm.values()):   # pichhli (doosri) party ka GSTIN tha - hatao; haath se daala naya GSTIN rehne do
        ss[k] = ""
    ak = ADDR_K[who]; bp = bill_parties()          # address bhi party ke saath yaad rehta hai
    a = str((bp.get(_pkey(ss.get("f_" + who))) or {}).get("addr", "") or "")
    if a:
        ss[ak] = a
    elif str(ss.get(ak, "")).strip() in {str(v.get("addr", "")).strip() for v in bp.values()}:
        ss[ak] = ""

@st.cache_data(ttl=60, show_spinner=False)
def party_names():
    """Dropdown ke liye saved Consignor/Consignee naam: Parties list + purane LR + laptop ki list."""
    seen = {}
    def add(n):
        n = re.sub(r"\s+", " ", str(n or "")).strip()
        if n and _pkey(n) not in seen:
            seen[_pkey(n)] = n
    try:
        for v in bill_parties().values():
            add(v.get("name"))
    except Exception:
        pass
    try:
        for x in lr_all():
            add(x.get("consignor")); add(x.get("consignee"))
    except Exception:
        pass
    try:
        for n in parties():
            add(n)
    except Exception:
        pass
    return sorted(seen.values(), key=str.upper)

@st.cache_data(ttl=60, show_spinner=False)
def place_names():
    """From / To dropdown ke liye purane LR ki jagah ke naam."""
    seen = {}
    try:
        for x in lr_all():
            for n in (x.get("frm"), x.get("to")):
                n = re.sub(r"\s+", " ", str(n or "")).strip()
                if n and _pkey(n) not in seen:
                    seen[_pkey(n)] = n
    except Exception:
        pass
    return sorted(seen.values(), key=str.upper)

@st.cache_data(ttl=60, show_spinner=False)
def truck_names():
    """Saari gaadiyan (ek gaadi ek hi baar, sabse naye LR wali likhawat)."""
    seen = {}
    try:
        for x in lr_all():
            t = re.sub(r"\s+", " ", str(x.get("truck") or "")).strip().upper()
            if truck_key(t):
                seen.setdefault(truck_key(t), t)
    except Exception:
        pass
    return sorted(seen.values())

def _place_pick_cb(k):
    ss = st.session_state
    if ss.get("pick_" + k):
        ss["f_" + k] = ss["pick_" + k]

def _party_pick_cb(who):
    """Dropdown se party chuni to naam aur saved GSTIN form mein bhar do."""
    ss = st.session_state
    v = ss.get("pick_" + who)
    if v:
        ss["f_" + who] = v
        _party_gst_cb(who)

def _gst_upper_cb(k):
    st.session_state[k] = re.sub(r"\s+", "", str(st.session_state.get(k, ""))).upper()

# ---------- LR copies: 1 ya 4 (user ki choice, yaad rehti hai) ----------
def lr_all_copies():
    return [x.strip().upper() for x in str(cfg("LR_COPIES", "CONSIGNEE COPY,CONSIGNOR COPY,DRIVER COPY,TRANSPORTER COPY")).split(",") if x.strip()]

def lr_copy_mode():
    m = st.session_state.get("lr_ncopy") or cfg("LR_COPY_MODE", "all")
    return "1" if str(m) == "1" else "all"

def lr_copy_list():
    allc = lr_all_copies()
    return [""] if lr_copy_mode() == "1" or not allc else allc

def _ncopy_cb(wkey):
    v = st.session_state.get(wkey, "all")
    st.session_state["lr_ncopy"] = v
    try:
        with db() as c:
            c.execute("insert or replace into settings values('LR_COPY_MODE', ?)", (v,))
    except Exception:
        pass

def copy_choice(wkey):
    """LR PDF ki copies chunne ka option (Naya LR aur Saved LR dono jagah, ek hi choice)."""
    n = len(lr_all_copies()) or 1
    st.session_state[wkey] = lr_copy_mode()
    st.radio("LR PDF mein kitni copies?", ["1", "all"], key=wkey, horizontal=True, on_change=_ncopy_cb, args=(wkey,),
             format_func=lambda v: "1 copy" if v == "1" else f"{n} copies ({', '.join(x.title() for x in lr_all_copies())})")

# ---------- form state ----------
MAXI = 8   # ek LR mein max item lines
KEYS = ["lr_no", "consignor", "consignee", "frm", "to", "truck",
        "weight", "freight", "hamali", "advance", "value", "invoice", "esugam"]
def init():
    for k in KEYS:
        st.session_state.setdefault("f_" + k, "")
    st.session_state.setdefault("n_items", 1)
    for i in range(MAXI):
        for p in ("ipk", "ipack", "idesc"):
            st.session_state.setdefault(f"f_{p}_{i}", "")
    st.session_state.setdefault("f_ftype", "To Pay")
    st.session_state.setdefault("f_date", dt.date.today())
    st.session_state.setdefault("f_cnor_gst", ""); st.session_state.setdefault("f_cnee_gst", ""); st.session_state.setdefault("f_po", "")
    st.session_state.setdefault("f_cnor_addr", ""); st.session_state.setdefault("f_cnee_addr", ""); st.session_state.setdefault("f_art", "LOOSE")
    st.session_state.setdefault("f_rate", ""); st.session_state.setdefault("f_runit", "MT")
    if not st.session_state["f_lr_no"]:
        st.session_state["f_lr_no"] = next_lr_no()

LABEL = {"lr_no": "LR No.", "consignor": "Consignor", "consignee": "Consignee", "frm": "From", "to": "To",
         "truck": "Truck No.",
         "weight": "Weight Actual", "cweight": "Weight Charged", "freight": "Freight Rs.", "advance": "Advance",
         "value": "Value", "invoice": "Invoice No.", "hamali": "Hamali", "esugam": "E-Sugam No."}

def apply(d):
    """Sirf wahi fields bharta hai jo bole gaye; baaki jaise hain waise rehte hain."""
    for _p in ("consignor", "consignee", "frm", "to", "truck"):   # dropdown khaali
        st.session_state["pick_" + _p] = None
    filled = []
    for k in KEYS:
        v = str(d.get(k, "") or "").strip()
        if k in ("consignor", "consignee"):
            v = match_party(v)
        if v:
            st.session_state["f_" + k] = v
            filled.append(LABEL[k])
    items = d.get("items")
    if not isinstance(items, list):
        items = []
    if not items and any(d.get(x) for x in ("packages", "packing", "descr")):
        items = [{"packages": d.get("packages", ""), "packing": d.get("packing", ""), "descr": d.get("descr", "")}]
    items = [it for it in items if isinstance(it, dict) and any(str(it.get(x, "") or "").strip() for x in ("packages", "packing", "descr"))][:MAXI]
    if items:
        st.session_state["n_items"] = len(items)
        for i in range(MAXI):
            it = items[i] if i < len(items) else {}
            st.session_state[f"f_ipk_{i}"] = str(it.get("packages", "") or "").strip()
            st.session_state[f"f_ipack_{i}"] = str(it.get("packing", "") or "").strip()
            st.session_state[f"f_idesc_{i}"] = str(it.get("descr", "") or "").strip()
        filled.append(f"Items ({len(items)})")
    w = str(d.get("weight", "") or "").strip() or str(d.get("cweight", "") or "").strip()
    u = str(d.get("wunit", "") or "").strip() or str(d.get("cunit", "") or "").strip()
    if w or u:
        st.session_state["f_weight"] = parse_wt(f"{w} {u}")[0]
        if "Weight Actual" not in filled:
            filled.append("Weight Actual")
    if d.get("ftype") == "Paid":
        d["ftype"] = "Prepaid"
    if d.get("ftype") in FTYPES:
        st.session_state["f_ftype"] = d["ftype"]
        filled.append("Freight type")
    try:
        if d.get("date"):
            st.session_state["f_date"] = dt.date.fromisoformat(d["date"])
    except ValueError:
        pass
    for who in ("consignor", "consignee"):
        if str(d.get(who, "") or "").strip():
            _party_gst_cb(who)
        if str(d.get(who + "_addr", "") or "").strip():
            st.session_state[ADDR_K[who]] = str(d[who + "_addr"]).strip(); filled.append(LABEL[who] + " address")
    if num(d.get("rate")):
        st.session_state["f_rate"] = str(d["rate"]).strip(); filled.append("Rate")
        if d.get("runit") in ("MT", "KG"):
            st.session_state["f_runit"] = d["runit"]
        if not num(d.get("freight")):
            _lr_rate_cb()          # Freight = Weight x Rate
    return filled

def num(x):
    try:
        return float(str(x).replace(",", "") or 0)
    except ValueError:
        return 0.0

def get_items(ss):
    out = []
    for i in range(int(ss.get("n_items", 1))):
        it = {"packages": str(ss.get(f"f_ipk_{i}", "")).strip(), "packing": str(ss.get(f"f_ipack_{i}", "")).strip(),
              "descr": re.sub(r"\s*\n\s*", " ", str(ss.get(f"f_idesc_{i}", ""))).strip()}
        if any(it.values()):
            out.append(it)
    return out

def parse_wt(text):
    """Actual Wt box ka text ('2 MT', '500 kg', '2.5 ton', 'Fixed', '5 MT fixed') ->
    (chhapne wala text, unit 'KG'/'MT'/'Fixed'). Unit na likha ho to KG."""
    t = str(text or "").strip()
    if not t:
        return "", "KG"
    low = t.lower()
    m = re.search(r"\d[\d,]*(?:\.\d+)?", t)
    n = m.group(0).replace(",", "") if m else ""
    fixed = "fix" in low
    low = re.sub(r"fix(ed)?", " ", low)   # '3mtfixed' jaisa likha ho to bhi MT pakde
    # number se chipka unit bhi chalega: 3MT, 3mt, 2.5ton, 500kg
    if re.search(r"(?<![a-z])(mt|m\.\s*t\.?|tons?|tonnes?|tn)(?![a-z])|टन", low):
        base = "MT"
    elif re.search(r"(kg|kgs|kilo|किलो)", low):
        base = "KG"
    else:
        base = "KG" if n else ""
    if n and re.search(r"(qtls?|quintals?|kuntal)(?![a-z])|क्विंटल|कुंटल", low):   # 250 quintal = 25000 KG
        n, base = f"{float(n) * 100:g}" if float(n) * 100 < 1e6 else str(int(float(n) * 100)), "KG"
    if fixed:
        return (f"{n} {base} FIXED".replace("  ", " ") if n else "FIXED"), "Fixed"
    return (f"{n} {base}" if n else t), (base or "KG")

def wtxt(d, which="weight"):
    """Chhapa jaane wala text. Actual: '2 MT', '500 KG', 'Fixed'. Charged: sirf unit - 'MT', 'KG' ya 'FIXED'."""
    wunit = d.get("wunit") or "KG"
    v = str(d.get("weight", "") or "").strip()
    if which == "weight":
        if wunit == "Fixed" and not v:
            return "FIXED"
        if v and not re.search(r"[A-Za-z\u0900-\u097F]", v):   # purane LR: sirf number + alag unit
            return f"{v} {wunit}"
        return v
    unit = d.get("cunit") or wunit
    if not v and unit != "Fixed":
        return ""
    return {"Fixed": "FIXED"}.get(unit, unit)

def items_summary(items):
    """DB / list / WhatsApp ke liye chhota saar."""
    pk = [it["packages"] for it in items if it["packages"]]
    try:
        total = f"{sum(float(x) for x in pk):g}" if pk else ""
    except ValueError:
        total = " + ".join(pk)
    packing = ", ".join(dict.fromkeys(it["packing"] for it in items if it["packing"]))
    descr = "; ".join(it["descr"] for it in items if it["descr"])
    return total, packing, descr

# ---------- QR code ----------
def lr_qr_text(d):
    """QR mein LR ki zaroori details (scan karne par text dikhta hai)."""
    try:
        dd = dt.date.fromisoformat(d["date"]).strftime("%d-%m-%Y")
    except ValueError:
        dd = d["date"]
    goods = "; ".join(" ".join(x for x in (it["packages"], it["packing"], it["descr"]) if x) for it in (d.get("items") or []))
    rows = [("LR No", d["lr_no"]), ("Date", dd), ("From", d["frm"]), ("To", d["to"]), ("Consignor", d["consignor"]),
            ("Consignee", d["consignee"]), ("Truck", d["truck"]), ("Goods", goods[:70]),
            ("Wt", wtxt(d)), ("Freight", d["ftype"] + (f" Rs {inr(lr_money(d)[2])}" if lr_money(d)[2] else "")),
            ("Inv", d.get("invoice", "")[:40])]
    return "\n".join(f"{k}: {v}" for k, v in rows if v)

import re, base64, hmac, hashlib, zlib

_F = ["lr_no", "date", "frm", "to", "consignor", "consignee", "truck", "weight", "cweight", "ftype",
      "freight", "advance", "rate", "runit", "hamali", "value", "invoice", "esugam", "art", "consignor_addr", "consignee_addr"]

def _qr_secret():
    return str(S.get("QR_SECRET") or "sa-road-linen-lr").encode()

def _clean(x):
    return str(x or "").replace("\x1f", " ").replace("\x1e", " ").replace("\x1d", " ")

def lr_token(d, descr_max=None):
    """LR ki saari details ek chhote, signed token mein (database ke bina link se LR wapas ban jaata hai)."""
    items = d.get("items") or []
    rows = []
    for it in items:
        ds = _clean(it["descr"])
        rows.append("\x1f".join([_clean(it["packages"]), _clean(it["packing"]), ds[:descr_max] if descr_max else ds]))
    head = "\x1f".join((_clean(d.get(k, ""))[:descr_max] if descr_max and k.endswith("_addr") else _clean(d.get(k, ""))) for k in _F) + "\x1f" + ("1" if d.get("sign", True) else "0") + "\x1f" + _clean(d.get("wunit") or "KG") + "\x1f" + _clean(d.get("cunit") or "KG")
    head += "\x1f" + _clean(d.get("consignor_gst", "")) + "\x1f" + _clean(d.get("consignee_gst", "")) + "\x1f" + _clean(d.get("po_no", ""))   # purane QR mein ye nahi the - koi dikkat nahi
    raw = (head + "\x1d" + "\x1e".join(rows)).encode("utf-8")
    co = zlib.compressobj(9, zlib.DEFLATED, -15)
    comp = co.compress(raw) + co.flush()
    sig = hmac.new(_qr_secret(), comp, hashlib.sha256).digest()[:6]
    return base64.urlsafe_b64encode(sig + comp).decode().rstrip("=")

def lr_from_token(tok):
    b = base64.urlsafe_b64decode(tok + "=" * (-len(tok) % 4))
    sig, comp = b[:6], b[6:]
    if not hmac.compare_digest(sig, hmac.new(_qr_secret(), comp, hashlib.sha256).digest()[:6]):
        raise ValueError("signature galat")
    do = zlib.decompressobj(-15)
    raw = do.decompress(comp, 20000).decode("utf-8")
    head, _, rest = raw.partition("\x1d")
    p = head.split("\x1f")
    d = {k: p[i] if i < len(p) else "" for i, k in enumerate(_F)}
    d["sign"] = (p[len(_F)] != "0") if len(p) > len(_F) else True
    d["wunit"] = p[len(_F) + 1] if len(p) > len(_F) + 1 and p[len(_F) + 1] else "KG"
    d["cunit"] = p[len(_F) + 2] if len(p) > len(_F) + 2 and p[len(_F) + 2] else "KG"
    d["consignor_gst"] = p[len(_F) + 3] if len(p) > len(_F) + 3 else ""
    d["consignee_gst"] = p[len(_F) + 4] if len(p) > len(_F) + 4 else ""
    d["po_no"] = p[len(_F) + 5] if len(p) > len(_F) + 5 else ""
    items = []
    for r in rest.split("\x1e") if rest else []:
        q = (r.split("\x1f") + ["", "", ""])[:3]
        items.append({"packages": q[0], "packing": q[1], "descr": q[2]})
    d["items"] = items
    d["packages"], d["packing"], d["descr"] = items_summary(items)
    return d

def lr_qr_payload(d):
    """APP_URL ho to QR mein LR kholne ka link, warna LR ki details ka text."""
    base = str(cfg("APP_URL")).strip().rstrip("/")
    if base:
        if not base.startswith("http"):
            base = "https://" + base
        url = base + "/?lr=" + lr_token(d)
        if len(url) > 520:
            url = base + "/?lr=" + lr_token(d, descr_max=40)
        return url
    return lr_qr_text(d)

def pdf_name(d):
    """PDF ki file ka naam = Consignor + LR number + date (search karna aasaan)."""
    import unicodedata
    def clean(x, n):
        t = "".join(ch if (unicodedata.category(ch)[0] in "LMN" or ch in " .-_") else " " for ch in str(x or ""))
        return re.sub(r"\s+", " ", t).strip(" .")[:n]
    try:
        ds = dt.date.fromisoformat(str(d.get("date"))).strftime("%d-%m-%Y")
    except Exception:
        ds = ""
    return " ".join(x for x in (clean(d.get("consignor"), 50), clean(d.get("lr_no"), 20), ds) if x) + ".pdf"

def fit_a4(pdf_bytes, landscape=True, margin=18):
    """Har page ko A4 par (printer ke kinare chhod kar) poora fit karo - koi column na kate."""
    try:
        import pymupdf as fitz
    except ImportError:
        try:
            import fitz
        except ImportError:
            return pdf_bytes
    src = fitz.open(stream=pdf_bytes, filetype="pdf")
    out = fitz.open()
    W, H = (842, 595) if landscape else (595, 842)
    for i in range(len(src)):
        r = src[i].rect
        sc = min((W - 2 * margin) / r.width, (H - 2 * margin) / r.height)
        w, h = r.width * sc, r.height * sc
        x0, y0 = (W - w) / 2, margin if not landscape else (H - h) / 2
        pg = out.new_page(width=W, height=H)
        pg.show_pdf_page(fitz.Rect(x0, y0, x0 + w, y0 + h), src, i)
    out.set_metadata(src.metadata or {})
    return out.tobytes(garbage=3, deflate=True)

def _auto_dl(data, fname, mime="application/pdf"):
    """Save ke baad PDF apne aap download (browser mein)."""
    import streamlit.components.v1 as components, time as _t
    b64 = base64.b64encode(data).decode()
    components.html(f"""<!-- {_t.time()} --><script>
(function(){{ const s = atob("{b64}"); const a = new Uint8Array(s.length); for (let i = 0; i < s.length; i++) a[i] = s.charCodeAt(i);
let W = window; try {{ if (window.parent && window.parent.document) W = window.parent; }} catch (e) {{}}
const l = W.document.createElement("a"); l.href = W.URL.createObjectURL(new W.Blob([a], {{type: "{mime}"}})); l.download = {json.dumps(fname)};
l.style.display = "none"; W.document.body.appendChild(l); l.click(); setTimeout(() => l.remove(), 2000); }})();
</script>""", height=0)

def _defer_cb(key):
    """Button ka kaam agle run mein (taaza details ke saath) - taaki aakhri bhara box bhi save/PDF mein aaye."""
    st.session_state["_defer"] = key

def _run_defer(key, cb, args=(), dl=None):
    ss = st.session_state
    if dl is not None and ss.get("_autodl") == key:
        ss.pop("_autodl", None)
        _auto_dl(*dl)
        st.download_button("⬇️ Download na hua ho to yahan dabayein", dl[0], file_name=dl[1], mime=dl[2] if len(dl) > 2 else "application/pdf",
                           use_container_width=True, key="again_" + key)
    if ss.get("_defer") != key:
        return
    ss.pop("_defer", None)
    for m in ("msg2", "bmsg"):
        ss.pop(m, None)
    _before = {k: ss[k] for k in list(ss.keys()) if str(k).startswith(("msg", "bmsg"))}
    g = globals()
    _ob = g.get("open_bill_cb")
    if _ob:   # bill page kholna agle run ki shuruaat mein (menu ban chuka hai)
        g["open_bill_cb"] = lambda no, *a, **k: ss.__setitem__("_open_bill_next", no)
    try:
        r = cb(*args)
    finally:
        if _ob:
            g["open_bill_cb"] = _ob
    ok = r is True or (r is None and any(str(k).startswith(("msg", "bmsg")) and isinstance(v, (tuple, list)) and v and v[0] == "success"
                                         and _before.get(k) is not v for k, v in ss.items()))
    if dl is not None and ok:
        ss["_autodl"] = key
    st.rerun()

def print_button(pdf_bytes, label="🖨️ Print", key="p", auto=False):
    """Button dabate hi browser ka Print dialog khulta hai (PDF chhupi frame mein load hoti hai).
    Mobile par PDF naye tab mein khulti hai, wahan se Share > Print karein."""
    import streamlit.components.v1 as components
    b64 = base64.b64encode(pdf_bytes).decode()
    components.html(f"""
<style>
 body{{margin:0;font-family:"Source Sans Pro",sans-serif}}
 button{{width:100%;height:40px;border-radius:8px;border:1px solid rgba(49,51,63,.25);background:#fff;
   font-size:15px;cursor:pointer;color:#31333F}}
 button:hover{{border-color:#ff4b4b;color:#ff4b4b}}
</style>
<button id="b">{label}</button>
<script>
const b64 = "{b64}";
function blobUrl(){{
  const bin = atob(b64); const arr = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
  return URL.createObjectURL(new Blob([arr], {{type: "application/pdf"}}));
}}
document.getElementById("b").onclick = function(){{
  const url = blobUrl();
  if (/Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent)) {{ window.open(url, "_blank"); return; }}
  let f = document.getElementById("pf");
  if (f) f.remove();
  f = document.createElement("iframe");
  f.id = "pf"; f.style.position = "fixed"; f.style.width = "1px"; f.style.height = "1px";
  f.style.border = "0"; f.style.opacity = "0"; f.src = url;
  f.onload = function(){{
    setTimeout(function(){{
      try {{ f.contentWindow.focus(); f.contentWindow.print(); }}
      catch (e) {{ window.open(url, "_blank"); }}
    }}, 300);
  }};
  document.body.appendChild(f);
}};
if ({'true' if auto else 'false'} && !/Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent)) {{ document.getElementById("b").click(); }}
</script>""", height=44)

def pdf_to_png(pdf_bytes):
    try:
        try:
            import pymupdf as fz
        except ImportError:
            import fitz as fz
        doc = fz.open(stream=pdf_bytes, filetype="pdf")
        return doc[0].get_pixmap(dpi=140).tobytes("png")
    except Exception:
        return None

def _qr(text):
    """QR banata hai reportlab ke apne encoder se (koi extra library nahi chahiye)."""
    from reportlab.graphics.barcode import qrencoder
    q = qrencoder.QRCode(None, qrencoder.QRErrorCorrectLevel.L)
    q.addData(text)
    q.make()
    return q

def qr_matrix(text):
    q = _qr(text)
    n = q.getModuleCount()
    return [[bool(q.isDark(r, c)) for c in range(n)] for r in range(n)]

def qr_png(text, box=12, border=4):
    from PIL import Image
    m = qr_matrix(text)
    n = len(m)
    im = Image.new("1", ((n + 2 * border) * box,) * 2, 1)
    px = im.load()
    for r, row in enumerate(m):
        for c, v in enumerate(row):
            if v:
                for y in range((r + border) * box, (r + border + 1) * box):
                    for x in range((c + border) * box, (c + border + 1) * box):
                        px[x, y] = 0
    buf = io.BytesIO()
    im.convert("L").save(buf, "PNG")
    return buf.getvalue()

# ---------- LR ke fonts (Open Sans, SIL Open Font License - FONTS_OFL.txt) ----------
# File ke andar hi hain, taaki GitHub par alag 'fonts' folder daalna na pade.
_FONT_DATA = {
    "SA-Bold": (
        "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"
    ),
    "SA-Regular": (
        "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"
    ),
    "SA-Black": (
        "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"
    ),
}

# ---------- PDF (S.A Road Linen ka G.C. Note) ----------
# Code string mein hai taaki Streamlit ka 'magic' har draw call ka None screen par na chhape.
_PDF_SRC = r'''
from reportlab.lib.utils import simpleSplit, ImageReader
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
_HERE = os.path.dirname(os.path.abspath(__file__))
LOGO = os.path.join(_HERE, "logo.png")
SIGN = os.path.join(_HERE, "signature.png")
STAMP = os.path.join(_HERE, "stamp.png")   # rubber stamp (bill par sign ke saath)
for _n in ("SA-Bold", "SA-Regular", "SA-Black"):
    if _n not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(_n, io.BytesIO(zlib.decompress(base64.b64decode(_FONT_DATA[_n])))))
K = 0.6                       # 1 photo pixel = 0.6 pt
TOP = 14                      # photo ka upar ka khaali hissa
PW, PH = 1364 * K, 1096 * K
RED = (1.0, 0.0, 0.0); ORANGE = (1.0, 0.27, 0.0); INK = (0, 0, 0)
FB, FR, FX = "SA-Bold", "SA-Regular", "SA-Black"

def _flow(words, widths, font, sz):
    """Shabdon ko lines mein baantta hai; har line ki chaudai alag ho sakti hai (aakhri chaudai aage bhi)."""
    lines, cur = [], ""
    for w in words:
        t = (cur + " " + w).strip()
        if cur and stringWidth(t, font, sz) > widths[min(len(lines), len(widths) - 1)]:
            lines.append(cur); cur = w
        else:
            cur = t
    return lines + ([cur] if cur else [])

def make_pdf(d):
    """S.A Road Linen ka Goods Consignment Note - unki chhapi hui copy jaisa. Saare x,y us photo ke pixel hain."""
    NAME, SUB = cfg("COMPANY_NAME"), cfg("TAGLINE")
    MOB = [m.strip() for m in cfg("MOBILES").split(",") if m.strip()]
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(PW, PH))
    c.setTitle(f"G.C. Note {d.get('lr_no', '')}")
    X = lambda x: x * K
    Y = lambda y: PH - (y - TOP) * K
    def T(x, y, s, sz=26, f=FB, rgb=INK, al="l", maxw=None, hs=100.0):
        """sz aur maxw photo ke pixel mein; hs = akshar ki chaudai %."""
        s = str(s or "")
        if not s:
            return 0
        w = stringWidth(s, f, sz) * hs / 100
        if maxw and w > maxw:
            k = maxw / w
            if k < 0.8:                 # bahut lamba: size bhi chhota
                sz *= k / 0.8; k = 0.8
            hs *= k; w = stringWidth(s, f, sz) * hs / 100
        x0 = x - (w if al == "r" else w / 2 if al == "c" else 0)
        t = c.beginText(X(x0), Y(y)); t.setFont(f, sz * K); t.setHorizScale(hs); t.setFillColorRGB(*rgb)
        t.textOut(s); c.drawText(t)
        return w
    def P(x1, x2, y, s, sz, f=FB, rgb=INK):
        """Chhapa hua label: photo wali jagah aur chaudai mein bilkul fit."""
        T(x1, y, s, sz, f, rgb, hs=100.0 * (x2 - x1) / stringWidth(s, f, sz))
    def L(x1, y1, x2, y2, w=2.6, dots=False):
        c.setStrokeColorRGB(0, 0, 0); c.setLineWidth(w * K)
        if dots:
            c.setLineCap(1); c.setDash([0.01, 6.3 * K])
        c.line(X(x1), Y(y1), X(x2), Y(y2)); c.setDash(); c.setLineCap(0)
    def money(xr, xp, y, v, sz=25):
        """Rs. aur Ps. alag-alag."""
        rs, _, ps = inr(v).partition(".")
        T(xr, y, rs, sz, al="r", maxw=112); T(xp, y, ps, sz, al="c")

    fr, ham, tot, adv, bal = lr_money(d)
    ft = d.get("ftype") or ""
    kg = lr_kg(d)
    for COPY in lr_copy_list():   # har copy alag page
        c.setFillColorRGB(1, 1, 1); c.rect(0, 0, PW, PH, fill=1, stroke=0)
        if COPY:
            T(1352, 39, COPY, 19, FB, al="r")
        # ---------- header ----------
        if os.path.exists(LOGO):
            c.drawImage(ImageReader(LOGO), X(34), Y(288), 231 * K, 234 * K, preserveAspectRatio=True, anchor="c", mask="auto")
        P(460, 907, 86, "GOODS CONSIGNMENT NOTE", 32)
        if MOB:
            T(1040, 82, "Mob. :", 26, al="r")
            for i, m in enumerate(MOB[:4]):
                T((1189, 1344)[i % 2], 81 + 27 * (i // 2), m, 25.5, al="r", maxw=140)
        T(734, 187, NAME, 104, FX, al="c", maxw=868, hs=100.0 * 868 / stringWidth("S.A ROAD LINEN", FX, 104))
        T(735, 251, SUB, 66, FB, ORANGE, "c", maxw=850, hs=100.0 * 850 / stringWidth("LOGISTIC AND TRANSPORT", FB, 66))
        T(724, 284, cfg("COMPANY_ADDRESS"), 28.5, al="c", maxw=884, hs=100.0 * 884 / stringWidth(DEFAULTS["COMPANY_ADDRESS"], FB, 28.5))
        if cfg("EMAIL"):
            T(683, 318, "E-mail: " + cfg("EMAIL"), 27.5, al="c", maxw=620)
        if cfg("GSTIN"):
            T(1344, 318, "GSTIN: " + cfg("GSTIN"), 22, al="r", maxw=300)
        # ---------- frame ----------
        c.setStrokeColorRGB(0, 0, 0); c.setLineWidth(3.4 * K); c.rect(X(10), Y(1098), 1345 * K, 1050 * K, stroke=1, fill=0)
        for y in (329, 583, 649, 949):
            L(10, y, 1355, y)
        L(142, 583, 142, 949); L(768, 583, 768, 1098); L(958, 583, 958, 714); L(1148, 583, 1148, 949)
        for y in (714, 773, 833, 893):
            L(768, y, 1355, y, 1.6)
        # ---------- number, date, gaadi, party ----------
        P(26, 136, 369, "G.C. No.:", 28)
        T(170, 377, d["lr_no"], 46, "Times-Bold", RED, maxw=560, hs=116)
        P(1060, 1134, 374, "Date :", 28); L(1143, 372, 1335, 372, 2.6, True)
        try:
            dd = dt.date.fromisoformat(d["date"]).strftime("%d-%m-%Y")
        except ValueError:
            dd = d["date"]
        T(1240, 368, dd, 26, al="c", maxw=190)
        P(26, 172, 415, "Vehicle No.", 28); L(176, 413, 523, 413, 2.6, True)
        P(531, 598, 415, "From", 28); L(606, 413, 958, 413, 2.6, True)
        P(966, 997, 415, "To", 28); L(1007, 413, 1335, 413, 2.6, True)
        T(184, 409, d["truck"], 27, maxw=335); T(614, 409, d["frm"], 27, maxw=340); T(1014, 409, d["to"], 27, maxw=320)
        P(26, 159, 463, "Consignor", 28); P(697, 834, 463, "Consignee", 28)
        for x0, xn, x1, who in ((28, 170, 606, "consignor"), (700, 843, 1335, "consignee")):
            L(xn, 461, x1, 461, 2.6, True); L(x0 + 2, 508, x1, 508, 2.6, True); L(x0 + 2, 555, x1, 555, 2.6, True)
            nm = re.sub(r"\s+", " ", str(d.get(who) or "")).strip()
            ad = re.sub(r"\s+", " ", str(d.get(who + "_addr") or "").replace("\n", ", ")).strip()
            g = str(d.get(who + "_gst") or "").strip().upper()
            w1, w2 = x1 - xn - 8, x1 - x0 - 6
            sz = 27.0
            while True:   # naam (zaroorat ho to 2 line) + address + GSTIN: 3 dotted line mein
                a_ = _flow(nm.split(), [w1, w2], FB, sz)
                sa = min(sz, 24.0)
                b_ = _flow(ad.split() + (["GSTIN:\u00a0" + g] if g else []), [w2], FB, sa)
                if len(a_) + len(b_) <= 3 or sz <= 12:
                    break
                sz -= 0.5
            if len(a_) + len(b_) > 3:
                keep = max(1, 3 - len(a_)); b_ = b_[:keep - 1] + [" ".join(b_[keep - 1:])]
            for i, ln in enumerate((a_ or [""]) + b_):
                y_ = (457, 504, 551)[min(i, 2)]
                T((xn if i == 0 else x0) + 6, y_, ln, sz if i < len(a_) else sa, maxw=w1 if i == 0 else w2)
        # ---------- table heading ----------
        P(47, 114, 613, "No.of", 27); P(33, 126, 639, "Articles", 27)
        P(333, 587, 614, "Description of Goods", 27)
        P(831, 919, 611, "Weight", 27); P(798, 847, 638, "Qty.", 27); P(898, 950, 638, "Kgs.", 27)
        P(972, 1134, 611, "Rate per Ton.", 27); P(998, 1034, 638, "Rs.", 27); P(1090, 1126, 638, "Ps.", 27)
        P(1210, 1296, 611, "Freight", 27); P(1191, 1227, 639, "Rs.", 27); P(1293, 1329, 639, "Ps.", 27)
        # ---------- maal ----------
        items = d.get("items") or []
        by_no = d.get("art") == "NO"        # No. of Articles mein LOOSE ki jagah sankhya
        rows = []
        for sz in (28, 26, 24, 22, 20, 18, 16, 14, 12):
            rows, n = [], 0
            for it in items:
                pk, pg, ds = it.get("packages", ""), it.get("packing", ""), it.get("descr", "")
                head = " ".join(x for x in ((pg,) if by_no else (pk, pg)) if x)
                ln = simpleSplit(" - ".join(x for x in (head, ds) if x), FB, sz, 600) or [""]
                rows.append((pk, ln)); n += len(ln)
            if n * sz * 1.3 <= 134:
                break
        y = 658 + sz
        for pk, ln in rows:
            if by_no:
                T(76, y, pk, max(sz, 18), al="c", maxw=120)
            for s in ln:
                T(156, y, s, sz, maxw=604); y += sz * 1.3
        if not by_no:
            for i, ch in enumerate("LOOSE"):
                T(78, 713 + i * 50.7, ch, 58, FX, al="c")
        if d.get("po_no"):
            T(163, 842, "PO No.: " + d["po_no"], 22, maxw=440)
        P(163, 392, 879, "PREPAID / TO PAY", 28); L(163, 887, 392, 887, 2)
        if ft in ("Prepaid", "To Pay"):     # jo lagu hai us par gola
            x1, x2 = (155, 282) if ft == "Prepaid" else (290, 402)
            c.setStrokeColorRGB(0.05, 0.15, 0.65); c.setLineWidth(2.6 * K); c.ellipse(X(x1), Y(893), X(x2), Y(848), stroke=1, fill=0)
        elif ft:
            T(412, 879, ft, 28, rgb=(0.05, 0.15, 0.65))
        P(163, 333, 925, "E-Sugam No.:", 28)
        T(343, 925, d.get("esugam"), 25, maxw=265)
        try:    # QR: scan karne par LR
            mat = qr_matrix(lr_qr_payload(d)); nq = len(mat); qs = 140.0; cq = qs / nq; qx, qy = 620, 803
            c.setFillColorRGB(0, 0, 0)
            for r_, row_ in enumerate(mat):
                for k_, v_ in enumerate(row_):
                    if v_:
                        c.rect(X(qx + k_ * cq), Y(qy + (r_ + 1) * cq), cq * K + 0.1, cq * K + 0.1, stroke=0, fill=1)
        except Exception:
            pass
        # ---------- weight, rate, rakam ----------
        fixed = d.get("wunit") == "Fixed"
        q_ = items_summary(items)[0]
        T(824, 692, q_, 25, al="c", maxw=100)
        if kg:
            T(950, 692, f"{kg:,.3f}".rstrip("0").rstrip(".").replace(",", ""), 25, al="r", maxw=80 if q_ else 170)
        elif fixed:
            T(918, 692, "FIXED", 23, al="c", maxw=72)
        rt, ru = num(d.get("rate")), d.get("runit")
        if ru == "FIXED" and rt:
            T(1053, 692, "FIXED", 25, al="c")
        elif rt:
            money(1078, 1112, 692, rt * 1000 if ru == "KG" else rt)
        if fr:
            money(1282, 1316, 692, fr)
        for yb, x1, lab in ((755, 1018, "HAMALI"), (818, 1043, "TOTAL"), (876, 997, "ADVANCE"), (932, 1033, "TO PAY")):
            P(x1, 1133, yb, lab, 29)
        if ham:
            money(1282, 1316, 754, ham)
        if tot:
            money(1282, 1316, 817, tot)
        if adv:
            money(1282, 1316, 876, adv)
        if ft == "To Pay" and (tot or adv):
            money(1282, 1316, 932, bal)
        elif ft == "Prepaid":
            T(1250, 932, "NIL", 25, al="c")
        elif ft:                            # TBB: consignee se kuch nahi lena
            T(1250, 932, ft, 25, al="c")
        # ---------- neeche ----------
        P(26, 262, 989, "Party\u2019s Invoice No.", 28); L(268, 990, 464, 990, 2)
        P(474, 544, 989, "Value", 28); L(552, 990, 750, 990, 2)
        T(366, 985, d.get("invoice"), 24, al="c", maxw=192); T(651, 985, d.get("value"), 24, al="c", maxw=192)
        P(26, 175, 1026, "IMPORTANT :", 23); L(26, 1028, 175, 1028, 1.8)
        P(26, 760, 1052, "Self Consignment can only delivered to production of Consignee\u2019s Copy", 24, FR)
        P(26, 764, 1082, "Pounch Should be cleared within 90 days otherwise no payment shall be done.", 24, FR)
        T(1071, 988, "For " + comp_full(), 27, al="c", maxw=548)
        if d.get("sign", True) and os.path.exists(SIGN):
            c.drawImage(ImageReader(SIGN), X(990), Y(1050), 240 * K, 54 * K, preserveAspectRatio=True, anchor="c", mask="auto")
        P(974, 1246, 1074, "Authorised Signatory", 29)
        c.showPage()
    c.save()
    return fit_a4(buf.getvalue(), landscape=True)   # A4 page par, kinaron se andar
'''
exec(compile(_PDF_SRC, 'pdf_code', 'exec'), globals())

def prep_png(data, ink=None, max_w=700):
    """Logo/signature ki photo ko transparent PNG banata hai (light ya kaale background se)."""
    from PIL import Image, ImageFilter, ImageDraw
    im = Image.open(io.BytesIO(data))
    im.load()
    if im.width > 1100:
        im = im.resize((1100, int(im.height * 1100 / im.width)), Image.LANCZOS)
    if im.mode in ("RGBA", "LA") and im.getchannel("A").getextrema()[0] < 250:
        out = im.convert("RGBA")
    else:
        g = im.convert("L")
        mean = g.resize((1, 1), Image.BOX).getpixel((0, 0))
        if mean > 100:      # halka background (safed/copy ka kaagaz), gehri lakeer
            import numpy as np
            a = np.asarray(im.convert("RGB")).astype(np.float32)
            gg = a.mean(axis=2)
            gi = Image.fromarray(gg.astype(np.uint8))
            bg = np.asarray(gi.filter(ImageFilter.MaxFilter(23)).filter(ImageFilter.GaussianBlur(18))).astype(np.float32)
            al = np.clip((np.clip(bg - gg, 0, 255) - 38) / 45.0, 0, 1)
            al = al ** 0.7                               # halki lakeer thodi gehri
            strong = al > 0.8
            if ink:
                col = tuple(ink)                         # signature: tay kiya hua ink rang
            else:                                        # logo: photo ka apna rang (aam taur par kaala)
                col = tuple(int(x) for x in (np.median(a[strong], axis=0) if strong.sum() > 50 else (0, 0, 0)))
            out = Image.new("RGBA", im.size, col + (0,))
            out.putalpha(Image.fromarray((al * 255).astype(np.uint8)))
        else:               # kaala background, patli outline wali lakeer
            mask = g.point(lambda v: 255 if v > 8 else 0).filter(ImageFilter.MaxFilter(3))
            fl = mask.copy()
            ImageDraw.floodfill(fl, (0, 0), 128)
            filled = fl.point(lambda v: 0 if v == 128 else 255).filter(ImageFilter.MinFilter(3))
            alpha = filled.filter(ImageFilter.GaussianBlur(1.2))
            out = Image.new("RGBA", im.size, tuple(ink or (10, 25, 140)) + (0,))
            out.putalpha(alpha)
    box = out.getchannel("A").point(lambda v: 255 if v > 20 else 0).getbbox()
    if box:
        m = 6
        out = out.crop((max(0, box[0] - m), max(0, box[1] - m), min(out.width, box[2] + m), min(out.height, box[3] + m)))
    if out.width > max_w:
        out = out.resize((max_w, int(out.height * max_w / out.width)), Image.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, "PNG")
    return buf.getvalue()

# ---------- WhatsApp par PDF bhejna (Meta WhatsApp Cloud API) ----------
def wa_ready():
    return bool(S.get("WA_TOKEN") and S.get("WA_PHONE_ID"))

def wa_number(raw):
    n = "".join(ch for ch in str(raw or "") if ch.isdigit())
    return "91" + n if len(n) == 10 else n

def send_wa(pdf_bytes, fname, to, caption, summary):
    """PDF ko WhatsApp par bhejta hai. WA_TEMPLATE ho to approved template (kabhi bhi chalta hai),
    warna seedha document (sirf tab jab samne wale ne pichhle 24 ghante mein business number ko message kiya ho)."""
    import requests
    ver = S.get("WA_API_VERSION", "v25.0")
    base = f"https://graph.facebook.com/{ver}/{S['WA_PHONE_ID']}"
    head = {"Authorization": "Bearer " + str(S["WA_TOKEN"])}
    r = requests.post(base + "/media", headers=head, timeout=60,
                      data={"messaging_product": "whatsapp", "type": "application/pdf"},
                      files={"file": (fname, pdf_bytes, "application/pdf")})
    if r.status_code >= 300:
        raise RuntimeError("PDF upload fail: " + r.text[:300])
    media_id = r.json()["id"]
    to = wa_number(to)
    if S.get("WA_TEMPLATE"):
        msg = {"messaging_product": "whatsapp", "to": to, "type": "template",
               "template": {"name": S["WA_TEMPLATE"], "language": {"code": S.get("WA_LANG", "en")},
                            "components": [
                                {"type": "header", "parameters": [{"type": "document", "document": {"id": media_id, "filename": fname}}]},
                                {"type": "body", "parameters": [{"type": "text", "text": summary}]}]}}
    else:
        msg = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to, "type": "document",
               "document": {"id": media_id, "filename": fname, "caption": caption}}
    r = requests.post(base + "/messages", headers=head, json=msg, timeout=60)
    if r.status_code >= 300:
        raise RuntimeError(r.text[:400])
    return r.json()

def wa_after_download(pdf_bytes, fname, to, caption, summary):
    try:
        send_wa(pdf_bytes, fname, to, caption, summary)
        st.session_state["msg2"] = ("success", f"PDF WhatsApp par {wa_number(to)} ko bhej diya gaya.")
    except Exception as e:
        st.session_state["msg2"] = ("error", f"WhatsApp par nahi gaya: {e}")

MIME = {"wav": "audio/wav", "mp3": "audio/mp3", "m4a": "audio/aac", "aac": "audio/aac",
        "ogg": "audio/ogg", "opus": "audio/ogg", "oga": "audio/ogg", "flac": "audio/flac"}

def do_fill():
    ss = st.session_state
    text = ss.get("spoken", "").strip()
    g = ss.get("audio_gen", 0)
    up, mic = ss.get(f"upl_{g}"), ss.get(f"mic_{g}")
    src = up or mic
    try:
        if not (S.get("GEMINI_API_KEY") or S.get("ANTHROPIC_API_KEY")):
            ss["msg"] = ("error", "API key nahi mili. .streamlit/secrets.toml mein GEMINI_API_KEY daalein, phir app dobara chalayein. Tab tak form haath se bhar sakte hain.")
            return
        if src is not None:
            data = src.getvalue()
            h = hash(data)
            if ss.get("last_audio") != h or not text:
                ext = (src.name.rsplit(".", 1)[-1].lower() if up else "wav")
                mime = MIME.get(ext, "audio/wav")
                fname = "voice." + ("ogg" if ext in ("opus", "oga") else ext)
                ss["spoken"] = text = transcribe(data, mime, fname)
                ss["last_audio"] = h
        if not text:
            ss["msg"] = ("warning", "Pehle bolein, audio file upload karein ya likhein.")
            return
        filled = apply(extract(text))
        empty = [LABEL[k] for k in KEYS if not ss["f_" + k] and k != "lr_no"]
        if not get_items(ss):
            empty.insert(0, "Items")
        if filled:
            m = f"{len(filled)} field bhare: " + ", ".join(filled) + "."
            if empty:
                m += " Baaki haath se bharein: " + ", ".join(empty) + "."
            ss["msg"] = ("success", m + " Check karke theek karein.")
        else:
            ss["msg"] = ("warning", "Awaaz/text mein koi field nahi mila. Form haath se bhar sakte hain, ya dobara bolkar dekhein.")
    except Exception as e:
        ss["msg"] = ("error", f"Error: {e}")

def add_item():
    if st.session_state["n_items"] < MAXI:
        st.session_state["n_items"] += 1

def del_item():
    n = st.session_state["n_items"]
    if n > 1:
        for p in ("ipk", "ipack", "idesc"):
            st.session_state[f"f_{p}_{n - 1}"] = ""
        st.session_state["n_items"] = n - 1

def _lr_key_del(key):
    """Edit mein LR ka number badla (ya purane number mein space tha) to purani entry hatao."""
    sb = _sb()
    if sb:
        import requests
        _chk(requests.delete(sb[0] + "/rest/v1/" + TABLE, headers=sb[1], params={"lr_no": "eq." + str(key)}, timeout=20))
    else:
        with db() as c:
            c.execute("delete from lr where lr_no=?", (str(key),))
    st.cache_data.clear()


def save_current(d, auto=False):
    """LR ko save/update karta hai. auto=True: PDF download par apne aap."""
    ss = st.session_state
    no = str(d.get("lr_no", "")).strip()
    d = dict(d, lr_no=no)   # LR number ke aage-peeche ka space hata do
    _old_edit = ss.get("edit_lr")
    if not no or not d["consignor"] or not d["consignee"]:
        ss["msg2"] = ("warning" if auto else "error", "LR No, Consignor aur Consignee zaroori hain" + (" - isliye LR save nahi hua." if auto else "."))
        return False
    try:
        if lr_exists(no) and _norm_no(_old_edit) != _norm_no(no):
            ss["msg2"] = ("error", f"LR {no} pehle se saved hai, naya save nahi hua. LR number badlein, ya 'Saved LR' se use edit karein.")
            return False
        was = _norm_no(_old_edit) == _norm_no(no)
        lr_save(d)
        if str(_old_edit or "").strip() and str(_old_edit) != no:   # number badla / purane mein space tha
            try:
                _lr_key_del(_old_edit)
            except Exception:
                pass
        ss["edit_lr"] = no
        ss["msg2"] = ("success", f"LR {no} " + ("update ho gaya." if was else "save ho gaya."))
        return True
    except Exception as e:
        ss["msg2"] = ("error", f"LR save nahi hua: {e}")
        return False

def save_print_cb(d):
    """Save + Print: pehle LR save, phir print khulega."""
    if save_current(d):
        st.session_state["do_print_lr"] = True

def dl_cb(d, *wa):
    save_current(d, auto=True)
    if wa:
        wa_after_download(*wa)

def edit_lr_cb(d):
    for _p in ("consignor", "consignee", "frm", "to", "truck"):   # dropdown khaali
        st.session_state["pick_" + _p] = None
    ss = st.session_state
    for k in KEYS:
        ss["f_" + k] = str(d.get(k, "") or "")
    items = d.get("items") or []
    ss["n_items"] = max(1, min(len(items), MAXI))
    for i in range(MAXI):
        it = items[i] if i < len(items) else {}
        ss[f"f_ipk_{i}"] = str(it.get("packages", "") or "")
        ss[f"f_ipack_{i}"] = str(it.get("packing", "") or "")
        ss[f"f_idesc_{i}"] = str(it.get("descr", "") or "")
    ss["f_ftype"] = d.get("ftype") if d.get("ftype") in FTYPES else "To Pay"
    ss["f_weight"] = wtxt(d, "weight")
    ss["f_sign"] = bool(d.get("sign", True))
    gm = gst_master()
    ss["f_cnor_gst"] = d.get("consignor_gst") or gm.get(_pkey(d.get("consignor")), "")
    ss["f_cnee_gst"] = d.get("consignee_gst") or gm.get(_pkey(d.get("consignee")), "")
    ss["f_po"] = d.get("po_no", "")
    ss["f_cnor_addr"] = d.get("consignor_addr", ""); ss["f_cnee_addr"] = d.get("consignee_addr", "")
    ss["f_art"] = d.get("art") if d.get("art") in ("LOOSE", "NO") else "LOOSE"
    ss["f_rate"] = str(d.get("rate", "") or "")
    ss["f_runit"] = d.get("runit") if d.get("runit") in RATE_UNITS else "MT"
    try:
        ss["f_date"] = dt.date.fromisoformat(str(d.get("date")))
    except ValueError:
        ss["f_date"] = dt.date.today()
    ss["edit_lr"] = d["lr_no"]
    ss["page"] = "Naya LR"

def _lr_rate_cb():
    """LR form: Rate ya unit badla to Freight = Weight x Rate."""
    ss = st.session_state
    w, wu = parse_wt(ss.get("f_weight", ""))
    a = rate_amount(f"{w} {wu}" if w else "", ss.get("f_rate"), ss.get("f_runit"))
    if a is not None:
        ss["f_freight"] = f"{a:.2f}".rstrip("0").rstrip(".")

@st.fragment
def _party_block():
    """Consignor, Consignee, From, To, Truck: dropdown chunne par sirf ye hissa dobara chalta hai - jaldi select hota hai."""
    for who, gk in (("consignor", "f_cnor_gst"), ("consignee", "f_cnee_gst")):
        _pn = party_names()
        st.selectbox(f"📋 Saved {who} chunein", _pn, index=None, key="pick_" + who,
                     placeholder="Naam type karke dhoondhein, ya neeche naya naam likhein" if _pn else "LR save karte hi naam yahan aa jaayenge",
                     on_change=_party_pick_cb, args=(who,))
        n1, n2 = st.columns([2, 1])
        n1.text_input(who.capitalize(), key="f_" + who, on_change=_party_gst_cb, args=(who,))
        n2.text_input(f"{who.capitalize()} GSTIN", key=gk, on_change=_gst_upper_cb, args=(gk,),
                      placeholder="ek baar daalne par yaad rahega")
        st.text_input(f"{who.capitalize()} ka address", key=ADDR_K[who], placeholder="LR par naam ke neeche chhapega; ek baar daalne par yaad rahega")
        g = str(st.session_state.get(gk, "")).strip()
        if g and not GSTIN_RE.match(g):
            n2.caption("⚠️ GSTIN sahi nahi lag raha (15 akshar, jaise 29AAACJ7097D1ZQ)")
    c1, c2 = st.columns(2)
    _pl = place_names()
    for col_, k, lab in ((c1, "frm", "From"), (c2, "to", "To")):
        col_.selectbox(f"📋 Saved {lab} chunein", _pl, index=None, key="pick_" + k,
                       placeholder="Jagah type karke dhoondhein" if _pl else "LR save karte hi jagah yahan aa jaayegi", on_change=_place_pick_cb, args=(k,))
        col_.text_input(lab, key="f_" + k)
    c1, c2 = st.columns(2)
    _tn = truck_names()
    c1.selectbox("📋 Saved Truck chunein", _tn, index=None, key="pick_truck", placeholder="Gaadi number type karke dhoondhein" if _tn else "LR save karte hi gaadi yahan aa jaayegi",
                 on_change=_place_pick_cb, args=("truck",))
    c2.text_input("Vehicle / Truck No.", key="f_truck", placeholder="KA17A1234")

def reset_form():
    for _p in ("consignor", "consignee", "frm", "to", "truck"):   # dropdown khaali
        st.session_state["pick_" + _p] = None
    st.session_state["edit_lr"] = None
    st.session_state["n_items"] = 1
    for i in range(MAXI):
        for p in ("ipk", "ipack", "idesc"):
            st.session_state[f"f_{p}_{i}"] = ""
    for k in KEYS:
        st.session_state["f_" + k] = ""
    st.session_state["f_ftype"] = "To Pay"
    st.session_state["f_cnor_gst"] = ""; st.session_state["f_cnee_gst"] = ""; st.session_state["f_po"] = ""
    st.session_state["f_cnor_addr"] = ""; st.session_state["f_cnee_addr"] = ""; st.session_state["f_art"] = "LOOSE"
    st.session_state["f_rate"] = ""; st.session_state["f_runit"] = "MT"
    st.session_state["spoken"] = ""
    st.session_state["last_audio"] = None
    # mic recording aur upload ki hui file bhi hatao: naya key = naya khaali widget
    _g = st.session_state.get("audio_gen", 0)
    for _k in (f"mic_{_g}", f"upl_{_g}"):
        st.session_state.pop(_k, None)
    st.session_state["audio_gen"] = _g + 1

# ---------- BILL / INVOICE (har LR ka ek bill, GST invoice format) ----------
GST_STATES = {"01": "Jammu & Kashmir", "02": "Himachal Pradesh", "03": "Punjab", "04": "Chandigarh", "05": "Uttarakhand",
    "06": "Haryana", "07": "Delhi", "08": "Rajasthan", "09": "Uttar Pradesh", "10": "Bihar", "11": "Sikkim",
    "12": "Arunachal Pradesh", "13": "Nagaland", "14": "Manipur", "15": "Mizoram", "16": "Tripura", "17": "Meghalaya",
    "18": "Assam", "19": "West Bengal", "20": "Jharkhand", "21": "Odisha", "22": "Chhattisgarh", "23": "Madhya Pradesh",
    "24": "Gujarat", "26": "Dadra & Nagar Haveli and Daman & Diu", "27": "Maharashtra", "29": "Karnataka", "30": "Goa",
    "31": "Lakshadweep", "32": "Kerala", "33": "Tamil Nadu", "34": "Puducherry", "35": "Andaman & Nicobar Islands",
    "36": "Telangana", "37": "Andhra Pradesh", "38": "Ladakh", "97": "Other Territory"}
TAX_OPTS = {   # GST: RCM 5% ki table dikhe (total mein nahi judta) | Non GST: tax ka kuch nahi chhapta
    "RCM5": "GST (RCM 5%)",
    "NONE": "Non GST",
}

def tax_mode(v):
    """Purane bill/party mein 5%/12%/18% wala option tha - ab GST matlab RCM 5%."""
    v = str(v or "")
    return "RCM5" if v.startswith(("RCM", "FCM")) else "NONE"
TAX_RATE = {"NONE": 0, "RCM5": 5, "FCM5": 5, "FCM12": 12, "FCM18": 18}

def state_of(gstin, fallback=""):
    """GSTIN ke pehle 2 ank se state code. Na ho to fallback code."""
    g = str(gstin or "").strip()
    code = g[:2] if len(g) >= 2 and g[:2].isdigit() else str(fallback or "")
    return code, GST_STATES.get(code, "")

def inr(x):
    """Indian style: 1,23,456.00"""
    v = round(float(x or 0) + 1e-9, 2)
    neg = v < 0; v = abs(v)
    whole, dec = f"{v:.2f}".split(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        head = ",".join([head[max(0, i - 2):i] for i in range(len(head), 0, -2)][::-1])
        whole = head + "," + tail
    return ("-" if neg else "") + whole + "." + dec

_ONES = ["", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Eleven", "Twelve",
         "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen", "Eighteen", "Nineteen"]
_TENS = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]
def _w99(n):
    return _ONES[n] if n < 20 else (_TENS[n // 10] + (" " + _ONES[n % 10] if n % 10 else ""))
def _w999(n):
    h, r = divmod(n, 100)
    return ((_ONES[h] + " Hundred" + (" " if r else "")) if h else "") + (_w99(r) if r else "")
def words_in(n):
    n = int(n)
    if n == 0:
        return "Zero"
    out = []
    for div, name in ((10 ** 7, "Crore"), (10 ** 5, "Lakh"), (1000, "Thousand")):
        q, n = divmod(n, div)
        if q:
            out.append((words_in(q) if q > 99 else _w99(q)) + " " + name)
    if n:
        out.append(_w999(n))
    return " ".join(out)
def amount_words(x):
    v = round(float(x or 0) + 1e-9, 2)
    r, p = int(v), int(round((v - int(v)) * 100))
    return "INR " + words_in(r) + (f" and {words_in(p)} paise" if p else "") + " Only"

def tax_calc(b):
    """(rate, igst?, taxable, half/igst amount, total tax, grand total)"""
    mode = tax_mode(b.get("tax")); rate = TAX_RATE.get(mode, 0)
    taxable = num(b.get("amount"))
    comp = state_of(cfg("GSTIN"), HOME_STATE)[0]
    buyer = b.get("buyer_state") or comp
    igst = buyer != comp
    tax = round(taxable * rate / 100, 2)
    grand = taxable + (tax if mode.startswith("FCM") else 0)
    return rate, igst, taxable, tax, grand

def fmt_d(x):
    try:
        return dt.date.fromisoformat(str(x)).strftime("%d-%b-%y")
    except ValueError:
        return str(x or "")

# ---- chhoti key-value jagah (online: Supabase special row, laptop: settings) ----
def kv_get(key):
    sb = _sb()
    if sb:
        import requests
        r = requests.get(sb[0] + "/rest/v1/" + TABLE + f"?select=data&lr_no=eq.{key}", headers=sb[1], timeout=20)
        _chk(r)
        rows = r.json()
        return rows[0]["data"] if rows else ""
    with db() as c:
        r = c.execute("select v from settings where k=?", (key,)).fetchone()
    return r[0] if r and r[0] else ""

def kv_set(key, val):
    sb = _sb()
    if sb:
        import requests
        h = dict(sb[1]); h["Prefer"] = "resolution=merge-duplicates"
        r = requests.post(sb[0] + "/rest/v1/" + TABLE + "?on_conflict=lr_no", headers=h, timeout=20,
                          json={"lr_no": key, "data": val, "updated": "2000-01-01T00:00:00Z"})
        _chk(r)
        return
    with db() as c:
        c.execute("insert or replace into settings values(?,?)", (key, val))

PARTY_KEY = "__BILL_PARTIES__"
def bill_parties():
    try:
        return json.loads(kv_get(PARTY_KEY) or "{}")
    except Exception:
        return {}

def bill_party_save(name, addr, gstin, state, tax):
    if not str(name).strip():
        return
    p = bill_parties()
    rec = dict(p.get(_pkey(name), {}))
    rec.update({"name": str(name).strip(), "addr": addr, "gstin": str(gstin).strip().upper(), "state": state, "tax": tax})
    p[_pkey(name)] = rec
    kv_set(PARTY_KEY, json.dumps(p, ensure_ascii=False)); party_names.clear(); place_names.clear(); truck_names.clear()

def bill_party_delete(name):
    p = bill_parties()
    if p.pop(_pkey(name), None) is not None:
        kv_set(PARTY_KEY, json.dumps(p, ensure_ascii=False)); party_names.clear(); place_names.clear(); truck_names.clear()

def bill_numbers(skip_lr=None, rows=None):
    out = {}
    try:
        for x in (rows if rows is not None else lr_all(True)):
            b = x.get("bill") or {}
            if b.get("inv_no") and _norm_no(x["lr_no"]) != _norm_no(skip_lr):
                out[_norm_no(b["inv_no"])] = x["lr_no"]
    except Exception:
        pass
    return out

def next_bill_no():
    pre = cfg("BILL_PREFIX", "INV/")
    try:
        start = int(cfg("BILL_START", "1") or 1)
    except ValueError:
        start = 1
    best = None   # sabse bada (aakhri) bill number - prefix chahe jo ho
    for k in bill_numbers():
        m = re.search(r"(\d+)$", k)
        if m and (best is None or int(m.group(1)) > best[0]):
            best = (int(m.group(1)), k[:m.start()], len(m.group(1)))
    if best is None or best[0] < start:
        return f"{pre}{start}"
    n, p, w = best   # jaise aakhri 234 tha to 235 (aage ke 0 bhi wahi rahenge: 009 -> 010)
    return f"{p}{str(n + 1).zfill(w)}"

def lr_line(d):
    """Ek LR se bill ki ek line: LR no, description, quantity, amount."""
    qty = "1 Fixed"
    if d.get("wunit") in ("MT", "KG"):
        m = re.search(r"\d[\d,]*(?:\.\d+)?", str(d.get("weight") or ""))
        if m:
            qty = f"{m.group(0)} {d['wunit']}"
    descr = f"{d.get('consignor', '')} {d.get('frm', '')} TO {d.get('consignee', '')} {d.get('to', '')}"
    return {"lr_no": str(d.get("lr_no", "")), "descr": re.sub(r"\s+", " ", descr).strip().upper(), "qty": qty,
            "rate": str(d.get("rate", "") or ""),
            "runit": d.get("runit") if (d.get("runit") in ("MT", "KG", "FIXED") and num(d.get("rate"))) else (d.get("wunit") if d.get("wunit") in ("MT", "KG") else "FIXED"),
            "hamali": str(d.get("hamali", "") or ""),
            "amount": f"{lr_money(d)[2]:.2f}".rstrip("0").rstrip(".") if lr_money(d)[2] else ""}

RATE_UNITS = {"MT": "Per MT", "KG": "Per KG", "FIXED": "Fixed"}

def rate_txt(x):
    """Bill par rate: jaise '850.00/MT' ya '2.50/KG'; rate na ho to khaali."""
    r = num(x.get("rate"))
    if not r:
        return ""
    u = str(x.get("runit") or "").upper()
    return inr(r) + (f"/{u}" if u in ("MT", "KG") else "")

def rate_amount(qty, rate, unit):
    """Quantity x Rate (MT/KG badal kar). Fixed ho to rate hi amount. Na bane to None."""
    r = num(rate)
    if not r:
        return None
    unit = str(unit or "").upper()
    if unit == "FIXED":
        return round(r, 2)
    m = re.match(r"\s*([\d,]*\.?\d+)\s*([A-Za-z]*)", str(qty or ""))
    if not m:
        return None
    q = float(m.group(1).replace(",", "")); qu = m.group(2).upper()
    if qu == "MT" and unit == "KG":
        q *= 1000
    elif qu == "KG" and unit == "MT":
        q /= 1000
    return round(q * r, 2)

def bill_lines(d, b):
    """Bill ki saari lines (purane ek-LR wale bill ke liye bhi)."""
    ls = [x for x in (b.get("lines") or []) if isinstance(x, dict)]
    if ls:
        return ls
    return [{"lr_no": str(d.get("lr_no", "")), "descr": b.get("descr", ""), "qty": b.get("qty", ""),
             "rate": b.get("rate", ""), "runit": b.get("runit", ""), "hamali": b.get("hamali", ""), "amount": b.get("amount", "")}]

def qty_total(lines):
    """Sab line ka unit ek ho to jod (jaise 3 Fixed), warna khaali."""
    tot, unit = 0.0, None
    for ln in lines:
        m = re.match(r"\s*([\d,]*\.?\d+)\s*(.*)$", str(ln.get("qty", "") or ""))
        if not m:
            return ""
        u = m.group(2).strip().upper()
        if unit is None:
            unit = u
        elif u != unit:
            return ""
        tot += float(m.group(1).replace(",", ""))
    if unit is None:
        return ""
    u0 = next((re.match(r"\s*[\d,.]+\s*(.*)$", str(l.get("qty"))).group(1).strip() for l in lines), unit)
    return f"{tot:g} {u0}"

def _bill_defaults_lr(d):
    """LR se bill ke shuru ke details."""
    ln = lr_line(d)
    qty, descr = ln["qty"], ln["descr"]
    return {"lines": [ln], "lrs": [str(d.get("lr_no", ""))], "inv_no": next_bill_no(), "inv_date": str(dt.date.today()), "bill_to": "Consignor",
            "buyer": d.get("consignor", ""), "ship_same": True, "shipto": d.get("consignee", ""),
            "dn": d.get("lr_no", ""), "dn_date": str(d.get("date", "")), "disp_doc": d.get("lr_no", ""),
            "through": "BY TRUCK", "dest": d.get("to", ""), "vehicle": d.get("truck", ""),
            "ref": "", "order": "", "other": "", "lading": "", "remarks": "",
            "descr": descr, "hsn": "996791", "qty": qty,
            "hamali": ln["hamali"], "amount": ln["amount"], "sign": True}

def bill_defaults(d, *a, **k):
    """LR se bill ke shuru ke details (bina LR ho to sab khaali)."""
    b = _bill_defaults_lr(d, *a, **k)
    if is_nolr(d):
        if str(b.get("inv_no", "")).startswith(NOLR_PRE):   # bill no. LR no. se banta tha - bina LR mein naya number
            try:
                _u = {str((x.get("bill") or {}).get("inv_no", "")).strip().upper() for x in lr_all(True)}
            except Exception:
                _u = set()
            _n = 1
            while f"B-{_n}" in _u:
                _n += 1
            b["inv_no"] = f"B-{_n}"
        for k_ in ("buyer", "shipto", "dn", "disp_doc", "through", "dest", "vehicle", "descr", "qty", "amount", "rate", "lading"):
            if k_ in b:
                b[k_] = ""
        if "bill_to" in b:
            b["bill_to"] = "Doosri party"
        b["lines"] = [{"lr_no": d["lr_no"], "descr": "", "qty": "", "rate": "", "runit": "FIXED", "amount": ""}]
        b["lrs"] = [d["lr_no"]]
    return b

def _rupee(c, x, y, sz):
    """Rupee ka nishaan (Helvetica mein nahi hota), x,y = baseline ka baayan kona."""
    w = sz * 0.55; t = y + sz * 0.70
    c.setLineWidth(sz * 0.07); c.setStrokeColorRGB(0, 0, 0)
    c.line(x, t, x + w, t); c.line(x, t - sz * 0.22, x + w, t - sz * 0.22)
    p = c.beginPath(); p.moveTo(x, t); p.curveTo(x + w * 0.95, t, x + w * 0.95, t - sz * 0.42, x, t - sz * 0.42)
    c.drawPath(p, stroke=1, fill=0)
    c.line(x, t - sz * 0.42, x + w * 0.8, y)
    return w + sz * 0.25

BANK_FIELDS = [("BANK_HOLDER", "A/c Holder (bank khate ka naam)", ""),
               ("BANK_NAME", "Bank ka naam (bill par chhapega, khaali = nahi)", ""),
               ("BANK_AC", "Bank A/c No.", ""),
               ("BANK_BRANCH", "Bank Branch ka address", ""),
               ("BANK_IFSC", "IFS Code", "")]

def bank_details():
    return [(lab, cfg(k, dflt).strip()) for (k, _l, dflt), lab in zip(BANK_FIELDS, ("A/c Holder", "Bank Name", "A/c No.", "Branch", "IFS Code"))
            if cfg(k, dflt).strip()]

def stamp_parts():
    """Stamp ko do hisson mein kaato (upar naam, neeche Proprietor) - beech mein sign ki jagah."""
    from PIL import Image
    im = Image.open(STAMP).convert("RGBA")
    al, w_ = im.getchannel("A").tobytes(), im.width
    rows = [max(al[y * w_:(y + 1) * w_]) > 60 for y in range(im.height)]
    ys = [y for y, r in enumerate(rows) if r]
    cut = None
    for p, q in zip(ys, ys[1:]):
        if q - p > im.height * 0.08 and (cut is None or q - p > cut[1] - cut[0]):
            cut = (p, q)
    pieces = [im.crop((0, 0, im.width, cut[0] + 3)), im.crop((0, cut[1] - 3, im.width, im.height))] if cut else [im]
    out = []
    for pc in pieces:
        bio = io.BytesIO(); pc.save(bio, "PNG"); bio.seek(0); out.append((bio, pc.height))
    return out, im.width

def make_bill_pdf(d, b):
    """Tax Invoice - halke neele patte (colourful), A4."""
    from reportlab.lib.utils import simpleSplit, ImageReader
    from reportlab.pdfbase.pdfmetrics import stringWidth
    W, H = 595.0, 842.0
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(W, H))
    c.setTitle(f"Invoice {b.get('inv_no', '')}")
    BLUE, BLUE2, LINE = (0.78, 0.91, 0.96), (0.60, 0.82, 0.93), (0.18, 0.33, 0.47)
    NAVY, ORANGE, BLACK = (0.04, 0.22, 0.42), (0.90, 0.32, 0.0), (0, 0, 0)
    B, R = "Helvetica-Bold", "Helvetica"
    X0, X1 = 16.0, 579.0
    XR = 352.0   # daayein khane ki shuruat
    Y = lambda y: H - y

    def T(x, y, s, sz=7.5, f=B, al="l", maxw=None, col=BLACK):
        s = str(s or "")
        if not s:
            return
        while maxw and stringWidth(s, f, sz) > maxw and sz > 4:
            sz -= 0.25
        c.setFillColorRGB(*col); c.setFont(f, sz)
        {"l": c.drawString, "c": c.drawCentredString, "r": c.drawRightString}[al](x, Y(y), s)
    def KV(x, y, k, v, maxw=200, sz=7.5):
        """'Label: value' - label neela, value kaala."""
        k = k + ":"
        T(x, y, k, sz, B, col=NAVY)
        T(x + stringWidth(k, B, sz) + 4, y, v, sz, B, maxw=max(20, maxw - stringWidth(k, B, sz) - 4))
    def L(x1, y1, x2, y2, w=0.6):
        c.setStrokeColorRGB(*LINE); c.setLineWidth(w); c.line(x1, Y(y1), x2, Y(y2))
    def BAND(y1, y2, col=BLUE, x1=X0, x2=X1):
        c.setFillColorRGB(*col); c.rect(x1, Y(y2), x2 - x1, y2 - y1, stroke=0, fill=1)
    def wrap(s, f, sz, w):
        out = []
        for part in str(s or "").split("\n"):
            out += simpleSplit(part, f, sz, w) or [""]
        return out

    COMPANY = cfg("COMPANY_NAME", "Your Transport Company")
    cg = str(cfg("GSTIN")).strip().upper()
    ccode, cstate = state_of(cg, HOME_STATE)
    rate, igst, taxable, tax, grand = tax_calc(b)
    mode = tax_mode(b.get("tax"))
    blines = bill_lines(d, b)
    lrs = b.get("lrs") or [str(d.get("lr_no", ""))]
    copies = [x.strip().upper() for x in str(cfg("BILL_COPIES", "ORIGINAL FOR RECIPIENT")).split(",") if x.strip()] or [""]

    for COPY in copies:
        c.setFillColorRGB(1, 1, 1); c.rect(0, 0, W, H, stroke=0, fill=1)
        BAND(10, 14)
        if COPY:
            T(X1, 24, f"({COPY})", 7.5, B, "r")
        T(W / 2, 33, "INVOICE", 10, B, "c", col=NAVY)

        # ---------- company patti ----------
        BAND(38, 106)
        if os.path.exists(LOGO):
            try:
                c.drawImage(ImageReader(LOGO), X0 + 4, Y(104), 64, 64, preserveAspectRatio=True, anchor="c", mask="auto")
            except Exception:
                pass
        T(W / 2 + 18, 62, COMPANY.upper(), 26, FX, "c", maxw=X1 - X0 - 120)   # bada naam
        T(W / 2 + 18, 75, cfg("TAGLINE").upper(), 12.5, FB, "c", maxw=X1 - X0 - 120, col=ORANGE)
        yy = 85
        for ln in wrap(cfg("COMPANY_ADDRESS").upper().replace("\n", ", "), B, 7.5, 420)[:2]:
            T(W / 2 + 18, yy, ln, 7.5, B, "c", maxw=440); yy += 9
        mob = ", ".join(m.strip() for m in str(cfg("MOBILES")).split(",") if m.strip())
        info = "  |  ".join(x for x in (f"Mob: {mob}" if mob else "", cfg("EMAIL"), f"PAN: {cg[2:12]}" if len(cg) == 15 else "") if x)
        if info:
            T(W / 2 + 18, min(yy + 1, 103), info, 7, B, "c", maxw=440)
        BAND(106, 119, BLUE2)
        T(W / 2, 115.5, (f"GSTIN/UIN: {cg}      " if cg else "") + (f"State Name: {cstate}, Code: {ccode}" if cstate else ""), 8, B, "c")
        L(X0, 106, X1, 106); L(X0, 119, X1, 119)

        # ---------- Buyer + Invoice ki details ----------
        def party(y0, label, name, addr, gstin, scode, with_gst=True):
            T(X0 + 6, y0, label, 7.5, B, col=NAVY)
            yv = y0 + 10
            T(X0 + 6, yv, str(name or "").upper(), 8, B, maxw=XR - X0 - 16); yv += 9.5
            for ln in wrap(str(addr or "").upper(), B, 7.2, XR - X0 - 16)[:4]:
                T(X0 + 6, yv, ln, 7.2, B); yv += 9
            sname = GST_STATES.get(scode or "", "")
            if sname:
                T(X0 + 6, yv, f"State Name: {sname}   Code: {scode}", 7.2, B); yv += 9
            if gstin and with_gst:
                KV(X0 + 6, yv, "GSTIN/UIN", gstin, 300, 7.2); yv += 9
            return yv
        y0 = 129
        ly = party(y0, "Buyer (Bill to)", b.get("buyer"), b.get("buyer_addr"), b.get("buyer_gstin"), b.get("buyer_state"))
        lrs = [x for x in (lr_show(x) for x in lrs) if x]   # bina LR wale bill mein LR No khaali
        lr_txt = ", ".join(lrs) if len(lrs) <= 4 else f"{lrs[0]} ... {lrs[-1]} ({len(lrs)} LR)"
        ry = y0
        for k, v in (("Invoice No.", b.get("inv_no")), ("Dated", fmt_d(b.get("inv_date"))), ("LR No.", lr_txt),
                     ("Buyer's Order No.", b.get("order")), ("Reference No. & Date.", b.get("ref"))):
            KV(XR, ry, k, v, X1 - XR - 6); ry += 10
        y1 = max(ly, ry) + 2
        L(X0, y1, X1, y1); L(XR - 8, 119, XR - 8, y1)

        # ---------- Consignee (neeli patti) ----------
        if b.get("ship_same", True):
            sn, sa, sg, ss_ = b.get("buyer"), b.get("buyer_addr"), b.get("buyer_gstin"), b.get("buyer_state")
        else:
            sn, sa, sg, ss_ = b.get("shipto"), b.get("ship_addr"), b.get("ship_gstin"), b.get("ship_state")
        h2 = 10 + 9.5 + 9 * len(wrap(str(sa or "").upper(), B, 7.2, XR - X0 - 16)[:4]) + (9 if GST_STATES.get(ss_ or "") else 0) + 6
        BAND(y1, y1 + h2)
        party(y1 + 10, "Consignee (Ship to)", sn, sa, sg, ss_, with_gst=False)
        if sg:
            KV(XR, y1 + 10, "GSTIN/UIN", sg, X1 - XR - 6)
        y2 = y1 + h2
        L(X0, y2, X1, y2)

        # ---------- Dispatch ----------
        left = (("Delivery Note", b.get("dn")), ("Delivery Note Date", fmt_d(b.get("dn_date"))), ("Dispatch Doc No.", b.get("disp_doc")),
                ("Dispatched through", b.get("through")))
        right = (("Destination", b.get("dest")), ("Motor Vehicle No.", b.get("vehicle")), ("Bill of Lading/LR-RR No.", b.get("lading")),
                 ("Other References", b.get("other")))
        yy = y2 + 10
        for (k1, v1), (k2, v2) in zip(left, right):
            KV(X0 + 6, yy, k1, v1, XR - X0 - 16); KV(XR, yy, k2, v2, X1 - XR - 6); yy += 10
        y3 = yy
        L(X0, y3, X1, y3)

        # ---------- Bill QR ----------
        QS = 92.0 if len(blines) <= 12 else 64.0   # bahut LR hon to QR chhota, items ko jagah
        XB = X0 + 150          # bank details yahan se (QR ke baju mein)
        XQ = X1 - QS - 12      # QR yahan se
        BAND(y3 + 6, y3 + 19, BLUE, X0, X0 + 120)
        T(X0 + 6, y3 + 15.5, "Bill QR", 9, B, col=NAVY)
        for k_, ln in enumerate(wrap("Is QR ko phone se scan karke ye bill dekhein.", R, 7.2, XB - X0 - 14)):
            T(X0 + 6, y3 + 34 + 9 * k_, ln, 7.2, R)
        for k_, ln in enumerate(wrap(f"Scan this QR to view invoice {b.get('inv_no', '')}.", R, 7.2, XB - X0 - 14)):
            T(X0 + 6, y3 + 58 + 9 * k_, ln, 7.2, R)
        bank = bank_details()
        bh = 0
        if bank:
            # bank details alag rang mein highlight: halka peela dabba, orange heading, value gehre laal bold
            HL, HEAD, VAL, BS = (1.0, 0.96, 0.78), (0.90, 0.40, 0.05), (0.62, 0.04, 0.10), 7.8
            bw = XQ - XB - 18
            rows = []
            for k, v in bank:
                if k == "Branch":
                    rows.append(("Branch:", None))
                    rows += [(None, ln) for ln in wrap(v.upper(), B, BS, bw)[:4]]
                else:
                    rows.append((k, v.upper() if k != "Bank Name" else v))
            bh = 30 + 10 * len(rows)
            BAND(y3 + 1, y3 + bh - 2, HL, XB + 1, XQ - 7)
            BAND(y3 + 4, y3 + 19, HEAD, XB + 1, XQ - 7)
            T(XB + 6, y3 + 15, "COMPANY'S BANK DETAILS", 9, B, col=(1, 1, 1))
            yb = y3 + 31
            for k, v in rows:
                if v is None:
                    T(XB + 6, yb, k, BS, B, col=NAVY)
                elif k is None:
                    T(XB + 6, yb, v, BS, B, col=VAL)
                else:
                    T(XB + 6, yb, k + ":", BS, B, col=NAVY)
                    kw = stringWidth(k + ":", B, BS) + 4
                    T(XB + 6 + kw, yb, v, BS + (0.6 if k in ("A/c No.", "IFS Code") else 0), B, col=VAL, maxw=bw - kw)
                yb += 10
            L(XB, y3, XB, y3 + max(QS + 8, bh)); L(XQ - 6, y3, XQ - 6, y3 + max(QS + 8, bh))
        try:
            _draw_qr(c, bill_qr_payload(d, b), X1 - QS - 8, y3 + 4, QS, H)
        except Exception:
            pass
        y4 = y3 + max(QS + 8, bh)

        # ---------- neeche se upar: footer, sign, declaration, remarks/bank, tax, words, total ----------
        FOOT = 830.0
        BAND(FOOT - 12, FOOT); T(W / 2, FOOT - 3.5, "This is a Computer Generated Invoice", 8, B, "c", col=NAVY)
        has_stamp = os.path.exists(STAMP)
        s_top = FOOT - 12 - (74 if has_stamp else 60)
        L(X0, s_top, X1, s_top); L(W / 2, s_top, W / 2, FOOT - 12)
        T(X0 + 6, s_top + 11, "Customer's Seal and Signature", 7.5, B, col=NAVY)
        if has_stamp:
            # rubber stamp: upar company ka naam, neeche Proprietor - beech mein jagah banakar sign Proprietor ke upar
            SW_ = 186.0
            try:
                parts, pw = stamp_parts()
                k_ = SW_ / pw
                sx = X1 - SW_ - 8
                (top, th), (bot, bh_) = parts[0], parts[-1]
                c.drawImage(ImageReader(top), sx, Y(s_top + 5 + th * k_), SW_, th * k_, mask="auto")
                c.drawImage(ImageReader(bot), sx, Y(FOOT - 15), SW_, bh_ * k_, mask="auto")
                g_top, g_bot = s_top + 5 + th * k_, FOOT - 15 - bh_ * k_   # sign ki jagah
            except Exception:
                g_top, g_bot = s_top + 20, FOOT - 30
            if b.get("sign", True) and os.path.exists(SIGN):
                try:
                    c.drawImage(ImageReader(SIGN), X1 - 8 - 120, Y(g_bot - 1), 110, g_bot - g_top - 2, preserveAspectRatio=True, anchor="c", mask="auto")
                except Exception:
                    pass
        else:
            T(X1 - 6, s_top + 11, f"for {comp_full().upper()}", 7.5, B, "r", maxw=W / 2 - 20, col=ORANGE)
            if b.get("sign", True) and os.path.exists(SIGN):
                try:
                    c.drawImage(ImageReader(SIGN), X1 - 160, Y(s_top + 49), 140, 34, preserveAspectRatio=True, anchor="c", mask="auto")
                except Exception:
                    pass
            T(X1 - 6, FOOT - 16, "Authorised Signatory", 7.5, B, "r", col=NAVY)
        d_top = s_top - 24
        T(X0 + 6, d_top + 9, "Declaration", 7.5, B, col=NAVY)
        T(X0 + 6, d_top + 19, "We declare that this invoice shows the actual price of the services described and that all particulars are true and correct.", 7, B, maxw=X1 - X0 - 12)
        bank = []   # bank details ab QR ke baju mein
        rem = re.sub(r"\s+", " ", str(b.get("remarks", "") or "")).strip()
        rb_h = 0
        if bank or rem:
            rl = wrap(rem.upper(), B, 7, X1 - X0 - 20)[:3] if rem else []
            rb_h = 14 + 9 * max(len(bank), len(rl), 1) + 4
            rb_top = d_top - rb_h
            L(X0, d_top, X1, d_top)
            if rem:
                T(X0 + 6, rb_top + 10, "Remarks", 7.5, B, col=NAVY)
                for k_, ln in enumerate(rl):
                    T(X0 + 6, rb_top + 20 + 9 * k_, ln, 7, B)
            if bank:
                T(XR, rb_top + 10, "Company's Bank Details", 7.5, B, col=NAVY)
                for k_, (k, v) in enumerate(bank):
                    KV(XR, rb_top + 20 + 9 * k_, k, v, X1 - XR - 6, 7)
            d_top = rb_top
        L(X0, d_top, X1, d_top)
        # tax analysis
        tx_top = d_top
        if mode != "NONE":
            th = 13 + 22 + 12 + 12 + 13 + (11 if mode.startswith("RCM") else 0)
            tx_top = d_top - th
            yt = tx_top
            BAND(yt, yt + 13); T(W / 2, yt + 9.5, "Tax Analysis", 8, B, "c", col=NAVY); L(X0, yt + 13, X1, yt + 13)
            yh = yt + 13
            if igst:
                cols = [X0, 300, 380, 430, 505, X1]
                heads = [("HSN/SAC", 0, 1), ("Taxable Value", 1, 2), ("IGST", 2, 4), ("Total Tax Amount", 4, 5)]
            else:
                cols = [X0, 250, 320, 355, 415, 450, 510, X1]
                heads = [("HSN/SAC", 0, 1), ("Taxable Value", 1, 2), ("CGST", 2, 4), ("SGST/UTGST", 4, 6), ("Total Tax Amount", 6, 7)]
            BAND(yh, yh + 22, (0.88, 0.95, 0.98))
            for lab, a_, b_ in heads:
                mid = (cols[a_] + cols[b_]) / 2
                if b_ - a_ == 2:
                    T(mid, yh + 9, lab, 7.3, B, "c", col=NAVY); L(cols[a_], yh + 11, cols[b_], yh + 11)
                    T((cols[a_] + cols[a_ + 1]) / 2, yh + 19, "Rate", 6.8, B, "c", col=NAVY)
                    T((cols[a_ + 1] + cols[b_]) / 2, yh + 19, "Amount", 6.8, B, "c", col=NAVY)
                else:
                    T(mid, yh + 14, lab, 7.3, B, "c", col=NAVY)
            half = round(tax / 2, 2); other = round(tax - half, 2)
            r1, r2 = yh + 22, yh + 34
            L(X0, r1, X1, r1); L(X0, r2, X1, r2); L(X0, r2 + 12, X1, r2 + 12)
            for xv in cols[1:-1]:
                L(xv, yh + (11 if xv in (cols[3],) or (not igst and xv == cols[5]) else 0), xv, r2 + 12)
            T(X0 + 6, r1 + 9, b.get("hsn"), 7.3, B)
            vals = ([inr(taxable), f"{rate:g}%", inr(tax), inr(tax)] if igst else
                    [inr(taxable), f"{rate / 2:g}%", inr(half), f"{rate / 2:g}%", inr(other), inr(tax)])
            for k_, v in enumerate(vals):
                T(cols[k_ + 2] - 4, r1 + 9, v, 7.3, B, "r")
            T(cols[1] - 6, r2 + 9, "Total", 7.5, B, "r")
            tvals = ([inr(taxable), "", inr(tax), inr(tax)] if igst else [inr(taxable), "", inr(half), "", inr(other), inr(tax)])
            for k_, v in enumerate(tvals):
                T(cols[k_ + 2] - 4, r2 + 9, v, 7.5, B, "r")
            yw = r2 + 12
            BAND(yw, yw + 13); L(X0, yw + 13, X1, yw + 13)
            KV(X0 + 6, yw + 9.5, "Tax Amount (in words)", amount_words(tax), X1 - X0 - 12, 7.5)
            if mode.startswith("RCM"):
                T(X0 + 6, yw + 22, "Amount of tax subject to Reverse Charge: Yes", 7.3, B, col=NAVY)
            L(X0, tx_top, X1, tx_top)
        # amount in words
        aw_top = tx_top - 14
        BAND(aw_top, tx_top); L(X0, aw_top, X1, aw_top)
        KV(X0 + 6, aw_top + 10, "Amount Chargeable (in words)", amount_words(grand), X1 - X0 - 60, 7.5)
        T(X1 - 6, aw_top + 10, "E. & O.E", 7.3, "Helvetica-BoldOblique", "r")
        tot_b, tot_t = aw_top, aw_top - 16

        # ---------- items ----------
        CX = [X0, 38, 84, 336, 384, 436, 500, X1]
        ih = y4 + 22
        BAND(y4, ih); L(X0, y4, X1, y4); L(X0, ih, X1, ih)
        for k_, (lab, a_) in enumerate((("Sl", 0), ("Bilty No.", 1), ("Description of Services", 2), ("HSN/SAC", 3),
                                         ("Quantity", 4), ("Rate", 5), ("Amount", 6))):
            T((CX[a_] + CX[a_ + 1]) / 2, y4 + 14, lab, 7.5, B, "c", col=NAVY)
        avail = tot_t - ih - 10
        pitch = None
        for fs in (8.5, 8, 7.5, 7, 6.5, 6, 5.5):
            lh = fs + 2.5
            wraps = [wrap(str(x.get("descr", "")).upper(), B, fs, CX[3] - CX[2] - 10)[:4]
                     + ([f"(Freight {inr(num(x.get('amount')) - num(x['hamali']))} + Hamali {inr(num(x['hamali']))})"] if num(x.get("hamali")) else []) for x in blines]
            need = sum(max(1, len(w)) * lh + 4 for w in wraps)
            if need <= avail:
                break
        if need > avail:
            wraps = [w[:1] for w in wraps]; pitch = avail / max(1, len(blines))
        ly = ih + 6 + fs
        for i_, (x, w) in enumerate(zip(blines, wraps)):
            y_ = ly
            T((CX[0] + CX[1]) / 2, y_, str(i_ + 1), min(fs, 8), B, "c")
            T(CX[1] + 3, y_, lr_show(x.get("lr_no")), min(fs, 8), B, maxw=CX[2] - CX[1] - 5)
            for ln in (w or [""]):
                T(CX[2] + 5, ly, ln, fs, B); ly += lh
            T((CX[3] + CX[4]) / 2, y_, b.get("hsn"), min(fs, 8), B, "c", maxw=CX[4] - CX[3] - 4)
            T((CX[4] + CX[5]) / 2, y_, x.get("qty"), min(fs, 8), B, "c", maxw=CX[5] - CX[4] - 4)
            T((CX[5] + CX[6]) / 2, y_, rate_txt(x), min(fs, 8), B, "c", maxw=CX[6] - CX[5] - 4)
            T(X1 - 5, y_, inr(num(x.get("amount"))), fs, B, "r", maxw=X1 - CX[6] - 8)
            ly += 4
            if pitch:
                ly = y_ + pitch
        L(X0, tot_t, X1, tot_t)
        for xv in CX[1:-1]:
            L(xv, y4, xv, tot_b)
        T(CX[3] - 6, tot_t + 11, "Total", 8, B, "r", col=NAVY)
        T((CX[4] + CX[5]) / 2, tot_t + 11, qty_total(blines) if len(blines) > 1 else b.get("qty"), 8, B, "c", maxw=CX[5] - CX[4] - 4)
        gs = inr(grand); gsz = 9.5
        while stringWidth(gs, B, gsz) + gsz + 8 > X1 - CX[6] - 6 and gsz > 6:
            gsz -= 0.5
        gw = stringWidth(gs, B, gsz)
        T(X1 - 5, tot_t + 11.5, gs, gsz, B, "r")
        _rupee(c, X1 - 5 - gw - gsz, Y(tot_t + 11.5), gsz - 1)

        # bahar ka border
        c.setStrokeColorRGB(*LINE); c.setLineWidth(1.0); c.rect(X0, Y(FOOT), X1 - X0, FOOT - 38)
        c.showPage()
    c.save()
    return fit_a4(buf.getvalue(), landscape=False)   # A4 page par, kinaron se andar

# ---- Bill ka QR: scan karne par yahi bill khulta hai (LR wale QR jaisa) ----
_BF = ["inv_no", "inv_date", "buyer", "buyer_addr", "buyer_gstin", "buyer_state", "ship_same", "shipto", "ship_addr",
       "ship_gstin", "ship_state", "dn", "dn_date", "disp_doc", "through", "dest", "vehicle", "ref", "order", "other",
       "lading", "descr", "hsn", "qty", "amount", "tax", "sign", "rate", "runit", "hamali"]

def bill_token(d, b, addr_max=None):
    vals = []
    for k in _BF:
        v = b.get(k, "")
        if k in ("ship_same", "sign"):
            v = "1" if v in (True, "1", None) or (k == "ship_same" and v == "") else "0"
        v = _clean(v)
        if addr_max and k in ("buyer_addr", "ship_addr"):
            v = v[:addr_max]
        vals.append(v)
    ls = b.get("lines") or []
    if len(ls) > 1:   # kai LR wala bill: lines bhi (description chhoti)
        vals.append("\x1e".join("\x1d".join(_clean(x.get(k, ""))[:70 if k == "descr" else 40] for k in ("lr_no", "descr", "qty", "amount", "rate", "runit", "hamali")) for x in ls))
    raw = ("\x1f".join([_clean(d.get("lr_no", ""))] + vals)).encode("utf-8")
    co = zlib.compressobj(9, zlib.DEFLATED, -15)
    comp = co.compress(raw) + co.flush()
    sig = hmac.new(_qr_secret() + b"/bill", comp, hashlib.sha256).digest()[:6]
    return base64.urlsafe_b64encode(sig + comp).decode().rstrip("=")

def bill_from_token(tok):
    raw = base64.urlsafe_b64decode(tok + "=" * (-len(tok) % 4))
    sig, comp = raw[:6], raw[6:]
    if not hmac.compare_digest(sig, hmac.new(_qr_secret() + b"/bill", comp, hashlib.sha256).digest()[:6]):
        raise ValueError("signature galat")
    p = zlib.decompressobj(-15).decompress(comp, 20000).decode("utf-8").split("\x1f")
    d = {"lr_no": p[0]}
    b = {k: (p[i + 1] if i + 1 < len(p) else "") for i, k in enumerate(_BF)}
    b["ship_same"] = b["ship_same"] != "0"; b["sign"] = b["sign"] != "0"
    if len(p) > len(_BF) + 1 and p[len(_BF) + 1]:
        b["lines"] = [dict(zip(("lr_no", "descr", "qty", "amount", "rate", "runit", "hamali"), x.split("\x1d"))) for x in p[len(_BF) + 1].split("\x1e")]
    return d, b

def bill_qr_payload(d, b):
    """APP_URL ho to bill kholne ka link, warna bill ki details ka text."""
    base = str(cfg("APP_URL")).strip().rstrip("/")
    if len(b.get("lrs") or []) > 12:   # bahut LR: chhota QR, isliye link ki jagah chhota text
        base = ""
    if base:
        if not base.startswith("http"):
            base = "https://" + base
        url = base + "/?bill=" + bill_token(d, b)
        if len(url) > 420:   # QR chhota aur aasaani se scan hone layak rahe
            url = base + "/?bill=" + bill_token(d, b, addr_max=60)
        if len(url) > 560:   # bahut saari LR: link ki jagah details ka text (QR saaf scan ho)
            base = ""
        if base:
            return url
    rate, igst, taxable, tax, grand = tax_calc(b)
    rows = [("Invoice", b.get("inv_no")), ("Date", fmt_d(b.get("inv_date"))), ("Party", b.get("buyer")),
            ("GSTIN", b.get("buyer_gstin")),
            ("LR", (lambda l: ", ".join(l) if len(l) <= 5 else f"{l[0]} ... {l[-1]} ({len(l)} LR)")([x for x in (lr_show(x) for x in (b.get("lrs") or [d.get("lr_no", "")])) if x])),
            ("Truck", b.get("vehicle") if len(b.get("lrs") or []) <= 5 else ""),
            ("Amount", "Rs " + inr(grand)), ("From", cfg("COMPANY_NAME"))]
    return "\n".join(f"{k}: {v}" for k, v in rows if v)

def _draw_qr(c, text, x, ytop, size, H):
    mat = qr_matrix(text); n = len(mat); cq = size / n
    c.setFillColorRGB(1, 1, 1); c.rect(x - 2, H - ytop - size - 2, size + 4, size + 4, stroke=0, fill=1)   # safed patti taaki scan ho
    c.setFillColorRGB(0, 0, 0)
    for r_, row_ in enumerate(mat):
        for k_, v_ in enumerate(row_):
            if v_:
                c.rect(x + k_ * cq, H - (ytop + (r_ + 1) * cq), cq + 0.1, cq + 0.1, stroke=0, fill=1)

def bill_pdf_name(d, b):
    s = re.sub(r"[^A-Za-z0-9 ._-]+", " ", f"Bill {b.get('inv_no', '')} {b.get('buyer', '')}" + (f" LR {d.get('lr_no', '')}" if lr_show(d.get("lr_no")) else ""))
    return re.sub(r"\s+", "_", s.strip())[:120] + ".pdf"

def save_bill_print_cb(d, b):
    if save_bill(d, b):
        st.session_state["do_print_bill"] = True

def save_bill(d, b, auto=False):
    """Bill ko usi LR ke saath save karta hai, aur party ke details yaad rakhta hai."""
    ss = st.session_state
    if not str(b.get("inv_no", "")).strip():
        ss["bmsg"] = ("error", "Invoice No zaroori hai."); return False
    if not str(b.get("buyer", "")).strip():
        ss["bmsg"] = ("error", "Buyer (Bill to) ka naam zaroori hai."); return False
    used = bill_numbers(skip_lr=d["lr_no"])
    if _norm_no(b["inv_no"]) in used:
        ss["bmsg"] = ("error", f"Invoice No {b['inv_no']} pehle se LR {used[_norm_no(b['inv_no'])]} ke bill mein hai. Bill save nahi hua.")
        return False
    try:
        lrs = [x for x in (b.get("lrs") or [d["lr_no"]]) if x]
        prev = ((lr_get(d["lr_no"]) or {}).get("bill") or {}).get("lrs") or []
        for o in lrs[1:]:   # pakka karo ki ye LR kisi aur bill mein na ho
            od = lr_get(o) or {}
            bi = od.get("billed_in") or {}
            if od.get("bill") or (bi and _norm_no(bi.get("lr")) != _norm_no(d["lr_no"])):
                ss["bmsg"] = ("error", f"LR {o} pehle se doosre bill ({(od.get('bill') or bi).get('inv_no')}) mein hai. Bill save nahi hua.")
                return False
        nd = dict(d); nd["bill"] = b; nd["billed_in"] = None
        lr_save(nd)
        for o in lrs[1:]:
            od = lr_get(o)
            if od:
                od = dict(od); od["billed_in"] = {"inv_no": b["inv_no"], "lr": d["lr_no"]}; lr_save(od)
        for o in prev:   # bill se hatai gayi LR ka link hatao
            if o not in lrs and _norm_no(o) != _norm_no(d["lr_no"]):
                od = lr_get(o)
                if od and od.get("billed_in"):
                    od = dict(od); od["billed_in"] = None; lr_save(od)
        bill_party_save(b["buyer"], b.get("buyer_addr", ""), b.get("buyer_gstin", ""), b.get("buyer_state", ""), b.get("tax", "NONE"))
        if not b.get("ship_same", True):
            old = bill_parties().get(_pkey(b.get("shipto", "")), {})
            bill_party_save(b.get("shipto", ""), b.get("ship_addr", ""), b.get("ship_gstin", ""), b.get("ship_state", ""), old.get("tax", "NONE"))
        ss["bmsg"] = ("success", f"Bill {b['inv_no']} " + ("(bina LR)" if is_nolr(d) else f"(LR {', '.join(lrs)})") + " save ho gaya.")
        if is_nolr(d):
            ss["_nolr_next"] = d["lr_no"]; ss.pop("b_nolr_new", None)   # agli baar yahi bill chuna rahe
        return True
    except Exception as e:
        ss["bmsg"] = ("error", f"Bill save nahi hua: {e}")
        return False

def open_bill_cb(lr_no):
    bi = (lr_get(lr_no) or {}).get("billed_in") or {}
    if bi.get("lr"):
        lr_no = bi["lr"]   # ye LR kisi aur LR ke bill mein hai - wahi bill kholo
    st.session_state["bill_lr"] = lr_no
    st.session_state["b_for"] = None
    st.session_state["page"] = "🧾 Bill"

def bill_from_form_cb(d):
    """Naya LR page se: LR save karke uska bill kholo."""
    ss = st.session_state
    if not (_norm_no(d.get("lr_no")) in lr_numbers() and _norm_no(ss.get("edit_lr")) == _norm_no(d.get("lr_no"))):
        if not save_current(d):
            return
    open_bill_cb(d["lr_no"])

def _fill_party(prefix):
    """Party ka naam badla to uske yaad rakhe hue address/GSTIN/tax bhar do."""
    ss = st.session_state
    nm = _pkey(ss.get(f"b_{prefix}", ""))
    p = bill_parties().get(nm)
    if p:
        if p.get("name"):
            ss[f"b_{prefix}" if prefix == "buyer" else "b_shipto"] = p["name"]   # Parties list wala sahi naam
        ss[f"b_{prefix}_addr"] = p.get("addr", ""); ss[f"b_{prefix}_gstin"] = p.get("gstin", "")
        if p.get("state") in GST_STATES:
            ss[f"b_{prefix}_state"] = p["state"]
        if prefix == "buyer" and p.get("tax"):
            ss["b_tax"] = tax_mode(p["tax"])

def _lr_gst_into(prefix, gstin):
    """LR mein bhara GSTIN bill mein lagao (state bhi usi se)."""
    g = str(gstin or "").strip().upper()
    if g:
        ss = st.session_state
        ss[f"b_{prefix}_gstin"] = g
        code = state_of(g)[0]
        if code in GST_STATES:
            ss[f"b_{prefix}_state"] = code

def _bill_to_cb(d):
    ss = st.session_state
    ch = ss.get("b_bill_to")
    if ch == "Consignor":
        ss["b_buyer"] = d.get("consignor", "")
    elif ch == "Consignee":
        ss["b_buyer"] = d.get("consignee", "")
    if ch not in ("Consignor", "Consignee"):   # teesri party: naam khud likhein (ya saved party chunein)
        for k_ in ("b_buyer", "b_buyer_addr", "b_buyer_gstin"):
            ss[k_] = ""
        ss["b_tp_pick"] = None
    _fill_party("buyer")
    if ch in ("Consignor", "Consignee"):
        _lr_gst_into("buyer", d.get(ch.lower() + "_gst"))

def _set_line_state(x):
    ss = st.session_state; k = str(x.get("lr_no", ""))
    ss[f"bl_d_{k}"] = str(x.get("descr", "") or ""); ss[f"bl_q_{k}"] = str(x.get("qty", "") or "")
    ss[f"bl_a_{k}"] = str(x.get("amount", "") or "")
    ss[f"bl_r_{k}"] = str(x.get("rate", "") or ""); ss[f"bl_h_{k}"] = str(x.get("hamali", "") or "")
    u = str(x.get("runit") or "").upper()
    if u not in RATE_UNITS:
        m = re.search(r"(MT|KG)\b", str(x.get("qty", "")).upper())
        u = m.group(1) if m else "FIXED"
    ss[f"bl_u_{k}"] = u

def _rate_cb(k):
    """Rate / unit / quantity badla to Amount apne aap: Quantity x Rate."""
    ss = st.session_state
    a = rate_amount(ss.get(f"bl_q_{k}"), ss.get(f"bl_r_{k}"), ss.get(f"bl_u_{k}"))
    if a is not None:
        ss[f"bl_a_{k}"] = f"{a + num(ss.get(f'bl_h_{k}')):.2f}".rstrip("0").rstrip(".")

def _more_cb(d, byno):
    """Bill mein LR jodi/hatayi: nayi LR ki line bharo, dispatch details sab LR se."""
    ss = st.session_state
    lrs = [d["lr_no"]] + [x for x in ss.get("b_more", []) if x in byno]
    for k in lrs:
        if f"bl_d_{k}" not in ss:
            _set_line_state(lr_line(byno[k]))
    uniq = lambda vals: ", ".join(dict.fromkeys(v for v in vals if v))
    ss["b_dn"] = ss["b_disp_doc"] = ", ".join(lrs)
    ss["b_vehicle"] = uniq(byno[k].get("truck", "") for k in lrs)
    ss["b_dest"] = uniq(byno[k].get("to", "") for k in lrs)

def _load_bill_state(d):
    ss = st.session_state
    for k_ in [k_ for k_ in list(ss.keys()) if str(k_).startswith(("bl_d_", "bl_q_", "bl_a_", "bl_r_", "bl_u_", "bl_h_", "bl_show_"))]:
        del ss[k_]   # pichhle bill ki lines saaf
    b = dict(bill_defaults(d)); b.update(d.get("bill") or {})
    comp = state_of(cfg("GSTIN"), HOME_STATE)[0]
    for k in ("inv_no", "bill_to", "buyer", "shipto", "dn", "disp_doc", "through", "dest", "vehicle",
              "ref", "order", "other", "lading", "descr", "hsn", "qty", "amount", "remarks"):
        ss["b_" + k] = str(b.get(k, "") or "")
    for k, dflt in (("inv_date", dt.date.today()), ("dn_date", None)):
        try:
            ss["b_" + k] = dt.date.fromisoformat(str(b.get(k)))
        except ValueError:
            ss["b_" + k] = dflt or dt.date.today()
    ss["b_ship_same"] = bool(b.get("ship_same", True)); ss["b_sign"] = bool(b.get("sign", True))
    if ss["b_bill_to"] not in ("Consignor", "Consignee", "Doosri party"):
        ss["b_bill_to"] = "Consignor"
    for pre in ("buyer", "ship"):
        src = "buyer" if pre == "buyer" else "ship"
        ss[f"b_{pre}_addr"] = str(b.get(f"{src}_addr", "") or "")
        ss[f"b_{pre}_gstin"] = str(b.get(f"{src}_gstin", "") or "")
        ss[f"b_{pre}_state"] = b.get(f"{src}_state") if b.get(f"{src}_state") in GST_STATES else comp
    ss["b_tax"] = tax_mode(b.get("tax"))
    ls = bill_lines(d, b)
    ss["b_more"] = [str(x.get("lr_no")) for x in ls[1:] if x.get("lr_no")]
    for x in ls:
        _set_line_state(x)
    if not d.get("bill"):   # naya bill: party master se details, GSTIN LR se
        _fill_party("buyer")
        if ss["b_bill_to"] in ("Consignor", "Consignee"):
            _lr_gst_into("buyer", d.get(ss["b_bill_to"].lower() + "_gst"))
        p = bill_parties().get(_pkey(ss["b_shipto"]))
        if p:
            ss["b_ship_addr"] = p.get("addr", ""); ss["b_ship_gstin"] = p.get("gstin", "")
            if p.get("state") in GST_STATES:
                ss["b_ship_state"] = p["state"]
        _lr_gst_into("ship", d.get("consignee_gst"))
    ss["b_for"] = d["lr_no"]

def _gst_state_cb(prefix):
    ss = st.session_state
    g = str(ss.get(f"b_{prefix}_gstin", "")).strip().upper()
    ss[f"b_{prefix}_gstin"] = g
    code = state_of(g)[0]
    if code in GST_STATES:
        ss[f"b_{prefix}_state"] = code

def _tp_pick_cb():
    """Teesri party: saved party chuni to naam/address/GSTIN bhar do."""
    ss = st.session_state
    if ss.get("b_tp_pick"):
        ss["b_buyer"] = ss["b_tp_pick"]; _fill_party("buyer")

def _pn_list():
    try:
        return sorted({(p.get("name") or "").strip() for p in bill_parties().values() if (p.get("name") or "").strip()}, key=str.upper)
    except Exception:
        return []

B_MODE_LR, B_MODE_NOLR = "🚚 LR se bill", "📝 Bina LR ka bill (sirf Invoice)"

def _nolr_new_cb():
    st.session_state["b_nolr_new"] = NOLR_PRE + dt.datetime.now().strftime("%Y%m%d%H%M%S%f")
    st.session_state["b_nolr_pick"] = "__new__"; st.session_state["b_for"] = None

def bill_page():
    ss = st.session_state
    try:
        rows_all = lr_all(True)
    except Exception as e:
        st.error(f"Saved LR nahi mil paye: {e}"); return
    nl = {r["lr_no"]: r for r in rows_all if is_nolr(r)}
    if ss.get("bill_lr") in nl:   # Saved Bills se bina LR wala bill khola
        ss["b_mode"] = B_MODE_NOLR; ss["b_nolr_pick"] = ss["bill_lr"]; ss["bill_lr"] = None; ss["b_for"] = None
    st.radio("Bill kaise banayein?", [B_MODE_LR, B_MODE_NOLR], key="b_mode", horizontal=True,
             help="Kuch party ko LR nahi chahiye, sirf invoice - unke liye 'Bina LR ka bill' chunein.")
    if ss.get("b_mode") == B_MODE_NOLR:
        return _nolr_bill_page(nl)
    rows = [r for r in rows_all if not is_nolr(r)]
    if not rows:
        st.info("Pehle LR save karein, phir uska bill yahan banega. Bina LR ka bill banana ho to upar '📝 Bina LR ka bill' chunein."); return
    nos = [r["lr_no"] for r in rows]
    want = ss.get("bill_lr")
    if want in nos:
        ss["b_pick"] = want; ss["bill_lr"] = None
    if ss.get("b_pick") not in nos:
        ss["b_pick"] = nos[0]
    byno = {r["lr_no"]: r for r in rows}
    st.selectbox("Kis LR ka bill?", nos, key="b_pick",
                 format_func=lambda n: f"{n} | {byno[n]['consignor']} → {byno[n]['consignee']} | Rs {lr_money(byno[n])[2]:g}"
                                       + ("  ✅ Bill: " + str(byno[n]['bill'].get('inv_no')) if byno[n].get('bill') else "")
                                       + ("  🔗 Bill: " + str(byno[n]['billed_in'].get('inv_no')) if byno[n].get('billed_in') else ""))
    d = byno[ss["b_pick"]]
    bi = d.get("billed_in") or {}
    if bi.get("lr") in byno:
        st.info(f"LR {d['lr_no']} pehle se bill {bi.get('inv_no')} mein hai (LR {bi['lr']} ke saath).")
        st.button(f"🧾 Bill {bi.get('inv_no')} kholein", type="primary", on_click=open_bill_cb, args=(bi["lr"],))
        return
    _bill_body(d, rows, byno)

def _nolr_bill_page(nl):
    """Bina LR ka bill: party aur lines khud bharein."""
    ss = st.session_state
    opts = ["__new__"] + sorted(nl, key=lambda k: str((nl[k].get("bill") or {}).get("inv_date", "")), reverse=True)
    if ss.get("_nolr_next") in opts:   # abhi save hua bill hi chuna rahe
        ss["b_nolr_pick"] = ss.pop("_nolr_next")
    if ss.get("b_nolr_pick") not in opts:
        ss["b_nolr_pick"] = "__new__"
    if ss["b_nolr_pick"] == "__new__" and not ss.get("b_nolr_new"):
        ss["b_nolr_new"] = NOLR_PRE + dt.datetime.now().strftime("%Y%m%d%H%M%S%f")
    def _lab(k):
        if k == "__new__":
            return "➕ Naya bill (bina LR)"
        b_ = nl[k].get("bill") or {}
        return f"{b_.get('inv_no', '')} | {b_.get('buyer', '')} | {b_.get('inv_date', '')}"
    c1, c2 = st.columns([3, 1])
    c1.selectbox("Kaunsa bill?", opts, key="b_nolr_pick", format_func=_lab)
    c2.button("➕ Naya", use_container_width=True, on_click=_nolr_new_cb, key="b_nolr_newbtn")
    k = ss["b_nolr_pick"]
    if k == "__new__":
        d = {kk: "" for kk in KEYS}
        d.update({"lr_no": ss["b_nolr_new"], "no_lr": True, "items": [], "date": str(dt.date.today()), "sign": True})
    else:
        d = nl[k]
    _bill_body(d, [], {d["lr_no"]: d})

def _bill_body(d, rows, byno):
    ss = st.session_state
    nolr = is_nolr(d)
    if ss.get("b_for") != d["lr_no"] or "b_inv_no" not in ss:   # doosre page se laute to bhi bill dobara bharo
        _load_bill_state(d)
    if d.get("bill"):
        st.caption(f"Is LR ka bill {d['bill'].get('inv_no')} pehle se bana hai - badlaav karke dobara save/download kar sakte hain.")
    # kai LR ka ek bill: wahi LR jinka apna bill nahi hai aur jo kisi aur bill mein nahi judi
    def _free(r):
        if r["lr_no"] == d["lr_no"] or r.get("bill"):
            return False
        bi_ = r.get("billed_in") or {}
        return not bi_ or _norm_no(bi_.get("lr")) == _norm_no(d["lr_no"])
    free = [] if nolr else [r["lr_no"] for r in rows if _free(r)]
    ss["b_more"] = [x for x in ss.get("b_more", []) if x in free]
    st.multiselect("➕ Is bill mein aur LR jodein (ek se zyada LR ka ek bill)", free, key="b_more", on_change=_more_cb, args=(d, byno),
                   format_func=lambda n: f"{n} | {fmt_d(byno[n]['date'])} | {byno[n]['consignor']} → {byno[n]['consignee']} | Rs {lr_money(byno[n])[2]:g}")
    lrs = [d["lr_no"]] + list(ss.get("b_more", []))
    for k in lrs:
        if f"bl_d_{k}" not in ss:
            _set_line_state(lr_line(byno[k]))

    c1, c2 = st.columns(2)
    c1.text_input("Invoice No.", key="b_inv_no")
    c2.date_input("Bill Date", key="b_inv_date", format="DD-MM-YYYY")
    used = bill_numbers(skip_lr=d["lr_no"], rows=rows)
    if _norm_no(ss["b_inv_no"]) in used:
        st.warning(f"⚠️ Invoice No {ss['b_inv_no']} pehle se LR {used[_norm_no(ss['b_inv_no'])]} ke bill mein hai! Doosra number daalein.")

    st.markdown("**Buyer (Bill to)**")
    if nolr:
        ss["b_bill_to"] = 'Doosri party'
    else:
        st.radio("Bill kiske naam?", ["Consignor", "Consignee", "Doosri party"], key="b_bill_to", format_func=lambda o: "Teesri party (naam likhein)" if o in ("Doosri party", "Third Party") else o, horizontal=True,
                 on_change=_bill_to_cb, args=(d,))
    if st.session_state.get("b_bill_to") in ("Doosri party", "Third Party") and _pn_list():
        st.selectbox("📋 Saved party chunein (ya neeche naya naam likhein)", _pn_list(), index=None, key="b_tp_pick",
                     placeholder="Naam type karke dhoondhein", on_change=_tp_pick_cb)
    st.text_input("Party ka naam", key="b_buyer", on_change=_fill_party, args=("buyer",))
    st.text_area("Address", key="b_buyer_addr", height=80, placeholder="Address (har line alag)")
    g1, g2 = st.columns(2)
    g1.text_input("GSTIN", key="b_buyer_gstin", on_change=_gst_state_cb, args=("buyer",))
    g2.selectbox("State", list(GST_STATES), key="b_buyer_state", format_func=lambda k: f"{GST_STATES[k]} ({k})")

    st.checkbox("Consignee (Ship to) bhi yahi party hai", key="b_ship_same")
    if not ss["b_ship_same"]:
        st.markdown("**Consignee (Ship to)**")
        st.text_input("Ship to - naam", key="b_shipto", on_change=_fill_party, args=("ship",))
        st.text_area("Ship to - address", key="b_ship_addr", height=80)
        s1, s2 = st.columns(2)
        s1.text_input("Ship to - GSTIN", key="b_ship_gstin", on_change=_gst_state_cb, args=("ship",))
        s2.selectbox("Ship to - State", list(GST_STATES), key="b_ship_state", format_func=lambda k: f"{GST_STATES[k]} ({k})")

    st.markdown(f"**Bill ki lines** ({len(lrs)} LR)")
    for i, k in enumerate(lrs):
        if f"bl_u_{k}" not in ss:
            ss[f"bl_u_{k}"] = "FIXED"
        l0, l2, l4, l5, l6, l3 = st.columns([1.1, 1.2, 1, 1.1, 1, 1.3])
        l0.text_input("LR No." if not nolr else "Line", value=k if not nolr else str(i + 1), disabled=True, key=f"bl_show_{k}")
        l2.text_input("Quantity", key=f"bl_q_{k}", on_change=_rate_cb, args=(k,))
        l4.text_input("Rate Rs.", key=f"bl_r_{k}", on_change=_rate_cb, args=(k,), placeholder="jaise 850",
                      help="Rate daalte hi Amount apne aap ban jaata hai (Quantity x Rate). Amount haath se bhi badal sakte hain.")
        l5.selectbox("Rate kis par", list(RATE_UNITS), key=f"bl_u_{k}", format_func=RATE_UNITS.get, on_change=_rate_cb, args=(k,))
        l6.text_input("Hamali Rs.", key=f"bl_h_{k}", on_change=_rate_cb, args=(k,), help="Amount mein jud jaata hai. Rate khaali ho to Amount haath se theek karein.")
        l3.text_input("Amount Rs.", key=f"bl_a_{k}")
        st.text_area(f"Description (LR {k})" if not nolr else "Description (kya kaam / saamaan, kahan se kahan)", key=f"bl_d_{k}", height=72)
    st.text_input("HSN/SAC", key="b_hsn")
    st.text_input("Remarks (bill par chhapega, na ho to khaali)", key="b_remarks")
    st.radio("GST", list(TAX_OPTS), key="b_tax", format_func=lambda k: TAX_OPTS[k], horizontal=True,
             help="GST: bill par RCM 5% ki tax table chhapegi (total mein nahi judta). Non GST: tax ka kuch nahi chhapega.")

    with st.expander("Dispatch details (LR se apne aap bhare hain)"):
        e1, e2 = st.columns(2)
        e1.text_input("Delivery Note", key="b_dn"); e2.date_input("Delivery Note Date", key="b_dn_date", format="DD-MM-YYYY")
        e1.text_input("Dispatch Doc No.", key="b_disp_doc"); e2.text_input("Dispatched through", key="b_through")
        e1.text_input("Destination", key="b_dest"); e2.text_input("Motor Vehicle No.", key="b_vehicle")
        e1.text_input("Reference No. & Date", key="b_ref"); e2.text_input("Other References", key="b_other")
        e1.text_input("Buyer's Order No.", key="b_order"); e2.text_input("Bill of Lading/LR-RR No.", key="b_lading")
    st.checkbox("✍️ Digital signature lagayein", key="b_sign")

    b = {k: ss["b_" + k] for k in ("inv_no", "bill_to", "buyer", "buyer_addr", "buyer_gstin", "buyer_state", "ship_same",
                                    "shipto", "ship_addr", "ship_gstin", "ship_state", "dn", "disp_doc", "through", "dest",
                                    "vehicle", "ref", "order", "other", "lading", "hsn", "tax", "sign", "remarks")}
    b["lines"] = [{"lr_no": k, "descr": re.sub(r"\s*\n\s*", " ", str(ss.get(f"bl_d_{k}", ""))).strip(), "qty": str(ss.get(f"bl_q_{k}", "")).strip(),
                   "rate": str(ss.get(f"bl_r_{k}", "")).strip(), "runit": ss.get(f"bl_u_{k}", "FIXED"),
                   "hamali": str(ss.get(f"bl_h_{k}", "")).strip(),
                   "amount": str(ss.get(f"bl_a_{k}", "")).strip()} for k in lrs]
    b["rate"], b["runit"], b["hamali"] = b["lines"][0]["rate"], b["lines"][0]["runit"], b["lines"][0]["hamali"]
    b["lrs"] = lrs
    b["descr"] = b["lines"][0]["descr"]
    b["qty"] = b["lines"][0]["qty"] if len(lrs) == 1 else qty_total(b["lines"])
    tot_ = round(sum(num(x["amount"]) for x in b["lines"]), 2)
    b["amount"] = f"{tot_:g}" if tot_ else ""
    b["inv_no"] = str(b["inv_no"]).strip()
    b["inv_date"] = str(ss["b_inv_date"]); b["dn_date"] = str(ss["b_dn_date"])
    rate, igst, taxable, tax, grand = tax_calc(b)
    msg = f"**Taxable: Rs {inr(taxable)}**"
    if b["tax"] != "NONE":
        msg += f"  |  {'IGST' if igst else 'CGST+SGST'} {rate:g}%: Rs {inr(tax)}" + ("  (RCM - total mein nahi juda)" if b["tax"].startswith("RCM") else "")
    st.write(msg + f"  |  **Bill Total: Rs {inr(grand)}**")

    pdf = make_bill_pdf(d, b)
    k1, k2 = st.columns(2)
    k1.button("💾 Save + 🧾 Bill PDF", use_container_width=True, type="primary", key="go_billpdf", on_click=_defer_cb, args=("go_billpdf",))
    _run_defer("go_billpdf", save_bill, (d, b, True), dl=(pdf, bill_pdf_name(d, b)))
    k2.button("💾 Save + 🖨️ Print", use_container_width=True, key="go_billprint", on_click=_defer_cb, args=("go_billprint",))
    _run_defer("go_billprint", save_bill_print_cb, (d, b))
    if ss.pop("do_print_bill", False):
        st.caption("Bill save ho gaya. Print window na khule (mobile par) to ye button dabayein:")
        print_button(pdf, "🖨️ Bill Print karein", "pbill", auto=True)
    if "bmsg" in ss:
        kind, txt = ss.pop("bmsg")
        getattr(st, kind)(txt)
    with st.expander("👁️ Bill ka preview"):
        try:
            st.image(pdf_to_png(pdf), use_container_width=True)
        except Exception as e:
            st.caption(f"Preview nahi bana: {e}")



# ---------- PARTIES: naam, GSTIN, address ek baar - LR aur Bill dono mein apne aap ----------
def _pt_load_cb():
    ss = st.session_state
    k = ss.get("pt_pick")
    p = bill_parties().get(k) if k and k != "__new__" else None
    ss["pt_name"] = (p or {}).get("name", ""); ss["pt_gstin"] = (p or {}).get("gstin", "")
    ss["pt_addr"] = (p or {}).get("addr", ""); ss["pt_tax"] = tax_mode((p or {}).get("tax"))

def _pt_save_cb():
    ss = st.session_state
    nm = str(ss.get("pt_name", "")).strip()
    g = re.sub(r"\s+", "", str(ss.get("pt_gstin", ""))).upper()
    if not nm:
        ss["ptmsg"] = ("error", "Party ka naam zaroori hai."); return
    if g and not GSTIN_RE.match(g):
        ss["ptmsg"] = ("error", f"GSTIN {g} sahi nahi lag raha (15 akshar, jaise 29AAACJ7097D1ZQ)."); return
    old = ss.get("pt_pick")
    try:
        if old and old not in ("__new__", _pkey(nm)):   # naam badla
            bill_party_delete(old)
        code = state_of(g)[0]
        prev = bill_parties().get(_pkey(nm), {})
        bill_party_save(nm, str(ss.get("pt_addr", "")).strip(), g, code if code in GST_STATES else prev.get("state", ""), ss.get("pt_tax", "NONE"))
        ss["ptmsg"] = ("success", f"Party '{nm}' save ho gayi. Ab LR aur Bill mein iska GSTIN/address apne aap aayega.")
        ss["pt_pick"] = _pkey(nm)
    except Exception as e:
        ss["ptmsg"] = ("error", f"Save nahi hua: {e}")


def parties_page():
    import pandas as pd
    ss = st.session_state
    st.subheader("🏢 Parties (Consignor / Consignee / Bill wali party)")
    st.caption("Party ka naam, GSTIN aur address yahan ek baar daalein. LR form mein naam likhte hi GSTIN, aur Bill mein address + GSTIN apne aap aa jaayega. "
               "LR ya Bill save karne par bhi party yahan apne aap jud jaati hai.")
    try:
        parties = bill_parties()
    except Exception as e:
        st.error(f"Parties nahi mil payi: {e}"); return
    keys = sorted(parties, key=lambda k: parties[k].get("name", k))
    q = st.text_input("🔍 Party dhoondhein", key="pt_q").strip().lower()
    shown = [k for k in keys if not q or q in (parties[k].get("name", "") + " " + parties[k].get("gstin", "")).lower()]
    if shown:
        pick_table(pd.DataFrame([{"Party": parties[k].get("name", k), "GSTIN": parties[k].get("gstin", ""),
                                    "State": GST_STATES.get(parties[k].get("state", ""), ""),
                                    "Address": str(parties[k].get("addr", "")).replace("\n", ", "),
                                    "Bill GST": TAX_OPTS.get(tax_mode(parties[k].get("tax")), "")} for k in shown]), [A_party(k) for k in shown], "tb1")
        st.caption(CLICK)
    st.write(f"**{len(keys)} party**")
    opts = ["__new__"] + keys
    if ss.get("pt_pick") not in opts:
        ss["pt_pick"] = "__new__"; _pt_load_cb()
    for k_ in ("pt_name", "pt_gstin", "pt_addr"):
        ss.setdefault(k_, "")
    ss.setdefault("pt_tax", "NONE")
    st.selectbox("Nayi party jodein ya purani badlein", opts, key="pt_pick", on_change=_pt_load_cb,
                 format_func=lambda k: "➕ Nayi party" if k == "__new__" else f"✏️ {parties[k].get('name', k)}")
    with st.form("pt_form"):
        a, b = st.columns(2)
        a.text_input("Party ka naam", key="pt_name")
        b.text_input("GSTIN", key="pt_gstin", placeholder="na ho to khaali")
        st.text_area("Address (bill par chhapega)", key="pt_addr", height=80)
        st.radio("Bill mein GST", list(TAX_OPTS), key="pt_tax", format_func=lambda k: TAX_OPTS[k], horizontal=True)
        st.form_submit_button("💾 Party save karein", type="primary", use_container_width=True, on_click=_pt_save_cb)
    if ss.get("pt_pick") not in (None, "__new__"):
        delete_ui("party", ss["pt_pick"], f"Party {parties[ss['pt_pick']].get('name', '')}")
    if "ptmsg" in ss:
        kind, txt = ss.pop("ptmsg"); getattr(st, kind)(txt)

# ---------- LR REGISTER (form se entry + software ki LR -> professional Excel) ----------
REG_KEY = "__LR_REGISTER__"

def reg_manual():
    try:
        return json.loads(kv_get(REG_KEY) or "[]")
    except Exception:
        return []

def reg_manual_save(rows):
    kv_set(REG_KEY, json.dumps(rows, ensure_ascii=False))

def reg_rows(include_saved=True):
    """Register ki saari lines: haath se jodi hui + software mein bani LR (ek LR do baar nahi)."""
    out, seen = [], set()
    if include_saved:
        try:
            for x in lr_all():
                out.append({"date": str(x.get("date", "")), "lr_no": x["lr_no"], "consignor": x.get("consignor", ""),
                            "consignee": x.get("consignee", ""), "frm": x.get("frm", ""), "to": x.get("to", ""),
                            "truck": x.get("truck", ""), "src": "Software"})
                seen.add(_norm_no(x["lr_no"]))
        except Exception:
            pass
    for i, m in enumerate(reg_manual()):
        if _norm_no(m.get("lr_no")) in seen:
            continue
        out.append(dict(m, src="Form", idx=i)); seen.add(_norm_no(m.get("lr_no")))
    def k(r):
        try:
            return (dt.date.fromisoformat(r["date"]), r["lr_no"])
        except ValueError:
            return (dt.date.max, r["lr_no"])
    return sorted(out, key=k)

def _xl_wrap_row(ws, r, cols_widths, base=18):
    """Lambe naam (jaise ek se zyada Consignor) agli line mein aa jaayein: wrap + row ki oonchai badhao."""
    import textwrap
    from openpyxl.styles import Alignment
    lines = 1
    for col, w in cols_widths:
        c = ws.cell(r, col)
        txt = str(c.value or "")
        if not txt:
            continue
        c.alignment = Alignment(horizontal=c.alignment.horizontal, vertical="center", wrap_text=True, indent=c.alignment.indent)
        cpl = max(4, int(w * 1.05) - 2)   # Arial 10 mein lagbhag itne akshar ek line mein
        n = sum(max(1, len(textwrap.wrap(part, cpl))) for part in txt.split("\n"))
        lines = max(lines, n)
    ws.row_dimensions[r].height = max(base, 13.5 * lines + 4)

def reg_xlsx(rows, period=""):
    """LR Register ki professional Excel (company naam, address, GSTIN ke saath)."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
    from openpyxl.worksheet.datavalidation import DataValidation
    ORANGE, BLUE, BAND = "E65100", "0D47A1", "F7F9FC"
    thin = Side(style="thin", color="9E9E9E"); box = Border(left=thin, right=thin, top=thin, bottom=thin)
    F = lambda **k: Font(name="Arial", **k)
    wb = Workbook(); ws = wb.active; ws.title = "LR Register"
    HEADS = ["SN", "Date", "LR Number", "Name of Consignor", "Name of Consignee", "From", "To", "Truck Number"]
    KEYS_ = [None, "date", "lr_no", "consignor", "consignee", "frm", "to", "truck"]
    COLS = "ABCDEFGH"; LC = COLS[len(HEADS) - 1]; CENTER = (1, 2, 3, 8)
    for col, w in zip(COLS, (6, 12, 12, 32, 32, 16, 16, 15)):
        ws.column_dimensions[col].width = w
    def band(row, text, size, color, bold=True, fill=None, h=None):
        ws.merge_cells(f"A{row}:{LC}{row}"); c = ws[f"A{row}"]; c.value = text
        c.font = F(size=size, bold=bold, color=color); c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        if fill:
            for col in COLS:
                ws[f"{col}{row}"].fill = PatternFill("solid", fgColor=fill)
        if h:
            ws.row_dimensions[row].height = h
    band(1, comp_full().upper(), 18, ORANGE, h=30)
    band(2, cfg("COMPANY_ADDRESS").replace("\n", ", "), 10, "333333", bold=False, h=16)
    info = [x for x in (f"GSTIN: {cfg('GSTIN')}" if cfg("GSTIN") else "", f"Mob: {cfg('MOBILES')}" if cfg("MOBILES") else "", cfg("EMAIL")) if x]
    band(3, "     |     ".join(info), 9.5, "333333", bold=False, h=16)
    band(4, "LR REGISTER" + (f"   ({period})" if period else ""), 13, "FFFFFF", fill=BLUE, h=24)
    ws.row_dimensions[5].height = 6
    HDR, FIRST = 6, 7
    for i, h in enumerate(HEADS):
        c = ws.cell(HDR, i + 1, h)
        c.font = F(size=10.5, bold=True, color="FFFFFF"); c.fill = PatternFill("solid", fgColor=ORANGE)
        c.alignment = Alignment(horizontal="center", vertical="center"); c.border = box
    ws.row_dimensions[HDR].height = 22
    extra = 50   # aage haath se likhne ke liye khaali lines
    LAST = FIRST + len(rows) + extra - 1
    for n in range(len(rows) + extra):
        r = FIRST + n
        if n < len(rows):
            x = rows[n]
            ws.cell(r, 1, n + 1)
            try:
                ws.cell(r, 2, dt.date.fromisoformat(str(x.get("date"))))
            except ValueError:
                ws.cell(r, 2, str(x.get("date") or ""))
            for col in range(3, len(HEADS) + 1):
                ws.cell(r, col, str(x.get(KEYS_[col - 1]) or ""))
        else:
            ws.cell(r, 1, f'=IF(C{r}="","",MAX($A${FIRST}:A{r - 1})+1)')
        for col in range(1, len(HEADS) + 1):
            c = ws.cell(r, col); c.border = box; c.font = F(size=10)
            c.alignment = Alignment(horizontal="center" if col in CENTER else "left", vertical="center", indent=0 if col in CENTER else 1)
            if n % 2:
                c.fill = PatternFill("solid", fgColor=BAND)
            if col >= 3:
                c.number_format = "@"
        ws.cell(r, 2).number_format = "dd-mm-yyyy"
        ws.row_dimensions[r].height = 18
        if n < len(rows):
            _xl_wrap_row(ws, r, [(4, 32), (5, 32), (6, 16), (7, 16), (8, 15)])
    dv = DataValidation(type="date", operator="greaterThan", formula1="DATE(2000,1,1)", allow_blank=True, showErrorMessage=True,
                        errorTitle="Date galat hai", error="Date dd-mm-yyyy mein likhein, jaise 10-12-2026")
    ws.add_data_validation(dv); dv.add(f"B{FIRST}:B{LAST}")
    ws.freeze_panes = f"A{FIRST}"; ws.auto_filter.ref = f"A{HDR}:{LC}{LAST}"
    ws.print_title_rows = f"{HDR}:{HDR}"; ws.print_area = f"A1:{LC}{LAST}"
    ws.page_setup.orientation = "landscape"; ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1; ws.page_setup.fitToHeight = 0; ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_options.horizontalCentered = True
    ws.page_margins.left = ws.page_margins.right = 0.4; ws.page_margins.top = 0.5; ws.page_margins.bottom = 0.6
    ws.oddFooter.center.text = "Page &P of &N"; ws.oddFooter.right.text = cfg("COMPANY_NAME"); ws.oddFooter.right.size = 8
    ws.sheet_view.showGridLines = False
    buf = io.BytesIO(); wb.save(buf)
    return buf.getvalue()

def _reg_add_cb():
    ss = st.session_state
    no = str(ss.get("rg_lr", "")).strip()
    if not no:
        ss["rgmsg"] = ("error", "LR Number zaroori hai."); return
    if not (str(ss.get("rg_cnor", "")).strip() or str(ss.get("rg_cnee", "")).strip()):
        ss["rgmsg"] = ("error", "Consignor ya Consignee ka naam daalein."); return
    if any(_norm_no(r["lr_no"]) == _norm_no(no) and (ss.get("rg_edit") is None or r.get("idx") != ss["rg_edit"]) for r in reg_rows(True)):
        ss["rgmsg"] = ("error", f"LR {no} pehle se register mein hai. Dobara nahi joda."); return
    rows = reg_manual()
    _reg_put(rows, {"date": str(ss["rg_date"]), "lr_no": no, "consignor": str(ss.get("rg_cnor", "")).strip(),
                 "consignee": str(ss.get("rg_cnee", "")).strip(), "frm": str(ss.get("rg_frm", "")).strip(),
                 "to": str(ss.get("rg_place_to", "")).strip(), "truck": str(ss.get("rg_truck", "")).strip().upper()})
    try:
        reg_manual_save(rows)
        ss["rgmsg"] = ("success", f"LR {no} " + ("badal di gayi." if ss.get("rg_edit") is not None else "register mein jud gayi."))
        ss["rg_edit"] = None
        for k in ("rg_lr", "rg_cnor", "rg_cnee", "rg_frm", "rg_place_to", "rg_truck"):
            ss[k] = ""
    except Exception as e:
        ss["rgmsg"] = ("error", f"Save nahi hua: {e}")


def register_page():
    ss = st.session_state
    st.subheader("📒 LR Register")
    st.caption("Software mein bani LR apne aap register mein aati hain. Bahar (haath se) bani LR neeche form se jodein.")
    ss.setdefault("rg_date", dt.date.today())
    with st.form("rg_form"):
        a, b = st.columns(2)
        a.date_input("Date", key="rg_date", format="DD-MM-YYYY")
        b.text_input("LR Number", key="rg_lr")
        a.text_input("Name of Consignor", key="rg_cnor")
        b.text_input("Name of Consignee", key="rg_cnee")
        a.text_input("From", key="rg_frm")
        b.text_input("To", key="rg_place_to")
        a.text_input("Truck Number", key="rg_truck")
        st.form_submit_button("💾 Badlav save karein" if ss.get("rg_edit") is not None else "➕ Register mein jodein", type="primary", use_container_width=True, on_click=_reg_add_cb)
    if "rgmsg" in ss:
        kind, txt = ss.pop("rgmsg"); getattr(st, kind)(txt)

    rows_all = reg_rows(st.checkbox("Software mein bani LR bhi register mein dikhayein", value=True, key="rg_inc"))
    dates = []
    for r in rows_all:
        try:
            dates.append(dt.date.fromisoformat(r["date"]))
        except ValueError:
            pass
    f1, f2 = st.columns(2)
    d_from = f1.date_input("Kab se", value=min(dates) if dates else dt.date.today(), format="DD-MM-YYYY", key="rg_from")
    d_to = f2.date_input("Kab tak", value=max(dates + [dt.date.today()]), format="DD-MM-YYYY", key="rg_to")
    def inrange(r):
        try:
            return d_from <= dt.date.fromisoformat(r["date"]) <= d_to
        except ValueError:
            return True
    rows = [r for r in rows_all if inrange(r)]
    st.write(f"**{len(rows)} LR**  ({d_from.strftime('%d-%m-%Y')} se {d_to.strftime('%d-%m-%Y')})")
    if rows:
        import pandas as pd
        pick_table(pd.DataFrame([{"SN": i + 1, "Date": fmt_d(r["date"]), "LR Number": r["lr_no"], "Name of Consignor": r["consignor"],
                                    "Name of Consignee": r["consignee"], "From": r.get("frm", ""), "To": r.get("to", ""),
                                    "Truck Number": r["truck"], "Kahan se": r["src"]}
                                   for i, r in enumerate(rows)]), A_regs(rows), "tb2")
        st.caption(CLICK)
    period = f"{d_from.strftime('%d-%m-%Y')} to {d_to.strftime('%d-%m-%Y')}" if rows else ""
    st.download_button("📥 Excel Register download karein", reg_xlsx(rows, period),
                       file_name=f"LR_Register_{d_from.strftime('%d-%m-%Y')}_to_{d_to.strftime('%d-%m-%Y')}.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       type="primary", use_container_width=True)
    rk_reg_pdf(rows, period)

def saved_bills_page():
    ss = st.session_state
    st.subheader("🗂️ Saved Bills")
    try:
        rows = [r for r in lr_all(True) if (r.get("bill") or {}).get("inv_no")]
    except Exception as e:
        st.error(f"Bills nahi mil paye: {e}"); return
    if not rows:
        st.info("Abhi koi bill save nahi hua. LR ka bill '🧾 Bill' section se banayein."); return
    def bdate(r):
        try:
            return dt.date.fromisoformat(str(r["bill"].get("inv_date")))
        except ValueError:
            return None
    q = st.text_input("🔍 Dhoondhein (Invoice No / Party / GSTIN / LR No / Truck)", key="sb_q").strip().lower()
    ds = [x for x in (bdate(r) for r in rows) if x]
    f1, f2 = st.columns(2)
    d_from = f1.date_input("Kab se", value=min(ds) if ds else dt.date.today(), format="DD-MM-YYYY", key="sb_from")
    d_to = f2.date_input("Kab tak", value=max(ds + [dt.date.today()]), format="DD-MM-YYYY", key="sb_to")
    def keep(r):
        b = r["bill"]; dd = bdate(r)
        if dd and not (d_from <= dd <= d_to):
            return False
        hay = " ".join(str(x) for x in (b.get("inv_no"), b.get("buyer"), b.get("buyer_gstin"), r["lr_no"], " ".join(b.get("lrs") or []), b.get("vehicle"), r.get("truck"))).lower()
        return q in hay if q else True
    shown = sorted([r for r in rows if keep(r)], key=lambda r: (bdate(r) or dt.date.min, str(r["bill"].get("inv_no"))), reverse=True)
    tot_t = tot_g = 0.0
    table = []
    for r in shown:
        b = r["bill"]; rate, igst, taxable, tax, grand = tax_calc(b)
        tot_t += taxable; tot_g += grand
        table.append({"Invoice No": b.get("inv_no"), "Date": fmt_d(b.get("inv_date")), "LR No": "Bina LR" if is_nolr(r) else ", ".join(b.get("lrs") or [r["lr_no"]]),
                      "Party (Bill to)": b.get("buyer"), "GSTIN": b.get("buyer_gstin", ""),
                      "GST": TAX_OPTS.get(tax_mode(b.get("tax")), ""), "Amount": inr(taxable),
                      "Tax (RCM)": inr(tax) if tax else "", "Bill Total": inr(grand)})
    st.write(f"**{len(shown)} bill**  |  Amount: Rs {inr(tot_t)}  |  Bill Total: Rs {inr(tot_g)}")
    if not shown:
        st.info("In filters mein koi bill nahi mila."); return
    import pandas as pd
    pick_table(pd.DataFrame(table), [A_bill(r) for r in shown], "tb3")
    st.caption(CLICK)
    idx = st.selectbox("Bill chunein", range(len(shown)), key="sb_pick",
                       format_func=lambda i: f"{shown[i]['bill'].get('inv_no')} | {shown[i]['bill'].get('buyer')} | LR {shown[i]['lr_no']} | Rs {table[i]['Bill Total']}")
    r = shown[idx]; b = r["bill"]
    try:
        pdf = make_bill_pdf(r, b)
    except Exception as e:
        st.error(f"Bill PDF nahi bani: {e}"); return
    c1, c2 = st.columns(2)
    c1.button("✏️ Bill kholein / badlein", type="primary", use_container_width=True, on_click=open_bill_cb, args=(r["lr_no"],))
    c2.download_button("📄 Bill PDF download", pdf, file_name=bill_pdf_name(r, b), mime="application/pdf", use_container_width=True)
    delete_ui("bill", r["lr_no"], f"Bill {b.get('inv_no', '')}", "Sirf bill hatega, LR saved rahenge.")
    p1, p2 = st.columns(2)
    with p1:
        print_button(pdf, f"🖨️ Bill {b.get('inv_no', '')} Print", "sbp")
    with p2:
        try:
            print_button(make_pdf(r), f"🖨️ LR {r['lr_no']} Print", "sbl")
        except Exception:
            pass
    with st.expander("👁️ Bill ka preview"):
        try:
            st.image(pdf_to_png(pdf), use_container_width=True)
        except Exception as e:
            st.caption(f"Preview nahi bana: {e}")

# ---------- REPORTS: din-wise / mahine-wise LR report (screen + Excel) ----------
def _lr_date(r):
    try:
        return dt.date.fromisoformat(str(r.get("date")))
    except ValueError:
        return None

def report_data(d_from, d_to):
    rows = []
    for r in lr_all():
        dd = _lr_date(r)
        if dd and d_from <= dd <= d_to:
            rows.append(r)
    return sorted(rows, key=lambda r: (_lr_date(r), str(r["lr_no"])))

def _months(d_from, d_to):
    out, y, m = [], d_from.year, d_from.month
    while (y, m) <= (d_to.year, d_to.month):
        out.append(dt.date(y, m, 1)); m += 1
        if m == 13:
            y, m = y + 1, 1
    return out

def report_xlsx(rows, d_from, d_to):
    """3 sheet: Day-wise, Month-wise (dono formulas se LR Details par), aur LR Details."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
    ORANGE, BLUE, BAND, TOT = "E65100", "0D47A1", "F7F9FC", "FFF3E0"
    thin = Side(style="thin", color="9E9E9E"); box = Border(left=thin, right=thin, top=thin, bottom=thin)
    F = lambda **k: Font(name="Arial", **k)
    MONEY = '#,##0.00;-#,##0.00;"-"'; CNT = '0;-0;"-"'
    period = f"{d_from.strftime('%d-%m-%Y')} to {d_to.strftime('%d-%m-%Y')}"
    wb = Workbook()

    def header(ws, title, ncol, widths):
        cols = [chr(65 + i) for i in range(ncol)]; lc = cols[-1]
        for col, w in zip(cols, widths):
            ws.column_dimensions[col].width = w
        def band(row, text, size, color, bold=True, fill=None, h=None):
            ws.merge_cells(f"A{row}:{lc}{row}"); c = ws[f"A{row}"]; c.value = text
            c.font = F(size=size, bold=bold, color=color); c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            if fill:
                for col in cols:
                    ws[f"{col}{row}"].fill = PatternFill("solid", fgColor=fill)
            if h:
                ws.row_dimensions[row].height = h
        band(1, comp_full().upper(), 16, ORANGE, h=26)
        band(2, cfg("COMPANY_ADDRESS").replace("\n", ", "), 9.5, "333333", bold=False, h=15)
        info = [x for x in (f"GSTIN: {cfg('GSTIN')}" if cfg("GSTIN") else "", f"Mob: {cfg('MOBILES')}" if cfg("MOBILES") else "") if x]
        band(3, "     |     ".join(info), 9, "333333", bold=False, h=15)
        band(4, f"{title}   ({period})", 12.5, "FFFFFF", fill=BLUE, h=22)
        ws.row_dimensions[5].height = 6
        ws.sheet_view.showGridLines = False
        ws.page_setup.paperSize = ws.PAPERSIZE_A4; ws.page_setup.fitToWidth = 1; ws.page_setup.fitToHeight = 0
        ws.sheet_properties.pageSetUpPr.fitToPage = True; ws.print_options.horizontalCentered = True
        ws.page_margins.left = ws.page_margins.right = 0.4
        ws.oddFooter.center.text = "Page &P of &N"; ws.oddFooter.right.text = cfg("COMPANY_NAME"); ws.oddFooter.right.size = 8
        return cols

    def head_row(ws, heads, r=6):
        for i, h in enumerate(heads):
            c = ws.cell(r, i + 1, h); c.font = F(size=10, bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor=ORANGE); c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True); c.border = box
        ws.row_dimensions[r].height = 30

    def style_row(ws, r, n, ncol, center=(), fmt=None, total=False):
        for col in range(1, ncol + 1):
            c = ws.cell(r, col); c.border = box; c.font = F(size=10, bold=total)
            c.alignment = Alignment(horizontal="center" if col in center else ("right" if fmt and col in fmt else "left"), vertical="center", indent=0 if (col in center or (fmt and col in fmt)) else 1)
            if total:
                c.fill = PatternFill("solid", fgColor=TOT)
            elif n % 2:
                c.fill = PatternFill("solid", fgColor=BAND)
            if fmt and col in fmt:
                c.number_format = fmt[col]

    # ---- LR Details (pehle bana lete hain, baaki sheet isse formulas lete hain) ----
    det = wb.active; det.title = "LR Details"
    wd = header(det, "LR DETAILS", 15, (6, 11, 11, 26, 26, 13, 13, 13, 11, 10, 13, 12, 13, 13, 13))
    head_row(det, ["SN", "Date", "LR Number", "Consignor", "Consignee", "From", "To", "Truck No.", "Weight", "Freight Type",
                   "Freight (Rs)", "Hamali (Rs)", "Total (Rs)", "Advance (Rs)", "Balance (Rs)"])
    FIRST = 7
    for n, r in enumerate(rows):
        i = FIRST + n
        vals = [n + 1, _lr_date(r), str(r["lr_no"]), r.get("consignor", ""), r.get("consignee", ""), r.get("frm", ""), r.get("to", ""),
                r.get("truck", ""), wtxt(r), r.get("ftype", ""), num(r.get("freight")), num(r.get("hamali")), f"=K{i}+L{i}", num(r.get("advance"))]
        for col, v in enumerate(vals, 1):
            det.cell(i, col, v)
        det.cell(i, 15, f'=IF(J{i}="Prepaid",0,M{i}-N{i})')
        style_row(det, i, n, 15, center=(1, 2, 3, 8, 10), fmt={k: MONEY for k in range(11, 16)})
        det.cell(i, 2).number_format = "dd-mm-yyyy"
        _xl_wrap_row(det, i, [(4, 26), (5, 26), (6, 13), (7, 13), (8, 13), (9, 11)])
    last = FIRST + max(len(rows), 1) - 1
    tr = last + 1
    det.cell(tr, 1, "Total"); det.merge_cells(f"A{tr}:J{tr}")
    for col, L in ((11, "K"), (12, "L"), (13, "M"), (14, "N"), (15, "O")):
        det.cell(tr, col, f"=SUM({L}{FIRST}:{L}{last})")
    style_row(det, tr, 0, 15, center=(1,), fmt={k: MONEY for k in range(11, 16)}, total=True)
    det.freeze_panes = f"A{FIRST}"; det.auto_filter.ref = f"A6:O{last}"; det.print_title_rows = "6:6"
    det.page_setup.orientation = "landscape"
    RNG = lambda col: f"'LR Details'!${col}${FIRST}:${col}${last}"

    MH = [("Freight (Rs)", "K"), ("Hamali (Rs)", "L"), ("Total (Rs)", "M"), ("Advance (Rs)", "N"), ("Balance (Rs)", "O")]

    # ---- Day-wise ----
    dw = wb.create_sheet("Day-wise", 0)
    header(dw, "DAY-WISE LR REPORT", 9, (6, 13, 12, 10, 14, 13, 14, 14, 14))
    head_row(dw, ["SN", "Date", "Day", "No. of LR"] + [h for h, _ in MH])
    fm = {4: CNT, **{k: MONEY for k in range(5, 10)}}
    days = [d_from + dt.timedelta(days=k) for k in range((d_to - d_from).days + 1)]
    for n, day in enumerate(days):
        i = FIRST + n
        dw.cell(i, 1, n + 1); dw.cell(i, 2, day); dw.cell(i, 3, day.strftime("%A"))
        dw.cell(i, 4, f"=COUNTIFS({RNG('B')},B{i})")
        for k, (_, src) in enumerate(MH):
            dw.cell(i, 5 + k, f"=SUMIFS({RNG(src)},{RNG('B')},B{i})")
        style_row(dw, i, n, 9, center=(1, 2, 3, 4), fmt=fm)
        dw.cell(i, 2).number_format = "dd-mm-yyyy"
    dl = FIRST + len(days) - 1; t = dl + 1
    dw.cell(t, 1, "Total"); dw.merge_cells(f"A{t}:C{t}")
    for col in range(4, 10):
        dw.cell(t, col, f"=SUM({chr(64 + col)}{FIRST}:{chr(64 + col)}{dl})")
    style_row(dw, t, 0, 9, center=(1, 4), fmt=fm, total=True)
    dw.freeze_panes = f"A{FIRST}"; dw.print_title_rows = "6:6"; dw.page_setup.orientation = "portrait"

    # ---- Month-wise ----
    mw = wb.create_sheet("Month-wise", 1)
    header(mw, "MONTH-WISE LR REPORT", 8, (6, 17, 10, 14, 13, 14, 14, 14))
    head_row(mw, ["SN", "Month", "No. of LR"] + [h for h, _ in MH])
    fm = {3: CNT, **{k: MONEY for k in range(4, 9)}}
    months = _months(d_from, d_to)
    for n, m1 in enumerate(months):
        i = FIRST + n
        nxt = dt.date(m1.year + (m1.month == 12), m1.month % 12 + 1, 1)
        lo, hi = max(m1, d_from), min(nxt - dt.timedelta(days=1), d_to)
        mw.cell(i, 1, n + 1); mw.cell(i, 2, m1.strftime("%B %Y"))
        cond = f'{RNG("B")},">="&DATE({lo.year},{lo.month},{lo.day}),{RNG("B")},"<="&DATE({hi.year},{hi.month},{hi.day})'
        mw.cell(i, 3, f"=COUNTIFS({cond})")
        for k, (_, src) in enumerate(MH):
            mw.cell(i, 4 + k, f"=SUMIFS({RNG(src)},{cond})")
        style_row(mw, i, n, 8, center=(1, 2, 3), fmt=fm)
    ml = FIRST + len(months) - 1; t = ml + 1
    mw.cell(t, 1, "Total"); mw.merge_cells(f"A{t}:B{t}")
    for col in range(3, 9):
        mw.cell(t, col, f"=SUM({chr(64 + col)}{FIRST}:{chr(64 + col)}{ml})")
    style_row(mw, t, 0, 8, center=(1, 3), fmt=fm, total=True)
    mw.freeze_panes = f"A{FIRST}"; mw.page_setup.orientation = "portrait"
    wb.active = 0
    buf = io.BytesIO(); wb.save(buf)
    return buf.getvalue()

def reports_page():
    import pandas as pd
    st.subheader("📊 LR Reports")
    today = dt.date.today()
    fy0 = today.year if today.month >= 4 else today.year - 1
    mode = st.radio("Kis samay ki report?", ["Is mahina", "Mahina chunein", "Financial year", "Apni dates"], horizontal=True, key="rp_mode")
    if mode == "Is mahina":
        d_from, d_to = today.replace(day=1), today
    elif mode == "Mahina chunein":
        opts = []
        y, m = today.year, today.month
        for _ in range(24):
            opts.append(dt.date(y, m, 1)); m -= 1
            if m == 0:
                y, m = y - 1, 12
        m1 = st.selectbox("Mahina", opts, format_func=lambda x: x.strftime("%B %Y"), key="rp_month")
        nxt = dt.date(m1.year + (m1.month == 12), m1.month % 12 + 1, 1)
        d_from, d_to = m1, min(nxt - dt.timedelta(days=1), today) if m1 <= today else nxt - dt.timedelta(days=1)
    elif mode == "Financial year":
        fy = st.selectbox("Financial year", [fy0 - k for k in range(5)], format_func=lambda y: f"{y}-{str(y + 1)[2:]} (Apr {y} - Mar {y + 1})", key="rp_fy")
        d_from, d_to = dt.date(fy, 4, 1), min(dt.date(fy + 1, 3, 31), today)
    else:
        c1, c2 = st.columns(2)
        d_from = c1.date_input("Kab se", value=today.replace(day=1), format="DD-MM-YYYY", key="rp_from")
        d_to = c2.date_input("Kab tak", value=today, format="DD-MM-YYYY", key="rp_to")
        if d_to < d_from:
            st.error("'Kab tak' ki date 'Kab se' ke baad honi chahiye."); return
    try:
        rows = report_data(d_from, d_to)
    except Exception as e:
        st.error(f"LR nahi mil paye: {e}"); return
    mm = [lr_money(r) for r in rows]
    fr, adv, bal = (sum(x[k] for x in mm) for k in (2, 3, 4))
    st.caption(f"{d_from.strftime('%d-%m-%Y')} se {d_to.strftime('%d-%m-%Y')}")
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Kul LR", len(rows)); k2.metric("Freight + Hamali", f"₹ {inr(fr)}"); k3.metric("Advance", f"₹ {inr(adv)}"); k4.metric("Balance", f"₹ {inr(bal)}")
    if not rows:
        st.info("Is samay mein koi LR nahi bani.")
    t1, t2, t3 = st.tabs(["📅 Day-wise", "🗓️ Month-wise", "📄 LR list"])
    def group(kf):
        g = {}
        for r, x in zip(rows, mm):
            v = g.setdefault(kf(_lr_date(r)), [0, 0.0, 0.0, 0.0, 0.0, 0.0]); v[0] += 1
            for k in range(5):
                v[k + 1] += x[k]
        return sorted(g.items())
    mny = lambda v: dict(zip(("Freight", "Hamali", "Total", "Advance", "Balance"), map(inr, v[1:])))
    with t1:
        st.dataframe(pd.DataFrame([{"Date": dd.strftime("%d-%m-%Y"), "Day": dd.strftime("%A"), "No. of LR": v[0], **mny(v)}
                                   for dd, v in group(lambda x: x)]), hide_index=True, use_container_width=True)
        st.caption("Screen par sirf LR wale din. Excel mein poore samay ka har din aata hai.")
    with t2:
        st.dataframe(pd.DataFrame([{"Month": k.strftime("%B %Y"), "No. of LR": v[0], **mny(v)}
                                   for k, v in group(lambda x: x.replace(day=1))]), hide_index=True, use_container_width=True)
    with t3:
        pick_table(pd.DataFrame([{"Date": _lr_date(r).strftime("%d-%m-%Y"), "LR No": r["lr_no"], "Consignor": r.get("consignor", ""),
                                    "Consignee": r.get("consignee", ""), "From": r.get("frm", ""), "To": r.get("to", ""),
                                    "Truck": r.get("truck", ""), "Total": inr(lr_money(r)[2])} for r in rows]), [A_lr(r) for r in rows], "tb4")
        st.caption(CLICK)
    st.download_button("📥 Excel Report download karein (Day-wise + Month-wise + LR Details)", report_xlsx(rows, d_from, d_to),
                       file_name=f"LR_Report_{d_from.strftime('%d-%m-%Y')}_to_{d_to.strftime('%d-%m-%Y')}.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", type="primary", use_container_width=True)
    rk_lr_pdf(rows, d_from, d_to)

# ---------- TRUCK REPORT: gaadi number daalo -> us gaadi mein lade saare LR ----------
def truck_rows(tk, d_from=None, d_to=None):
    """Ek gaadi ke LR, purani date pehle. KA-17 A 1234 aur ka17a1234 ek hi gaadi hai."""
    out = []
    for r in lr_all():
        if tk and truck_key(r.get("truck")) == tk:
            dd = _lr_date(r)
            if d_from and (not dd or not (d_from <= dd <= d_to)):
                continue
            out.append(r)
    return sorted(out, key=lambda r: (_lr_date(r) or dt.date.min, str(r["lr_no"]).zfill(12)))

def lr_goods(r):
    return "; ".join(" ".join(x for x in (it.get("packages"), it.get("packing"), it.get("descr")) if x) for it in (r.get("items") or []))

def truck_totals(rows):
    m = [lr_money(r) for r in rows]
    return {"n": len(rows), "pk": sum(num(items_summary(r.get("items") or [])[0]) for r in rows), "kg": sum(lr_kg(r) for r in rows),
            "tot": sum(x[2] for x in m), "adv": sum(x[3] for x in m),
            "topay": sum(x[4] for r, x in zip(rows, m) if r.get("ftype") == "To Pay")}

def truck_pdf(truck, rows, period, amounts=True):
    """Gaadi ka loading report, A4 aadi."""
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image as RLImage
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib import colors
    from xml.sax.saxutils import escape
    st_ = lambda sz, f=FB, col=colors.black, al=0: ParagraphStyle("x", fontName=f, fontSize=sz, leading=sz * 1.25, textColor=col, alignment=al)
    p = lambda s, sz=8, f=FR, col=colors.black, al=0: Paragraph(escape(str(s if s is not None else "")).replace("\n", "<br/>"), st_(sz, f, col, al))
    OR, NV = colors.Color(1, .27, 0), colors.Color(.04, .16, .36)
    W = 802
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=20, rightMargin=20, topMargin=18, bottomMargin=28,
                            title=f"Truck Report {truck}", author=comp_full())
    head = [p(cfg("COMPANY_NAME"), 20, FX, al=1), p(cfg("TAGLINE"), 12.5, FB, OR, 1), p(cfg("COMPANY_ADDRESS"), 8.5, FB, al=1),
            p("Mob.: " + cfg("MOBILES"), 8.5, FB, al=1)]
    lg = RLImage(LOGO, 62, 62, kind="proportional") if os.path.exists(LOGO) else ""
    ht = Table([[lg, head, ""]], colWidths=[80, W - 160, 80]); ht.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    tt = truck_totals(rows)
    band = Table([[p(f"TRUCK LOADING REPORT  -  {truck}", 13, FB, colors.white), p(period, 9.5, FB, colors.white, 2)]], colWidths=[W * .6, W * .4])
    band.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), NV), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    heads = ["SN", "G.C. No.", "Date", "Consignor", "Consignee", "From", "To", "Material (Maal)", "Articles", "Weight (Kg)", "Type"]
    wid = [22, 44, 50, 104, 104, 62, 62, 118, 42, 52, 40]
    if amounts:
        heads += ["Total Rs.", "Advance Rs.", "To Pay Rs."]; wid += [52, 50, 52]
    k = W / sum(wid); wid = [w * k for w in wid]
    kgt = lambda v: f"{v:,.3f}".rstrip("0").rstrip(".") if v else ""
    data = [[p(h, 8, FB, colors.white, 1) for h in heads]]
    for i, r in enumerate(rows):
        _, _, tot, adv, bal = lr_money(r)
        dd = _lr_date(r)
        row = [p(i + 1, al=1), p(r["lr_no"], f=FB, al=1), p(dd.strftime("%d-%m-%Y") if dd else "", al=1), p(r.get("consignor")), p(r.get("consignee")),
               p(r.get("frm")), p(r.get("to")), p(lr_goods(r)), p(items_summary(r.get("items") or [])[0] or "Loose", al=1),
               p(kgt(lr_kg(r)) or wtxt(r), al=2), p(r.get("ftype"), al=1)]
        if amounts:
            row += [p(inr(tot), al=2), p(inr(adv) if adv else "-", al=2), p(inr(bal) if r.get("ftype") == "To Pay" else "-", al=2)]
        data.append(row)
    tr = [p(f"TOTAL  ({tt['n']} LR)", 9, FB)] + [""] * 7 + [p(f"{tt['pk']:g}" if tt["pk"] else "", 8.5, FB, al=1), p(kgt(tt["kg"]), 8.5, FB, al=2), ""]
    if amounts:
        tr += [p(inr(tt[x]), 8.5, FB, al=2) for x in ("tot", "adv", "topay")]
    data.append(tr)
    t = Table(data, colWidths=wid, repeatRows=1)
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), .5, colors.Color(.6, .6, .6)), ("BACKGROUND", (0, 0), (-1, 0), OR),
                           ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                           ("ROWBACKGROUNDS", (0, 1), (-1, -2), [colors.white, colors.Color(.96, .97, .99)]),
                           ("SPAN", (0, -1), (7, -1)), ("BACKGROUND", (0, -1), (-1, -1), colors.Color(1, .95, .88))]))
    def foot(c, _):
        c.setFont(FR, 8); c.drawString(22, 14, f"{comp_full()}  |  Truck {truck}"); c.drawRightString(820, 14, f"Page {c.getPageNumber()}")
    doc.build([ht, Spacer(1, 4), band, Spacer(1, 5), t], onFirstPage=foot, onLaterPages=foot)
    return buf.getvalue()

def truck_xlsx(truck, rows, period, amounts=True):
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
    thin = Side(style="thin", color="9E9E9E"); box = Border(left=thin, right=thin, top=thin, bottom=thin)
    F = lambda **k: Font(name="Arial", **k)
    wb = Workbook(); ws = wb.active; ws.title = "Truck Report"
    heads = [("SN", 6), ("G.C. No.", 11), ("Date", 12), ("Consignor", 26), ("Consignee", 26), ("From", 15), ("To", 15), ("Material (Maal)", 32),
             ("Articles", 10), ("Weight (Kg)", 13), ("Type", 10)]
    if amounts:
        heads += [("Freight (Rs)", 13), ("Hamali (Rs)", 12), ("Total (Rs)", 13), ("Advance (Rs)", 13), ("To Pay (Rs)", 13)]
    N = len(heads); lc = chr(64 + N)
    for r, (txt, sz, col, fill, h) in enumerate(((comp_full().upper(), 16, "E65100", None, 26), (cfg("COMPANY_ADDRESS"), 9.5, "333333", None, 15),
                                                 ("Mob: " + cfg("MOBILES"), 9, "333333", None, 15),
                                                 (f"TRUCK LOADING REPORT - {truck}   ({period})", 12.5, "FFFFFF", "0D47A1", 22)), 1):
        ws.merge_cells(f"A{r}:{lc}{r}"); c = ws.cell(r, 1, txt); c.font = F(size=sz, bold=r in (1, 4), color=col)
        c.alignment = Alignment(horizontal="center", vertical="center"); ws.row_dimensions[r].height = h
        if fill:
            c.fill = PatternFill("solid", fgColor=fill)
    for i, (h, w) in enumerate(heads, 1):
        ws.column_dimensions[chr(64 + i)].width = w
        c = ws.cell(6, i, h); c.font = F(size=10, bold=True, color="FFFFFF"); c.fill = PatternFill("solid", fgColor="E65100"); c.border = box
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.row_dimensions[6].height = 28
    for n, r in enumerate(rows):
        i = 7 + n; fr, ham, tot, adv, bal = lr_money(r)
        pk = items_summary(r.get("items") or [])[0]
        vals = [n + 1, str(r["lr_no"]), _lr_date(r) or str(r.get("date", "")), r.get("consignor", ""), r.get("consignee", ""), r.get("frm", ""), r.get("to", ""),
                lr_goods(r), (num(pk) or pk) if pk else "Loose", lr_kg(r) or wtxt(r), r.get("ftype", "")]
        if amounts:
            vals += [fr, ham, f"=L{i}+M{i}", adv, f'=IF(K{i}="To Pay",N{i}-O{i},0)']
        for col, v in enumerate(vals, 1):
            c = ws.cell(i, col, v); c.border = box; c.font = F(size=10)
            if isinstance(v, str) and v[:1] in "=+-@" and col <= 11:
                c.data_type = "s"      # naam '=' se shuru ho to bhi formula na bane
            c.alignment = Alignment(horizontal="center" if col in (1, 2, 3, 9, 11) else "right" if col >= 10 else "left", vertical="center")
            if col >= 12:
                c.number_format = '#,##0.00;-#,##0.00;"-"'
        ws.cell(i, 3).number_format = "dd-mm-yyyy"; ws.cell(i, 10).number_format = "#,##0.###"
        _xl_wrap_row(ws, i, [(4, 26), (5, 26), (6, 15), (7, 15), (8, 32)])
    last = 6 + max(1, len(rows)); t = last + 1
    ws.cell(t, 1, "Total"); ws.merge_cells(f"A{t}:H{t}")
    for col in [9, 10] + list(range(12, N + 1)):
        L_ = chr(64 + col); ws.cell(t, col, f"=SUM({L_}7:{L_}{last})")
        ws.cell(t, col).number_format = "#,##0.###" if col < 11 else "#,##0.00"
    for col in range(1, N + 1):
        c = ws.cell(t, col); c.font = F(size=10, bold=True); c.fill = PatternFill("solid", fgColor="FFF3E0"); c.border = box
        c.alignment = Alignment(horizontal="center" if col in (1, 9) else "right")
    ws.freeze_panes = "A7"; ws.print_title_rows = "6:6"; ws.sheet_view.showGridLines = False
    ws.page_setup.orientation = "landscape"; ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1; ws.page_setup.fitToHeight = 0; ws.sheet_properties.pageSetUpPr.fitToPage = True
    buf = io.BytesIO(); wb.save(buf)
    return buf.getvalue()

def truck_page():
    ss = st.session_state
    st.subheader("🚛 Truck Report")
    st.caption("Gaadi number chunein - us gaadi mein jitne bhi LR ka maal lada hai, sab ek saath dikhega.")
    names = truck_names()
    if not names:
        st.info("Abhi kisi LR mein Truck No. nahi bhara hai. LR save karte hi gaadi yahan aa jaayegi."); return
    pick = st.selectbox("Truck No. (type karke dhoondhein)", names, key="tr_pick")
    tk = truck_key(pick)
    allr = truck_rows(tk)
    ds = [x for x in (_lr_date(r) for r in allr) if x]
    mode = st.radio("Kaunsi loading?", ["Aakhri loading", "Dates chunein", "Ab tak ki sab"], horizontal=True, key="tr_mode",
                    help="Aakhri loading = is gaadi ki sabse nayi LR date ke saare LR")
    fd = lambda x: x.strftime("%d-%m-%Y")
    if mode == "Aakhri loading" and ds:
        a = b = max(ds)
    elif mode == "Dates chunein":
        c1, c2 = st.columns(2)
        a = c1.date_input("Kab se", value=min(ds) if ds else dt.date.today(), format="DD-MM-YYYY", key=f"tr_from_{tk}")
        b = c2.date_input("Kab tak", value=max(ds + [dt.date.today()]), format="DD-MM-YYYY", key=f"tr_to_{tk}")
        if b < a:
            st.error("'Kab tak' ki date 'Kab se' ke baad honi chahiye."); return
    else:
        a = b = None
    rows = truck_rows(tk, a, b) if a else allr
    period = ("Sab dates" if not a else fd(a) if a == b else f"{fd(a)} to {fd(b)}")
    if not a and ds:
        period = f"{fd(min(ds))} to {fd(max(ds))}"
    if not rows:
        st.info("In dates mein is gaadi ka koi LR nahi mila."); return
    amounts = st.checkbox("Bhada / amount bhi dikhayein (driver ko deni ho to hata dein)", value=True, key="tr_amt")
    t = truck_totals(rows)
    st.markdown(f"**{pick}**  |  {period}")
    k = st.columns(4 if amounts else 3)
    k[0].metric("Kul LR", t["n"]); k[1].metric("Weight", f"{t['kg'] / 1000:,.3f} MT"); k[2].metric("Articles", f"{t['pk']:g}")
    if amounts:
        k[3].metric("Total bhada", f"₹ {inr(t['tot'])}")
        st.caption(f"Advance: Rs {inr(t['adv'])}  |  To Pay (delivery par lena hai): Rs {inr(t['topay'])}")
    nw = sum(1 for r in rows if not lr_kg(r))
    if nw:
        st.caption(f"⚠️ {nw} LR mein weight number mein nahi hai (Fixed ya khaali), wo total weight mein nahi juda.")
    tab = []
    for r in rows:
        _, _, tot, adv, bal = lr_money(r)
        x = {"G.C. No.": r["lr_no"], "Date": fmt_d(r["date"]), "Consignor": r["consignor"], "Consignee": r["consignee"], "From": r["frm"], "To": r["to"],
             "Material": lr_goods(r), "Weight": wtxt(r), "Type": r.get("ftype", "")}
        if amounts:
            x.update({"Total": inr(tot), "Advance": inr(adv), "To Pay": inr(bal) if r.get("ftype") == "To Pay" else "-"})
        tab.append(x)
    pick_table(pd.DataFrame(tab), [A_lr(r) for r in rows], "tb5")
    st.caption(CLICK)
    pdf = truck_pdf(pick, rows, period, amounts)
    fn = f"Truck_{tk}_{period.replace(' ', '_')}"
    c1, c2, c3 = st.columns(3)
    c1.download_button("📄 PDF", pdf, file_name=fn + ".pdf", mime="application/pdf", type="primary", use_container_width=True)
    c2.download_button("📥 Excel", truck_xlsx(pick, rows, period, amounts), file_name=fn + ".xlsx", use_container_width=True,
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    with c3:
        print_button(pdf, "🖨️ Print", "ptr")
    with st.expander("👁️ Report ka preview"):
        st.image(pdf_to_png(pdf), use_container_width=True)

# ---------- Password (login ID nahi, sirf password) ----------
import secrets as _secrets

def _pw_hash(pw, salt=None):
    salt = salt or _secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), bytes.fromhex(salt), 200_000).hex()
    return f"{salt}${h}"

def _pw_ok(pw, stored):
    try:
        salt, h = stored.split("$", 1)
        return hmac.compare_digest(_pw_hash(pw, salt).split("$", 1)[1], h)
    except Exception:
        return False

def pw_get():
    """Saved password ka hash ('' = abhi password nahi bana). Online ho to Supabase, warna lr.db."""
    sb = _sb()
    if sb:
        import requests
        r = requests.get(sb[0] + "/rest/v1/" + TABLE + f"?select=data&lr_no=eq.{PW_ROW}", headers=sb[1], timeout=20)
        _chk(r)
        rows = r.json()
        return rows[0]["data"] if rows else ""
    with db() as c:
        r = c.execute("select v from settings where k='APP_PASSWORD_HASH'").fetchone()
    return r[0] if r and r[0] else ""

def pw_set(pw):
    hv = _pw_hash(pw)
    sb = _sb()
    if sb:
        import requests
        h = dict(sb[1]); h["Prefer"] = "resolution=merge-duplicates"
        r = requests.post(sb[0] + "/rest/v1/" + TABLE + "?on_conflict=lr_no", headers=h, timeout=20,
                          json={"lr_no": PW_ROW, "data": hv, "updated": dt.datetime.utcnow().isoformat(timespec="seconds") + "Z"})
        _chk(r)
        return
    with db() as c:
        c.execute("insert or replace into settings values('APP_PASSWORD_HASH', ?)", (hv,))

def pw_check(pw, stored):
    """Saved password, ya secrets ka MASTER_PASSWORD (password bhool jaane par)."""
    master = str(S.get("MASTER_PASSWORD", "")).strip()
    return bool(pw) and ((stored and _pw_ok(pw, stored)) or (master and hmac.compare_digest(pw, master)))

def login_gate():
    ss = st.session_state
    if ss.get("auth"):
        return
    try:
        stored = pw_get()
    except Exception as e:
        st.error(f"Password check nahi ho paya: {e}")
        st.stop()
    st.title("🚚 " + (cfg("COMPANY_NAME") or "S.A Road Linen LR"))
    if not stored:
        st.subheader("🔐 Naya password banayein")
        st.caption("Pehli baar: app ke liye password rakhein. Aage se app kholne par sirf yahi password daalna hoga.")
        with st.form("pw_new"):
            p1 = st.text_input("Naya password", type="password")
            p2 = st.text_input("Password dobara", type="password")
            if st.form_submit_button("✅ Password set karein", type="primary", use_container_width=True):
                if len(p1) < 4:
                    st.error("Password kam se kam 4 akshar ka rakhein.")
                elif p1 != p2:
                    st.error("Dono password ek jaise nahi hain.")
                else:
                    try:
                        pw_set(p1); ss["auth"] = True; st.rerun()
                    except Exception as e:
                        st.error(f"Password save nahi hua: {e}")
    else:
        st.subheader("🔐 Password daalein")
        with st.form("pw_login"):
            p = st.text_input("Password", type="password")
            if st.form_submit_button("🔓 Kholein", type="primary", use_container_width=True):
                if pw_check(p, stored):
                    ss["auth"] = True; st.rerun()
                else:
                    st.error("Password galat hai.")
    st.stop()

# ---------- QR viewer: QR scan karne par LR khulta hai ----------
if "lr" in st.query_params:
    try:
        _d = lr_from_token(str(st.query_params["lr"]))
        st.title("🚚 " + (cfg("COMPANY_NAME") or "LR"))
        st.subheader(f"LR No: {_d['lr_no']}")
        _pdf = make_pdf(_d)
        _png = pdf_to_png(_pdf)
        if _png:
            st.image(_png, use_container_width=True)
        else:
            st.info(f"{_d['frm']} se {_d['to']} | {_d['consignor']} -> {_d['consignee']} | Truck {_d['truck']}")
        st.download_button("📄 LR PDF download karein", _pdf, file_name=pdf_name(_d), mime="application/pdf",
                           use_container_width=True, type="primary")
    except Exception:
        st.error("Ye LR link sahi nahi hai ya badal diya gaya hai. Nayi QR scan karein.")
    st.stop()

# ---------- Bill QR viewer: QR scan karne par bill khulta hai ----------
if "bill" in st.query_params:
    try:
        _d, _b = bill_from_token(str(st.query_params["bill"]))
        st.title("🧾 " + (cfg("COMPANY_NAME") or "Invoice"))
        st.subheader(f"Invoice No: {_b['inv_no']}  |  LR: {_d['lr_no']}")
        _pdf = make_bill_pdf(_d, _b)
        _png = pdf_to_png(_pdf)
        if _png:
            st.image(_png, use_container_width=True)
        st.download_button("📄 Bill PDF download karein", _pdf, file_name=bill_pdf_name(_d, _b), mime="application/pdf",
                           use_container_width=True, type="primary")
    except Exception:
        st.error("Ye bill link sahi nahi hai ya badal diya gaya hai. Nayi QR scan karein.")
    st.stop()

# ---------- SOFTWARE_ACCESS (Secrets): "on" / "off" - poora software chalu ya band ----------
def access_on():
    """Secrets mein SOFTWARE_ACCESS na ho to chalu. off / false / no / 0 / band = band."""
    v = next((v for k, v in S.items() if str(k).strip().upper() == "SOFTWARE_ACCESS"), "on")
    return str(v).strip().lower() not in ("off", "false", "no", "0", "band", "stop", "disabled")

if not access_on():
    st.session_state["auth"] = False      # jo pehle se login hain wo bhi bahar
    st.title("🚚 " + (cfg("COMPANY_NAME") or "Voice LR"))
    st.error("🔒 Software ka access abhi band hai.")
    st.info(str(S.get("ACCESS_MESSAGE") or "Dobara chalu karwane ke liye SSG Softech Solution se sampark karein: 9993199719"))
    st.caption("Aapka saara data surakshit hai.")
    st.stop()

login_gate()

# ---------- UI ----------
init()   # yahan, taaki saare helper functions pehle ban chuke hon (warna agla LR number galat aata tha)
st.title("🎤 बोलकर या फॉर्म भरकर LR बनाएं")
with st.expander("📲 Mobile par icon banayein – baar baar WhatsApp mein link na dhoondhein"):
    st.markdown(
        "Ek baar ye kar lein, phir mobile ki screen par software ka **icon** ban jayega. Us par tap karte hi software seedha khulega.\n\n"
        "**Android (Chrome):**\n"
        "1. Ye software **Chrome** mein kholein (WhatsApp ke andar khula ho to upar ⋮ dabakar **Open in Chrome** chunein).\n"
        "2. Chrome mein upar daayein **⋮ (teen dot)** dabayein.\n"
        "3. **Add to Home screen** (ya *Home screen par jodein*) dabayein, naam rakhein, phir **Add**.\n\n"
        "**iPhone (Safari):**\n"
        "1. Ye software **Safari** mein kholein.\n"
        "2. Neeche **Share ⬆️** button dabayein.\n"
        "3. **Add to Home Screen** chunkar **Add** dabayein.\n\n"
        "💡 Computer par: Chrome mein upar address bar ke paas ⭐ dabakar bookmark kar lein, ya ⋮ → *Cast, save and share* → **Install page as app**."
    )
st.caption(comp_full())
# ===================== TURANT DELETE + "WAPAS LAAYEIN" + HAR LINE MEIN EDIT / DELETE =====================
# Ek click = delete (kuch poochha nahi jaata). Usi page par "Wapas laayein" se entry jaisi thi waisi hi laut aati hai.
HAS_BTN = hasattr(st.column_config, "ButtonColumn")   # list ke andar button (naya Streamlit)
CLICK = "👉 Har line ke aakhir mein ✏️ Edit aur 🗑️ Delete hai (mobile par list ko side mein khiskayein)." if HAS_BTN else "👆 Line par click karein, neeche Edit aur Delete aayega."
_FULL = {"width": "stretch"} if tuple(int(x) for x in re.findall(r"\d+", st.__version__)[:2]) >= (1, 52) else {"use_container_width": True}

def _can_del():
    return True

def _row_url(sb):
    return sb[0] + "/rest/v1/" + TABLE

def _row_get(key):
    """Database ki ek poori line jaisi hai waisi (na ho to None)."""
    sb = _sb(); key = str(key)
    if sb:
        import requests
        r = requests.get(_row_url(sb), headers=sb[1], params={"select": "lr_no,data,updated", "lr_no": "eq." + key}, timeout=20)
        _chk(r); j = r.json()
        return j[0] if j else None
    with db() as c:
        if key.startswith("__"):
            r = c.execute("select v from settings where k=?", (key,)).fetchone()
            return {"data": r[0]} if r else None
        c.row_factory = sqlite3.Row
        r = c.execute("select * from lr where lr_no=?", (key,)).fetchone()
        return dict(r) if r else None

def _row_put(key, row):
    sb = _sb(); key = str(key)
    if sb:
        import requests
        h = dict(sb[1]); h["Prefer"] = "resolution=merge-duplicates"
        _chk(requests.post(_row_url(sb), headers=h, params={"on_conflict": "lr_no"}, json={"lr_no": key, "data": row["data"], "updated": row["updated"]}, timeout=20))
        return
    with db() as c:
        if key.startswith("__"):
            c.execute("insert or replace into settings(k, v) values(?,?)", (key, row["data"]))
        else:
            ks = list(row)
            c.execute(f"insert or replace into lr({','.join(ks)}) values({','.join('?' * len(ks))})", [row[k] for k in ks])

def _row_del(key):
    sb = _sb(); key = str(key)
    if sb:
        import requests
        h = dict(sb[1]); h["Prefer"] = "return=representation"
        r = requests.delete(_row_url(sb), headers=h, params={"lr_no": "eq." + key}, timeout=20)
        _chk(r)
        if not r.json():
            raise RuntimeError("Supabase ne entry nahi hatayi")
        return
    with db() as c:
        c.execute("delete from settings where k=?" if key.startswith("__") else "delete from lr where lr_no=?", (key,))

def _row_edit(ops, key, fn):
    """Line ka data badlo; purani line 'Wapas laayein' ke liye yaad rakho."""
    r = _row_get(key)
    if not r or not r.get("data"):
        raise RuntimeError(f"{key} nahi mila")
    ops.append((key, r)); d = json.loads(r["data"]); fn(d)
    n = dict(r, data=json.dumps(d, ensure_ascii=False))
    if not str(key).startswith("__"):
        n["updated"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if _sb() else dt.datetime.now().isoformat(timespec="seconds")
    _row_put(key, n)

def _row_drop(ops, key):
    r = _row_get(key)
    if not r:
        raise RuntimeError("ye entry ab list mein nahi hai")
    ops.append((key, r)); _row_del(key)

def _undo_ops(ops):
    for o in reversed(ops):
        if callable(o):
            o()
        else:
            _row_put(*o)

def _fresh():
    """Delete / wapas ke baad har list taaza ho."""
    st.cache_data.clear()
    pass

def _all_lr():
    return lr_all(True)

def _bill_auto(ds):
    """Bill ke wo khaane jo LR se apne aap bharte hain."""
    if not ds:
        return {}
    uniq = lambda vs: ", ".join(dict.fromkeys(str(v) for v in vs if v)); nos = ", ".join(str(x["lr_no"]) for x in ds)
    return {"dn": nos, "disp_doc": nos, "dn_date": str(ds[0].get("date", "")), "vehicle": uniq(x.get("truck", "") for x in ds), "dest": uniq(x.get("to", "") for x in ds)}

def _bill_unlink(inv, lrs, ops):
    pass

def _bill_del(rows, main, ops):
    """Bill hatao. LR rehte hain."""
    n = _norm_no(main["lr_no"]); inv = str((main.get("bill") or {}).get("inv_no", ""))
    for x in rows:
        if _norm_no((x.get("billed_in") or {}).get("lr")) == n:
            _row_edit(ops, x["lr_no"], lambda d: d.pop("billed_in", None))
    _row_edit(ops, main["lr_no"], lambda d: d.pop("bill", None))
    _bill_unlink(inv, [], ops)
    return inv

def _trim(x):
    return f"{x:.2f}".rstrip("0").rstrip(".") if x else ""

def _bill_drop(rows, main, n, ops):
    """Kai LR wale bill se ek LR nikaalo; bill baaki LR ka bana rehta hai. Bill hi hat gaya to uska number lautata hai."""
    b = json.loads(json.dumps(main["bill"])); by = {_norm_no(x["lr_no"]): x for x in rows}; m = _norm_no(main["lr_no"])
    own = "rows" if b.get("rows") else "lines"
    ls = b["rows"] if own == "rows" else bill_lines(main, b)
    keep = [x for x in ls if _norm_no(x.get("lr_no")) != n]
    left = [by[k] for k in dict.fromkeys(_norm_no(x.get("lr_no")) for x in keep) if k in by and (k == m or not by[k].get("bill"))]
    if not keep or not left:
        return _bill_del(rows, main, ops)
    head = main if m != n else left[0]
    if own == "rows":
        b["rows"] = keep
    else:
        was = _bill_auto([by[_norm_no(x.get("lr_no"))] for x in ls if _norm_no(x.get("lr_no")) in by]); now = _bill_auto(left)
        for k, v in now.items():      # haath se badla hua mat chhedo
            if k in b and str(b.get(k) or "").strip().upper() == str(was.get(k) or "").strip().upper():
                b[k] = v
        b["lines"] = keep; b["lrs"] = [str(x.get("lr_no")) for x in keep]
        for k in ("rate", "runit", "descr", "hamali", "extra", "fr", "oth", "pickup"):
            if k in b:
                b[k] = keep[0].get(k, "")
        if "qty" in b:
            b["qty"] = keep[0].get("qty", "") if len(keep) == 1 else qty_total(keep)
        b["amount"] = _trim(round(sum(num(x.get("amount")) + sum(num(x.get(k)) for k in ()) for x in keep), 2))
    h = _norm_no(head["lr_no"])
    for x in [main] if h == m else left if own == "lines" else [head]:
        def fn(d, me=_norm_no(x["lr_no"]) == h):
            if me:
                d["bill"] = b; d.pop("billed_in", None)
            else:
                d.pop("bill", None); d["billed_in"] = {"inv_no": b.get("inv_no", ""), "lr": head["lr_no"]}
        _row_edit(ops, x["lr_no"], fn)
    return ""

def _lr_unlink(n, ops):
    """LR se judi payment / kharcha / challan ka link hatao. Paisa hisab mein rehta hai."""
    return ""

def _bill_of(rows, n):
    """LR n jis bill mein hai, us bill wali LR (ya None)."""
    d = next((x for x in rows if _norm_no(x["lr_no"]) == n), None) or {}
    if (d.get("bill") or {}).get("inv_no"):
        return d
    k = _norm_no((d.get("billed_in") or {}).get("lr"))
    return next((x for x in rows if x.get("bill") and ((k and _norm_no(x["lr_no"]) == k) or
                 any(_norm_no(y.get("lr_no")) == n for y in x["bill"].get("rows") or [] if isinstance(y, dict)))), None)

def _lr_del(no, ops):
    """Ek LR hatao; bill mein ho to bill se bhi nikal jaata hai (akela LR ho to bill bhi)."""
    n = _norm_no(no); d = next((x for x in lr_all() if _norm_no(x["lr_no"]) == n), None)
    if not d:
        raise RuntimeError("ye LR ab list mein nahi hai")
    rows = _all_lr(); more = ""
    me = _row_get(d["lr_no"])
    if not me:
        raise RuntimeError("ye LR ab list mein nahi hai")
    ops.append((d["lr_no"], me))
    main = _bill_of(rows, n)
    if main:
        inv = str(main["bill"].get("inv_no", ""))
        more = f" Uska Bill {inv} bhi delete ho gaya." if _bill_drop(rows, main, n, ops) else f" Bill {inv} ab baaki LR ka hai."
    more += _lr_unlink(n, ops) or ""
    _row_del(d["lr_no"])
    return more

def _party_del(k, ops):
    p = json.loads(kv_get(PARTY_KEY) or "{}")
    if k not in p:
        raise RuntimeError("ye party ab list mein nahi hai")
    rec = p.pop(k); kv_set(PARTY_KEY, json.dumps(p, ensure_ascii=False))
    def back():
        q = json.loads(kv_get(PARTY_KEY) or "{}"); q.setdefault(k, rec); kv_set(PARTY_KEY, json.dumps(q, ensure_ascii=False))
    ops.append(back)
    return f"Party {rec.get('name', k)} delete ho gayi."

def _reg_del(v, ops):
    idx, no = v; rows = json.loads(kv_get(REG_KEY) or "[]")
    if not (0 <= idx < len(rows) and _norm_no(rows[idx].get("lr_no")) == _norm_no(no)):
        idx = next((i for i, r in enumerate(rows) if _norm_no(r.get("lr_no")) == _norm_no(no)), -1)
    if idx < 0:
        raise RuntimeError("ye entry ab register mein nahi hai")
    rec = rows.pop(idx); reg_manual_save(rows); st.session_state["rg_edit"] = None
    def back():
        rs = json.loads(kv_get(REG_KEY) or "[]"); rs.insert(min(idx, len(rs)), rec); reg_manual_save(rs)
    ops.append(back)
    return f"LR {rec.get('lr_no')} register se delete ho gayi."

def _undo_cb():
    ss = st.session_state; u = ss.pop("undo", None)
    if not u:
        return
    try:
        if u["lr"] and _row_get(u["lr"]):
            raise RuntimeError(f"LR {u['lr']} number se nayi LR ban chuki hai")
        _undo_ops(u["ops"]); ss["delmsg"] = ("success", "Wapas aa gaya.")
    except Exception as e:
        ss["undo"] = u; ss["delmsg"] = ("error", f"Wapas nahi aaya: {e}.")
    _fresh(); ss["_tbl_gen"] = ss.get("_tbl_gen", 0) + 1

def _delete_cb(kind, no):
    ss = st.session_state; ops = []; lr = ""
    try:
        if not _can_del():
            raise PermissionError("delete sirf Super Admin kar sakta hai")
        if kind == "bill":
            rows = _all_lr(); main = next((x for x in lr_all(True) if _norm_no(x["lr_no"]) == _norm_no(no) and x.get("bill")), None)
            if not main:
                raise RuntimeError("ye bill ab list mein nahi hai")
            msg = f"Bill {_bill_del(rows, main, ops)} delete ho gaya. Uske LR saved hain."
        elif kind == "party":
            msg = _party_del(no, ops)
            if ss.get("pt_pick") == no:
                ss["pt_pick"] = "__new__"; _pt_load_cb()
        elif kind == "reg":
            msg = _reg_del(no, ops)
        else:
            lr = str(no); msg = f"LR {no} delete ho gaya." + _lr_del(no, ops)
            if _norm_no(ss.get("edit_lr")) == _norm_no(no):
                reset_form()          # form mein khula tha - galti se dobara save na ho
    except Exception as e:
        try:   # beech mein ruka to jo badla tha use wapas karo
            _undo_ops(ops)
        except Exception:
            pass
        _fresh(); ss["delmsg"] = ("error", f"Delete nahi hua: {e}."); return
    _fresh()
    ss["undo"] = {"ops": ops, "msg": msg, "page": ss.get("page"), "lr": lr}
    ss["bill_lr"] = ss["b_for"] = None
    for k in ("b_pick", "lr_pick", "sb_pick", "b_open_no"):
        ss.pop(k, None)
    ss["lr_jump"] = ss["sb_jump"] = ""
    ss["_tbl_gen"] = ss.get("_tbl_gen", 0) + 1   # list ka purana selection hatao

def _del_msg():
    ss = st.session_state
    if "delmsg" in ss:
        k_, t_ = ss.pop("delmsg"); getattr(st, k_)(t_)
    u = ss.get("undo")
    if u and u["page"] != ss.get("page"):
        ss.pop("undo"); u = None
    if u:
        c1, c2 = st.columns([3, 1])
        c1.success("🗑️ " + u["msg"]); c2.button("↩️ Wapas laayein", key="undo_btn", on_click=_undo_cb, **_FULL)

def delete_ui(kind, no, label, note="", k=""):
    """Ek click = turant delete."""
    if _can_del():
        st.button(f"🗑️ {label} Delete karein", key=f"del_{kind}_{no}{k}", help=note or None, on_click=_delete_cb, args=(kind, no), **_FULL)

def _tbl_sig(df):
    """List badalte hi purana click hat jaaye - warna wahi line number doosri entry par lag jaata."""
    return f"{hashlib.md5(df.to_csv(index=False).encode('utf-8')).hexdigest()[:12]}_{st.session_state.get('_tbl_gen', 0)}"

def _click_wins(sel, jump, last):
    """List mein nayi line par click hua to upar likha purana number hata do."""
    ss = st.session_state
    if sel and sel != ss.get(last):
        ss[jump] = ""
    ss[last] = list(sel or [])

def _row_cb(ck, acts, which):
    c = st.session_state.get(ck)
    x = acts[c["row"]].get(which) if c and c["row"] < len(acts) else None
    if x and which == "d":
        _delete_cb(*x)
    elif x:
        x[0](*x[1])

def act_cols(df, acts, key):
    """Har line ke aakhir mein Edit aur Delete button. acts[i] = {"e": (function, args), "d": (kind, no)}, na ho to None."""
    sig = f"{key}_{_tbl_sig(df)}"
    if not HAS_BTN:
        return df, {}, sig
    df = df.copy(); cc = {}
    for w, h, lab in (("e", "Edit", "✏️ Edit"), ("d", "Delete", "🗑️ Delete")):
        if w == "d" and not _can_del() or not any(x and x.get(w) for x in acts):
            continue
        df[h] = [lab if x and x.get(w) else None for x in acts]
        cc[h] = st.column_config.ButtonColumn(h, width=92, type="secondary", key=f"{w}_{sig}", on_click=_row_cb, args=(f"{w}_{sig}", [x or {} for x in acts], w))
    return df, cc, sig

def pick_table(df, acts, key):
    acts = list(acts); d, cc, sig = act_cols(df, acts, key)
    if HAS_BTN:
        st.dataframe(d, hide_index=True, column_config=cc, key=sig, **_FULL)
        return
    try:      # purana Streamlit: chuni hui line ke button neeche
        ev = st.dataframe(d, hide_index=True, on_select="rerun", selection_mode="single-row", key=sig, **_FULL)
        s = list(ev.selection.rows) if ev is not None else []
    except TypeError:
        st.dataframe(d, hide_index=True, **_FULL); s = []
    x = acts[s[0]] if s and s[0] < len(acts) else None
    if x:
        c1, c2 = st.columns(2)
        if x.get("e"):
            c1.button("✏️ Edit", key="re_" + key, on_click=x["e"][0], args=x["e"][1], **_FULL)
        if x.get("d") and _can_del():
            c2.button("🗑️ Delete", key="rd_" + key, on_click=_delete_cb, args=x["d"], **_FULL)

def sel_table(df, acts, key):
    """Edit / Delete wali list jisme line par click karke bhi chun sakte hain. Chuni hui rows lautata hai."""
    st.caption(CLICK)
    try:
        d, cc, sig = act_cols(df, list(acts), key)
        ev = st.dataframe(d, hide_index=True, on_select="rerun", selection_mode="single-row", key=sig, column_config=cc, **_FULL)
        return list(ev.selection.rows) if ev is not None else []
    except TypeError:   # bahut purana Streamlit
        st.dataframe(df, hide_index=True, **_FULL)
        return []

def A_lr(r):
    return {"e": (edit_lr_cb, (r,)), "d": ("lr", str(r["lr_no"]))} if r else None

def A_bill(r):
    return {"e": (open_bill_cb, (r["lr_no"],)), "d": ("bill", str(r["lr_no"]))}

def _pt_edit_cb(k):
    ss = st.session_state; ss["pt_pick"] = k; _pt_load_cb()
    ss["delmsg"] = ("info", f"✏️ {ss.get('pt_name') or 'Party'}: neeche form mein khul gayi hai. Badalkar Save karein.")

def A_party(k):
    return {"e": (_pt_edit_cb, (k,)), "d": ("party", k)}

def _reg_edit_cb(r):
    ss = st.session_state; ss["rg_edit"] = r["idx"]
    try:
        ss["rg_date"] = dt.date.fromisoformat(r["date"])
    except ValueError:
        pass
    for k, f in (("rg_lr", "lr_no"), ("rg_cnor", "consignor"), ("rg_cnee", "consignee"), ("rg_frm", "frm"), ("rg_place_to", "to"), ("rg_truck", "truck")):
        ss[k] = str(r.get(f, "") or "")
    ss["delmsg"] = ("info", f"✏️ LR {r.get('lr_no')}: form mein khul gayi hai. Badalkar 'Badlav save karein' dabayein.")

def _reg_put(rows, new):
    """Edit chal raha ho to wahi entry badlo, warna nayi jodo."""
    ed = st.session_state.get("rg_edit")
    if ed is not None and 0 <= ed < len(rows):
        rows[ed] = {**rows[ed], **{k: v for k, v in new.items() if k not in ("branch", "br")}}
    else:
        rows.append(new)

def A_regs(rows):
    by = {_norm_no(x["lr_no"]): x for x in lr_all()}
    return [{"e": (_reg_edit_cb, (dict(r),)), "d": ("reg", (r["idx"], str(r["lr_no"])))} if r.get("src") == "Form" else A_lr(by.get(_norm_no(r["lr_no"]))) for r in rows]

# ===================== REPORTS: PDF + EXCEL =====================
# Har report wahi data dikhati hai jo software mein pehle se hai. table = {"title", "heads": [(naam, chaudai, kism)], "rows", "total"}
# kism: t = likha hua, d = date, c = beech mein, n = ginti, r = rakam. total = True ho to n / r ka jod neeche.
_XL = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

def _rk_txt(v, k):
    if v is None or v == "":
        return ""
    if isinstance(v, dt.date):
        return v.strftime("%d-%m-%Y")
    if k == "r" and isinstance(v, (int, float)):
        return inr(v)
    if k == "n" and isinstance(v, (int, float)):
        return f"{v:,.3f}".rstrip("0").rstrip(".") if v % 1 else f"{int(v)}"
    return re.sub(r"\s*\n\s*", ", ", str(v)).replace("→", "-").replace("₹", "Rs ").replace("–", "-").replace("\u200b", "").strip()

def _rk_total(t):
    out = []
    for i, (_h, _w, k) in enumerate(t["heads"]):
        vs = [r[i] for r in t["rows"] if isinstance(r[i], (int, float))]
        out.append(round(sum(vs), 2) if k in "nr" and vs and _h not in t.get("nosum", ()) else "")
    if out and out[0] == "":
        out[0] = "TOTAL"
    return out

def _rk_head():
    g = lambda k: str(cfg(k) or "").strip()
    return g("COMPANY_NAME"), re.sub(r"\s*\n\s*", ", ", g("COMPANY_ADDRESS")), " | ".join(x for x in (f"GSTIN: {g('GSTIN')}" if g("GSTIN") else "", f"Mob: {g('MOBILES')}" if g("MOBILES") else "") if x)

def _rk_uni(items):
    """Hindi / Gujarati likhawat: har alag shabd-samuh ek chhote page par, font ek hi baar. items = [(html, chaudai, unchai)]"""
    try:
        import pymupdf as mu
    except ImportError:
        import fitz as mu
    buf = io.BytesIO(); wr = mu.DocumentWriter(buf)
    for h, w, ht in items:
        rc = mu.Rect(0, 0, w, ht + 2); dev = wr.begin_page(rc); t = mu.Story(h, user_css="body{margin:0;padding:0}", em=8); t.place(mu.Rect(0, 2, w, ht + 2)); t.draw(dev); wr.end_page()
    wr.close(); d = mu.open("pdf", buf.getvalue())
    return mu, d

@st.cache_data(ttl=900, max_entries=30, show_spinner=False)
def _rk_pdf(head, title, sub, tables, metrics):
    from html import escape
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.pdfgen import canvas
    wide = max(sum(h[1] for h in t["heads"]) for t in tables) > 560
    W, H = (842, 595) if wide else (595, 842)
    M, SZ, LH = 24, 7.8, 10.2
    buf = io.BytesIO(); C = canvas.Canvas(buf, pagesize=(W, H)); C.setTitle(title); S_ = {"y": 0.0, "n": 0}; late, wm, lm = [], {}, {}
    DARK, SOFT, ZEB, LINE = (.17, .24, .36), (.88, .91, .95), (.97, .975, .985), (.72, .75, .8)
    def lat(s):
        if s not in lm:
            lm[s] = all(ord(ch) < 256 for ch in s)
        return lm[s]
    def tw(s, sz, b):
        k = (s, sz, b)
        if k not in wm:
            wm[k] = stringWidth(s, "Helvetica-Bold" if b else "Helvetica", sz) if lat(s) else len(s) * sz * .56
        return wm[k]
    def wrap(s, w, sz, b):
        if not s or tw(s, sz, b) <= w:
            return [s]
        out, cur = [], ""
        for word in s.split(" "):
            if tw((cur + " " + word).strip(), sz, b) <= w:
                cur = (cur + " " + word).strip(); continue
            if cur:
                out.append(cur)
            while tw(word, sz, b) > w and len(word) > 1:      # lamba shabd tod do
                k = len(word) - 1
                while k > 1 and tw(word[:k], sz, b) > w:
                    k -= 1
                out.append(word[:k]); word = word[k:]
            cur = word
        return out + ([cur] if cur else [])
    def put(x, y, w, lines, sz, b=False, al="l", col=(0, 0, 0)):
        """y = pehli line ka upar"""
        if all(map(lat, lines)):
            C.setFillColorRGB(*col); C.setFont("Helvetica-Bold" if b else "Helvetica", sz)
            for i, s in enumerate(lines):
                k = tw(s, sz, b); C.drawString(x if al == "l" else x + (w - k) / 2 if al == "c" else x + w - k, H - (y + sz + i * sz * 1.3), s)
        else:
            late.append((S_["n"] - 1, x, y - 1, (f'<p style="margin:0;font-family:sans-serif;font-size:{sz}px;line-height:1.15;{"font-weight:bold;" if b else ""}text-align:{dict(l="left", c="center", r="right")[al]};color:rgb({",".join(str(int(v * 255)) for v in col)})">{escape(" ".join(lines))}</p>', round(w, 1), round(len(lines) * sz * 1.35 + 6, 1))))
    def box(x, y, w, h, fill=None, line=LINE):
        C.setStrokeColorRGB(*line); C.setLineWidth(.5)
        if fill:
            C.setFillColorRGB(*fill)
        C.rect(x, H - y - h, w, h, stroke=1, fill=1 if fill else 0)
    def close():
        if S_["n"]:
            put(M, H - 20, W - 2 * M, [f"Page {S_['n']}"], 7, al="r", col=(.4, .4, .4)); put(M, H - 20, W - 2 * M, [title], 7, col=(.4, .4, .4)); C.showPage()
    def page():
        close(); S_["n"] += 1; S_["y"] = 22
    page()
    put(M, S_["y"], W - 2 * M, [head[0].upper()], 17, True, "c", DARK); S_["y"] += 24
    for s in head[1:]:
        if s:
            ls = wrap(s, W - 2 * M, 8, False); put(M, S_["y"], W - 2 * M, ls, 8, al="c"); S_["y"] += 11 * len(ls)
    S_["y"] += 5; box(M, S_["y"], W - 2 * M, 21, DARK, DARK)
    put(M + 7, S_["y"] + 4, (W - 2 * M) * .6, [title.upper()], 11, True, col=(1, 1, 1)); put(M + (W - 2 * M) * .5, S_["y"] + 5, (W - 2 * M) * .5 - 7, wrap(sub, (W - 2 * M) * .5 - 7, 9, True)[:1], 9, True, "r", (1, 1, 1)); S_["y"] += 27
    if metrics:
        w = (W - 2 * M) / len(metrics)
        for i, (a, v) in enumerate(metrics):
            box(M + i * w, S_["y"], w, 31, SOFT); put(M + i * w, S_["y"] + 4, w, [str(a)], 7.5, al="c"); put(M + i * w, S_["y"] + 14, w, [v if isinstance(v, str) else "Rs " + inr(v)], 11, True, "c", (.72, .1, .1) if not isinstance(v, str) and v < 0 else (0, 0, 0))
        S_["y"] += 38
    for t in tables:
        hs = t["heads"]; k = (W - 2 * M) / sum(h[1] for h in hs); ws = [h[1] * k for h in hs]; sz = SZ if k >= .8 else max(5.8, SZ * k / .8); lh = sz * 1.31      # bahut column = chhote akshar
        need = [tw("00-00-0000", sz, False) + 6.5 if h[2] == "d" else 0 for h in hs]; short = sum(max(0, n - w) for n, w in zip(need, ws)); free = sum(w for n, w, h in zip(need, ws, hs) if h[2] == "t") or 1      # date ek hi line mein
        ws = [max(n, w) if n else w - short * w / free if h[2] == "t" else w for n, w, h in zip(need, ws, hs)]; al = [dict(r="r", n="r", d="c", c="c").get(h[2], "l") for h in hs]
        def header():
            ls = [wrap(h[0], w - 5, sz, True) for h, w in zip(hs, ws)]; hh = max(map(len, ls)) * lh + 6; x = M
            for l_, w in zip(ls, ws):
                box(x, S_["y"], w, hh, DARK); put(x + 2.5, S_["y"] + 2.5, w - 5, l_, sz, True, "c", (1, 1, 1)); x += w
            S_["y"] += hh
        if S_["y"] > H - 95:
            page()
        if t.get("title"):
            put(M, S_["y"], W - 2 * M, [t["title"]], 10, True, col=DARK); S_["y"] += 16
        header()
        body = [(r, False) for r in t["rows"]] + ([(_rk_total(t), True)] if t.get("total") and t["rows"] else [])
        if not t["rows"]:
            put(M, S_["y"] + 5, W - 2 * M, ["Is samay mein koi entry nahi."], 8.5); S_["y"] += 20
        for n, (r, tot) in enumerate(body):
            ls = [wrap(_rk_txt(v, h[2]), w - 5, sz, tot) for v, h, w in zip(r, hs, ws)]; hh = max(max(map(len, ls)), 1) * lh + 4.5
            if S_["y"] + hh > H - 30:
                page(); header()
            x = M
            for i, (l_, w) in enumerate(zip(ls, ws)):
                box(x, S_["y"], w, hh, SOFT if tot else ZEB if n % 2 else None)
                put(x + 2.5, S_["y"] + 1.5, w - 5, l_, sz, tot, al[i], (.72, .1, .1) if hs[i][2] == "r" and isinstance(r[i], (int, float)) and r[i] < 0 else (0, 0, 0)); x += w
            S_["y"] += hh
        S_["y"] += 13
    close(); C.save()
    if not late:
        return buf.getvalue()
    uq = list(dict.fromkeys(x[3] for x in late)); mu, src = _rk_uni(uq); ix = {u: i for i, u in enumerate(uq)}; doc = mu.open("pdf", buf.getvalue())
    for pn, x, y, it in late:
        if ix[it] < src.page_count:
            doc[pn].show_pdf_page(mu.Rect(x, y, x + it[1], y + it[2] + 2), src, ix[it])
    try:
        doc.subset_fonts()
    except Exception:
        pass
    return doc.tobytes(garbage=3, deflate=True)

@st.cache_data(ttl=900, max_entries=30, show_spinner=False)
def _rk_xlsx(head, title, sub, tables, metrics):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter as GL
    s_ = Side(style="thin", color="B5BBC6"); bx = Border(left=s_, right=s_, top=s_, bottom=s_); F = lambda **k: Font(name="Arial", **k)
    wb = Workbook(); wb.remove(wb.active); used = set()
    def text(c, v):
        c.value = v
        if isinstance(v, str):
            c.data_type = "s"      # naam formula na ban jaaye
    for t in tables:
        nm = re.sub(r"[\[\]:*?/\\']", " ", t.get("sheet") or t.get("title") or title)[:28].strip() or "Report"; b, i = nm, 2
        while nm.lower() in used:
            nm = f"{b[:25]} {i}"; i += 1
        used.add(nm.lower()); ws = wb.create_sheet(nm); hs = t["heads"]; nc = max(len(hs), 2)
        top = [(head[0].upper(), 15, True), (head[1], 9, False), (head[2], 9, False), (f"{title.upper()}   ({sub})" if sub else title.upper(), 11.5, True)] + ([(t["title"], 10.5, True)] if t.get("title") and t["title"].upper() != title.upper() else [])
        for r, (v, sz, bold) in enumerate(top, 1):
            ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=nc); c = ws.cell(r, 1); text(c, v); c.font = F(size=sz, bold=bold); c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            ws.row_dimensions[r].height = 24 if r == 1 else 17
        r0 = len(top) + 1
        for i, (h, w, _k) in enumerate(hs, 1):
            c = ws.cell(r0, i); text(c, h); c.font = F(size=10, bold=True, color="FFFFFF"); c.fill = PatternFill("solid", fgColor="2B3D5C"); c.border = bx; c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            ws.column_dimensions[GL(i)].width = max(9, w / 5.2)
        ws.row_dimensions[r0].height = 30
        n = r0
        for row in t["rows"]:
            n += 1
            for i, v in enumerate(row, 1):
                k = hs[i - 1][2]; c = ws.cell(n, i); text(c, None if v == "" else v); c.border = bx; c.font = F(size=10)
                c.alignment = Alignment(vertical="center", wrap_text=k == "t", horizontal="center" if k in "cd" else "right" if k in "nr" else None)
                c.number_format = {"r": "#,##0.00", "n": "#,##0.###", "d": "dd-mm-yyyy"}.get(k, "@")
                if k == "n" and isinstance(v, (int, float)) and not v % 1:
                    c.number_format = "#,##0"
        if t.get("total") and t["rows"]:
            for i, v in enumerate(_rk_total(t), 1):
                c = ws.cell(n + 1, i); c.border = bx; c.font = F(size=10, bold=True); c.fill = PatternFill("solid", fgColor="E1E7F0")
                if isinstance(v, (int, float)):
                    c.value = f"=SUM({GL(i)}{r0 + 1}:{GL(i)}{n})"; c.number_format = "#,##0.00" if hs[i - 1][2] == "r" else "#,##0.###" if v % 1 else "#,##0"
                elif v:
                    text(c, v)
        ws.freeze_panes = f"A{r0 + 1}"; ws.page_setup.paperSize = 9; ws.page_setup.orientation = "landscape" if len(hs) > 7 else "portrait"
        ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0; ws.sheet_properties.pageSetUpPr.fitToPage = True; ws.print_title_rows = f"{r0}:{r0}"
        if t["rows"]:
            ws.auto_filter.ref = f"A{r0}:{GL(len(hs))}{n}"
    buf = io.BytesIO(); wb.save(buf)
    return buf.getvalue()

def rk_buttons(title, sub, tables, metrics=(), key="rk", xl=True):
    """PDF + Excel download button."""
    fn = re.sub(r"[\s\\/:*?\"<>|&%#.,()=]+", "_", f"{title}_{sub}").strip("_")[:90]; cs = st.columns(2) if xl else [st]
    a = (_rk_head(), title, sub, tables, tuple(metrics))
    try:
        cs[0].download_button("📄 PDF download karein", _rk_pdf(*a), file_name=fn + ".pdf", mime="application/pdf", type="primary", key=key + "_pdf", **_FULL)
    except Exception as e:
        cs[0].error(f"PDF nahi bani: {e}")
    if xl:
        cs[1].download_button("📥 Excel download karein", _rk_xlsx(*a), file_name=fn + ".xlsx", mime=_XL, key=key + "_xl", **_FULL)

def rk_show(title, sub, tables, metrics=(), key="rk"):
    """Report screen par + PDF / Excel button."""
    if metrics:
        for c, (n, v) in zip(st.columns(len(metrics)), metrics):
            c.metric(n, v if isinstance(v, str) else f"₹ {inr(v)}")
    rk_buttons(title, sub, tables, metrics, key)
    for i, t in enumerate(tables):
        if t.get("title"):
            st.markdown(f"**{t['title']}**")
        if not t["rows"]:
            st.info("Is samay mein koi entry nahi."); continue
        rows = t["rows"] + ([_rk_total(t)] if t.get("total") else [])
        st.dataframe(pd.DataFrame([[_rk_txt(v, h[2]) for v, h in zip(r, t["heads"])] for r in rows], columns=[h[0] for h in t["heads"]]), hide_index=True, key=f"{key}_{i}", **_FULL)

def rk_df_table(df, title="", total=True):
    """DataFrame se report table: number wale khaane = rakam."""
    hs = []
    for c in df.columns:
        num_ = pd.api.types.is_numeric_dtype(df[c]); ln = max([len(str(c))] + [min(len(_rk_txt(v, "r" if num_ else "t")), 34) for v in df[c]])
        hs.append((str(c), max(38, ln * 4.6), ("n" if pd.api.types.is_integer_dtype(df[c]) else "r") if num_ else "t"))
    return {"title": title, "nosum": ("Din",), "heads": hs, "rows": [[None if v is None or v != v else v.item() if hasattr(v, "item") else v for v in r] for r in df.itertuples(index=False)], "total": total and any(h[2] in "nr" for h in hs)}

def _rk_ft(r):
    return re.sub(r"[^a-z]", "", str(r.get("ftype") or "").lower())

def _rk_tot(r):
    return round(float(lr_money(r)[2]), 2)

def _rk_got(r):
    """LR par mila paisa: advance; Paid LR = poora."""
    a = num(r.get("advance"))
    return max(a, _rk_tot(r)) if _rk_ft(r) in ("paid", "prepaid") else a

def _rk_goods(r):
    d = str(r.get("descr") or "").strip()
    return d or ", ".join(dict.fromkeys(str(i.get("descr") or "").strip() for i in r.get("items") or [] if str(i.get("descr") or "").strip()))

def _rk_pk(r):
    return sum(num(i.get("packages")) for i in r.get("items") or []) if r.get("items") else num(r.get("packages"))

def _rk_no(r):
    return [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", str(r.get("lr_no") or ""))]

def _rk_period(key, first="Is mahina", every=False):
    """(kab se, kab tak) - na bane to None"""
    today = dt.date.today(); fy0 = today.year - (today.month < 4)
    o = ["Is mahina", "Mahina chunein", "Financial year", "Apni dates"] + (["Shuru se aaj tak"] if every else [])
    m = st.radio("Kis samay ki report?", o, index=o.index(first), horizontal=True, key=key + "m")
    if m == "Is mahina":
        return today.replace(day=1), today
    if m == "Mahina chunein":
        ms = [dt.date(today.year + (today.month - 1 - k) // 12, (today.month - 1 - k) % 12 + 1, 1) for k in range(36)]
        a = st.selectbox("Mahina", ms, format_func=lambda x: x.strftime("%B %Y"), key=key + "mm")
        return a, dt.date(a.year + a.month // 12, a.month % 12 + 1, 1) - dt.timedelta(days=1)
    if m == "Financial year":
        y = st.selectbox("Financial year", [fy0 - k for k in range(5)], format_func=lambda y: f"{y}-{str(y + 1)[2:]}", key=key + "fy")
        return dt.date(y, 4, 1), dt.date(y + 1, 3, 31)
    if m == "Apni dates":
        c1, c2 = st.columns(2)
        a = c1.date_input("Kab se", value=today.replace(day=1), format="DD-MM-YYYY", key=key + "a"); z = c2.date_input("Kab tak", value=today, format="DD-MM-YYYY", key=key + "z")
        if z < a:
            st.error("'Kab tak' ki date 'Kab se' ke baad honi chahiye."); return None
        return a, z
    return dt.date(2000, 1, 1), dt.date(2100, 1, 1)

def _rk_sub(p):
    return "Shuru se aaj tak" if p[0].year == 2000 else f"{p[0]:%d-%m-%Y} se {p[1]:%d-%m-%Y}"

def _rk_iso(x):
    try:
        return dt.date.fromisoformat(str(x)[:10])
    except ValueError:
        return None

# ---------- LR list ----------
def _rk_nb(t):
    """LR ka baaki = total - advance"""
    if not False:
        return t
    ix = [i for i, h in enumerate(t["heads"]) if h[0] != "Baaki Rs"]
    return {**t, "heads": [("LR par mila Rs" if h[0] == "Mila Rs" else h[0], *h[1:]) for h in t["heads"] if h[0] != "Baaki Rs"], "rows": [[r[i] for i in ix] for r in t["rows"]]}

def rk_lr_table(rows, title="LR list"):
    return _rk_nb({"title": title, "total": True, "heads": [("Date", 54, "d"), ("LR No", 48, "t"), ("Consignor", 116, "t"), ("Consignee", 118, "t"), ("From", 62, "t"), ("To", 62, "t"), ("Truck", 66, "t"), ("Maal", 84, "t"), ("Pkgs", 34, "n"), ("Weight", 46, "t"),
            ("Bhada type", 42, "c"), ("Total Rs", 62, "r"), ("Mila Rs", 58, "r"), ("Baaki Rs", 62, "r")],
            "rows": [[_lr_date(r) or "", str(r["lr_no"]), r.get("consignor", ""), r.get("consignee", ""), r.get("frm", ""), r.get("to", ""), str(r.get("truck") or "").upper(), _rk_goods(r), _rk_pk(r), wtxt(r), str(r.get("ftype") or ""),
                      _rk_tot(r), _rk_got(r), round(_rk_tot(r) - _rk_got(r), 2)] for r in sorted(rows, key=lambda r: (_lr_date(r) or dt.date.max, _rk_no(r)))]})

def rk_lr_day(rows):
    by, bm = {}, {}
    for r in rows:
        d = _lr_date(r)
        if d:
            for g, k in ((by, d), (bm, d.replace(day=1))):
                x = g.setdefault(k, [0, 0.0, 0.0]); x[0] += 1; x[1] += _rk_tot(r); x[2] += _rk_got(r)
    H = lambda n, k: [(n, 90, k), ("LR", 50, "n"), ("Total Rs", 100, "r"), ("Mila Rs", 100, "r"), ("Baaki Rs", 100, "r")]
    f = lambda v: [v[0], round(v[1], 2), round(v[2], 2), round(v[1] - v[2], 2)]
    return [_rk_nb(t) for t in [{"title": "Month-wise", "total": True, "heads": H("Mahina", "t"), "rows": [[k.strftime("%B %Y")] + f(v) for k, v in sorted(bm.items())]},
            {"title": "Day-wise", "total": True, "heads": H("Date", "d"), "rows": [[k] + f(v) for k, v in sorted(by.items())]}]]

def rk_lr_pdf(rows, a, z, key="rklr"):
    """Purani LR report ke saath PDF button."""
    rk_buttons("LR Report", _rk_sub((a, z)), rk_lr_day(rows) + [rk_lr_table(rows)], (), key, xl=False)

def rk_reg_pdf(rows, period, key="rkreg"):
    rk_buttons("LR Register", period, [{"title": "", "heads": [("SN", 26, "n"), ("Date", 54, "d"), ("LR No", 56, "t"), ("Consignor", 150, "t"), ("Consignee", 150, "t"), ("From", 76, "t"), ("To", 76, "t"), ("Truck No", 74, "t")],
                "rows": [[i + 1, _rk_iso(r.get("date")) or str(r.get("date") or ""), str(r.get("lr_no", "")), r.get("consignor", ""), r.get("consignee", ""), r.get("frm", ""), r.get("to", ""), str(r.get("truck") or "").upper()] for i, r in enumerate(rows)]}], (), key, xl=False)

# ---------- Invoice report ----------
def _rk_calc(b):
    """(rakam GST ke bina, GST, GST kaun bharega, bill total)"""
    rate, _i, taxable, tax, grand = tax_calc(b); m = tax_mode(b.get("tax")); return round(taxable, 2), round(tax, 2) if m.startswith("FCM") else 0.0, "" if m == "NONE" or not rate else f"RCM {rate:g}%" if m.startswith("RCM") else f"{rate:g}%", round(grand, 2)

def _rk_blrs(r, b):
    return [str(x) for x in (b.get("lrs") or [y.get("lr_no") for y in b.get("rows") or b.get("lines") or [] if isinstance(y, dict)]) if str(x or "").strip()] or [str(r["lr_no"])]

def rk_invoice():
    st.subheader("🧾 Invoice Report")
    p = _rk_period("rki_")
    if not p:
        return
    rows = [(r, r["bill"], _rk_iso(r["bill"].get("inv_date")) or _lr_date(r)) for r in lr_all(True) if (r.get("bill") or {}).get("inv_no")]
    rows = sorted([x for x in rows if x[2] and p[0] <= x[2] <= p[1]], key=lambda x: (x[2], _rk_no({"lr_no": x[1]["inv_no"]})))
    ps = {}
    for _r, b, _d in rows:
        ps.setdefault(_pkey(b.get("buyer")), str(b.get("buyer") or "").strip())
    who = st.selectbox("Party", [""] + sorted(ps, key=lambda k: ps[k].lower()), key="rki_p", format_func=lambda k: ps.get(k, "Sabhi party"))
    if who:
        rows = [x for x in rows if _pkey(x[1].get("buyer")) == who]
    T, by, bm = [], {}, {}
    for r, b, d in rows:
        amt, gst, how, tot = _rk_calc(b); T.append([str(b["inv_no"]), d, str(b.get("buyer") or ""), str(b.get("buyer_gstin") or ""), ", ".join(_rk_blrs(r, b)), amt, gst, how, tot])
        for g, k in ((by, _pkey(b.get("buyer"))), (bm, d.replace(day=1))):
            x = g.setdefault(k, [0, 0.0, 0.0, 0.0]); x[0] += 1; x[1] += amt; x[2] += gst; x[3] += tot
    f = lambda v: [v[0]] + [round(y, 2) for y in v[1:]]
    H = [("Bill", 45, "n"), ("Rakam Rs", 90, "r"), ("GST Rs", 80, "r"), ("Bill Total Rs", 95, "r")]
    ts = [{"title": "Invoice list", "total": True, "heads": [("Invoice No", 66, "t"), ("Date", 54, "d"), ("Party (Bill to)", 150, "t"), ("GSTIN", 92, "t"), ("LR No", 96, "t"), ("Rakam Rs", 74, "r"), ("GST Rs", 62, "r"), ("GST", 58, "c"), ("Bill Total Rs", 78, "r")], "rows": T},
          {"title": "Party-wise", "total": True, "heads": [("Party", 220, "t")] + H, "rows": [[ps[k]] + f(v) for k, v in sorted(by.items(), key=lambda x: -x[1][3])]},
          {"title": "Month-wise", "total": True, "heads": [("Mahina", 220, "t")] + H, "rows": [[k.strftime("%B %Y")] + f(v) for k, v in sorted(bm.items())]}]
    rk_show("Invoice Report" + (f" - {ps[who]}" if who else ""), _rk_sub(p), ts if T else ts[:1], (("Kul bill", str(len(T))), ("Rakam (bina GST)", round(sum(x[5] for x in T), 2)), ("GST", round(sum(x[6] for x in T), 2)), ("Bill Total", round(sum(x[8] for x in T), 2))), "rki")
    if any(str(x[7]).startswith("RCM") for x in T):
        st.caption("RCM wala GST party khud bharti hai, isliye wo Bill Total mein nahi juda.")

# ---------- Consignor / Consignee ledger aur party-wise baaki ----------
def _rk_payer(r):
    return str(r.get("consignee" if _rk_ft(r) == "topay" else "consignor") or r.get("consignor") or r.get("consignee") or "").strip()

def _rk_book():
    """Har entry: party, date, LR/Bill, vivran, rakam (Dr), mila (Cr). Bill bana ho to bill wali party aur bill ki rakam, warna To Pay = consignee, baaki = consignor."""
    rows = lr_all(True); ent, billed = [], {}
    for r in rows:
        b = r.get("bill") or {}
        if not b.get("inv_no"):
            continue
        amt, _g, _h, tot = _rk_calc(b); ls = [x for x in b.get("lines") or b.get("rows") or [] if isinstance(x, dict)]
        w = {_norm_no(x.get("lr_no")): num(x.get("amount")) for x in ls}; nos = _rk_blrs(r, b)
        for n in nos:
            k = _norm_no(n); billed[k] = {"party": str(b.get("buyer") or "").strip(), "inv": str(b["inv_no"]), "amt": round(tot * w[k] / sum(w.values()), 2) if sum(w.values()) and k in w else round(tot / len(nos), 2)}
        ent.append({"party": str(b.get("buyer") or "").strip(), "date": _rk_iso(b.get("inv_date")) or _lr_date(r) or dt.date.today(), "o": 0, "no": f"Bill {b['inv_no']}", "txt": "LR " + ", ".join(nos), "dr": tot, "cr": 0.0})
        if num(b.get("amt_recd")):
            ent.append({"party": str(b.get("buyer") or "").strip(), "date": _rk_iso(b.get("inv_date")) or _lr_date(r) or dt.date.today(), "o": 2, "no": f"Bill {b['inv_no']}", "txt": "Bill par mila", "dr": 0.0, "cr": num(b["amt_recd"])})
    for r in rows:
        k = _norm_no(r["lr_no"]); b = billed.get(k); d = _lr_date(r) or dt.date.today(); due = b["amt"] if b else _rk_tot(r); who = b["party"] if b else _rk_payer(r)
        way = f"{r.get('frm', '')} - {r.get('to', '')}".strip(" -"); txt = " | ".join(x for x in (way, str(r.get("truck") or "").upper(), _rk_goods(r)) if x)
        if not b and due:
            ent.append({"party": who, "date": d, "o": 0, "no": f"LR {r['lr_no']}", "txt": txt, "dr": due, "cr": 0.0})
        got = max(num(r.get("advance")), due) if _rk_ft(r) in ("paid", "prepaid") else num(r.get("advance"))
        if got:
            ent.append({"party": who, "date": d, "o": 1, "no": f"LR {r['lr_no']}", "txt": "Bhada mila (Paid)" if _rk_ft(r) in ("paid", "prepaid") else "LR par advance mila", "dr": 0.0, "cr": got})
    return rows, ent, billed

def _rk_names(rows, role):
    out = {}
    for r in rows:
        for n in ([r.get("consignor")] if role != "Consignee" else []) + ([r.get("consignee")] if role != "Consignor" else []) + ([(r.get("bill") or {}).get("buyer")] if role == "Sabhi party" else []):
            if str(n or "").strip():
                out.setdefault(_pkey(n), str(n).strip())
    return out

def rk_ledger():
    st.subheader("📗 Consignor / Consignee Ledger")
    role = st.radio("Kiska ledger?", ["Consignor", "Consignee", "Sabhi party"], horizontal=True, key="rkl_r")
    rows, ent, billed = _rk_book(); names = _rk_names(rows, role)
    if not names:
        st.info("Abhi koi party kisi saved LR mein nahi hai."); return
    if st.session_state.get("rkl_p") not in names:
        st.session_state["rkl_p"] = None
    pk = st.selectbox("Party chunein", sorted(names, key=lambda k: names[k].lower()), index=None, key="rkl_p", format_func=lambda k: names.get(k, ""), placeholder="Naam type karke dhoondhein")
    p = _rk_period("rkl_", "Financial year", True)
    if not pk or not p:
        return
    mine = [e for e in ent if _pkey(e["party"]) == pk]
    if st.checkbox("Jin LR ka bhada doosri party degi wo bhi dikhayein (rakam nahi judegi)", value=True, key="rkl_e"):
        for r in rows:
            b = billed.get(_norm_no(r["lr_no"])); who = b["party"] if b else _rk_payer(r)
            if _pkey(who) != pk and pk in (_pkey(r.get("consignor")), _pkey(r.get("consignee"))):
                mine.append({"date": _lr_date(r) or dt.date.today(), "o": 0, "no": f"LR {r['lr_no']}", "txt": f"{r.get('frm', '')} - {r.get('to', '')} | Bhada {who} dega", "dr": 0.0, "cr": 0.0})
    mine.sort(key=lambda e: (e["date"], e["o"], e["no"]))
    op = bal = round(sum(e["dr"] - e["cr"] for e in mine if e["date"] < p[0]), 2); T = [["", "", "Opening balance", None, None, op]] if p[0].year > 2000 else []
    for e in mine:
        if p[0] <= e["date"] <= p[1]:
            bal = round(bal + e["dr"] - e["cr"], 2); T.append([e["date"], e["no"], e["txt"], e["dr"] or None, e["cr"] or None, bal])
    dr, cr = (round(sum(x[i] or 0 for x in T), 2) for i in (3, 4))
    rk_show(f"Ledger - {names[pk]}", _rk_sub(p), [{"title": "", "sheet": "Ledger", "total": True, "nosum": ("Baaki Rs",), "heads": [("Date", 54, "d"), ("LR / Bill", 74, "t"), ("Vivran", 210, "t"), ("Rakam Rs (Dr)", 74, "r"), ("Mila Rs (Cr)", 74, "r"), ("Baaki Rs", 74, "r")], "rows": T}],
            (("Opening", op), ("Rakam", dr), ("Mila", cr), ("Lena baaki" if bal >= 0 else "Party ka jama", abs(bal))), "rkl")
    st.caption("Baaki mein minus (-) ka matlab party ka paisa jama hai. Bill bana ho to bill wali party ka naam aur bill ki rakam, warna To Pay LR consignee ka aur baaki LR consignor ka. Mila = LR ka advance aur Paid LR (baad mein aaya payment is software mein likha nahi jaata).")

def rk_due():
    st.subheader("👥 Party-wise baaki")
    _rows, ent, _b = _rk_book(); g = {}
    for e in ent:
        x = g.setdefault(_pkey(e["party"]), [e["party"] or "(naam nahi likha)", 0.0, 0.0]); x[1] += e["dr"]; x[2] += e["cr"]
    only = st.checkbox("Sirf jinse paisa baaki hai", value=True, key="rkd_o")
    T = sorted([[x[0], round(x[1], 2), round(x[2], 2), round(x[1] - x[2], 2)] for x in g.values() if not only or x[1] - x[2] > .5], key=lambda x: -x[3])
    rk_show("Party-wise baaki", f"{dt.date.today():%d-%m-%Y} tak", [{"title": "", "sheet": "Party baaki", "total": True, "heads": [("Party", 240, "t"), ("Kul rakam Rs", 95, "r"), ("Mil chuka Rs", 95, "r"), ("Baaki Rs", 95, "r")], "rows": T}], (("Party", str(len(T))), ("Kul baaki", round(sum(x[3] for x in T), 2))), "rkd")
    st.caption("Bill bana ho to bill wali party ka naam aur bill ki rakam, warna To Pay LR consignee ka aur baaki LR consignor ka. Mila = LR ka advance aur Paid LR (baad mein aaya payment is software mein likha nahi jaata).")

# ---------- Truck-wise ----------
def _rk_trucks(r):
    """{key: naam}"""
    return {re.sub(r"[^A-Z0-9]", "", str(x).upper()): str(x).strip().upper() for x in [r.get("truck")] if re.sub(r"[^A-Z0-9]", "", str(x).upper())}

def rk_truck():
    st.subheader("🚛 Truck-wise Report")
    p = _rk_period("rkt_")
    if not p:
        return
    rows = [r for r in lr_all() if _lr_date(r) and p[0] <= _lr_date(r) <= p[1]]; g, nm = {}, {}
    for r in rows:
        for k, n in (_rk_trucks(r) or {"": "(truck nahi likha)"}).items():
            nm.setdefault(k, n); g.setdefault(k, []).append(r)
    tk = st.selectbox("Truck", ["*"] + sorted(k for k in g if k), key="rkt_t", format_func=lambda k: "Sabhi truck" if k == "*" else nm.get(k, k))
    if tk != "*" and tk in g:
        L = g[tk]; t = rk_lr_table(L, "")
        rk_show(f"Truck Report - {nm[tk]}", _rk_sub(p), [t], (("LR", str(len(L))), ("Total", round(sum(map(_rk_tot, L)), 2)), ("LR par mila", round(sum(map(_rk_got, L)), 2)), ("Baaki", round(sum(_rk_tot(r) - _rk_got(r) for r in L), 2))), "rkt1"); return
    T = [[nm[k], len(v), _rk_pk_sum(v), ", ".join(dict.fromkeys(str(r.get("to") or "").strip() for r in v if r.get("to"))), max(map(_lr_date, v)), round(sum(map(_rk_tot, v)), 2), round(sum(map(_rk_got, v)), 2), round(sum(_rk_tot(r) - _rk_got(r) for r in v), 2)] for k, v in sorted(g.items(), key=lambda x: (x[0] == "", x[0]))]
    rk_show("Truck-wise Report", _rk_sub(p), [_rk_nb({"title": "", "sheet": "Truck-wise", "total": True, "heads": [("Truck", 84, "t"), ("LR", 34, "n"), ("Pkgs", 44, "n"), ("Kahan gaya", 170, "t"), ("Aakhri LR", 56, "d"), ("Total Rs", 74, "r"), ("Mila Rs", 74, "r"), ("Baaki Rs", 74, "r")], "rows": T})],
            (("Truck", str(len([k for k in g if k]))), ("LR", str(len(rows))), ("Total", round(sum(map(_rk_tot, rows)), 2))), "rkt")

def _rk_pk_sum(v):
    return round(sum(map(_rk_pk, v)), 2)

# ---------- Reports page ----------
def rep_center():
    R = {"📄 LR Report (day / month / LR list)": reports_page, "🧾 Invoice Report": rk_invoice, "🚛 Truck-wise Report": rk_truck, "📗 Consignor / Consignee Ledger": rk_ledger, "👥 Party-wise baaki": rk_due}
    w = st.selectbox("📑 Kaunsi report chahiye?", list(R), key="rk_which") if len(R) > 1 else list(R)[0]
    R[w]()

MENU = ["Naya LR", "Saved LR", "🧾 Bill", "🗂️ Saved Bills", "🏢 Parties", "📒 LR Register", "🚛 Truck Report", "📊 Reports", "Company Details", "🔐 Password"]
if st.session_state.get("_open_bill_next"):
    open_bill_cb(st.session_state.pop("_open_bill_next"))
page = st.radio("Menu", MENU, horizontal=True, key="page", label_visibility="collapsed")
if page not in ("Naya LR", "🧾 Bill", "Company Details", "💾 Backup", "🔐 Password", "🚚 Challan", "Subscription"):   # list wale page chaude, taaki Edit / Delete dikhe
    st.markdown("<style>[data-testid='stMainBlockContainer'], .block-container {max-width: 1500px !important;}</style>", unsafe_allow_html=True)
if page != "📒 LR Register":
    st.session_state["rg_edit"] = None      # adhura badlav agli nayi entry par na lage
_del_msg()   # kisi bhi page par delete ka jawab

if page == "🔐 Password":
    st.subheader("Password badlein")
    with st.form("pw_change", clear_on_submit=True):
        old = st.text_input("Purana password", type="password")
        n1 = st.text_input("Naya password", type="password")
        n2 = st.text_input("Naya password dobara", type="password")
        if st.form_submit_button("💾 Password badlein", type="primary", use_container_width=True):
            try:
                if not pw_check(old, pw_get()):
                    st.error("Purana password galat hai.")
                elif len(n1) < 4:
                    st.error("Naya password kam se kam 4 akshar ka rakhein.")
                elif n1 != n2:
                    st.error("Naye dono password ek jaise nahi hain.")
                else:
                    pw_set(n1)
                    st.success("Password badal gaya. Agli baar naya password daalein.")
            except Exception as e:
                st.error(f"Password nahi badla: {e}")
    st.caption("Password bhool jaayein to Streamlit Secrets mein MASTER_PASSWORD = \"koi password\" daalkar usse khol sakte hain, phir yahan naya password rakh dein.")
    st.divider()
    if st.button("🚪 Logout", use_container_width=True):
        st.session_state["auth"] = False
        st.rerun()

if page == "🧾 Bill":
    bill_page()

if page == "🗂️ Saved Bills":
    saved_bills_page()

if page == "🏢 Parties":
    parties_page()

if page == "📒 LR Register":
    register_page()

if page == "🚛 Truck Report":
    truck_page()

if page == "📊 Reports":
    rep_center()


if page == "Naya LR":
    if st.session_state.get("edit_lr"):
        st.info(f"✏️ Edit mode: LR {st.session_state['edit_lr']} - badlav karke PDF download karein, LR apne aap update ho jaayega.")
    _g = st.session_state.get("audio_gen", 0)
    st.audio_input("🎤 Mic dabake bolein, phir rok dein", key=f"mic_{_g}")
    st.file_uploader("📁 Ya voice file upload karein (WhatsApp voice note, mp3, m4a, wav, ogg, opus)",
                     type=["wav", "mp3", "m4a", "aac", "ogg", "opus", "oga", "flac"], key=f"upl_{_g}")
    st.text_area("Ya yahan type karein / bola hua text edit karein", key="spoken", height=80)
    st.button("🤖 Form bharein", type="primary", use_container_width=True, on_click=do_fill)
    if "msg" in st.session_state:
        kind, txt = st.session_state.pop("msg")
        getattr(st, kind)(txt)

    st.subheader("LR Form")
    plist = parties()
    c1, c2 = st.columns(2)
    c1.text_input("G.C. No. (LR No.)", key="f_lr_no")
    c2.date_input("Date", key="f_date", format="DD-MM-YYYY")
    _no = _norm_no(st.session_state["f_lr_no"])
    if _no and _no in lr_numbers() and _norm_no(st.session_state.get("edit_lr")) != _no:
        st.warning(f"⚠️ LR {st.session_state['f_lr_no'].strip()} pehle se ban chuki hai! Naya LR number daalein, "
                   "ya purani LR badalni ho to 'Saved LR' se Edit karein.")
    _party_block()
    st.markdown("**Items** (Packages · Method of Packing · Description · Weight sirf pehli line mein)")
    _wtext, _wunit = parse_wt(st.session_state["f_weight"])
    for i in range(int(st.session_state["n_items"])):
        if i:
            st.markdown(f"<div style='margin-top:4px;font-size:0.85em;opacity:.7'>Item {i + 1}</div>", unsafe_allow_html=True)
        if i == 0:
            a, b, w1, w2 = st.columns([1, 1.6, 1.5, 1.1])
        else:   # doosre item mein weight nahi - khaali jagah na bane
            a, b = st.columns([1, 1.6])
        a.text_input("Packages", key=f"f_ipk_{i}", placeholder="Pkgs")
        b.text_input("Method of Packing", key=f"f_ipack_{i}", placeholder="Packing")
        # Description: poori chaudai, 2 line ooncha - lamba description poora dikhe
        st.text_area("Description (said to contain)", key=f"f_idesc_{i}", height=72, placeholder="Description (lamba ho to bhi yahan poora likhein)")
        if i == 0:   # Actual / Charged weight sirf pehle item ke saath; 2nd, 3rd item mein khaali
            w1.text_input("Weight Actual", key="f_weight", placeholder="2 MT / 500 KG / Fixed", on_change=_lr_rate_cb,
                          help="Unit saath mein likhein: 2 MT, 500 KG, 20 quintal ya Fixed. Sirf number likha to KG maana jaayega.")
            w2.text_input("Weight Charged", value=wtxt({"weight": _wtext, "wunit": _wunit}, "cweight"), disabled=True,
                          help="Apne aap bharta hai: MT, KG ya FIXED")
    st.radio("LR ke 'No. of Articles' khaane mein kya chhape?", ["LOOSE", "NO"], key="f_art", horizontal=True,
             format_func={"LOOSE": "LOOSE (chhapi hui LR jaisa)", "NO": "Packages ki sankhya"}.get)
    i1, i2 = st.columns(2)
    i1.button("➕ Item jodein", use_container_width=True, on_click=add_item, disabled=st.session_state["n_items"] >= MAXI)
    i2.button("➖ Aakhri item hatayein", use_container_width=True, on_click=del_item, disabled=st.session_state["n_items"] <= 1)
    r1, r2, r3 = st.columns(3)
    r1.text_input("Rate Rs.", key="f_rate", on_change=_lr_rate_cb, placeholder="jaise 850",
                  help="Rate daalte hi Freight apne aap ban jaata hai (Weight x Rate). Freight haath se bhi badal sakte hain. Ye rate bill mein bhi jaata hai.")
    r2.selectbox("Rate kis par", list(RATE_UNITS), key="f_runit", format_func=RATE_UNITS.get, on_change=_lr_rate_cb)
    if num(st.session_state.get("f_rate")):
        r3.caption(f"Freight = {st.session_state.get('f_weight') or '?'} x Rs {st.session_state['f_rate']} {RATE_UNITS[st.session_state['f_runit']].lower()}")
    c1, c2, c4, c3 = st.columns(4)
    c1.selectbox("Prepaid / To Pay", FTYPES, key="f_ftype")
    c2.text_input("Freight Rs.", key="f_freight"); c4.text_input("Hamali Rs.", key="f_hamali"); c3.text_input("Advance Rs.", key="f_advance")
    c1, c2 = st.columns(2)
    c1.text_input("Value (maal ki keemat)", key="f_value")
    c2.text_input("Party's Invoice No. (ek se zyada ho to comma se alag karein)", key="f_invoice")
    c1.text_input("PO Number", key="f_po", placeholder="Purchase Order no. (na ho to khaali)")
    c2.text_input("E-Sugam No. / E-Way Bill No.", key="f_esugam")
    _m = lr_money({k: st.session_state["f_" + k] for k in ("freight", "hamali", "advance", "ftype")})
    st.write(f"**Total: Rs {inr(_m[2])}  |  {'To Pay' if st.session_state['f_ftype'] == 'To Pay' else 'Balance'}: Rs {inr(_m[4])}**")

    if os.path.exists(SIGN):
        st.session_state.setdefault("f_sign", True)
        st.checkbox("✍️ Digital signature lagayein", key="f_sign")
    else:
        st.session_state["f_sign"] = True
        st.caption("✍️ Digital signature lagana ho to 'Company Details' mein sign ki photo upload karein. Tab tak Authorised Signatory ki jagah khaali chhapegi.")
    d = {k: st.session_state["f_" + k] for k in KEYS}
    d["items"] = get_items(st.session_state)
    d["packages"], d["packing"], d["descr"] = items_summary(d["items"])
    d["sign"] = st.session_state["f_sign"]
    d["weight"], d["wunit"] = parse_wt(st.session_state["f_weight"])
    d["cweight"] = ""; d["cunit"] = d["wunit"]
    d["ftype"] = st.session_state["f_ftype"]; d["date"] = str(st.session_state["f_date"])
    d["consignor_gst"] = str(st.session_state["f_cnor_gst"]).strip().upper()
    d["consignee_gst"] = str(st.session_state["f_cnee_gst"]).strip().upper()
    d["consignor_addr"] = str(st.session_state["f_cnor_addr"]).strip(); d["consignee_addr"] = str(st.session_state["f_cnee_addr"]).strip()
    d["art"] = st.session_state["f_art"]
    d["truck"] = d["truck"].strip().upper(); d["lr_no"] = d["lr_no"].strip()
    d["po_no"] = str(st.session_state.get("f_po", "")).strip()
    d["rate"] = str(st.session_state.get("f_rate", "")).strip(); d["runit"] = st.session_state.get("f_runit", "MT")
    copy_choice("ncopy_new")
    b1, b2, b3 = st.columns(3)
    editing = st.session_state.get("edit_lr")
    sv = "💾 Update" if editing else "💾 Save"
    pdf = make_pdf(d)
    fname = pdf_name(d)
    wa_to = cfg("WA_TO", "")
    if wa_ready() and wa_number(wa_to):
        st.checkbox(f"📲 PDF download karte hi WhatsApp par {wa_number(wa_to)} ko bhejein", value=True, key="f_wa")
    send = wa_ready() and wa_number(wa_to) and st.session_state.get("f_wa", True)
    if send:
        summary = f"{d['lr_no']} | {d['frm']} se {d['to']} | {d['consignor']}"[:200]
        caption = f"LR No: {d['lr_no']}\n{d['frm']} to {d['to']}\nConsignor: {d['consignor']}\nConsignee: {d['consignee']}\nTruck: {d['truck']}\nGoods: {d['packages']} {d['packing']} {d['descr']}"
        b1.button(f"{sv} + 📄 PDF + WhatsApp", use_container_width=True, type="primary", key="go_lrwa", on_click=_defer_cb, args=("go_lrwa",))
        _run_defer("go_lrwa", dl_cb, (d, pdf, fname, wa_to, caption, summary), dl=(pdf, fname))
    else:
        b1.button(f"{sv} + 📄 PDF", use_container_width=True, type="primary", key="go_lrpdf", on_click=_defer_cb, args=("go_lrpdf",))
        _run_defer("go_lrpdf", dl_cb, (d,), dl=(pdf, fname))
        if not wa_ready():
            st.caption("WhatsApp par apne aap bhejne ke liye secrets mein WA_TOKEN aur WA_PHONE_ID daalein.")
    b2.button(f"{sv} + 🖨️ Print", use_container_width=True, key="go_lrprint", on_click=_defer_cb, args=("go_lrprint",))
    _run_defer("go_lrprint", save_print_cb, (d,))
    b3.button("🔳 QR (PNG)", use_container_width=True, key="go_qr", on_click=_defer_cb, args=("go_qr",))
    if "go_qr" in (st.session_state.get("_defer"), st.session_state.get("_autodl")):
        try:
            _run_defer("go_qr", lambda: True, dl=(qr_png(lr_qr_payload(d)), f"{d['lr_no']}_QR.png", "image/png"))
        except (ValueError, KeyError, IndexError) as e:
            b3.caption(f"QR nahi bana: {e}")
    if st.session_state.pop("do_print_lr", False):
        st.caption("LR save ho gaya. Print window na khule (mobile par) to ye button dabayein:")
        print_button(pdf, "🖨️ LR Print karein", "plr", auto=True)
    if "msg2" in st.session_state:
        kind, txt = st.session_state.pop("msg2")
        getattr(st, kind)(txt)
    st.button("🧾 Is LR ka Bill banayein", use_container_width=True, key="go_bill", on_click=_defer_cb, args=("go_bill",))
    _run_defer("go_bill", bill_from_form_cb, (d,))
    st.button("➕ Naya LR (form saaf)", use_container_width=True, on_click=reset_form)

if page == "Saved LR":
    st.caption("Storage: " + storage_mode())
    try:
        rows = lr_all()
    except Exception as e:
        rows = []
        st.error(f"Saved LR nahi mil paye: {e}")
    if not rows:
        st.info("Abhi koi LR save nahi hua. PDF download karte hi LR apne aap save ho jaata hai.")
    else:
        q = st.text_input("🔎 Khojein (LR number, party, truck, city...)", key="lr_q").strip().lower()
        def _line(r):
            return " ".join(str(r.get(k, "")) for k in ("lr_no", "consignor", "consignee", "frm", "to", "truck", "invoice")).lower()
        shown = [r for r in rows if q in _line(r)] if q else rows
        def _dd(x):
            try:
                return dt.date.fromisoformat(str(x)).strftime("%d-%m-%Y")
            except ValueError:
                return str(x)
        df = pd.DataFrame([{"G.C. No": r["lr_no"], "Date": _dd(r["date"]), "Consignor": r["consignor"], "Consignee": r["consignee"],
                            "From": r["frm"], "To": r["to"], "Truck": r["truck"], "Weight": wtxt(r), "Freight": r["freight"], "Hamali": r["hamali"],
                            "Advance": r["advance"], "Type": r["ftype"], "Invoice": r["invoice"],
                            "Bill No": (r.get("bill") or r.get("billed_in") or {}).get("inv_no", "")} for r in shown])
        pick_table(df, [A_lr(r) for r in shown], "tb6")
        st.caption(CLICK)
        if shown:
            idx = st.selectbox("Edit karne ke liye LR chunein", range(len(shown)), key="lr_pick",
                               format_func=lambda i: f"{shown[i]['lr_no']} | {_dd(shown[i]['date'])} | {shown[i]['consignee']}")
            e1, e2 = st.columns(2)
            e1.button("✏️ Ye LR edit karein / PDF dobara banayein", type="primary", use_container_width=True,
                      on_click=edit_lr_cb, args=(shown[idx],))
            e2.button("🧾 Bill dekhein" if (shown[idx].get("bill") or shown[idx].get("billed_in")) else "🧾 Is LR ka Bill banayein", use_container_width=True,
                      on_click=open_bill_cb, args=(shown[idx]["lr_no"],))
            delete_ui("lr", shown[idx]["lr_no"], f"LR {shown[idx]['lr_no']}")
            copy_choice("ncopy_saved")
            p1, p2 = st.columns(2)
            with p1:
                try:
                    print_button(make_pdf(shown[idx]), f"🖨️ LR {shown[idx]['lr_no']} Print", "slr")
                except Exception as e:
                    st.caption(f"LR print nahi bana: {e}")
            with p2:
                if shown[idx].get("bill"):
                    try:
                        print_button(make_bill_pdf(shown[idx], shown[idx]["bill"]), f"🖨️ Bill {shown[idx]['bill'].get('inv_no', '')} Print", "sbill")
                    except Exception as e:
                        st.caption(f"Bill print nahi bana: {e}")
        else:
            st.warning("Koi LR nahi mila.")
        st.download_button("⬇️ Excel/CSV", df.to_csv(index=False).encode("utf-8-sig"), "lr_list.csv", "text/csv")

if page == "Company Details":
    st.caption("Ye details LR ke PDF mein upar chhapti hain. Badalkar Save karein.")
    FIELDS = [("COMPANY_NAME", "Company ka naam", ""), ("TAGLINE", "Tagline (naam ke neeche wali line)", ""),
              ("COMPANY_ADDRESS", "Poora address", ""), ("GSTIN", "GSTIN", ""),
              ("MOBILES", "Mobile numbers (comma se alag, max 4)", ""), ("EMAIL", "Email", ""),
              ("LR_COPIES", "LR ki copies (comma se alag; har copy ka alag page)", "CONSIGNEE COPY,CONSIGNOR COPY,DRIVER COPY,TRANSPORTER COPY"),
              ("APP_URL", "App ka online link (QR scan par LR isi se khulega, jaise https://xxxx.streamlit.app)", ""), ("LR_START", "Pehla G.C. No. (is software se banne wala)", "45013"), ("LR_PREFIX", "G.C. No. ka prefix (na ho to khaali)", ""),
              ("WA_TO", "WhatsApp number jis par LR PDF jaana hai (country code ke saath)", ""),
              ("BILL_PREFIX", "Bill number ka prefix (jaise SA26-27/)", "INV/"),
              ("BILL_START", "Pehla bill number (is software se banne wala, jaise 286)", "1"),
              ("BILL_COPIES", "Bill ki copies (comma se alag, jaise ORIGINAL FOR RECIPIENT,DUPLICATE FOR TRANSPORTER)", "ORIGINAL FOR RECIPIENT"),
              ] + BANK_FIELDS
    with st.form("company"):
        vals = {k: st.text_input(lab, value=cfg(k, dflt), key="cfg_" + k) for k, lab, dflt in FIELDS}
        logo = st.file_uploader("Logo (png/jpg) - LR ke upar-baayen kone mein lagega", type=["png", "jpg", "jpeg"])
        stamp_up = st.file_uploader("Rubber stamp (png/jpg) - bill par sign ke saath lagega", type=["png", "jpg", "jpeg"])
        sign_up = st.file_uploader("Digital signature (safed kaagaz par sign ki photo, png/jpg) - LR aur bill mein Authorised Signatory ke upar lagega", type=["png", "jpg", "jpeg"])
        if st.form_submit_button("💾 Save Company Details", use_container_width=True):
            if _sb():
                kv_set("__COMPANY__", json.dumps({k: v.strip() for k, v in vals.items()}, ensure_ascii=False)); company_kv.clear()
            else:
                with db() as c:
                    for k, v in vals.items():
                        c.execute("insert or replace into settings values(?,?)", (k, v.strip()))
            try:
                if logo is not None:
                    open(LOGO, "wb").write(prep_png(logo.getvalue(), max_w=420))
                if stamp_up is not None:
                    open(STAMP, "wb").write(prep_png(stamp_up.getvalue(), ink=(88, 60, 185), max_w=900))
                if sign_up is not None:
                    open(SIGN, "wb").write(prep_png(sign_up.getvalue(), ink=(20, 50, 200), max_w=700))
            except Exception as e:
                st.error(f"Image process nahi hui: {e}")
            st.success("Save ho gaya. Ab se PDF mein ye details aayengi.")
    cc1, cc2 = st.columns(2)
    if os.path.exists(LOGO):
        cc1.image(LOGO, width=90, caption="Current logo")
    if os.path.exists(SIGN):
        cc2.image(SIGN, width=140, caption="Current signature")
    if os.path.exists(STAMP):
        st.image(STAMP, width=200, caption="Current rubber stamp")

st.session_state.pop("_defer", None)   # na chala ho to agli baar mat chalao
