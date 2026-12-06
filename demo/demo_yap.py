"""Kaggle'dan gelen demo verisini temizleyip şablona gömer ve tek dosyalık demo üretir.

Uygulanan kontroller (hepsi sistemin gerçek mantığının parçası olarak anlatılabilir):
  1. Bölge dışı konum reddi: deprem bölgesi dışına düşen konum hatalı kabul edilir.
  2. Düşük hassasiyetli (mahalle/ilçe) vakalarda, metni benzemeyen mesajlar ayrı vakaya bölünür.
  3. Konumu bulunamayan mesaj, konumu bilinen bir mesajın tekrarıysa onun vakasına bağlanır.
  4. Konumu bulunamayan mesajın yer işareti bilinen bir vakanınkiyle eşleşirse
     aynı bina ise o vakaya, değilse yer işareti çevresinde yeni bir arama alanına bağlanır.
"""
import json, math, re, sys, difflib
from pathlib import Path

import argparse, csv
ap = argparse.ArgumentParser()
ap.add_argument("veri"); ap.add_argument("sablon"); ap.add_argument("cikis")
ap.add_argument("--foto"); ap.add_argument("--sure"); ap.add_argument("--iz")
arg = ap.parse_args()
veri = json.loads(Path(arg.veri).read_text(encoding="utf-8"))
sablon = Path(arg.sablon).read_text(encoding="utf-8")
cikis = Path(arg.cikis)
foto_dosyasi = Path(arg.foto) if arg.foto else None
M = veri["mesajlar"]
# Ön deney için ham (düzeltme öncesi) durum
for m in M:
    m["_llm_yardim"] = m["yardim_cagrisi"]
    m["_ham_konum"] = m.get("konum")

# Senaryo: doğrulanamayacak abartılı ihbar (İHA geri bildirimini göstermek için, "örnek" etiketli)
ANTAKYA = [36.2025574, 36.1640991]
M.append({"id": 900, "dakika": 20, "kaynak": "ornek", "sahte_senaryo": True,
          "parcalar": [{"metin": "Antakya merkezde 20 katlı bir bina daha çöktü, yüzlerce kişi altında!! Herkes paylaşsın!!! #deprem #Hatay", "tip": None}],
          "yardim_cagrisi": True, "durum": "aktif", "vaka_id": "sahte",
          "analiz": {"ihtiyac": ["enkaz"], "aciliyet": 5, "kisi_sayisi": 100, "il": "Hatay", "ilce": "Antakya",
                     "mahalle": None, "sokak": None, "yer_isareti": None, "yon": None, "bina_tarifi": "20 katlı bina"},
          "konum": {"merkez": ANTAKYA, "konum_tipi": "ilçe", "yaricap": 2500, "alan": True, "sorgu": "Antakya merkez, Hatay"},
          "varliklar": []})

# Fotoğraflı çağrılar (Kaggle foto defterinin çıktısı)
if foto_dosyasi and foto_dosyasi.exists():
    for i, f in enumerate(json.loads(foto_dosyasi.read_text(encoding="utf-8"))):
        if not f.get("konum"):
            print("Foto konumlanamadı, atlandı:", f.get("dosya"))
            continue
        M.append({"id": 950 + i, "dakika": f.get("dakika", 70 + i * 45), "kaynak": "ornek",
                  "parcalar": [{"metin": f.get("mesaj", "Bu binada akrabalarımız var, haber alamıyoruz, adresi bilmiyoruz lütfen yardım edin #deprem"), "tip": None}],
                  "yardim_cagrisi": True, "durum": "aktif", "vaka_id": f"foto{i}",
                  "analiz": {"ihtiyac": ["enkaz"], "aciliyet": 5, "kisi_sayisi": None, "il": f["ipuclari"].get("il"),
                             "ilce": None, "mahalle": None, "sokak": None,
                             "yer_isareti": ", ".join(f["ipuclari"].get("yer_isaretleri") or []) or None,
                             "yon": None, "bina_tarifi": f["ipuclari"].get("bina_tarifi")},
                  "konum": dict(f["konum"], konum_tipi="fotoğraftan konum", alan=True),
                  "varliklar": [],
                  "foto": {"src": f["src"], "kredi": f["kredi"], "ipuclari": f["ipuclari"]}})
