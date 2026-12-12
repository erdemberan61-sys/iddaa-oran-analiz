import os
import re
import time
import sqlite3
import requests
from datetime import datetime, timedelta, timezone
from flask import Flask, render_template_string, jsonify, request

app = Flask(__name__)

BASE_DIR = os.environ.get("ANDROID_PRIVATE", os.path.abspath(os.path.dirname(__file__)))
DB_PATH = os.path.join(BASE_DIR, "iddaa_analiz.db")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Linux; Android 13; SM-G991B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://www.iddaa.com",
    "Referer": "https://www.iddaa.com/"
}

def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS maclar (
            iddaa_id INTEGER PRIMARY KEY,
            bri INTEGER,
            ev_sahibi TEXT,
            deplasman TEXT,
            mac_zamani INTEGER,
            tarih_str TEXT,
            ms_1 REAL, ms_0 REAL, ms_2 REAL,
            alt_25 REAL, ust_25 REAL,
            kg_var REAL, kg_yok REAL,
            iy_1 REAL, iy_0 REAL, iy_2 REAL,
            durum TEXT DEFAULT 'Bekliyor',
            iy_skor TEXT,
            ms_skor TEXT,
            kazanan_ms TEXT,
            kazanan_au TEXT,
            kazanan_kg TEXT,
            kazanan_iy TEXT,
            tahmin_kayit TEXT
        )
    """)
    # Mevcut veritabanı tablolarına tahmin_kayit sütunu yoksa ekle
    cols = [r["name"] for r in conn.execute("PRAGMA table_info(maclar)").fetchall()]
    if "tahmin_kayit" not in cols:
        conn.execute("ALTER TABLE maclar ADD COLUMN tahmin_kayit TEXT")

    su_an = int(time.time())
    conn.execute("""
        UPDATE maclar SET
            durum = 'Bekliyor',
            iy_skor = NULL, ms_skor = NULL,
            kazanan_ms = NULL, kazanan_au = NULL, kazanan_kg = NULL, kazanan_iy = NULL
        WHERE durum = 'Bitti' AND mac_zamani > ?
    """, (su_an - 6600,))
    conn.commit()
    conn.close()

STOP_WORDS = {"fc", "fk", "sk", "cf", "sc", "ac", "as", "cd", "ca", "club", "spor", "united", "utd", "city", "town", "athletic", "real", "sporting", "de", "la", "el", "al", "bc", "ik", "bk", "if", "sv", "vfb", "vfl", "tsv", "afc", "rc", "ud", "sd", "ad", "cs", "scm", "csm", "acs"}

def kategori_etiketi(ad):
    ad_l = (ad or "").lower()
    etiketler = set()
    if re.search(r"\(k\)|\bwomen\b|\bfemenino\b|\bfeminine\b|\bfrauen\b|\bw\b", ad_l):
        etiketler.add("women")
    for u in re.findall(r"\bu\d{2}\b", ad_l):
        etiketler.add(u)
    return etiketler

def norm_isim(ad):
    if not ad:
        return ""
    ad = ad.lower().strip()
    for tr, en in [("ş","s"),("ğ","g"),("ü","u"),("ö","o"),("ç","c"),("ı","i"),("á","a"),("é","e"),("í","i"),("ó","o"),("ú","u"),("ñ","n")]:
        ad = ad.replace(tr, en)
    ad = re.sub(r"\([^)]*\)", " ", ad)
    ad = re.sub(r"[^a-z0-9\s]", " ", ad)
    kelimeler = [k for k in ad.split() if k not in STOP_WORDS and len(k) > 1]
    return " ".join(kelimeler)

def isim_eslesir_mi(iddaa_ad, dis_ad):
    if kategori_etiketi(iddaa_ad) != kategori_etiketi(dis_ad):
        return False
    n1 = norm_isim(iddaa_ad)
    n2 = norm_isim(dis_ad)
    if not n1 or not n2:
        return False
    if n1 == n2 or n1 in n2 or n2 in n1:
        return True
    s1 = set(n1.split())
    s2 = set(n2.split())
    ortak = s1.intersection(s2)
    return len(ortak) >= 1 and any(len(k) >= 4 for k in ortak)

def tahmin_str_coz(kayit_str):
    """'ust_25:82,kg_var:75' -> {'ust_25': 82, 'kg_var': 75}"""
    sonuc = {}
    if not kayit_str:
        return sonuc
    for parca in kayit_str.split(","):
        if ":" in parca:
            k, y = parca.split(":", 1)
            try:
                sonuc[k.strip()] = int(y.strip())
            except ValueError:
                pass
    return sonuc

def tahmin_tuttu_mu(row, kod):
    if kod == "ms_1": return row["kazanan_ms"] == "1"
    if kod == "ms_0": return row["kazanan_ms"] == "0"
    if kod == "ms_2": return row["kazanan_ms"] == "2"
    if kod == "alt_25": return row["kazanan_au"] == "Alt"
    if kod == "ust_25": return row["kazanan_au"] == "Üst"
    if kod == "kg_var": return row["kazanan_kg"] == "Var"
    if kod == "kg_yok": return row["kazanan_kg"] == "Yok"
    if kod == "iy_1": return row["kazanan_iy"] == "1"
    if kod == "iy_0": return row["kazanan_iy"] == "0"
    if kod == "iy_2": return row["kazanan_iy"] == "2"
    return False

@app.route("/bulten-cek", methods=["POST", "GET"])
def bulten_cek():
    su_an = int(time.time())
    conn = get_db()
    eklenen = 0
    islendi = set()

    for ep in [
        "https://sportsbookv2.iddaa.com/sportsbook/events?st=1&type=0&version=0",
        "https://sportsbookv2.iddaa.com/sportsbook/events?st=1&type=1&version=0"
    ]:
        try:
            r = requests.get(ep, headers=HEADERS, timeout=20).json()
            events = r.get("data", {}).get("events", [])
            for ev in events:
                iddaa_id = ev.get("i")
                if not iddaa_id or iddaa_id in islendi:
                    continue
                islendi.add(iddaa_id)

                ts = ev.get("d", 0)
                if not ts or ts <= su_an:
                    continue

                bri = ev.get("bri")
                ev_sahibi = ev.get("hn", "")
                deplasman = ev.get("an", "")
                tarih_str = datetime.fromtimestamp(ts).strftime("%d.%m %H:%M")

                ms_1 = ms_0 = ms_2 = None
                alt_25 = ust_25 = None
                kg_var = kg_yok = None
                iy_1 = iy_0 = iy_2 = None

                for m in ev.get("m", []):
                    t = m.get("t")
                    st = m.get("st")
                    sov = str(m.get("sov"))
                    odds = {o.get("n"): o.get("odd") for o in m.get("o", [])}

                    if t == 1 and st == 1:
                        ms_1, ms_0, ms_2 = odds.get("1"), odds.get("0"), odds.get("2")
                    elif t == 2 and st == 101 and sov == "2.5":
                        alt_25, ust_25 = odds.get("Alt"), odds.get("Üst")
                    elif t == 2 and st == 89:
                        kg_var, kg_yok = odds.get("Var"), odds.get("Yok")
                    elif t == 2 and st == 88:
                        iy_1, iy_0, iy_2 = odds.get("1"), odds.get("0"), odds.get("2")

                mevcut = conn.execute("SELECT iddaa_id FROM maclar WHERE iddaa_id = ?", (iddaa_id,)).fetchone()
                if not mevcut and ms_1 is not None:
                    conn.execute("""
                        INSERT INTO maclar (
                            iddaa_id, bri, ev_sahibi, deplasman, mac_zamani, tarih_str,
                            ms_1, ms_0, ms_2, alt_25, ust_25, kg_var, kg_yok, iy_1, iy_0, iy_2
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        iddaa_id, bri, ev_sahibi, deplasman, ts, tarih_str,
                        ms_1, ms_0, ms_2, alt_25, ust_25, kg_var, kg_yok, iy_1, iy_0, iy_2
                    ))
                    eklenen += 1
        except Exception as e:
            print("Bülten hatası:", e)

    conn.commit()
    conn.close()
    return jsonify({"ok": True, "mesaj": f"{eklenen} yeni maç bültene eklendi."})

