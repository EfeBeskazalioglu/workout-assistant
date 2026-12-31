# Koç eval sonuçları

Koşum: `python -m eval.run_coach_eval --model openai/gpt-oss-120b` (repo kökünden). Set: `eval/coach_cases.py`, 25 örnek sohbet (1-3. koşumlarda 20), sabit geçmiş.

Puanı kod verir, LLM değil: doğru tool, doğru kayıt, doğru sayı, beklenen içerik, yanlış iddia yok. Bir sohbet, bütün kontrolleri geçerse geçmiş sayılır. Cevabın ne kadar doğal ya da yararlı olduğunu **ölçmez**.

Parser `openai/gpt-oss-20b`; sadece 4. koşumda `openai/gpt-oss-120b`.

| # | Tarih | Koç modeli | Geçen | Not |
|---|---|---|---|---|
| 1 | 29 Ara | `gpt-oss-20b` | 15/20 | 4 sohbet günlük kota (100 istek) dolduğu için **ölçülemedi**; 1 gerçek hata: "barfikste genel gidişatım" sorusunda tool çağırmadı |
| 2 | 29 Ara | `gpt-oss-120b` | 14/20 | 6 hatanın hepsi B5: `days: null` şemaya uymuyor, Groq 400 |
| 3 | 29 Ara | `gpt-oss-120b`, B5 düzeltildi | 6/6 | Sadece 2'de düşen 6 sohbet. İlk puan 5/6: "bir seans" yazılmıştı, kontrol "1" arıyordu; kontrol düzeltildi, cevap aynı |
| 4 | 29 Ara | `gpt-oss-120b`, program eklendi | 5/5 | Sadece program sohbetleri; `no-program` beklentisi yeni tool'a göre değişti |
| 5 | 30 Ara | `gpt-oss-120b`, tam set | 23/25 | `save-program-and-next`: program kaydedilmedi. `ask-two-sessions`: "barfikste" için bench press'e baktı (düzeltildi, 6'da geçti) |
| **6** | 30 Ara | `gpt-oss-120b`, tam set | **23/25** | Hatalar aşağıda |
| 7 | 30 Ara | `gpt-oss-120b`, 6'nın hatası düzeltildi | 3/3 | Sadece `save-program-and-next`, 3 tekrar |
| 8 | 31 Ara | `gpt-oss-120b`, kayıt zorunlu | 11/11 | Set dışı deneme: 7 farklı program cümlesi, ikisi 3'er kez. Sadece çağrı zorunluyken 6/8'di; tek tool ve ek talimatla 11/11 |

**Geçerli skor: 23/25, tek seferlik tam koşum (6).** 1-4 parçalı ölçümlerdi. `results.md`'deki 3 koşum kuralı günlük kota yüzünden henüz uygulanmadı.

Koşum 6'nın iki hatası:
- `ask-one-session`: cevap doğruydu ("İki seans ve 14 gün"), kontrol "2" rakamını arıyordu. Kontrol düzeltildi; yeni kontrolle aynı cevap geçiyor.
- `save-program-and-next`: **gerçek hata.** Aynı mesajda "sırada ne var?" olunca LLM programı kaydetmedi. Önce soru LLM'den gizlendi ve koşum 7'de 3/3 geçti, ama canlı demoda LLM yine kaydetmeden "Programını aldım" dedi. Artık programı kod tanıyor ve `save_program` çağrısını zorunlu tutuyor (koşum 8). Ders: aynı cümleyi 3 kez denemek yetmiyor, farklı cümleler gerekiyor.

**Seçim: koç için `gpt-oss-120b`.** Tek koşum, model farkını kanıtlamaz. Gerekçe daha çok kota: Groq sınırı model başına, parser 20b'de kaldığı için demo yaklaşık iki kat mesaj kaldırır.

## Gözlemler

- Kayıt sonrası sayıları kod yazdığı için log sohbetleri iki modelde de tam geçti.
- 20b'nin yorumlarında kayıtta olmayan iddia çıktı ("sırt ve bacak kaslarınızın toparlanma sürecinde olduğunu görebiliyoruz"). Kontroller bunu yakalamıyor.
- 120b'de 2 cevap/yorum koda takılıp değiştirildi (koşum 2).
- Eval demo ile aynı günlük kotayı kullanır: tam koşum yaklaşık 45 istek. Demo kullanılırken koşma.
- Kontrollerin yakalamadığı yanlış (koşum 6, `ask-down`): son iki seans aynıyken "önceki seansa göre ağırlık 10 kg azalmış" dedi. Sayı gerçek, yeri yanlış; dönem belirtmeyen sorularda bu risk sürüyor.
