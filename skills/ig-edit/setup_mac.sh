#!/usr/bin/env bash
# Установка монтажа для Mac: ffmpeg + распознавание речи + модель + рабочие копии скриптов.
#   bash setup_mac.sh             - всё, включая модель (~1.5 ГБ)
#   bash setup_mac.sh --no-model  - без предзагрузки модели
# Всё ставится в ~/.ig-blog/ и не трогает ваши остальные скиллы и проекты.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
BASE="$HOME/.ig-blog"
VENV="$BASE/venv"
BIN="$BASE/bin"

echo "== Монтаж рилсов: установка в $BASE =="

if ! command -v ffmpeg >/dev/null 2>&1; then
  if command -v brew >/dev/null 2>&1; then
    echo "Ставлю ffmpeg (несколько минут)..."
    brew install ffmpeg
  else
    echo
    echo "Нужен Homebrew - менеджер программ для Mac. Откройте Терминал, вставьте"
    echo "команду с сайта https://brew.sh, дождитесь конца (попросит пароль от Мака),"
    echo "потом запустите этот скрипт ещё раз."
    exit 1
  fi
fi

command -v python3 >/dev/null 2>&1 || { echo "Нет python3: brew install python"; exit 1; }

mkdir -p "$BIN"
if [[ ! -x "$VENV/bin/python" ]]; then
  echo "Создаю окружение $VENV ..."
  python3 -m venv "$VENV"
fi
"$VENV/bin/pip" install -q --upgrade pip
if [[ "$(uname -s)" == "Darwin" && "$(uname -m)" == "arm64" ]]; then
  echo "Apple Silicon: ставлю mlx-whisper..."
  "$VENV/bin/pip" install -q mlx-whisper
  BACKEND=mlx
else
  echo "Ставлю faster-whisper..."
  "$VENV/bin/pip" install -q faster-whisper
  BACKEND=faster
fi

# Рабочие копии скриптов: нужны, когда монтаж запускается из чата, связанного с Маком
# (в Claude Code скиллы берут скрипты из своей папки). Перезапуск скрипта обновляет копии.
cp "$HERE/reel_edit.py" "$BIN/"
[[ -f "$HERE/../ig-vault/vault_note.py" ]] && cp "$HERE/../ig-vault/vault_note.py" "$BIN/"
[[ -d "$HERE/../ig-vault/templates" ]] && rm -rf "$BIN/templates" && cp -R "$HERE/../ig-vault/templates" "$BIN/"
echo "Скрипты: $BIN"

if [[ "${1:-}" != "--no-model" ]]; then
  echo "Скачиваю модель распознавания (~1.5 ГБ, один раз)..."
  if [[ "$BACKEND" == "mlx" ]]; then
    "$VENV/bin/python" -c "from huggingface_hub import snapshot_download; snapshot_download('mlx-community/whisper-large-v3-turbo')" \
      || { echo "Модель не скачалась. Если huggingface.co недоступен - включите VPN и запустите скрипт снова."; exit 1; }
  else
    "$VENV/bin/python" -c "from faster_whisper import WhisperModel; WhisperModel('large-v3-turbo', compute_type='int8')" \
      || { echo "Модель не скачалась. Если huggingface.co недоступен - включите VPN и запустите скрипт снова."; exit 1; }
  fi
fi

echo
"$VENV/bin/python" "$BIN/reel_edit.py" doctor
