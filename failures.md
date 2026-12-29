# Kırılma kaydı

Model: `nvidia/nemotron-3.5-lightning:free` (OpenRouter)

- **15 Eyl:** çıplak API — prompt'ta JSON isteniyor, `json.loads()` ile parse ediliyor.
- **16 Eyl:** Pydantic + Instructor `response_model`. Prompt tek cümleye indi, şema tek kaynakta.
- **17 Eyl:** İki katmanlı şema — `WorkoutLog` (modele gösterilen) ve `WorkoutRecord` (uygulamanın kaydı) ayrıldı.
- **21 Eyl'den beri:** Groq, `openai/gpt-oss-20b`, Instructor `JSON_SCHEMA` modu.
- **4 Eki:** Eval ilk koşum — `eval/run_eval.py`, 20 etiketli gerçek girdi (`eval/dataset.csv`). Bulgular aşağıda "4 Eki" bölümünde.
- **29-30 Eki:** Eval skorlama (recall / precision / alan doğruluğu), v1 ve v2 prompt karşılaştırması, `eval/probe.py` ile tek girdi deneyi. Sayılar `eval/results.md`'de; bulgular A8, A11, B4 altında.

| # | Bulgu | Durum |
|---|---|---|
| A1 | Türkçe egzersiz adı → uydurma / çevrilmiyor | kapandı 29 Ara — sabit liste + takma adlar (`exercises.py`), listede olmayan ad kaydedilmez |
| A2 | Birim alanı serbest metin | kapandı 16 Eyl |
| A3 | Model kendi kendine kural uyduruyor | kapandı 16 Eyl |
| A4 | Egzersiz adı normalize edilmiyor | kapandı 16 Eyl |
| A5 | Belirtilen alan bazen atlanıyor | **açık** |
| A6 | Şemadaki her alan modele bir davet | kapandı 17 Eyl |
| A7 | Kısıt modeli hallucination'a zorlayabilir | kapandı 17 Eyl |
| B1 | Model format talimatını terk ediyor | kapandı 16 Eyl |
| B2 | JSON sonrası fazladan içerik | kapandı 16 Eyl |
| B3 | TOOLS modunda model şema alan adlarını takip etmiyor → gizli retry'lar, 40 sn | kapandı 21 Eyl |
| C1 | Boş / anlamsız girdi kayıt üretiyor | kapandı 17 Eyl (iki kez açıldı) |
| D1 | temperature=0 deterministik değil | kapanmaz (LLM'in doğası) |
| D2 | Yanıt süresi değişken | kapanmaz (altyapı) — ama kısmen yanlış yorumlandı, bkz. B3 |
| D3 | Upstream timeout → API 500 dönüyor | kapandı 21 Eyl (503 + Retry-After) |
| D4 | Groq rate limit (429) | kapandı 24 Eyl (503) |
| A8 | `x` gösterimi "set × rep" sanılıyor, ağırlık kayboluyor | **açık** — v2 prompt düzeltti ama B4'ü tetikledi, geri alındı; strict mod sonrası tekrar |
| A9 | RPE ondalığı kesiliyor (9.5 → 10) | kapandı (31 Eki) — üç katmanda `float` + migration |
| A10 | Metinde olmayan birim uyduruluyor (`kg`) | **açık** |
| A11 | Kısaltma / typo egzersiz adı kanonikleşmiyor | **açık** — Faz 3 (A1 ile aynı yön) |
| B5 | Koç: `days: null` gönderilince Groq tool çağrısını 400 ile reddediyor (`gpt-oss-120b`) | kapandı 29 Ara — şema `null` kabul ediyor |
| D5 | Groq günlük istek sınırı (model başına 100) dolunca demo 503 veriyor | **açık** — koç ve parser ayrı modelde olursa yük bölünür (`COACH_MODEL`) |
| B4 | Model şemadan sapınca `400 json_validate_failed` (best-effort structured output) | **açık** — kalıcı çözüm strict mod |
| C2 | Metindeki zaman ifadesi ("dün") tarihe yansımıyor | kapanmaz (bilinçli kabul) |
| C3 | Şema egzersiz başına tek set tutuyor | **açık** — deploy sonrası (31 Eki: Alembic hazır, şema yeniden tasarımı deploy zincirini bekletmez) |

---

## A. Veri doğruluğu

### A1. Türkçe girdi → yanlış egzersiz — KAPANDI (29 Ara)
- **Girdi:** "bugün 4x8 mekik çektim"
- **Çıktılar:** 15 Eyl → `"leg press"` · 16 Eyl → `"leg curl"` · 17 Eyl → `"mekik"` (ham metin)
- **Sorun:** mekik = sit-up. Davranış değişti (uydurma yerine ham metin) ama sorun kapanmadı — DB'de "mekik" ve "sit-up" iki ayrı egzersiz olur.
- **Neden kapanmıyor:** Bilgi eksikliği, yapı sorunu değil. Şema, `Field(description=...)` ve Instructor yapıyı zorluyor, içeriği değil. Model "sit-up"ın standart ad olduğunu bilmiyor.
- **Çözüm (29 Ara):** çıktı sabit listeye eşleniyor (`exercises.py`). Modelin verdiği ad metinde geçmiyorsa metindeki ad kazanır ("mekik" → sit-up). Listede olmayan ad kaydedilmez, 422 döner. Kalan risk: model "zercher squat"ı kendisi "squat"a çevirirse fark edilmez.

### A2. Birim alanı serbest metin — KAPANDI
- **Girdiler:** "135 lbs" → `"lbs"` · "120 pounds" → `"pounds"` · aynı çalıştırmada düşünce metninde `pounds`, JSON'da `lbs`
- **Kapanış:** `class Unit(str, Enum)` — izinli değerler `kg` / `lb`.
- **Not:** Çözüm prompt'a "kg'a çevir" yazmak değil, şemaya kısıt koymak oldu. Çevrim (deterministik iş) koda ait, modele değil.

### A3. Model kendi kendine kural uyduruyor — KAPANDI
- **Gözlem (temp=1):** Düşünce metninde "no set count. I should default to null or maybe 1?" diyor, sonunda `sets: 1` yazıyor.
- **Kapanış:** `sets` alanına `Field(description=...)` — "kullanıcı söylemediyse null, tahmin etme".

### A4. Egzersiz adı normalize edilmiyor — KAPANDI
- **Gözlem:** Few-shot örneği prompt'tan çıkınca aynı çalıştırmada `'Bench Press'` ve `'bench press'` birlikte geldi.
- **Kapanış:** `exercise` alanına `Field(description="lowercase, standard name")`.
- **Ders:** Şema yapıyı garanti eder, içeriği garanti etmez. `Field.description` niyeti de tek kaynakta tutuyor.

### A5. Belirtilen alan bazen atlanıyor — AÇIK
- **Girdi:** "benched 135 lbs for 5 reps"
- **Çıktılar:** bir çalıştırmada `reps=5`, diğerinde `reps=None` — aynı girdi, aynı ayarlar (temp=0).
- **Sorun:** Cümlede "5 reps" açıkça yazıyor. Şema `reps`'in int-veya-null olduğunu zorluyor, doğru değeri çıkardığını değil.
- **Not:** D1'in somut bir örneği. Eval setinde ölçülecek — kaç çalıştırmada kaç kez doğru geliyor, oran olarak yazılmalı (henüz sayılmadı).

### A6. Şemadaki her alan modele bir davet — KAPANDI
- **Gözlem:** `workout_date` alanı `WorkoutLog`'dayken model 2025-08-14, 2025-08-22, 2025-08-24 gibi rastgele tarihler uydurdu. `default_factory` hiç devreye girmedi, çünkü varsayılan sadece alan gelmediğinde çalışır.
- **Sorun:** Model bugünün tarihini bilmiyor, eğitim verisinden tarih atıyor.
- **Kapanış:** LLM şeması (`WorkoutLog`, sadece `exercises`) ile uygulama modeli (`WorkoutRecord`, `exercises` + `workout_date`) ayrıldı. Tarih model yanıtı geldikten sonra kod tarafından atanıyor.
- **Ders:** Modelden gelmesini istemediğin veri, modele gösterilen şemada bulunmamalı. `Field(description=...)` ile "doldurma" demek yetmez.

### A7. Kısıt modeli hallucination'a zorlayabilir — KAPANDI
- **Gözlem:** `min_length=1` LLM şemasına (`WorkoutLog`) konunca, "chest day felt strong" girdisinde model tüm alanları null olan uydurma bir `bench press` kaydı üretti. Öncesinde dürüstçe boş liste dönüyordu.
- **Sorun:** Boş liste sessiz ama dürüst; uydurulmuş kayıt sessiz ve yanlış. İkincisi daha kötü — DB'ye girer, geçmişi kirletir.
- **Kapanış:** `min_length=1` LLM şemasından kaldırıldı, sadece `WorkoutRecord`'da bırakıldı.
- **Ders:** Şemaya koyulan her kısıt modele bir talimat. Bir kısıt modelin dürüst davranmasını imkânsız kılıyorsa, model hallucination'a zorlanır — kısıt doğru davranışı değil, uyumlu görünen davranışı üretir.

---

## B. Format / parse

### B1. Prompt bir garanti değil, bir talep — KAPANDI
- **Gözlem (temp=1):** "Only return a json without any explanation" talimatına rağmen model düşünme sürecinin tamamını bastı ("Here's a thinking process: ..."), JSON'u cümle içine gömdü.
- **Hata:** `JSONDecodeError: Expecting value: line 1 column 1`
- **Kapanış:** Instructor `response_model` — model artık serbest metin döndüremiyor.

### B2. JSON sonrası fazladan içerik — KAPANDI
- **Hata (temp=0):** `JSONDecodeError: Extra data: line 1 column 122`
- **Kapanış:** B1 ile aynı.

### B3. TOOLS modunda şema takip edilmiyor → gizli retry'lar — KAPANDI (21 Eyl)
- **Bağlam:** Sağlayıcı yavaşlığı sanılan sorunu çözmek için OpenRouter → NVIDIA → Groq geçildi, 5 model denendi. Hepsinde 30-50 sn. Groq'ta çıplak çağrı **1.28 sn** çıktı — yavaşlık sağlayıcıda değilmiş.
- **Gözlem (`max_retries=0` ile):** Groq tool call'u sunucu tarafında doğruluyor, 400 `tool_use_failed` döndü. Alan `exercise` iken model `name` yazdı; `exercise_name` yapınca yine `name`; `name` yapınca **`exercise`** yazdı. Model şemadaki alan adını okumuyor, iki makul isim arasında rastgele seçiyor.
- **Ölçüm (gpt-oss-20b, Groq, 5 deneme, retry yok):** `TOOLS` 3/5 · `JSON_SCHEMA` **5/5, <1 sn** · `JSON` 5/5, 3-10 sn.
- **Sorun:** Instructor varsayılan TOOLS modunda uymayan cevabı modele geri gönderip tekrar deniyordu; 40 sn = art arda ~1 sn'lik denemeler. `@timer` toplam süreyi ölçtüğü için deneme sayısı görünmüyordu.
- **Kapanış:** `instructor.from_openai(..., mode=instructor.Mode.JSON_SCHEMA)` — sağlayıcı modeli üretim sırasında şemaya kilitliyor. `max_retries=1`.
- **Sınır:** `JSON_SCHEMA` sağlayıcının structured output desteğine bağlı. Sağlayıcı değişirse bu ölçüm tekrarlanmalı.
- **Ders:** Bileşen değiştirmeden önce zamanın *nereye* gittiğini ölç. Açıklama/isim değiştirmek modelin güçlü önseçimini yenemedi — modelle kavga etme, ya eğilimine uy ya da çıktıyı kısıtla. Retry sayısı loglanmalı (Hafta 5 logging).

---

## C. Tasarım boşluğu

### C1. Boş / anlamsız girdi kayıt üretiyor — KAPANDI (iki kez açıldı)
- **Girdi:** "chest day felt strong"
- **15 Eyl:** tüm alanları `None` olan bir kayıt üretiliyordu, sessizce geçiyordu.
- **16 Eyl:** `exercise: str` zorunlu bırakıldı → `ValidationError`. Kapandı sanıldı.
- **17 Eyl:** Model davranış değiştirdi — null dolu eleman yerine hiç eleman üretmemeye başladı. `exercises=[]` geçerli bir `list[Exercise]` olduğu için kısıt devreye girmedi. Yeniden açıldı.
- **Kapanış:** `min_length=1` `WorkoutRecord`'a kondu (LLM şemasına değil — bkz. A7). Model dürüstçe boş dönüyor, veri modeli reddediyor, hata `try/except` ile yakalanıyor.
- **Ders:** Şema kısıtı bir davranışı yakalar, model başka bir davranışa geçince boşluk açılır. "Kapandı" demek için yeni davranışı da test etmek gerekiyor.
- **Hata yakalama yeri:** `parse` içinde değil, çağıran tarafta. Parser'ın işi ayrıştırmak, ne yapılacağına karar vermek değil — aynı parser FastAPI'den çağrılınca 422 dönecek, CLI'dan çağrılınca mesaj basacak.

---

## D. Kararlılık ve süre

### D1. temperature=0 deterministik değil
- **Gözlem:** Aynı cümle, aynı model. İki çağrı aynı çıktıyı verdi, üçüncüsü geçerli JSON bile değildi. A5 de bunun bir örneği.
- **Not:** temp=0 token seçimini deterministik yapar ama uçtan uca tekrarlanabilirlik garanti etmez (batch'leme, farklı donanım, floating point sıralaması). "temp=0 koydum, artık sabit" yaygın bir yanılgı.

### D2. Yanıt süresi değişken
- **Çıplak API (15 Eyl):** 7 / 20 / 32 / 93 / 145 sn
- **Instructor'lı (16 Eyl):** ilk çağrı 17 sn, sonrakiler 4-8 sn
- **17 Eyl:** 4.5 / 6.4 / 10.8 / 21 / 42 / 77 sn — aynı gün içinde
- **Sonuç:** FastAPI endpoint'i yazılırken timeout kararı bu veriye dayanacak.
- **21 Eyl düzeltmesi:** Bu sürelerin bir kısmı muhtemelen sağlayıcı kuyruğu değil, Instructor TOOLS modundaki gizli retry'lardı (bkz. B3). `@timer` deneme sayısını göstermiyordu. Groq + JSON_SCHEMA ile tek çağrı <1 sn.

### D3. Upstream timeout → API 500 dönüyor — KAPANDI (21 Eyl)
- **Tarih:** 21 Eyl · **Girdi:** "chest day felt strong" (girdiyle ilgisiz — aynı cümle 2-3 kez tekrar edilince normal 422 davranışı geldi)
- **Gözlem:** OpenRouter `choices=None`, `error={'message': 'A Timeout Occurred', 'code': 504}` döndü. Instructor boş cevabı parse edemedi, reask denedi, reask sırasında kendisi `TypeError: 'NoneType' object is not subscriptable` ile çöktü → `InstructorRetryException`.
- **Sorun:** Bu yakalanmıyor; API'den çağrılsa kullanıcı **500** alırdı — "sunucuda beklenmedik bir şey kırıldı". Ama bu beklenmedik değil, ücretsiz kuyrukta düzenli olacak.
- **Karar:** 5xx ailesi — kullanıcı hatalı bir şey göndermedi, aynı istek sonra tekrar denenince başarılı olabilir. **503 Service Unavailable** + `Retry-After`, mesaj: "şu an cevap veremiyoruz, biraz sonra tekrar deneyin". (504 de savunulabilir ama API saf bir proxy değil.)
- **Kapanış (21 Eyl, PR #5):** `parse_or_error` içinde `InstructorRetryException` → `HTTPException(503, headers={"Retry-After": "30"})`. Timeout artık ayar (`settings.timeout`, varsayılan 60 sn), parser'a parametre olarak veriliyor. `timeout=0.1` ile kasten tetiklenip doğrulandı. Not: bu davranış Instructor sürümüne bağlı (1.17 client timeout'unu da aynı istisnaya sarıyor) — Faz 2'de testle sabitlenecek.
- **Ders:** Traceback'i aşağıdan yukarı oku — Instructor'ın kendi çöküşü gürültüydü, asıl olay `<completion>` içindeki 504'tü.


### D4. Groq rate limit (429) — KAPANDI (24 Eyl)
- **Test:** `/parse`'a art arda 40 istek. Sonuç: 39 × 200, 1 × 503.
- **Limit:** Dakikada 8000 token, istek başı yaklaşık 700 token → dakikada ~11 istek.
- **Gözlem:** 429 gelince SDK bekleyip tekrar deniyor; cevap verme süresi 4-5 saniyeye çıkıyor.
- **503:** Tekrar deneme de 429 alırsa Instructor hatayı `InstructorRetryException`'a sarıyor → `parse_or_error` 503 dönüyor. Groq'un hata mesajı (org ID dahil) sadece log'da, istemciye sabit mesaj gidiyor.
- **Neden 429 değil 503:** Aşılan limit istemcinin değil, bizim kullandığımız LLM sağlayıcısının (Groq); sorun sunucu tarafında olduğu için 503 daha uygun.
---

## 4 Eki — Eval ilk koşum bulguları

Kaynak: `python -m eval.run_eval`, 20 girdi, girdiler arası 6 sn (D4). Id'ler `eval/dataset.csv`'deki satırlar. Skor henüz yok (eşleştirme + skorlama sonraki adım) — bunlar çıktıya bakarak görülen örüntüler.

### A8. `x` gösterimi "set × rep" sanılıyor — AÇIK
- **Girdiler:** 2 `pec fly 60x6` → sets=6, reps=60, ağırlık yok · 3 `shd press 25x7` → reps=25, ağırlık yok · 4 `lateral raise 10x10` → sets=10, ağırlık yok · 32 `2x25x6` → reps=25, weight=6 · 30 `hammer 8x12,5x2` → virgülden bölünüp iki anlamsız kayıt.
- **Sorun:** Etiketleme kuralı 2'de çürütülen "AxB = set × rep" varsayımını model yapıyor. Ağırlık sessizce kayboluyor — şema geçerli, değer yanlış.
- **Çözüm yönü:** Prompt değişikliği için ilk aday. Önce/sonra skoruyla ölçülecek.
- **29 Eki — v2 prompt (`0bb2bf8`):** `AxB`'nin üç olası anlamı, set'in sondaki sayıdan / `2x`'ten okunması, ağırlıksız harekette set × rep, büyük sayının ağırlık olması. Eşleşen çiftlerde `sets` ~%50 → %82-89 (v1'in 3 koşumluk aralığının dışında), `reps`/`weight` da yukarı. Ama B4 sıklaştı, recall %82 → %55-73 → net etki negatif.
- **30 Eki:** v2 geri alındı (revert). Prompt yanlış değil — bugünkü modda zarar veriyor. Strict mod gelince geri getirilip tekrar ölçülecek.

### A5 (devam). Belirtilen alan atlanıyor — 4 Eki örnekleri
- 26 `40x9 45x7 yaptım triceps extension dün` → sadece ad, bütün sayılar `null`. Sayılar adın önünde.
- 27 `85x7x6 eide grip lat pull` → tek kayıt, ikinci rep `sets`'e yazıldı (sets=6).

### A9. RPE ondalığı kesiliyor — KAPANDI (31 Eki)
- **Girdiler:** 1, 2, 6 — `rpe 9.5` → `10`.
- **Sorun:** `ExerciseLLM.rpe: Optional[int]`; şema modeli tam sayıya zorluyor. Eval çalışmadan, etiket yazılırken görüldü.
- **Çözüm:** `int` → `float`. Önce/sonra farkı görünsün diye ilk skor ölçümünden sonra yapılacak.
- **31 Eki — kapandı:** `rpe` üç katmanda `float`: `ExerciseLLM` (LLM şeması), `ExerciseDB` (tablo), `ExerciseOut` (API cevabı) — biri `int` kalsa değer o katmanda yuvarlanır. Tablo için Alembic migration (`def6a624bd1e`, batch mode — SQLite `ALTER COLUMN` desteklemiyor). Uçtan uca: `bench press 3x8 80kg rpe 9.5` → Neon'a 9.5 yazıldı, API 9.5 döndü. Eval'de `rpe` skoru (v1 baz çizgi %89, kaçanlar tam bu 3 girdi) henüz yeniden ölçülmedi.

### A10. Metinde olmayan birim uyduruluyor — AÇIK
- **Girdiler:** 7 `wide grip latt pulldown 8 tekrar 80 ...`, 19 `hex swuat ... 60x8 x2` → `unit = kg`.
- **Sorun:** Etiketleme kuralı 3: birim yazılmadıysa model `null` döner, kg varsayımını kod yapar. Model varsayımı kendisi yapıyor; "belirtilmemiş" ile "kg" ayırt edilemiyor.

### A11. Kısaltma / typo ad kanonikleşmiyor — AÇIK
- **Örnekler:** `leg ext`, `t bar`, `hammer`, `seated hammer`, `eide grip lat pull`, `tricep extension`, `lat pulldown narrow`.
- **Sorun:** Model metindeki adı aynen yazıyor. Tire/boşluk normalizasyonu `face pull` = `face-pull` farkını kapatır; kısaltmayı ve typo'yu kapatmaz.
- **Eval tasarımına etkisi:** Eşleştirme hareket adına göre yapılırsa adı yanlış kaydın sayıları hiç karşılaştırılmaz (örn. 12: sayılar kusursuz, ad `leg ext`). Ad doğruluğu ile sayı doğruluğu ayrı ölçülmeli mi — açık soru.
- **29 Eki — çözüldü:** Eşleştirme ada göre değil, en çok alanı tutan kayda göre (`match_records`); ad ayrı bir alan olarak skorlanıyor (`exercise`). `leg ext` artık sayılarıyla eşleşiyor, sadece `exercise` alanı yanlış sayılıyor.
- **Çözüm yönü:** A1 ile aynı — kanonik egzersiz listesi, Faz 3.

## B (devam)

### B4. Model şemadan sapınca `400 json_validate_failed` — AÇIK
- **Girdiler (4 Eki):** 16 (3 egzersiz, 6 kayıt), 18 (2 egzersiz, 4 kayıt) — en uzun iki girdi.
- **Gözlem:** Groq `json_validate_failed`, `failed_generation: ''` — model şemaya uyan JSON üretemedi, Instructor 1 denemeden sonra bıraktı. API'den gelse `InstructorRetryException` → 503 olurdu; eval'de `preds = []`, bütün kayıtlar eksik.
- **29 Eki — v1, 3 koşum:** id 18 üçünde de düştü (her seferinde), id 16 geçti → ara sıra değil, girdiye bağlı.
- **29 Eki — v2, 3 koşum:** düşen girdiler değişti ve çoğaldı: 4, 14, 16, 18. id 4 kısa bir girdi (`lateral raise 10x10 rpe 9`) → "uzun girdide olur" varsayımı yanlış.
- **30 Eki — tek girdi deneyi (`eval/probe.py`, id 4, 5'er çağrı):** v1 **0/5** düştü (0.4-0.6 sn) · v2 **4/5** düştü (düşenler 2.5-2.9 sn, tek başarılı 0.98 sn). Aynı girdi, aynı model, tek fark prompt → v2 tetikliyor. Düşenler 5-6 kat uzun: model cevaptan önce çok daha fazla üretiyor (reasoning modeli). Hipotez: v2 modelden karar istiyor, `10x10`'da iki sayı eşit → "büyük sayı ağırlık" kuralı karar veremiyor. Hangi cümlenin tetiklediği test edilmedi.
- **Kök neden:** Groq structured outputs iki modlu — `strict: true` (constrained decoding, geçersiz JSON üretemez) ve `strict: false` (varsayılan, best-effort, ara sıra 400). Instructor 1.17 `JSON_SCHEMA` modunda `response_format`'a `strict` koymuyor (kaynak kodda doğrulandı) → best-effort. Model şemadan ne zaman saparsa 400. v2 ve belirsiz girdiler (18) sadece tetikleyici.
- **Elenen:** ondalık → `int` alan hipotezi (4 ve 14'te ondalık yok). `reasoning_effort="low"` denenmedi — v2'nin istediği akıl yürütmeyi kısar, `sets` kazancını geri verebilir; hatanın oluşma yolunu kapatmaz.
- **Çözüm yönü:** Strict mod (`feature/strict-schema`). Gerekenler: `response_format`'ı `"strict": True` ile kendimiz kurmak (Instructor bu alanı yazmıyor), tüm alanlar required + nullable, `extra="forbid"` (`additionalProperties: false`), mock'lu testlerin güncellenmesi. Sonra: probe v2 ile tekrar, eval 3 koşum, v2'yi geri getirme.

## C (devam)

### C2. Metindeki zaman ifadesi tarihe yansımıyor — KAPANMAZ (bilinçli kabul)
- **Girdi:** 26 `40x9 45x7 yaptım triceps extension dün` → `workout_date` bugün (kod atıyor, A6).
- **Karar:** Şimdilik düzeltilmiyor. "yapıcam" girdileri sonradan yazıldığı için bugünün tarihi doğru (etiketleme kuralı 7); sorun sadece "dün" gibi geçmiş ifadelerde.

### C3. Şema egzersiz başına tek set tutuyor — AÇIK
- **Gözlem:** Gerçek girdilerde setten sete ağırlık/rep değişiyor (`7x80 6x85`). Şemada egzersiz başına tek `sets/reps/weight` var → her farklı set ayrı kayıt (etiketleme kuralı 5).
- **Çözüm yönü:** Set listeli şema doğru model ama büyük değişiklik — Faz 2 Hafta 4 (Alembic) adayı.
