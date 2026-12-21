"""Yerel kurulum kontrolü. Token değerini hiçbir zaman ekrana yazdırmaz."""
import os, sys
required = ["TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"]
missing = [x for x in required if not os.getenv(x)]
print("Python:", sys.version.split()[0])
for key in required:
    print(f"{key}: {'tanımlı' if os.getenv(key) else 'EKSİK'}")
print("Eksik ayarlar:", ", ".join(missing) if missing else "yok")
if missing:
    raise SystemExit(1)
