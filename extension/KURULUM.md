# Akdeniz Operasyon Köprüsü — Chrome eklentisi

Uygulamanın normal Chrome'dan (özel "hata ayıklama" modu olmadan) canlı veri okumasını sağlar.

## Kurulum (bir kez)
1. Chrome'da adres çubuğuna `chrome://extensions` yazın.
2. Sağ üstten **Geliştirici modu**'nu açın.
3. **Paketlenmemiş öğe yükle** → bu `extension` klasörünü seçin.
4. Eklentiyi araç çubuğuna sabitleyin (yapboz simgesi → 📌).

## Kullanım
- Akdeniz Operasyon Takip uygulamasını açın (köprü `127.0.0.1:9223`'te kendiliğinden başlar).
- Chrome'da OSSFace / RTN / Arvento sekmelerini her zamanki gibi açıp giriş yapın.
- Eklenti simgesine tıklayınca "Uygulamaya bağlı" ve okunan sekmeler görünür.
  Simgede kırmızı **!** varsa uygulama kapalıdır.

## Güvenlik
- Yalnız şu sitelerin sekmeleri okunur: `192.0.2.10` (OSSFace), `192.0.2.20` (RTN),
  `192.0.2.30` (ATN), `*.arvento.com`. Diğer sekmeleriniz görülmez.
- Veri yalnız bu bilgisayardaki uygulamaya (127.0.0.1) gider; şifre veya çerez okunmaz.
- Bir sitenin güvenlik politikası kodu engellerse eklenti o sekmede Chrome'un hata ayıklama
  arayüzünü kullanır; Chrome bu sırada üstte "hata ayıklanıyor" şeridi gösterir (normaldir).

## Eski yol
"🚀 Chrome'u Aç & Bağlan" (9222 portu) çalışmaya devam eder; ikisi aynı anda açıksa uygulama
önce 9222'yi kullanır.