M.sort(key=lambda m: m["dakika"])
BOLGE = (35.5, 38.8, 35.3, 39.8)  # lat_min, lat_max, lng_min, lng_max (Hatay–Malatya)

def metin(m): return "".join(p["metin"] for p in m["parcalar"])
def sade(m): return re.sub(r"https?://\S+|#\S+|@\S+|…", "", metin(m)).lower().strip()
def benzer(a, b): return difflib.SequenceMatcher(None, sade(a), sade(b)).ratio()
def bolgede(k): return BOLGE[0] <= k["merkez"][0] <= BOLGE[1] and BOLGE[2] <= k["merkez"][1] <= BOLGE[3]
def kelimeler(s): return {w for w in re.findall(r"[a-zçğıöşü]{3,}", (s or "").lower())}
DUSUK = {"mahalle", "ilçe"}
rapor = []

# NER alt-kelime parçalarını kelime sınırına genişlet ("te"+"yzem"+"den" → "teyzemden")
HARF = re.compile(r"[A-Za-zÇĞİÖŞÜçğıöşüâîû]")
def ner_duzelt(m):
    if not any(p.get("tip") for p in m["parcalar"]):
        return
    t, spans, i = "", [], 0
    for p in m["parcalar"]:
        if p.get("tip"):
            spans.append([len(t), len(t) + len(p["metin"]), p["tip"]])
        t += p["metin"]
    for sp in spans:
        if sp[2] == "PERSON":
            continue
        while sp[0] > 0 and HARF.match(t[sp[0] - 1]):
            sp[0] -= 1
        while sp[1] < len(t) and (HARF.match(t[sp[1]]) or (t[sp[1]] in "'’" and sp[1] + 1 < len(t) and HARF.match(t[sp[1] + 1]))):
            sp[1] += 1
        while sp[0] < sp[1] and not (HARF.match(t[sp[0]]) or t[sp[0]].isdigit() or t[sp[0]] == "["):
            sp[0] += 1
    birlesik = []
    for sp in sorted(spans):
        if birlesik and sp[0] <= birlesik[-1][1] + (1 if sp[2] == birlesik[-1][2] and t[birlesik[-1][1]:sp[0]].strip() == "" else 0):
            if sp[2] == birlesik[-1][2] or sp[0] < birlesik[-1][1]:
                birlesik[-1][1] = max(birlesik[-1][1], sp[1]); continue
        birlesik.append(sp)
    yeni, k = [], 0
    for a, b, tip in birlesik:
        if a > k: yeni.append({"metin": t[k:a], "tip": None})
        yeni.append({"metin": t[a:b], "tip": tip}); k = b
    if k < len(t): yeni.append({"metin": t[k:], "tip": None})
    m["parcalar"] = yeni
    eski = {v["tip"]: v.get("skor") for v in m.get("varliklar") or []}
    m["varliklar"] = [{"tip": p["tip"], "metin": p["metin"], "skor": eski.get(p["tip"])} for p in yeni if p["tip"]]
for m in M:
    ner_duzelt(m)

# NER adresinden çok kısa/anlamsız sorgu (ör. "sok") ile bulunan konumları güvenme
for m in M:
    k = m.get("konum")
    if k and k.get("konum_tipi") == "NER adresi" and len(k["sorgu"].split(",")[0].strip(" '")) < 5:
        rapor.append(f"Zayıf NER adres sorgusu reddedildi ({k['sorgu']}): {metin(m)[:50]}")
        m["konum"], m["vaka_id"] = None, None

# Geçici isim maskeleme (NER boş geldiğinde): "X AİLESİ" ve "İSİMLERİ:" sonrası
AILE = re.compile(r"\b([A-ZÇĞİÖŞÜ][A-Za-zÇĞİÖŞÜçğıöşü]+)\s+(A[İI]LES[İI]|ailesi)\b")
ISIMLER = re.compile(r"(İSİMLERİ|isimleri|İsimleri)\s*:.*", re.S)
IYELIK = re.compile(r"(ımız|imiz|umuz|ümüz|ım|im|um|üm|ın|in|un|ün|ları|leri)$", re.I)
for m in M:
    tum = metin(m)
    adlar = {a.group(1) for a in AILE.finditer(tum) if a.group(1).isupper() or not IYELIK.search(a.group(1))}
    for p in m["parcalar"]:
        yeni = ISIMLER.sub(r"\1: [İsimler]", p["metin"])
        for ad in adlar:
            yeni = re.sub(rf"\b{re.escape(ad)}\b", "[İsim]", yeni)
        if yeni != p["metin"]:
            rapor.append(f"İsim maskelendi: {yeni[:60]}")
            p["metin"] = yeni
    for k, v in m["analiz"].items():
        if isinstance(v, str):
            m["analiz"][k] = None if ISIMLER.search(v) else v

