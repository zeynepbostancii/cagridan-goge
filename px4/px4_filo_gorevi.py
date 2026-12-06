#!/usr/bin/env python3
"""
Çağrıdan Göğe · çok İHA'lı PX4 görev atama uçuşu

Her vaka en yakın üsse atanır; her İHA kendi bölgesindeki en öncelikli vakaları
öncelik sırasıyla ziyaret eder (kalkış → vakaya git → çember tarama → … → RTL).
Üç İHA aynı anda uçar. Konumlar, her İHA'nın simülasyondaki ev noktasına göre
"üsten uzaklık" olarak taşınır; kayıt yine gerçek şehir koordinatlarına geri çevrilir.

Kullanım (önce 3 PX4 örneği çalışıyor olmalı, -i 0, -i 1, -i 2):
    python3 px4_filo_gorevi.py --veri px4_vakalari.json
    python3 px4_filo_gorevi.py --veri px4_vakalari.json --elle-kalkis
Çıktı: iz_filo.csv  (iha, t, lat, lon, irtifa_m, faz, vaka, sim_lat, sim_lon)
"""
import argparse, asyncio, csv, json, math, time

USLER = [("Kahramanmaraş", (37.5753, 36.9228)),
         ("Antakya", (36.2025, 36.1641)),
         ("Adıyaman", (37.7636, 38.2773))]


def mesafe_m(a, b):
    R = 6371000.0
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dl = math.radians(b[1] - a[1])
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(h))


def kuzey_dogu(us, nokta):
    k = (nokta[0] - us[0]) * 111320.0
    d = (nokta[1] - us[1]) * 111320.0 * math.cos(math.radians(us[0]))
    return k, d


def kaydir(us, kuzey, dogu):
    return (us[0] + kuzey / 111320.0, us[1] + dogu / (111320.0 * math.cos(math.radians(us[0]))))


def gorev_ata(yol, adet):
    """Görev atama: her vaka en yakın üsse; her üste öncelik (yüksek→düşük) sırası."""
    vakalar = json.load(open(yol, encoding="utf-8"))["vakalar"]
    listeler = [[] for _ in USLER]
    for v in vakalar:
        if not v.get("merkez") or v.get("sahte"):
            continue
        i = min(range(len(USLER)), key=lambda j: mesafe_m(USLER[j][1], v["merkez"]))
        if mesafe_m(USLER[i][1], v["merkez"]) > 20000:
            continue
        listeler[i].append(v)
    for L in listeler:
        L.sort(key=lambda v: (-v.get("oncelik", 0), v["no"]))
    return [L[:adet] for L in listeler]


