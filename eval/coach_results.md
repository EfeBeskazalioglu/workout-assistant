# Koç eval sonuçları

Koşum: `python -m eval.run_coach_eval --model openai/gpt-oss-120b` (repo kökünden). Set: `eval/coach_cases.py`, 24 örnek sohbet (program eklenmeden önce 20), sabit geçmiş.

Puanı kod verir, LLM değil: doğru tool, doğru kayıt, doğru sayı, beklenen içerik, yanlış iddia yok. Bir sohbet, bütün kontrolleri geçerse geçmiş sayılır. Cevabın ne kadar doğal ya da yararlı olduğunu **ölçmez**.

Parser 1-3. koşumlarda `openai/gpt-oss-20b`, 4. koşumda `openai/gpt-oss-120b` (demonun kotasını harcamamak için).

| # | Tarih | Koç modeli | Geçen | Not |
|---|---|---|---|---|
| 1 | 29 Ara | `gpt-oss-20b` | 15/20 | 4 sohbet günlük kota (100 istek) dolduğu için **ölçülemedi**; 1 gerçek hata: "barfikste genel gidişatım" sorusunda tool çağırmadı |
| 2 | 29 Ara | `gpt-oss-120b` | 14/20 | 6 hatanın hepsi B5: `days: null` şemaya uymuyor, Groq 400 |
| 3 | 29 Ara | `gpt-oss-120b`, B5 düzeltildi | 6/6 | Sadece 2'de düşen 6 sohbet. İlk puan 5/6: "bir seans" yazılmıştı, kontrol "1" arıyordu; kontrol düzeltildi, cevap aynı |
| 4 | 29 Ara | `gpt-oss-120b`, program eklendi | 5/5 | Sadece program sohbetleri; `no-program` beklentisi yeni tool'a göre değişti |

**120b toplamı 24/24**, ama parçalı: 13 sohbet 2., 6 sohbet 3., 5 sohbet 4. koşumdan. Eski 19 sohbet, program tool'ları eklendikten sonra tekrar koşulmadı. Tek seferlik koşum; `results.md`'deki 3 koşum kuralı henüz uygulanmadı.

**Seçim: koç için `gpt-oss-120b`.** Tek koşum, model farkını kanıtlamaz. Gerekçe daha çok kota: Groq sınırı model başına, parser 20b'de kaldığı için demo yaklaşık iki kat mesaj kaldırır.

## Gözlemler

- Kayıt sonrası sayıları kod yazdığı için log sohbetleri iki modelde de tam geçti.
- 20b'nin yorumlarında kayıtta olmayan iddia çıktı ("sırt ve bacak kaslarınızın toparlanma sürecinde olduğunu görebiliyoruz"). Kontroller bunu yakalamıyor.
- 120b'de 2 cevap/yorum koda takılıp değiştirildi (koşum 2).
- Eval demo ile aynı günlük kotayı kullanır: tam koşum yaklaşık 45 istek. Demo kullanılırken koşma.