# 0) Adres + AFAD etiketi içeren ama yardım çağrısı sayılmamış mesajlar
for m in M:
    a = m["analiz"]
    if not m["yardim_cagrisi"] and (a.get("mahalle") or a.get("sokak")) and re.search(r"[#@]afad", metin(m), re.I):
        m["yardim_cagrisi"], m["durum"] = True, "aktif"
        a["ihtiyac"], a["aciliyet"] = ["enkaz"], max(int(a.get("aciliyet") or 1), 4)
        rapor.append(f"Adres + AFAD etiketi → yardım çağrısı sayıldı: {metin(m)[:50]}")

# 1) Bölge dışı konum reddi
for m in M:
    if m.get("konum") and not bolgede(m["konum"]):
        rapor.append(f"Bölge dışı konum reddedildi ({m['konum']['sorgu']}): {metin(m)[:50]}")
        m["_bolge_disi"] = True
        m["konum"], m["vaka_id"] = None, None

# 2) Düşük hassasiyetli vakaları metin benzerliğine göre böl
sonraki_id = max([v["id"] for v in veri["vakalar"]] + [0]) + 1
for v in list(veri["vakalar"]):
    uyeler = [m for m in M if m.get("vaka_id") == v["id"]]
    if len(uyeler) < 2 or v["konum_tipi"] not in DUSUK:
        continue
    gruplar = []
    for m in sorted(uyeler, key=lambda x: x["dakika"]):
        g = next((g for g in gruplar if max(benzer(m, x) for x in g) >= 0.55), None)
        (g.append(m) if g else gruplar.append([m]))
    for g in gruplar[1:]:
        for m in g:
            m["vaka_id"] = sonraki_id
        rapor.append(f"Vaka {v['id']} bölündü (farklı bina): {metin(g[0])[:50]}")
        sonraki_id += 1

# 3–4) Konumu olmayan çağrıları tekrar / yer işareti üzerinden bağla
for m in sorted(M, key=lambda x: x["dakika"]):
    if not m["yardim_cagrisi"] or m.get("vaka_id") is not None:
        continue
    bagli = [x for x in M if x.get("vaka_id") is not None and x.get("konum") and x["dakika"] <= m["dakika"]]
    eslesme = max(bagli, key=lambda x: benzer(m, x), default=None)
    if eslesme and benzer(m, eslesme) >= 0.8:
        m["vaka_id"], m["konum"] = eslesme["vaka_id"], dict(eslesme["konum"])
        rapor.append(f"Tekrar mesaj olarak bağlandı → vaka {m['vaka_id']}: {metin(m)[:50]}")
        continue
    yer = (m["analiz"].get("yer_isareti") or "").lower()
    if not yer:
        continue
    adaylar = [x for x in bagli if x["analiz"].get("yer_isareti") and
               (yer in x["analiz"]["yer_isareti"].lower() or x["analiz"]["yer_isareti"].lower() in yer)]
    if not adaylar:
        continue
    ayni_bina = [x for x in adaylar if benzer(m, x) >= 0.55 or
                 kelimeler(m["analiz"].get("bina_tarifi")) & kelimeler(x["analiz"].get("bina_tarifi"))]
    if ayni_bina:
        x = ayni_bina[0]
        m["vaka_id"], m["konum"] = x["vaka_id"], dict(x["konum"])
        rapor.append(f"Aynı yer işareti ve bina → vaka {m['vaka_id']}: {metin(m)[:50]}")
    else:
        k = dict(adaylar[0]["konum"])
        bolge = m["analiz"].get("mahalle")
        k.update({"yaricap": 500, "alan": True, "konum_tipi": "belirsiz tarif",
                  "sorgu": ", ".join(p for p in [bolge, m["analiz"]["yer_isareti"] + " yakını", m["analiz"].get("il")] if p)})
        m["vaka_id"], m["konum"] = sonraki_id, k
        rapor.append(f"Yer işareti çevresinde yeni arama alanı → vaka {sonraki_id}: {metin(m)[:50]}")
        sonraki_id += 1

