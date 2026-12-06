# Çağrıdan Göğe

**Afette sosyal medya yardım çağrılarından otonom İHA görev atama sistemi**

GAZİ AI TECH 2026 finalisti (1035 başvuru arasından) · Karabük Üniversitesi, Bilgisayar Mühendisliği
Nuray Yavuz · Zeynep Bostancı

![Poster](docs/poster.png)

▶ **Demo videosu:** https://youtu.be/W15brFZP4GE

---

## Problem

6 Şubat 2023 depremlerinde enkaz altındakiler ve yakınları sosyal medyaya binlerce yardım çağrısı yazdı. Bu mesajların çoğu adres değil, **tarif** içeriyordu:

> "Pınarbaşı hünkar düğün salonu yanı firuze apartmanı. Haber alamıyoruz, herkes göçük altında."

Sokak ve numara olmadığı için düz adres araması bu mesajları bulamadı. Bulunanlar da haritada yüzlerce işarete dönüştü: aynı çağrı defalarca paylaşıldı, eski ve teyit edilmemiş ihbarlar karıştı.

## Fikir

Çağrıdan Göğe, bir yardım çağrısını bir İHA görevine çevirir:

1. **Anlamlandırma:** Dil modeli ve NER mesajdan yeri, ihtiyacı ve aciliyeti çıkarır.
2. **Birleştirme:** Aynı olayı anlatan mesajlar tek vakada toplanır.
3. **Belirsizlik çemberi:** Belirsiz tarif atılmaz, olasılıklı bir arama alanına çevrilir.
4. **Otonom görev atama:** Vakalar önceliğe ve konuma göre İHA'lara dağıtılır.
5. **Kendini düzelten döngü:** İHA'nın bulgusu mesajın güvenini günceller (planlı).

Son karar her zaman operatördedir.

---

## Prototip

Bu repo, fikrin ilk dört adımını küçük ölçekte deneyen prototipi içerir.

### NER (Varlık İsmi Tanıma)

