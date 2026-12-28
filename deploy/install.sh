#!/usr/bin/env bash
# WBOS ni /opt/wbos ga o'rnatadi yoki yangilaydi. Serverdagi boshqa botlarga tegmaydi.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")/.."
[ "$(id -u)" = 0 ] || { echo "sudo bilan ishga tushiring"; exit 1; }
[ "$PWD" = /opt/wbos ] || { echo "Kod /opt/wbos da turishi kerak, hozir: $PWD"; exit 1; }

find_python() {
  for p in python3 python3.13 python3.12 python3.11 python3.10; do
    if command -v "$p" >/dev/null && "$p" -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then
      echo "$p"; return
    fi
  done
}
PY=$(find_python)
[ -n "$PY" ] || { echo "Python 3.10+ topilmadi. Shu qatorni yuboring: $(. /etc/os-release; echo "$PRETTY_NAME")"; exit 1; }

echo "1/3 Kutubxonalar o'rnatilyapti..."
if ! "$PY" -c 'import ensurepip' 2>/dev/null; then
  V=$("$PY" -c 'import sys; print("%d.%d" % sys.version_info[:2])')
  apt-get install -y -q "python$V-venv" >/dev/null
fi
[ -x venv/bin/pip ] || "$PY" -m venv venv
venv/bin/pip install -q --disable-pip-version-check -r requirements.txt
if ! command -v tesseract >/dev/null; then  # hujjat o'qish uchun, bo'lmasa ham bot ishlaydi
  { apt-get update -q && apt-get install -y -q tesseract-ocr tesseract-ocr-rus tesseract-ocr-uzb; } >/dev/null \
    || echo "⚠️ tesseract o'rnatilmadi, hujjat o'qish o'chiq bo'ladi"
fi
id wbos >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin wbos

if [ ! -f .env ] || [ "${1:-}" = --qayta ] || [ "${1:-}" = --kalit ]; then
  echo "2/3 Sozlash"
  systemctl stop wbos 2>/dev/null || true
  venv/bin/python -m wbos.setup ${1:+"$1"}
else
  echo "2/3 Sozlama bor, o'zgartirilmadi"
fi

echo "3/3 Ishga tushirilyapti..."
install -m 644 deploy/wbos.service /etc/systemd/system/wbos.service
systemctl daemon-reload
systemctl enable -q wbos
systemctl restart wbos
sleep 6
if systemctl is-active -q wbos && [ "$(systemctl show -p NRestarts --value wbos)" = 0 ]; then
  echo
  echo "✅ Bot ishlayapti."
  echo "Oxirgi qadam: taxopark akkauntida Settings, Chat Automation, bot nomini kiriting"
  echo "va javob yozishga ruxsat bering. Guruhga 'Taxopark akkaunti ulandi' degan xabar keladi."
else
  echo "❌ Bot ishga tushmadi. Quyidagi yozuvni yuboring:"
  journalctl -u wbos -n 20 --no-pager
  exit 1
fi