@app.route("/sonuc-guncelle", methods=["POST", "GET"])
def sonuc_guncelle():
    su_an = int(time.time())
    conn = get_db()
    hedefler = conn.execute(
        "SELECT * FROM maclar WHERE (durum = 'Bekliyor' AND mac_zamani <= ?) OR (durum = 'Bitti' AND (iy_skor IS NULL OR iy_skor = '-'))",
        (su_an - 6600,)
    ).fetchall()

    if not hedefler:
        conn.close()
        return jsonify({"ok": True, "mesaj": "Güncellenecek maç bulunmuyor."})

    skor_havuzu = []
    hatalar = []

    # 1. Kaynak: FotMob
    fotmob_headers = {
        "User-Agent": "Mozilla/5.0 (Linux; Android 13; SM-G991B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36",
        "Accept": "application/json",
        "Referer": "https://www.fotmob.com/"
    }
    for gun_farki in [-1, 0]:
        tarih_fm = (datetime.now() + timedelta(days=gun_farki)).strftime("%Y%m%d")
        url = f"https://www.fotmob.com/api/data/matches?date={tarih_fm}"
        try:
            r = requests.get(url, headers=fotmob_headers, timeout=15)
            if r.status_code == 200:
                for lig in r.json().get("leagues", []):
                    for m in lig.get("matches", []):
                        st = m.get("status", {})
                        if not st.get("finished"):
                            continue
                        score_str = st.get("scoreStr", "")
                        if "-" not in score_str:
                            continue
                        parcalar = [p.strip() for p in score_str.split("-")]
                        if len(parcalar) != 2 or not parcalar[0].isdigit() or not parcalar[1].isdigit():
                            continue
                        ft_h, ft_a = int(parcalar[0]), int(parcalar[1])
                        ht_h = ht_a = None
                        ht_obj = st.get("halfTime") or {}
                        ht_str = ht_obj.get("scoreStr", "") if isinstance(ht_obj, dict) else ""
                        if "-" in ht_str:
                            hp = [p.strip() for p in ht_str.split("-")]
                            if len(hp) == 2 and hp[0].isdigit() and hp[1].isdigit():
                                ht_h, ht_a = int(hp[0]), int(hp[1])
                        h_ad = m.get("home", {}).get("name", "")
                        a_ad = m.get("away", {}).get("name", "")
                        h_long = m.get("home", {}).get("longName", "")
                        a_long = m.get("away", {}).get("longName", "")
                        ev_ts = None
                        utc_t = st.get("utcTime", "")
                        if utc_t:
                            try:
                                dt = datetime.strptime(utc_t[:16], "%Y-%m-%dT%H:%M").replace(tzinfo=timezone.utc)
                                ev_ts = int(dt.timestamp())
                            except Exception:
                                pass
                        skor_havuzu.append((f"{h_ad} {h_long}", f"{a_ad} {a_long}", ev_ts, ft_h, ft_a, ht_h, ht_a, 1))
        except Exception as e:
            hatalar.append(f"FotMob:{e}")

    # 2. Kaynak: Sofascore
    sofa_headers = {
        "User-Agent": "Mozilla/5.0 (Linux; Android 13; SM-G991B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36",
        "Accept": "*/*",
        "Referer": "https://www.sofascore.com/"
    }
    for gun_farki in [-1, 0]:
        tarih_iso = (datetime.now() + timedelta(days=gun_farki)).strftime("%Y-%m-%d")
        url = f"https://www.sofascore.com/api/v1/sport/football/scheduled-events/{tarih_iso}"
        try:
            r = requests.get(url, headers=sofa_headers, timeout=15)
            if r.status_code == 200:
                for ev in r.json().get("events", []):
                    if ev.get("status", {}).get("type", "") != "finished":
                        continue
                    h_score = ev.get("homeScore", {})
                    a_score = ev.get("awayScore", {})
                    ft_h = h_score.get("current")
                    ft_a = a_score.get("current")
                    ht_h = h_score.get("period1")
                    ht_a = a_score.get("period1")
                    if ft_h is not None and ft_a is not None:
                        h_ad = ev.get("homeTeam", {}).get("name", "")
                        a_ad = ev.get("awayTeam", {}).get("name", "")
                        h_short = ev.get("homeTeam", {}).get("shortName", "")
                        a_short = ev.get("awayTeam", {}).get("shortName", "")
                        ev_ts = ev.get("startTimestamp")
                        skor_havuzu.append((
                            f"{h_ad} {h_short}", f"{a_ad} {a_short}", ev_ts,
                            int(ft_h), int(ft_a),
                            (int(ht_h) if ht_h is not None else None),
                            (int(ht_a) if ht_a is not None else None),
                            1
                        ))
        except Exception as e:
            hatalar.append(f"Sofa:{e}")

    # 3. Yedek Kaynak: ESPN
    for gun_farki in [-1, 0]:
        tarih_str = (datetime.now() + timedelta(days=gun_farki)).strftime("%Y%m%d")
        url = f"https://site.api.espn.com/apis/site/v2/sports/soccer/all/scoreboard?dates={tarih_str}"
        try:
            r = requests.get(url, headers=HEADERS, timeout=15).json()
            for ev in r.get("events", []):
                comp = (ev.get("competitions") or [{}])[0]
                if not comp.get("status", {}).get("type", {}).get("completed"):
                    continue
                ev_date_str = ev.get("date", "")
                ev_ts = None
                if ev_date_str:
                    try:
                        dt = datetime.strptime(ev_date_str[:16], "%Y-%m-%dT%H:%M").replace(tzinfo=timezone.utc)
                        ev_ts = int(dt.timestamp())
                    except Exception:
                        pass
                comps = comp.get("competitors", [])
                home = next((c for c in comps if c.get("homeAway") == "home"), None)
                away = next((c for c in comps if c.get("homeAway") == "away"), None)
                if home and away and home.get("score") is not None and away.get("score") is not None:
                    h_ad = home.get("team", {}).get("displayName", "")
                    a_ad = away.get("team", {}).get("displayName", "")
                    h_short = home.get("team", {}).get("shortDisplayName", "")
                    a_short = away.get("team", {}).get("shortDisplayName", "")
                    skor_havuzu.append((
                        f"{h_ad} {h_short}", f"{a_ad} {a_short}", ev_ts,
                        int(home["score"]), int(away["score"]), None, None, 2
                    ))
        except Exception as e:
            hatalar.append(f"ESPN:{e}")

    skor_havuzu.sort(key=lambda x: x[7])

    guncellenen = 0
    iy_tamamlanan = 0
    for row in hedefler:
        ev_ad = row["ev_sahibi"]
        dep_ad = row["deplasman"]
        mac_ts = row["mac_zamani"] or 0
        bulunan = None

        for h_havuz, a_havuz, ev_ts, ft_h, ft_a, ht_h, ht_a, _ in skor_havuzu:
            if ev_ts and mac_ts and abs(ev_ts - mac_ts) > 21600:
                continue
            if isim_eslesir_mi(ev_ad, h_havuz) and isim_eslesir_mi(dep_ad, a_havuz):
                bulunan = (ft_h, ft_a, ht_h, ht_a)
                if ht_h is not None and ht_a is not None:
                    break

        if bulunan:
            ft_h, ft_a, ht_h, ht_a = bulunan
            ms_skor = f"{ft_h}-{ft_a}"
            iy_skor = f"{ht_h}-{ht_a}" if (ht_h is not None and ht_a is not None) else "-"
            kazanan_ms = "1" if ft_h > ft_a else ("2" if ft_a > ft_h else "0")
            kazanan_au = "Üst" if (ft_h + ft_a) > 2.5 else "Alt"
            kazanan_kg = "Var" if (ft_h > 0 and ft_a > 0) else "Yok"
            kazanan_iy = "-"
            if ht_h is not None and ht_a is not None:
                kazanan_iy = "1" if ht_h > ht_a else ("2" if ht_a > ht_h else "0")

            if row["durum"] == "Bekliyor":
                conn.execute("""
                    UPDATE maclar SET
                        durum = 'Bitti',
                        iy_skor = ?, ms_skor = ?,
                        kazanan_ms = ?, kazanan_au = ?, kazanan_kg = ?, kazanan_iy = ?
                    WHERE iddaa_id = ?
                """, (iy_skor, ms_skor, kazanan_ms, kazanan_au, kazanan_kg, kazanan_iy, row["iddaa_id"]))
                guncellenen += 1
            elif iy_skor != "-" and (not row["iy_skor"] or row["iy_skor"] == "-"):
                conn.execute("""
                    UPDATE maclar SET
                        iy_skor = ?, kazanan_iy = ?
                    WHERE iddaa_id = ?
                """, (iy_skor, kazanan_iy, row["iddaa_id"]))
                iy_tamamlanan += 1

    conn.commit()
    conn.close()
    bilgi = f"{guncellenen} yeni maç sonuçlandı"
    if iy_tamamlanan > 0:
        bilgi += f", {iy_tamamlanan} maçın İY skoru eklendi"
    bilgi += f". (Skor havuzu: {len(skor_havuzu)})"
    if guncellenen == 0 and iy_tamamlanan == 0 and hatalar:
        bilgi += f" | Hata: {hatalar[0]}"
    return jsonify({"ok": True, "guncellenen": guncellenen, "mesaj": bilgi})