- **Model:** [`ctoraman/deprem-mdeberta-ner`](https://huggingface.co/ctoraman/deprem-mdeberta-ner). mDeBERTa tabanlı, 2023 deprem tweetleriyle eğitilmiş Türkçe token sınıflandırma modeli (Toraman ve ark., 2023). Hazır model olarak kullanıldı; ince ayar yapılmadı.
- **Çalıştırma:** Hugging Face Transformers `token-classification` pipeline'ı.
- **Sistemdeki rolü:** Tweetin içinden adres parçalarını ayırır. Dil modelinin bulduğu adres haritada çıkmazsa NER'in adresi yedek konum kaynağı olarak denenir. Demo ekranında adres parçaları renkli işaretlenir.
- **Karşılaşılan problem:** Model alt-kelime (subword) parçalarına etiket verdiği için adresler parça parça geliyordu (`▁Akev` + `ler`, kelime ortasında başlayan etiketler). `demo/demo_yap.py` içindeki `ner_duzelt` fonksiyonu etiketli aralıkları kelime sınırlarına genişletir, bitişik ya da üst üste binen aralıkları birleştirir ve parçaları yeniden kurar. Çok kısa ve anlamsız NER adresleri (5 karakterden kısa ilk sorgu) konum aramasına gönderilmez.

### Diğer bileşenler

| Adım | Kullanılan |
|---|---|
| Bilgi çıkarımı | `Qwen/Qwen2.5-7B-Instruct` (4-bit, ince ayarsız): yardım çağrısı mı, ihtiyaç, aciliyet (1–5), kişi sayısı, il/ilçe, mahalle, sokak, bina, yer işareti |
| Konum bulma | Nominatim / OpenStreetMap; kademeli arama: sokak (150 m) → yer işareti (350 m) → NER adresi (400 m) → mahalle (700 m) → ilçe (2500 m) |
| Tekrar birleştirme | `paraphrase-multilingual-MiniLM-L12-v2` gömmeleri + kosinüs benzerliği (aynı noktada > 0,35; 300 m içinde > 0,50) |
| Öncelik | aciliyet × 10 + kişi sayısı (en fazla 10). Paylaşım sayısı bilerek dahil edilmedi |
| Görev atama | Açgözlü (greedy): en yakın üs (≤ 20 km), öncelik sırası, İHA başına 3 vaka |
| Uçuş | PX4 SITL + Gazebo (`gz_x500`), MAVSDK-Python / MAVLink; 3 İHA aynı anda, çember tarama |
| Demo | HTML + JavaScript, Leaflet, Esri uydu katmanı; uçuşlar PX4 kayıtlarından oynatılır |

### Ön deney sonuçları (30 gerçek tweet)

| Ölçüm | Sonuç |
|---|---|
| Yardım çağrısı tanıma | 29 / 30 |
| Konumu bulunan çağrı (düz arama → sistem) | 15 → 21 |
| Tekrar birleştirme | 12 mesaj → 4 vaka |
| Simülasyon uçuşu | 3 İHA, 9 vaka, ≈ 17 km |

Küçük örneklemdir; yalnızca recall ölçülmüştür, yanlış alarm oranı ölçülmemiştir.

---

## Repo yapısı

```
notebook/  Kaggle not defteri: NER + LLM + gömme + konum bulma + vaka birleştirme
demo/      demo_yap.py (veriyi birleştirir, kişisel verileri maskeler), şablon, hazır demo sayfası
px4/       Çoklu İHA görev atama ve uçuş betikleri, uçuş kaydı (iz_filo.csv)
docs/      Poster
```

### Çalıştırma

**Not defteri:** `notebook/cagridan_goge_demo.ipynb` dosyasını Kaggle'da GPU (T4 x2) ile çalıştırın. Çıktı JSON'unu indirin.

**Demo sayfası:**
```bash
python3 demo/demo_yap.py veri.json demo/template.html demo.html --iz px4/iz_filo.csv
```
Hazır sürüm: `demo/cagridan_goge_demo.html` (tarayıcıda açın).

**PX4 uçuşu:** PX4-Autopilot ile 3 SITL örneği (`-i 0/1/2`) başlatıldıktan sonra:
```bash
pip install "mavsdk<4"
python3 px4/px4_filo_gorevi.py --veri demo/px4_vakalari.json --iha 3 --adet 3 --cikti iz_filo.csv
```

---

## Sınırlar ve yol haritası

**Prototipte olmayanlar:**
- QLoRA ile Türkçe afet diline ince ayar
- Görüntüden tespit (YOLO) ve güven güncellemesi
- Fotoğraftan konum (çapraz görüş)
- Menzil kısıtlı rota optimizasyonu (VRP)

Uçuşlar simülasyondur. Modüller ayrı çalıştırılıp sonuçları demoda birleştirilmiştir; canlı akışa bağlı değildir.

## Veri, modeller ve atıflar

- **Tweetler:** [`merve/parsed-dataset-xlm-roberta`](https://huggingface.co/datasets/merve/parsed-dataset-xlm-roberta) (Hugging Face, 2023 depremi). Kişi adları ve telefonlar demo verisinde maskelenmiştir.
- **NER modeli:** Toraman, C., Kucukkaya, I. E., Ozcelik, O., Sahin, U. (2023). *Tweets Under the Rubble: Detection of Messages Calling for Help in Earthquake Disaster.* arXiv:2302.13403. Model lisansı CC BY-NC-SA 4.0 (ticari olmayan kullanım).
- **Dil modeli:** Qwen2.5-7B-Instruct (Alibaba Qwen ekibi).
- **Gömme modeli:** sentence-transformers / paraphrase-multilingual-MiniLM-L12-v2.
- **Harita:** © OpenStreetMap katkıcıları, Esri uydu görüntüsü.

## Lisans

Bu repodaki kod MIT lisansıyla paylaşılmıştır. Kullanılan modeller ve veri setleri kendi lisanslarına tabidir.
