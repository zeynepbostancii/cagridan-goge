"""
Çağrıdan Göğe – Vaka koordinatlarını PX4 otopilotuna görev olarak gönderir (SITL + Gazebo).

Ne yapar:
  1. Demo verisindeki Antakya bölgesi vakalarını aciliyete göre sıralar.
  2. Her vakanın Antakya üssüne göre konumunu (kuzey/doğu metre) korur ve İHA'nın
     simülasyondaki kalkış noktasına uygular. Böylece Gazebo dünyası nerede olursa olsun
     uçuş, gerçek vaka geometrisiyle yapılır.
  3. Kalkış → her vakaya git → vakanın üzerinde daire çizerek tara → üsse dön → in.
  4. Uçuş boyunca konumu 2 Hz ile iz.csv dosyasına yazar (Antakya koordinatlarına geri çevrilmiş).
     Bu dosya demoya eklenince haritada "PX4 otopilot uçuş izi" olarak görünür.

Kurulum:
  pip install mavsdk

Çalıştırma:
  1) Terminal 1:  cd PX4-Autopilot && make px4_sitl gz_x500
     (Gazebo Classic kullanıyorsan: make px4_sitl gazebo-classic)
  2) Terminal 2:  python3 px4_vaka_gorevi.py --veri demo_verisi_v2.json --adet 3
     Veri dosyası verilmezse betik içindeki 4 gerçek Antakya vakası kullanılır.

Bağlantı hatası alırsan --baglanti "udp://:14540" dene (eski MAVSDK sürümleri).
"""
import argparse, asyncio, csv, json, math, time

ANTAKYA_US = (36.2025, 36.1641)
VARSAYILAN_VAKALAR = [  # demo verisinden: (no, etiket, lat, lon, yaricap_m, oncelik)
    (6, "Saray Caddesi, Antakya", 36.1981408, 36.1605415, 150, 52),
    (1, "Rüzgar Sk., Akevler", 36.2110359, 36.1558766, 150, 50),
    (12, "Gürses Sk., Odabaşı", 36.2282832, 36.1665492, 150, 50),
    (3, "Defne Hastanesi çevresi", 36.1959157, 36.1633587, 350, 50),
]
M_DERECE = 111320.0


def kuzey_dogu(us, nokta):
    lat0 = math.radians(us[0])
    return (nokta[0] - us[0]) * M_DERECE, (nokta[1] - us[1]) * M_DERECE * math.cos(lat0)


def kaydir(us, kuzey, dogu):
    lat0 = math.radians(us[0])
    return us[0] + kuzey / M_DERECE, us[1] + dogu / (M_DERECE * math.cos(lat0))


def mesafe_m(a, b):
    k, d = kuzey_dogu(a, b)
    return math.hypot(k, d)


def vakalari_oku(yol, adet):
    if not yol:
        return VARSAYILAN_VAKALAR[:adet]
    veri = json.load(open(yol, encoding="utf-8"))
    secilen = []
    for v in veri["vakalar"]:
        if v.get("merkez") and mesafe_m(ANTAKYA_US, v["merkez"]) < 20000 and not v.get("sahte"):
            secilen.append((v["no"], v.get("etiket", ""), v["merkez"][0], v["merkez"][1], v["yaricap"], v.get("oncelik", 0)))
    secilen.sort(key=lambda x: -x[5])
    return secilen[:adet] or VARSAYILAN_VAKALAR[:adet]