def oran_bandi(val):
    if not isinstance(val, (int, float)) or val <= 1.0:
        return None
    return round(int(val * 10) / 10.0, 1)

def gecmis_analiz_yap(biten_maclar):
    istatistik = {}
    alanlar = [
        ("ms_1", "kazanan_ms", "1"),
        ("ms_0", "kazanan_ms", "0"),
        ("ms_2", "kazanan_ms", "2"),
        ("alt_25", "kazanan_au", "Alt"),
        ("ust_25", "kazanan_au", "Üst"),
        ("kg_var", "kazanan_kg", "Var"),
        ("kg_yok", "kazanan_kg", "Yok"),
        ("iy_1", "kazanan_iy", "1"),
        ("iy_0", "kazanan_iy", "0"),
        ("iy_2", "kazanan_iy", "2"),
    ]
    for m in biten_maclar:
        for kolon, sonuc_kolon, hedef in alanlar:
            bant = oran_bandi(m[kolon])
            if bant is None:
                continue
            anahtar = (kolon, bant)
            if anahtar not in istatistik:
                istatistik[anahtar] = [0, 0]
            istatistik[anahtar][0] += 1
            if m[sonuc_kolon] == hedef:
                istatistik[anahtar][1] += 1

    yuksek_olasilik = {}
    for anahtar, (toplam, tutan) in istatistik.items():
        if toplam >= 5:
            yuzde = round((tutan / toplam) * 100)
            if yuzde >= 70:
                yuksek_olasilik[anahtar] = (yuzde, toplam)
    return yuksek_olasilik