async def iha_ucur(i, gorevler, a, yaz, t0, kilit):
    from mavsdk import System
    from mavsdk.action import OrbitYawBehavior

    ad, us = USLER[i]
    etiket = f"İHA-{i + 1} ({ad})"
    if not gorevler:
        print(f"{etiket}: bölgede vaka yok, uçmuyor")
        return
    dron = System(port=50051 + i)
    await dron.connect(system_address=f"udpin://0.0.0.0:{a.port + i}")
    print(f"{etiket}: PX4 örneği {i}'e bağlanılıyor (port {a.port + i})…", flush=True)
    async for d in dron.core.connection_state():
        if d.is_connected:
            break
    # Yer istasyonu / RC kontrollerini kapat, seyir hızını ayarla (her örnek için ayrı)
    for ad_p, deger in [("NAV_DLL_ACT", 0), ("NAV_RCL_ACT", 0), ("COM_RC_IN_MODE", 4)]:
        try:
            await dron.param.set_param_int(ad_p, deger)
        except Exception as e:
            print(f"{etiket}: {ad_p} ayarlanamadı ({e})")
    try:
        await dron.param.set_param_float("MPC_XY_CRUISE", float(a.hiz))
    except Exception as e:
        print(f"{etiket}: MPC_XY_CRUISE ayarlanamadı ({e})")

    print(f"{etiket}: konum kilidi bekleniyor…", flush=True)
    async for s in dron.telemetry.health():
        if s.is_global_position_ok and s.is_home_position_ok:
            break
    async for ev in dron.telemetry.home():
        ev_konum, ev_irtifa = (ev.latitude_deg, ev.longitude_deg), ev.absolute_altitude_m
        break
    ucus_irtifa = ev_irtifa + a.irtifa

    def simde(lat, lon):
        k, d = kuzey_dogu(us, (lat, lon))
        return kaydir(ev_konum, k * a.olcek, d * a.olcek)

    def gercekte(lat, lon):
        k, d = kuzey_dogu(ev_konum, (lat, lon))
        return kaydir(us, k / a.olcek, d / a.olcek)

    durum = {"faz": "kalkis", "vaka": "-"}
    son = {}

    async def kaydedici():
        son_yazim = 0.0
        async for p in dron.telemetry.position():
            son["p"] = p
            if time.time() - son_yazim < 0.5:
                continue
            son_yazim = time.time()
            lat, lon = gercekte(p.latitude_deg, p.longitude_deg)
            async with kilit:
                yaz.writerow([i + 1, f"{time.time() - t0:.1f}", f"{lat:.7f}", f"{lon:.7f}", f"{p.relative_altitude_m:.1f}",
                              durum["faz"], durum["vaka"], f"{p.latitude_deg:.7f}", f"{p.longitude_deg:.7f}"])

    kayit = asyncio.ensure_future(kaydedici())

    def irtifa():
        p = son.get("p")
        return p.relative_altitude_m if p else 0.0

    async def var(hedef, esik=8.0):
        while True:
            p = son.get("p")
            if p and mesafe_m(hedef, (p.latitude_deg, p.longitude_deg)) < esik:
                return
            await asyncio.sleep(0.5)

    try:
        await dron.action.set_takeoff_altitude(a.irtifa)
    except Exception as e:
        print(f"{etiket}: kalkış irtifası ayarlanamadı ({e})")

    sira = " → ".join(f"Vaka {v['no']}" for v in gorevler)
    print(f"{etiket}: görev listesi (öncelik sırası): {sira}", flush=True)

    if a.elle_kalkis:
        print(f"{etiket}: elle kalkış bekleniyor → {i}. örneğin pxh> istemine 'commander takeoff' yaz", flush=True)
        while irtifa() < 2.0:
            await asyncio.sleep(0.5)
    else:
        for deneme in range(1, 4):
            try:
                await dron.action.arm()
                await asyncio.sleep(2)
                await dron.action.takeoff()
            except Exception as e:
                print(f"{etiket}: PX4 reddetti ({e})", flush=True)
            bas = time.time()
            while time.time() - bas < 15 and irtifa() < 2.0:
                await asyncio.sleep(0.5)
            if irtifa() >= 2.0:
                break
            print(f"{etiket}: kalkmadı, tekrar deneniyor ({deneme})", flush=True)
        else:
            print(f"{etiket}: kalkış başarısız, --elle-kalkis ile dene")
            kayit.cancel()
            return

    bas = time.time()
    while irtifa() < a.irtifa * 0.9 and time.time() - bas < 60:
        await asyncio.sleep(1.0)

    for v in gorevler:
        hedef = simde(*v["merkez"])
        durum.update(faz="yolda", vaka=str(v["no"]))
        print(f"{etiket}: → Vaka {v['no']} ({v.get('etiket', '')})", flush=True)
        await dron.action.goto_location(hedef[0], hedef[1], ucus_irtifa, 0)
        await var(hedef)
        durum["faz"] = "tarama"
        yaricap = min(max(v.get("yaricap", 150) * 0.5 * a.olcek, 30), 150)
        print(f"{etiket}:   Vaka {v['no']} üzerinde {yaricap:.0f} m çember tarama", flush=True)
        try:
            await dron.action.do_orbit(radius_m=yaricap, velocity_ms=5.0,
                                       yaw_behavior=OrbitYawBehavior.HOLD_FRONT_TO_CIRCLE_CENTER,
                                       latitude_deg=hedef[0], longitude_deg=hedef[1], absolute_altitude_m=ucus_irtifa)
        except Exception as e:
            print(f"{etiket}:   orbit desteklenmedi, noktada bekleniyor ({e})")
        await asyncio.sleep(a.tarama)

    durum.update(faz="donus", vaka="-")
    print(f"{etiket}: üsse dönüş (RTL)", flush=True)
    await dron.action.return_to_launch()
    async for havada in dron.telemetry.in_air():
        if not havada:
            break
    durum["faz"] = "indi"
    await asyncio.sleep(1)
    kayit.cancel()
    print(f"{etiket}: indi", flush=True)


async def main(a):
    atama = gorev_ata(a.veri, a.adet)
    print("Görev atama (en yakın üs + öncelik):")
    for i, gorevler in enumerate(atama[:a.iha]):
        print(f"  İHA-{i + 1} ({USLER[i][0]}): " + (", ".join(f"Vaka {v['no']} · {v.get('etiket', '')}" for v in gorevler) or "-"))
    dosya = open(a.cikti, "w", newline="", encoding="utf-8")
    yaz = csv.writer(dosya)
    yaz.writerow(["iha", "t", "lat", "lon", "irtifa_m", "faz", "vaka", "sim_lat", "sim_lon"])
    kilit = asyncio.Lock()
    t0 = time.time()
    try:
        await asyncio.gather(*[iha_ucur(i, atama[i], a, yaz, t0, kilit) for i in range(a.iha)])
    finally:
        dosya.close()
    print(f"Bitti. Uçuş izi: {a.cikti} · süre {time.time() - t0:.0f} sn")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--veri", default="px4_vakalari.json")
    ap.add_argument("--iha", type=int, default=3, help="kaç İHA (PX4 örneği) uçacak")
    ap.add_argument("--adet", type=int, default=3, help="her İHA'ya en fazla kaç vaka")
    ap.add_argument("--irtifa", type=float, default=40.0)
    ap.add_argument("--hiz", type=float, default=12.0, help="seyir hızı (m/s), MPC_XY_CRUISE")
    ap.add_argument("--tarama", type=float, default=30.0, help="her vakada tarama süresi (sn)")
    ap.add_argument("--olcek", type=float, default=1.0)
    ap.add_argument("--port", type=int, default=14540, help="ilk örneğin MAVLink portu (örnek i → port+i)")
    ap.add_argument("--elle-kalkis", action="store_true")
    ap.add_argument("--cikti", default="iz_filo.csv")
    asyncio.run(main(ap.parse_args()))
