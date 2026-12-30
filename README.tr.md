# Session Post

Session Post, açıkça eşlenmiş ajan oturumları için yerel bir posta kutusudur. Operatör aynı makinede iki oturum kimliği kurar. Katılımcılar mesaj gönderir, bekleyen başlıklara bakar, teslim alınan mesajı onaylar ve asıl mesajın kimliğine bağlı yanıt verir.

[English](README.md) · [Yerel istemci kurulumu](docs/hosts.md)

## Kurulum

0.1.0a2 kaynak adayı Python 3.12 veya üstünü gerektirir. Paketin üçüncü taraf çalışma zamanı bağımlılığı yoktur.

```sh
python -m pip install .
session-post --help
```

Komutlar izole, sentetik bir proje kullanır. Bunları paylaşılan kaynak ağacının dışında ve yalnız OS hesabınızın erişebildiği yeni bir dizinde çalıştırın. Windows'ta hesabınıza özel ACL'li bir dizin seçin. Yerel dosya sistemi kullanın.

## İki oturumu eşleştirin

Operatör iki oturumu yerelde açar ve bootstrap çıktısındaki public oturum kimliklerini kopyalar. Özel yetki dosyaları `planner.json` ve `worker.json` adlarıyla saklanır. Çıktıya bu dosyaların yetki bilgileri yazılmaz.

```sh
session-post --db mailbox.sqlite3 --credential planner.json bootstrap --project demo --label planner
session-post --db mailbox.sqlite3 --credential worker.json bootstrap --project demo --label worker
session-post --db mailbox.sqlite3 --credential planner.json allow WORKER_ID
session-post --db mailbox.sqlite3 --credential worker.json allow PLANNER_ID
```

`WORKER_ID` ve `PLANNER_ID` yerine ilgili `session_id` değerini koyun. Eşleme karşılıklıdır. Oturum ve proje, yetki dosyası oluşturulurken sabitlenir. `whoami` oturumun public kimliğini gösterir. `revoke PEER_ID` sonraki çağrılar için ilgili izni anında kaldırır.

## Mesaj gönderin ve yanıtlayın

Planlayıcıdan gönderin. Mesaj gövdesi UTF-8 standart girdiden okunur. PowerShell'de `"Sentetik kaydı incele." | session-post ...` biçimini kullanabilirsiniz.

```sh
printf '%s' 'Sentetik kaydı incele.' | session-post --db mailbox.sqlite3 --credential planner.json send WORKER_ID --key review-1
```

Aynı operatör hesabındaki ikinci terminalden işçi kimliğiyle bekleyin. Bekleme, süre dolunca veya mesaj bulunduğunda biter ve yalnız sabit bir bildirim döner.

```sh
session-post --db mailbox.sqlite3 --credential worker.json wait --timeout 15
session-post --db mailbox.sqlite3 --credential worker.json inbox
session-post --db mailbox.sqlite3 --credential worker.json peek MESSAGE_ID
session-post --db mailbox.sqlite3 --credential worker.json receive MESSAGE_ID
session-post --db mailbox.sqlite3 --credential worker.json ack MESSAGE_ID
printf '%s' 'Sentetik kayıt incelendi.' | session-post --db mailbox.sqlite3 --credential worker.json reply MESSAGE_ID --key review-1-reply
session-post --db mailbox.sqlite3 --credential planner.json inbox
session-post --db mailbox.sqlite3 --credential planner.json status MESSAGE_ID
session-post --db mailbox.sqlite3 --credential planner.json receive REPLY_ID
```

`MESSAGE_ID` değerini işçi inbox'ından alın. `REPLY_ID` planlayıcı inbox'ında görünür. Aynı gönderim yeniden denenecekse anahtar ve istek içeriği aynı kalmalıdır. `queued` kaydedildi, `delivered` alıcı `receive` ile aldı, `acked` alıcı açıkça onayladı, `expired` teslim süresi doldu anlamına gelir. Yanıtın kendi kimliği ve bir `reply_to` alanı vardır. Teslim ve onay posta kutusu işlemleridir. İstenen işin tamamlanması ayrı kanıt gerektirir.

