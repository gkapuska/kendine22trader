# Kendine22 Trader — MEXC Futures Radar

Bu depo, MEXC USDT-M perpetual piyasası için Telegram üzerinden teknik radar sağlayan bağımsız bir başlangıç uygulamasıdır. Emir açmaz.

## Telegram topic yönlendirmesi

- Grup: `-1004499951553`
- LONG topic: `67700`
- SHORT topic: `54274`
- Komut topic: `1`

Botu gruba yönetici olarak ekleyin veya mesaj gönderme yetkisi verin. Forum topic'lerine mesaj gönderebilmesi gerekir.

## GitHub'a yükleme

ZIP'i açıp içeriğini `gkapuska/kendine22trader` deposunun `main` dalına yükleyin. `run.py` depo kökünde olmalıdır. `.env.example` içindeki örnek token gerçek token değildir.

## Render kurulumu

1. Render Dashboard → New → Web Service → GitHub deposunu seçin.
2. Runtime: Python.
3. Build: `pip install -r requirements.txt`
4. Start: `python run.py`
5. Environment bölümünde `TELEGRAM_BOT_TOKEN` değerini güvenli şekilde girin.
6. Diğer değişkenleri `render.yaml` içindeki varsayılanlarla kullanın.
7. Deploy sonrası `/health` adresinin `ok` döndürdüğünü kontrol edin.

Render Free servisleri uykuya girebilir ve yeniden başlayabilir. Health ping kesintisiz çalışma garantisi değildir. `/tmp` üzerindeki cooldown durumu kalıcı değildir; yeniden başlatmada sıfırlanabilir.

## Önemli güvenlik

- Bot tokenini GitHub'a, koda veya sohbete koymayın.
- `ALLOWED_USER_IDS` boşsa `OPEN_TO_GROUP_MEMBERS=true` nedeniyle gruptaki herkes komutları kullanabilir. Yönetim erişimi istiyorsanız `OPEN_TO_GROUP_MEMBERS=false` yapıp kendi Telegram kullanıcı ID'nizi `ALLOWED_USER_IDS` alanına yazın.
- Aynı bot tokeniyle başka bir uygulama `getUpdates` polling yapmamalıdır. Telegram'da aynı token için tek polling tüketicisi kullanın.

## İlk sürüm kapsamı ve sınırlar

- Tarama: 1H kapanmış mumlar, 15 dakikada bir.
- Likidite filtresi: ticker yanıtındaki `amount24` veya `amount` alanı bir turnover proxy'si olarak kullanılır. MEXC'nin sözleşme ve endpoint sürümüne göre alan birimi değişebileceğinden canlı kullanım öncesi örnek yanıtla doğrulayın. Bu alan doğrulanmadan kesin USDT hacmi kabul edilmemelidir.
- Skor 100 üzerinden teknik kural puanıdır; başarı yüzdesi veya olasılık değildir.
- RSI, ortalama trendi, 24s değişim, hacim oranı ve son mum kırılımı kullanılır.
- OI, funding, 4H teyidi, order block, likidite havuzları ve formasyon tanıma bu başlangıç paketinde henüz tam uygulanmış değildir.
- `/radar`, `/long`, `/short`, `/hacim`, `/rsimap` komutları şu an bilgilendirme yanıtı verir; ayrıntılı komut çıktısı sonraki geliştirme aşamasıdır.
- MEXC API limitleri ve alan semantiği canlı ortamda test edilmelidir. Tarama sırasında coin başına istek gönderildiğinden `MAX_COINS` değerini gereksiz yükseltmeyin.

## Yerel çalıştırma

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\\Scripts\\activate
pip install -r requirements.txt
cp .env.example .env
# .env değerlerini doldurun; tokeni paylaşmayın.
python run.py
```

## ZIP sinyal motoru entegrasyonu

Yüklenen `kripto-sinyal-botu.zip` içindeki 1H kanal/hacim stratejisi mevcut Telegram botunun içine eklenmiştir; ayrı polling süreci başlatılmaz.

- Otomatik taramada, aynı 1H mum verisi kullanılarak ZIP kanal kırılımı ve 2.5x hacim teyidi kontrol edilir.
- Her taramada bu ek motordan en fazla 2 sinyal gönderilir; LONG/SHORT topic'leri mevcut botla paylaşılır.
- Giriş, 0.5 ATR yapısal stop, 1.5R ve 3R hedefleri ve en fazla %8 stop mesafesi kontrolü uygulanır.
- `/zipanaliz BTC` komutu tek bir sembolü ZIP stratejisiyle analiz eder.
- Akış baskısı yalnızca mum konumundan türetilen hacim proxy'sidir; gerçek CVD değildir.
- Yüklenen paketteki balina işlemi modülü henüz taşınmamıştır: mevcut adaptör standartlaştırılmış agresör tarafı/deal verisi sunmadığından yanlış balina yorumu üretmek yerine kapsam dışında bırakılmıştır.
- Bu sürüm borsaya emir göndermez. TP/SL gerçekleşme takibi ve kalıcı performans günlüğü henüz eklenmemiştir.

## Sağlamlık notu

Bu bir başlangıç sürümüdür; gerçek para ile işlem veya otomatik emir yürütme içermez. Sinyalleri bağımsız olarak doğrulayın. Üretim kullanımı öncesinde MEXC ticker alanları, topic izinleri, polling tekilliği ve canlı mesaj teslimatı test edilmelidir.