async def main(a):
    from mavsdk import System
    from mavsdk.action import OrbitYawBehavior

    vakalar = vakalari_oku(a.veri, a.adet)
    print("Görev listesi (aciliyet sırasıyla):")
    for no, et, lat, lon, r, _ in vakalar:
        print(f"  Vaka {no:>2} · {et} · üsse {mesafe_m(ANTAKYA_US, (lat, lon)):.0f} m")

    dron = System()
    await dron.connect(system_address=a.baglanti)
    print("PX4'e bağlanılıyor…")
    async for d in dron.core.connection_state():
        if d.is_connected:
            break
    print("Konum kilidi bekleniyor…")
    async for s in dron.telemetry.health():
        if s.is_global_position_ok and s.is_home_position_ok:
            break
    async for ev in dron.telemetry.home():
        ev_konum, ev_irtifa = (ev.latitude_deg, ev.longitude_deg), ev.absolute_altitude_m
        break
    ucus_irtifa = ev_irtifa + a.irtifa

    def simde(lat, lon):        # Antakya vakası → simülasyondaki karşılığı
        k, d = kuzey_dogu(ANTAKYA_US, (lat, lon))
        return kaydir(ev_konum, k * a.olcek, d * a.olcek)

    def antakyada(lat, lon):    # simülasyon konumu → Antakya haritasındaki karşılığı
        k, d = kuzey_dogu(ev_konum, (lat, lon))
        return kaydir(ANTAKYA_US, k / a.olcek, d / a.olcek)

    durum = {"faz": "kalkis", "vaka": "-"}
    son_konum = {}
    t0 = time.time()
    dosya = open(a.cikti, "w", newline="", encoding="utf-8")
    yaz = csv.writer(dosya)
    yaz.writerow(["t", "lat", "lon", "irtifa_m", "faz", "vaka", "sim_lat", "sim_lon"])

    async def kaydedici():
        son_yazim = 0.0
        async for p in dron.telemetry.position():
            son_konum["p"] = p                      # her mesajı al ki veri bayatlamasın
            if time.time() - son_yazim < 0.5:
                continue
            son_yazim = time.time()
            lat, lon = antakyada(p.latitude_deg, p.longitude_deg)
            yaz.writerow([f"{time.time() - t0:.1f}", f"{lat:.7f}", f"{lon:.7f}", f"{p.relative_altitude_m:.1f}",
                          durum["faz"], durum["vaka"], f"{p.latitude_deg:.7f}", f"{p.longitude_deg:.7f}"])
            dosya.flush()

    kayit = asyncio.ensure_future(kaydedici())

    async def var(hedef, esik=8.0):
        while True:
            p = son_konum.get("p")
            if p and mesafe_m(hedef, (p.latitude_deg, p.longitude_deg)) < esik:
                return
            await asyncio.sleep(0.5)

    await dron.action.set_takeoff_altitude(a.irtifa)
    try:
        await dron.action.set_maximum_speed(a.hiz)
    except Exception as e:
        print("Hız ayarlanamadı, varsayılan hız kullanılacak:", e)
    def irtifa():
        p = son_konum.get("p")
        return p.relative_altitude_m if p else 0.0

    if a.elle_kalkis:
        print("Elle kalkış bekleniyor: pxh> istemine 'commander takeoff' yaz", flush=True)
        while irtifa() < 2.0:
            await asyncio.sleep(0.5)
    else:
        for deneme in range(1, 4):
            print(f"Arm + kalkış (deneme {deneme})", flush=True)
            try:
                await dron.action.arm()
                await asyncio.sleep(2)
                await dron.action.takeoff()
            except Exception as e:
                print("   PX4 reddetti:", e, flush=True)
            bas = time.time()
            while time.time() - bas < 15 and irtifa() < 2.0:
                await asyncio.sleep(0.5)
            if irtifa() >= 2.0:
                break
            print(f"   15 sn içinde yerden kalkmadı (irtifa {irtifa():.1f} m), tekrar deneniyor", flush=True)
        else:
            print("Kalkış başarısız. pxh> çıktısına bak ya da --elle-kalkis ile çalıştır.")
            kayit.cancel(); dosya.close(); return

    print("Havada, görev irtifasına çıkılıyor", flush=True)
    bas = time.time()
    while irtifa() < a.irtifa * 0.9 and time.time() - bas < 60:
        await asyncio.sleep(1.0)
    print(f"   irtifa {irtifa():.1f} m", flush=True)

    for no, et, lat, lon, r, _ in vakalar:
        hedef = simde(lat, lon)
        durum.update(faz="yolda", vaka=str(no))
        print(f"→ Vaka {no} ({et}) için yola çıktı")
        await dron.action.goto_location(hedef[0], hedef[1], ucus_irtifa, 0)
        await var(hedef)
        durum["faz"] = "tarama"
        yaricap = min(max(r * 0.5 * a.olcek, 30), 150)
        print(f"   Vaka {no} üzerinde {yaricap:.0f} m yarıçaplı tarama ({a.tarama} sn)")
        try:
            await dron.action.do_orbit(radius_m=yaricap, velocity_ms=5.0,
                                       yaw_behavior=OrbitYawBehavior.HOLD_FRONT_TO_CIRCLE_CENTER,
                                       latitude_deg=hedef[0], longitude_deg=hedef[1], absolute_altitude_m=ucus_irtifa)
        except Exception as e:
            print("   Orbit desteklenmedi, noktada bekleniyor:", e)
        await asyncio.sleep(a.tarama)

    durum.update(faz="donus", vaka="-")
    print("Üsse dönüş (RTL)")
    await dron.action.return_to_launch()
    async for havada in dron.telemetry.in_air():
        if not havada:
            break
    durum["faz"] = "indi"
    await asyncio.sleep(1)
    kayit.cancel()
    dosya.close()
    print(f"Bitti. Uçuş izi: {a.cikti} · süre {time.time() - t0:.0f} sn")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Vaka koordinatlarını PX4'e görev olarak gönder")
    ap.add_argument("--veri", help="demo_verisi_v2.json (verilmezse gömülü Antakya vakaları)")
    ap.add_argument("--adet", type=int, default=3, help="kaç vaka uçulacak")
    ap.add_argument("--irtifa", type=float, default=40.0, help="uçuş irtifası (m, kalkışa göre)")
    ap.add_argument("--hiz", type=float, default=12.0, help="azami yatay hız (m/s)")
    ap.add_argument("--tarama", type=float, default=30.0, help="her vakada tarama süresi (sn)")
    ap.add_argument("--elle-kalkis", action="store_true", help="kalkışı pxh> içinde commander takeoff ile sen yap")
    ap.add_argument("--olcek", type=float, default=1.0, help="mesafe ölçeği; video kısa olsun diye 0.5 gibi değer verilebilir")
    ap.add_argument("--baglanti", default="udpin://0.0.0.0:14540")
    ap.add_argument("--cikti", default="iz.csv")
    asyncio.run(main(ap.parse_args()))