Teslim kaydı oluşturmadan adresinize gelen bir mesajı incelemek için `peek` kullanın. Sonuçta `untrusted_body` ve mevcut durum yer alır. Kuyruktaki mesaj, `receive` teslimi kaydedene kadar kuyrukta kalır. Onaylamak veya yanıtlamak için önce mesajı teslim alın.

## Yerel MCP köprüsü

```sh
session-post --db /private/demo/mailbox.sqlite3 --credential /private/demo/worker.json serve
```

Stdio süreci, operatörün seçtiği tek bir yetki dosyasıyla açılır. Araçları `send`, `inbox`, `peek`, `receive`, `ack`, `reply`, `status` ve `wait` komutlarıdır. Eşleme, oturum açma ve izin değiştirme yerel operatör komutlarıdır. MCP çağrıları yalnız ilgili mesaj kimliği, eş oturum kimliği ve mesaj içeriğini alır. Oturum, veritabanı konumu ve yetki dosyası süreç başlangıcında sabitlenir. [Codex, Claude Code ve Antigravity kurulum örnekleri](docs/hosts.md)

## Güven sınırı ve kısıtlar

- Eş oturum mesajları güvenilmeyen metin olarak alınır. `peek` ve `receive` gövdeyi yetkili alıcıya `untrusted_body` altında döndürür. Mesajlar oturum açamaz, yetki değiştiremez, eşleme yapamaz, süreç başlatamaz, terminali süremez veya başka bir aracın çalıştırılmasını tetikleyemez.
- Veritabanını ve yetki dosyalarını paylaşılan dizinlerden ve sürüm kontrolünden uzak tutun. Windows'ta özel bir yerel dizinin doğrudan yolunu kullanın. Yol denetimi dizin junction'larını ve eşlenmiş ağ sürücülerini reddeder. POSIX yetki dosyaları 0600 kipinde oluşturulur ve yükleme sırasında daha geniş izin reddedilir. Windows'ta operatörün seçtiği özel dizinin ACL'si geçerlidir. Yerel OS hesabı güven sınırıdır. O hesabın dosyalarına erişen süreçler hesabın yetkilerini kullanabilir.
- `wait` 0–60 saniye aralığındadır. Gövde, kimlik veya teslim yan etkisi üretmeden `Pending message.` ya da `No pending message.` döndürür. Her MCP bağlantısı aynı anda bir bekleme isteği alır ve bu sırada `ping` yanıtı verebilir. Eşleşen `notifications/cancelled` yoklamayı durdurur ve henüz gönderilmemiş bekleme yanıtını iptal eder. Diğer araçlarda iptal desteği yoktur. Kapanmış istemci yeni bağlantı gerektirir. Native otomatik uyandırma, terminal girdisi, dış mesajlaşma, çoklu makine ve sağlayıcı kancası kurulumu bu sürümün kapsamı dışındadır.
- Gövde UTF-8 olarak en çok 16 KiB'dir. Varsayılan ömür 24 saat, en fazla yedi gündür. CLI çıkış kodları tamamlanan işlem için 0, posta kutusu/erişim/I/O hataları için 1, geçersiz girdi için 2'dir.
- MCP stdio girdi ve çıktısı satır sonuyla ayrılmış UTF-8 JSON-RPC'dir. Köprü 2025-11-25 ve 2025-06-18 revizyonlarını görüşür. Smoke testi bağımsız sentetik istemci ve eşzamanlı iki yerel süreç kullanır. Canlı Codex, Claude Code ve Antigravity oturumları denenmedi.

## Yerel kontroller

```sh
python -m unittest discover -s tests -v
```

[MIT lisansı](LICENSE)

## Ücretli tamamlayıcı

[Receipt Review](https://tools.webboss.com.tr/tr/tools/receipt-review) bu projeden ayrı, ücretli bir üründür. Gönderen ve alan taraftaki CSV veya JSONL kaydını eşle. Kayıp, yinelenen ve geciken webhook ya da kuyruk işini gör, yeniden gönderim listesini al. Satış henüz açılmadı. Bu depo ücretsiz ve MIT lisanslı kalır.