# 5) Vakaları yeniden hesapla ve ilk görünme sırasına göre numarala
gruplar = {}
for m in sorted(M, key=lambda x: x["dakika"]):
    if m.get("vaka_id") is not None and m.get("konum"):
        gruplar.setdefault(m["vaka_id"], []).append(m)
yeni_vakalar, eski_yeni = [], {}
for no, (eski_id, uyeler) in enumerate(gruplar.items(), start=1):
    k = min((u["konum"] for u in uyeler), key=lambda k: k["yaricap"])
    aciliyet = max(int(u["analiz"].get("aciliyet") or 1) for u in uyeler)
    kisi = max([int(u["analiz"]["kisi_sayisi"]) for u in uyeler if str(u["analiz"].get("kisi_sayisi") or "").isdigit()] or [0])
    yeni_vakalar.append({"sahte": any(u.get("sahte_senaryo") for u in uyeler), "id": no, "no": no, "merkez": k["merkez"], "yaricap": k["yaricap"], "alan": k["alan"],
                         "konum_tipi": k["konum_tipi"], "aciliyet": aciliyet, "kisi_sayisi": kisi or None,
                         "ihtiyac": sorted({i for u in uyeler for i in (u["analiz"].get("ihtiyac") or [])}),
                         "etiket": ", ".join(k["sorgu"].split(", ")[:2]), "oncelik": aciliyet * 10 + min(kisi, 10)})
    eski_yeni[eski_id] = no
for m in M:
    m["vaka_id"] = eski_yeni.get(m.get("vaka_id")) if m.get("konum") else None
veri["vakalar"] = yeni_vakalar
for m in M:
    if "saat" not in m:
        t = 4 * 60 + 17 + m["dakika"]
        m["saat"] = f"{(t // 60) % 24:02d}:{t % 60:02d}"
veri["ner_var"] = any(m.get("varliklar") for m in M)

for r in rapor:
    print("•", r)
# ---- Ön deney ölçümleri (yalnızca gerçek tweetler; bu veri setindeki tüm gerçek tweetler yardım çağrısıdır) ----
G = [m for m in M if m.get("kaynak") == "gercek"]
tip = {}
for m in G:
    k = m.get("_ham_konum")
    if k and not m.get("_bolge_disi"):
        tip[k["konum_tipi"]] = tip.get(k["konum_tipi"], 0) + 1
vaka_gercek = {}
for m in G:
    if m.get("vaka_id") is not None:
        vaka_gercek.setdefault(m["vaka_id"], []).append(m)
tekrar = [(v, len(ms)) for v, ms in vaka_gercek.items() if len(ms) > 1]
veri["olcum"] = {
    "gercek": len(G),
    "llm_yardim": sum(1 for m in G if m["_llm_yardim"]),
    "son_yardim": sum(1 for m in G if m["yardim_cagrisi"]),
    "ham_konum": sum(tip.values()), "konum_tipleri": tip,
    "bolge_disi": sum(1 for m in G if m.get("_bolge_disi")),
    "son_konum": sum(1 for m in G if m.get("vaka_id") is not None),
    "tekrar_vaka": len(tekrar), "tekrar_mesaj": sum(n for _, n in tekrar),
    "tekrar_liste": [{"vaka": next(x["no"] for x in veri["vakalar"] if x["id"] == v), "mesaj": n} for v, n in sorted(tekrar, key=lambda t: -t[1])],
}
if arg.sure:
    veri["olcum"]["sure"] = json.loads(Path(arg.sure).read_text(encoding="utf-8"))