def fmt(val):
    return f"{val:.2f}" if isinstance(val, (int, float)) else "-"

HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="tr">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
    <title>İddaa Oran & Sonuç Analizi</title>
    <style>
        * { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
        body {
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
            background-color: #eef1f5;
            color: #1e293b;
            margin: 0;
            padding: 0 0 24px 0;
        }
        .topbar {
            background-color: #006837;
            color: #ffffff;
            padding: 12px 14px;
            position: sticky;
            top: 0;
            z-index: 100;
            box-shadow: 0 2px 6px rgba(0,0,0,0.2);
        }
        .topbar-title {
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 10px;
        }
        .topbar-title h1 { margin: 0; font-size: 17px; font-weight: 700; }
        .topbar-badge {
            background: #facc15;
            color: #0f172a;
            font-size: 11px;
            font-weight: 800;
            padding: 3px 8px;
            border-radius: 12px;
        }
        .action-row { display: flex; gap: 8px; }
        .btn {
            flex: 1;
            padding: 11px 8px;
            border: none;
            border-radius: 6px;
            font-size: 13px;
            font-weight: 700;
            cursor: pointer;
        }
        .btn:disabled { opacity: 0.6; }
        .btn-bulten { background-color: #ffffff; color: #006837; }
        .btn-sonuc { background-color: #facc15; color: #0f172a; }
        .status-toast {
            display: none;
            background: #0f172a;
            color: #facc15;
            font-size: 12px;
            font-weight: 700;
            padding: 8px 12px;
            text-align: center;
        }
        .subbar {
            background-color: #004d29;
            display: flex;
            padding: 6px 8px;
            gap: 4px;
        }
        .subbar a {
            flex: 1;
            text-align: center;
            text-decoration: none;
            color: #cbd5e1;
            font-size: 11px;
            font-weight: 700;
            padding: 7px 2px;
            border-radius: 5px;
        }
        .subbar a.active {
            background-color: #006837;
            color: #facc15;
            border-bottom: 2px solid #facc15;
        }
        .subbar a.hot-tab.active {
            background-color: #dc2626;
            color: #ffffff;
            border-bottom: 2px solid #facc15;
        }
        .summary-bar {
            display: flex;
            background: #ffffff;
            margin: 8px 10px;
            border-radius: 8px;
            border: 1px solid #cbd5e1;
            overflow: hidden;
        }
        .sum-item {
            flex: 1;
            text-align: center;
            padding: 8px 4px;
            border-right: 1px solid #e2e8f0;
        }
        .sum-item:last-child { border-right: none; }
        .sum-num { font-size: 15px; font-weight: 800; color: #006837; }
        .sum-lbl { font-size: 10px; color: #64748b; font-weight: 600; text-transform: uppercase; }
        .limit-note {
            text-align: center;
            font-size: 11px;
            color: #64748b;
            margin: 4px 10px;
            font-weight: 600;
        }
        .match-card {
            background-color: #ffffff;
            margin: 8px 10px;
            border-radius: 8px;
            border: 1px solid #cbd5e1;
            box-shadow: 0 1px 2px rgba(0,0,0,0.05);
            overflow: hidden;
        }
        .match-card.hot-card {
            border: 2px solid #dc2626;
            box-shadow: 0 2px 8px rgba(220, 38, 38, 0.25);
        }
        .match-card.hit-card {
            border: 2px solid #16a34a;
            box-shadow: 0 2px 8px rgba(22, 163, 74, 0.25);
        }
        .match-card.miss-card {
            border: 2px solid #991b1b;
        }
        .match-header {
            background-color: #f8fafc;
            padding: 6px 10px;
            border-bottom: 1px solid #e2e8f0;
            display: flex;
            justify-content: space-between;
            align-items: center;
            font-size: 11px;
            color: #475569;
            font-weight: 700;
        }
        .match-card.hot-card .match-header {
            background-color: #dc2626;
            color: #ffffff;
            border-bottom-color: #b91c1c;
        }
        .match-card.hit-card .match-header {
            background-color: #15803d;
            color: #ffffff;
            border-bottom-color: #166534;
        }
        .match-card.miss-card .match-header {
            background-color: #991b1b;
            color: #ffffff;
            border-bottom-color: #7f1d1d;
        }
        .match-body { padding: 8px 10px; }
        .teams-row {
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 8px;
        }
        .team-names { font-size: 14px; font-weight: 700; color: #0f172a; line-height: 1.35; }
        .score-box { text-align: right; min-width: 82px; }
        .score-ms {
            display: inline-block;
            background-color: #16a34a;
            color: #ffffff;
            font-weight: 800;
            font-size: 13px;
            padding: 3px 8px;
            border-radius: 5px;
        }
        .score-iy { display: block; font-size: 10px; color: #64748b; font-weight: 700; margin-top: 2px; }
        .score-pending {
            display: inline-block;
            background-color: #e2e8f0;
            color: #475569;
            font-size: 11px;
            font-weight: 700;
            padding: 4px 8px;
            border-radius: 5px;
        }
        .score-hot {
            display: inline-block;
            background-color: #dc2626;
            color: #ffffff;
            font-size: 11px;
            font-weight: 800;
            padding: 4px 8px;
            border-radius: 5px;
        }
        .odds-section { display: flex; flex-direction: column; gap: 6px; }
        .odds-row { display: flex; gap: 5px; }
        .odd-box {
            flex: 1;
            border: 1px solid #cbd5e1;
            border-radius: 5px;
            overflow: hidden;
            text-align: center;
            background-color: #ffffff;
        }
        .odd-lbl {
            background-color: #e2e8f0;
            color: #334155;
            font-size: 10px;
            font-weight: 700;
            padding: 2px 0;
        }
        .odd-val { color: #0f172a; font-size: 13px; font-weight: 800; padding: 4px 0; }
        .odd-prob {
            display: block;
            font-size: 9px;
            font-weight: 800;
            padding-bottom: 2px;
        }
        .odd-box.won { border-color: #15803d; background-color: #16a34a; }
        .odd-box.won .odd-lbl { background-color: #15803d; color: #dcfce7; }
        .odd-box.won .odd-val { background-color: #16a34a; color: #ffffff; }
        .odd-box.won .odd-prob { background-color: #16a34a; color: #fef08a; }
        .odd-box.hot { border-color: #b91c1c; background-color: #dc2626; box-shadow: 0 1px 4px rgba(220, 38, 38, 0.4); }
        .odd-box.hot .odd-lbl { background-color: #b91c1c; color: #fee2e2; }
        .odd-box.hot .odd-val { background-color: #dc2626; color: #ffffff; }
        .odd-box.hot .odd-prob { background-color: #dc2626; color: #fef08a; }
        .odd-box.missed { border: 2px solid #dc2626; background-color: #fef2f2; }
        .odd-box.missed .odd-lbl { background-color: #dc2626; color: #ffffff; }
        .odd-box.missed .odd-val { color: #991b1b; }
        .odd-box.missed .odd-prob { color: #dc2626; }
    </style>
</head>
<body>
    <div class="topbar">
        <div class="topbar-title">
            <h1>⚽ İddaa Oran & Sonuç Analizi</h1>
            <span class="topbar-badge">{{ biten }}/{{ toplam }} Bitti</span>
        </div>
        <div class="action-row">
            <button id="btnBulten" type="button" class="btn btn-bulten" onclick="islemYap('/bulten-cek', 'btnBulten', '📥 1. Bülteni Kaydet')">📥 1. Bülteni Kaydet</button>
            <button id="btnSonuc" type="button" class="btn btn-sonuc" onclick="islemYap('/sonuc-guncelle', 'btnSonuc', '✅ 2. Sonuçları Çek')">✅ 2. Sonuçları Çek</button>
        </div>
    </div>

    <div id="statusToast" class="status-toast"></div>

    <div class="subbar">
        <a href="/?filtre=tumu" class="{{ 'active' if filtre=='tumu' else '' }}">TÜMÜ ({{ toplam }})</a>
        <a href="/?filtre=tahmin" class="hot-tab {{ 'active' if filtre=='tahmin' else '' }}">🔥 TAHMİN ({{ tahmin_sayisi }})</a>
        <a href="/?filtre=bitti" class="{{ 'active' if filtre=='bitti' else '' }}">BİTEN ({{ biten }})</a>
        <a href="/?filtre=bekliyor" class="{{ 'active' if filtre=='bekliyor' else '' }}">BEKLEYEN ({{ toplam - biten }})</a>
    </div>

    <div class="summary-bar">
        <div class="sum-item">
            <div class="sum-num">{{ toplam }}</div>
            <div class="sum-lbl">Kayıtlı</div>
        </div>
        <div class="sum-item">
            <div class="sum-num" style="color:#16a34a;">{{ biten }}</div>
            <div class="sum-lbl">Biten</div>
        </div>
        <div class="sum-item">
            <div class="sum-num" style="color:#dc2626;">{{ tahmin_sayisi }}</div>
            <div class="sum-lbl">Tahmin</div>
        </div>
        <div class="sum-item">
            <div class="sum-num" style="color:#0284c7;">
                {% if toplam_tahmin_sonuc > 0 %}%{{ tahmin_basari_yuzde }} ({{ tutan_tahmin_sayisi }}/{{ toplam_tahmin_sonuc }}){% else %}-{% endif %}
            </div>
            <div class="sum-lbl">Tahmin Başarısı</div>
        </div>
    </div>

    {% if mac_listesi|length >= 300 %}
    <div class="limit-note">⚡ Performans koruması: Bu sekmede en güncel 300 maç listeleniyor (Tüm veritabanı analizde aktif).</div>
    {% endif %}

    {% for item in mac_listesi %}
    {% set m = item.row %}
    {% set p = item.tahminler %}
    <div class="match-card {{ item.card_class }}">
        <div class="match-header">
            <span>🕒 {{ m['tarih_str'] }} • Kod: {{ m['iddaa_id'] }}</span>
            <span>{{ item.header_badge }}</span>
        </div>
        <div class="match-body">
            <div class="teams-row">
                <div class="team-names">
                    <div>{{ m['ev_sahibi'] }}</div>
                    <div>{{ m['deplasman'] }}</div>
                </div>
                <div class="score-box">
                    {% if m['durum'] == 'Bitti' %}
                        <span class="score-ms">MS {{ m['ms_skor'] }}</span>
                        <span class="score-iy">İY {{ m['iy_skor'] }}</span>
                    {% elif item.is_hot %}
                        <span class="score-hot">🔥 %{{ item.max_yuzde }}</span>
                    {% else %}
                        <span class="score-pending">Bekliyor</span>
                    {% endif %}
                </div>
            </div>

            <div class="odds-section">
                <div class="odds-row">
                    {% for kod, lbl, kaz in [('ms_1','1','1'), ('ms_0','0','0'), ('ms_2','2','2'), ('alt_25','Alt 2.5','Alt'), ('ust_25','Üst 2.5','Üst')] %}
                    {% set kazan = (m['durum']=='Bitti' and ((kod.startswith('ms') and m['kazanan_ms']==kaz) or (kod.endswith('25') and m['kazanan_au']==kaz))) %}
                    {% set tahmin_edildi = (kod in p) %}
                    {% set sicak = (m['durum']=='Bekliyor' and tahmin_edildi) %}
                    {% set yatti = (m['durum']=='Bitti' and tahmin_edildi and not kazan) %}
                    <div class="odd-box {{ 'won' if kazan else ('hot' if sicak else ('missed' if yatti else '')) }}">
                        <div class="odd-lbl">{{ lbl }}</div>
                        <div class="odd-val">{{ fmt(m[kod]) }}</div>
                        {% if m['durum'] == 'Bitti' and tahmin_edildi %}
                            <span class="odd-prob">{{ '✅ TUTTU' if kazan else '❌ YATTI' }} (%{{ p[kod] }})</span>
                        {% elif sicak %}
                            <span class="odd-prob">%{{ p[kod] }}</span>
                        {% endif %}
                    </div>
                    {% endfor %}
                </div>

                <div class="odds-row">
                    {% for kod, lbl, kaz in [('kg_var','KG Var','Var'), ('kg_yok','KG Yok','Yok'), ('iy_1','İY 1','1'), ('iy_0','İY 0','0'), ('iy_2','İY 2','2')] %}
                    {% set kazan = (m['durum']=='Bitti' and ((kod.startswith('kg') and m['kazanan_kg']==kaz) or (kod.startswith('iy') and m['kazanan_iy']==kaz))) %}
                    {% set tahmin_edildi = (kod in p) %}
                    {% set sicak = (m['durum']=='Bekliyor' and tahmin_edildi) %}
                    {% set yatti = (m['durum']=='Bitti' and tahmin_edildi and not kazan) %}
                    <div class="odd-box {{ 'won' if kazan else ('hot' if sicak else ('missed' if yatti else '')) }}">
                        <div class="odd-lbl">{{ lbl }}</div>
                        <div class="odd-val">{{ fmt(m[kod]) }}</div>
                        {% if m['durum'] == 'Bitti' and tahmin_edildi %}
                            <span class="odd-prob">{{ '✅ TUTTU' if kazan else '❌ YATTI' }} (%{{ p[kod] }})</span>
                        {% elif sicak %}
                            <span class="odd-prob">%{{ p[kod] }}</span>
                        {% endif %}
                    </div>
                    {% endfor %}
                </div>
            </div>
        </div>
    </div>
    {% endfor %}

    <script>
        window.addEventListener('DOMContentLoaded', () => {
            const msg = sessionStorage.getItem('sonMesaj');
            if (msg) {
                const toast = document.getElementById('statusToast');
                toast.innerText = msg;
                toast.style.display = 'block';
                sessionStorage.removeItem('sonMesaj');
            }

            if (!sessionStorage.getItem('otoSenkronTamam')) {
                sessionStorage.setItem('otoSenkronTamam', '1');
                otomatikAcilisSenkronu();
            }
        });

        async function otomatikAcilisSenkronu() {
            const btn1 = document.getElementById('btnBulten');
            const btn2 = document.getElementById('btnSonuc');
            const toast = document.getElementById('statusToast');
            btn1.disabled = true;
            btn2.disabled = true;
            toast.innerText = '🔄 Açılış senkronizasyonu: Bülten ve sonuçlar güncelleniyor...';
            toast.style.display = 'block';

            try {
                const r1 = await fetch('/bulten-cek?t=' + Date.now(), { method: 'POST' });
                const d1 = await r1.json();
                const r2 = await fetch('/sonuc-guncelle?t=' + Date.now(), { method: 'POST' });
                const d2 = await r2.json();
                sessionStorage.setItem('sonMesaj', (d1.mesaj || '') + ' | ' + (d2.mesaj || ''));
                window.location.href = '/?filtre={{ filtre }}&r=' + Date.now();
            } catch (err) {
                btn1.disabled = false;
                btn2.disabled = false;
                toast.innerText = 'Otomatik güncelleme hatası: ' + err;
            }
        }

        function islemYap(endpoint, btnId, orijinalMetin) {
            const btn1 = document.getElementById('btnBulten');
            const btn2 = document.getElementById('btnSonuc');
            const aktifBtn = document.getElementById(btnId);
            btn1.disabled = true;
            btn2.disabled = true;
            aktifBtn.innerText = '⏳ İşleniyor...';

            fetch(endpoint + '?t=' + Date.now(), { method: 'POST' })
                .then(r => r.json())
                .then(data => {
                    if (data.mesaj) {
                        sessionStorage.setItem('sonMesaj', data.mesaj);
                    }
                    window.location.href = '/?filtre={{ filtre }}&r=' + Date.now();
                })
                .catch(err => {
                    btn1.disabled = false;
                    btn2.disabled = false;
                    aktifBtn.innerText = orijinalMetin;
                    const toast = document.getElementById('statusToast');
                    toast.innerText = 'Bağlantı hatası: ' + err;
                    toast.style.display = 'block';
                });
        }
    </script>
</body>
</html>
"""

@app.route("/")
def index():
    filtre = request.args.get("filtre", "tumu")
    su_an = int(time.time())
    conn = get_db()
    toplam = conn.execute("SELECT COUNT(*) FROM maclar").fetchone()[0]
    biten_rows = conn.execute("SELECT * FROM maclar WHERE durum='Bitti'").fetchall()
    biten = len(biten_rows)

    yuksek_olasilik = gecmis_analiz_yap(biten_rows)
    alan_listesi = ["ms_1", "ms_0", "ms_2", "alt_25", "ust_25", "kg_var", "kg_yok", "iy_1", "iy_0", "iy_2"]

    # Henüz başlamamış maçlar için hesaplanan tahminleri veritabanına kalıcı mühürle
    oynanabilir_bekleyenler = conn.execute("SELECT * FROM maclar WHERE durum='Bekliyor' AND mac_zamani > ?", (su_an,)).fetchall()
    tahmin_sayisi = 0
    guncellenecek_tahminler = []

    for b in oynanabilir_bekleyenler:
        bulunan_tahminler = []
        for k in alan_listesi:
            bnd = oran_bandi(b[k])
            if bnd is not None and (k, bnd) in yuksek_olasilik:
                yuzde, _ = yuksek_olasilik[(k, bnd)]
                bulunan_tahminler.append(f"{k}:{yuzde}")
        if bulunan_tahminler:
            tahmin_sayisi += 1
            yeni_str = ",".join(bulunan_tahminler)
            if b["tahmin_kayit"] != yeni_str:
                guncellenecek_tahminler.append((yeni_str, b["iddaa_id"]))

    if guncellenecek_tahminler:
        conn.executemany("UPDATE maclar SET tahmin_kayit = ? WHERE iddaa_id = ?", guncellenecek_tahminler)
        conn.commit()

    # Biten maçlardaki mühürlü tahminlerin genel başarı oranını hesapla
    tutan_tahmin_sayisi = 0
    toplam_tahmin_sonuc = 0
    for br in biten_rows:
        kayitli_t = tahmin_str_coz(br["tahmin_kayit"])
        for kod in kayitli_t:
            toplam_tahmin_sonuc += 1
            if tahmin_tuttu_mu(br, kod):
                tutan_tahmin_sayisi += 1

    tahmin_basari_yuzde = round((tutan_tahmin_sayisi / toplam_tahmin_sonuc) * 100) if toplam_tahmin_sonuc > 0 else 0

    if filtre == "bitti":
        ham_maclar = conn.execute("SELECT * FROM maclar WHERE durum='Bitti' ORDER BY mac_zamani DESC LIMIT 300").fetchall()
    elif filtre == "bekliyor":
        ham_maclar = conn.execute("SELECT * FROM maclar WHERE durum='Bekliyor' ORDER BY mac_zamani ASC LIMIT 300").fetchall()
    elif filtre == "tahmin":
        ham_maclar = conn.execute("SELECT * FROM maclar WHERE durum='Bekliyor' AND mac_zamani > ? ORDER BY mac_zamani ASC", (su_an,)).fetchall()
    else:
        ham_maclar = conn.execute("SELECT * FROM maclar ORDER BY durum ASC, mac_zamani ASC LIMIT 300").fetchall()

    mac_listesi = []
    for r in ham_maclar:
        tahminler = {}
        max_yuzde = 0
        card_class = ""
        header_badge = "BÜLTEN"

        if r["durum"] == "Bekliyor" and (r["mac_zamani"] or 0) > su_an:
            for k in alan_listesi:
                bnd = oran_bandi(r[k])
                if bnd is not None and (k, bnd) in yuksek_olasilik:
                    yuzde, _ = yuksek_olasilik[(k, bnd)]
                    tahminler[k] = yuzde
                    if yuzde > max_yuzde:
                        max_yuzde = yuzde
            if tahminler:
                card_class = "hot-card"
                header_badge = f"🔥 YÜKSEK OLASILIK (%{max_yuzde})"
        elif r["durum"] == "Bitti":
            tahminler = tahmin_str_coz(r["tahmin_kayit"])
            if tahminler:
                tutanlar = sum(1 for kod in tahminler if tahmin_tuttu_mu(r, kod))
                if tutanlar == len(tahminler):
                    card_class = "hit-card"
                    header_badge = f"🎯 TAHMİN TUTTU ({tutanlar}/{len(tahminler)})"
                elif tutanlar > 0:
                    card_class = "hit-card"
                    header_badge = f"⚡ KISMİ TUTTU ({tutanlar}/{len(tahminler)})"
                else:
                    card_class = "miss-card"
                    header_badge = f"❌ TAHMİN YATTI (0/{len(tahminler)})"
            else:
                header_badge = "SONUÇLANDI"

        is_hot = (r["durum"] == "Bekliyor" and len(tahminler) > 0)
        if filtre == "tahmin" and not is_hot:
            continue

        mac_listesi.append({
            "row": r,
            "tahminler": tahminler,
            "is_hot": is_hot,
            "max_yuzde": max_yuzde,
            "card_class": card_class,
            "header_badge": header_badge
        })

    if filtre == "tahmin":
        mac_listesi.sort(key=lambda x: x["max_yuzde"], reverse=True)
        mac_listesi = mac_listesi[:300]

    conn.close()
    return render_template_string(
        HTML_TEMPLATE,
        mac_listesi=mac_listesi, toplam=toplam, biten=biten,
        tahmin_sayisi=tahmin_sayisi,
        tutan_tahmin_sayisi=tutan_tahmin_sayisi,
        toplam_tahmin_sonuc=toplam_tahmin_sonuc,
        tahmin_basari_yuzde=tahmin_basari_yuzde,
        filtre=filtre, fmt=fmt
    )

def start_server():
    init_db()
    app.run(host="127.0.0.1", port=5000, threaded=True, use_reloader=False)