if arg.iz and Path(arg.iz).exists():
    with open(arg.iz, encoding="utf-8") as f:
        satirlar = list(csv.DictReader(f))
    USLER_PX4 = {"1": (37.5753, 36.9228), "2": (36.2025, 36.1641), "3": (37.7636, 38.2773)}
    gruplar = {}
    for r in satirlar:
        gruplar.setdefault(r.get("iha") or "2", []).append(r)   # tek İHA'lı eski kayıt = Antakya (İHA-2)
    def uzunluk_km(rs):
        return sum(6371 * math.hypot(math.radians(float(b["lon"]) - float(a["lon"])) * math.cos(math.radians(float(a["lat"]))),
                                     math.radians(float(b["lat"]) - float(a["lat"]))) for a, b in zip(rs, rs[1:]))
    filo = []
    for iha, rs in sorted(gruplar.items()):
        t0 = float(rs[0]["t"])
        tar = [[float(r["lat"]), float(r["lon"]), r["vaka"]] for k, r in enumerate(rs)
               if r["faz"] == "tarama" and (k == 0 or rs[k - 1]["faz"] != "tarama")]
        filo.append({"iha": int(iha), "akis": [[round(float(r["t"]) - t0, 1), round(float(r["lat"]), 6), round(float(r["lon"]), 6), r["faz"], r["vaka"]] for r in rs[::2]],
                     "taramalar": tar, "km": round(uzunluk_km(rs), 2), "sure_sn": round(float(rs[-1]["t"]) - t0),
                     "irtifa": max(float(r["irtifa_m"]) for r in rs),
                     "sira": list(dict.fromkeys(r["vaka"] for r in rs if r.get("vaka") not in (None, "", "-")))})
    veri["px4_filo"] = filo
    # PX4 ile uçulan vakaları eşleştir; ilk mesajlarını akışın başına al (zaman sıralaması temsilidir)
    px4_vaka_ids = set()
    for e in filo:
        for la, lo, _ in e["taramalar"]:
            en = min((v for v in veri["vakalar"] if v.get("merkez")), key=lambda v: (v["merkez"][0] - la) ** 2 + (v["merkez"][1] - lo) ** 2, default=None)
            if en and math.dist(en["merkez"], (la, lo)) * 111000 < 300:
                px4_vaka_ids.add(en["id"])
    slot = 10
    for vid in sorted(px4_vaka_ids, key=lambda v: min(m["dakika"] for m in M if m.get("vaka_id") == v) if any(m.get("vaka_id") == v for m in M) else 999):
        ilk = sorted((m for m in M if m.get("vaka_id") == vid), key=lambda m: m["dakika"])
        if ilk and ilk[0]["dakika"] > slot:
            ilk[0]["dakika"] = slot
        slot += 3
    M.sort(key=lambda m: m["dakika"])
    veri["olcum"]["px4"] = {"iha": len(filo), "vakalar": [v for e in filo for v in e["sira"]],
                            "sure_sn": max(e["sure_sn"] for e in filo), "km": round(sum(e["km"] for e in filo), 2),
                            "irtifa": max(e["irtifa"] for e in filo),
                            "sira": filo[0]["sira"] if len(filo) == 1 else [],
                            "taramalar": [t for e in filo for t in e["taramalar"]]}
for m in M:
    for k in [k for k in m if k.startswith("_")]:
        del m[k]
o = veri["olcum"]
print(f"Ön deney: yardım {o['llm_yardim']}/{o['gercek']} (LLM), konum {o['ham_konum']}/{o['gercek']} doğrudan, {o['son_konum']}/{o['gercek']} bağlantıyla, tekrar {o['tekrar_mesaj']} mesaj → {o['tekrar_vaka']} vaka")
gomulu = json.dumps(veri, ensure_ascii=False).replace("</", "<\\/")
cikis.write_text(sablon.replace("__DATA__", gomulu), encoding="utf-8")
Path(cikis.with_name("px4_vakalari.json")).write_text(json.dumps({"vakalar": veri["vakalar"]}, ensure_ascii=False, indent=1), encoding="utf-8")
cagri = sum(m["yardim_cagrisi"] for m in M)
konumsuz = sum(1 for m in M if m["yardim_cagrisi"] and m.get("vaka_id") is None)
print(f"\nYazıldı: {cikis.name} | {len(M)} mesaj, {cagri} çağrı, {len(yeni_vakalar)} vaka, {konumsuz} manuel inceleme")
