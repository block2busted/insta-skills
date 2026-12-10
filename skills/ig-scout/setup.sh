#!/usr/bin/env bash
# Установка поиска референсов (ig-scout) на Маке: окружение Python + команда ~/.ig-blog/bin/ig-scout.
#   bash setup.sh           - установить или обновить (перезапуск обновляет рабочую копию)
#   bash setup.sh --check   - то же плюс юнит-тесты на сохранённых ответах, без сети
# Всё ставится в ~/.ig-blog/ и не трогает ваши остальные скиллы и проекты.
set -euo pipefail
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
HERE="$(cd "$(dirname "$0")" && pwd)"
BASE="$HOME/.ig-blog"
VENV="$BASE/scout-venv"
SRC="$BASE/scout"
BIN="$BASE/bin"
CACHE="$BASE/scout-cache"

echo "== Поиск референсов: установка в $BASE =="

new_enough() { "$1" -c 'import sys; sys.exit(sys.version_info < (3, 11))' >/dev/null 2>&1; }

PY=""
for cand in python3.13 python3.12 python3.11 python3; do
  if command -v "$cand" >/dev/null 2>&1 && new_enough "$(command -v "$cand")"; then
    PY="$(command -v "$cand")"
    break
  fi
done
if [[ -z "$PY" ]]; then
  echo "Нужен Python 3.11 или новее. На Маке: brew install python@3.12 (Homebrew - https://brew.sh)."
  exit 1
fi

if [[ -x "$VENV/bin/python" ]] && ! new_enough "$VENV/bin/python"; then
  rm -rf "$VENV"
fi
if [[ ! -x "$VENV/bin/python" ]]; then
  echo "Создаю окружение $VENV ($("$PY" --version))..."
  "$PY" -m venv "$VENV"
fi
"$VENV/bin/pip" install -q --upgrade pip
"$VENV/bin/pip" install -q "httpx>=0.27" "pytest>=8"

# Рабочая копия кода: нужна, когда поиск запускается из чата, связанного с Маком
# (в Claude Code скилл может брать код и из своей папки).
mkdir -p "$BIN" "$CACHE"
rm -rf "$SRC"
mkdir -p "$SRC"
cp -R "$HERE/src/ig_scout" "$SRC/"
find "$SRC" -name __pycache__ -prune -exec rm -rf {} +

cat > "$BIN/ig-scout" <<WRAP
#!/usr/bin/env bash
export IG_SCOUT_CACHE_DIR="\${IG_SCOUT_CACHE_DIR:-$CACHE}"
export PYTHONPATH="$SRC\${PYTHONPATH:+:\$PYTHONPATH}"
exec "$VENV/bin/python" -m ig_scout.cli "\$@"
WRAP
chmod +x "$BIN/ig-scout"
"$BIN/ig-scout" --help >/dev/null
echo "Команда: $BIN/ig-scout"
echo "Кэш ответов: $CACHE"

if [[ "${1:-}" == "--check" ]]; then
  echo "Юнит-тесты (без сети)..."
  (cd "$HERE" && PYTHONDONTWRITEBYTECODE=1 "$VENV/bin/python" -m pytest -q -p no:cacheprovider)
fi

PROXY="${IG_SCOUT_PROXY:-http://127.0.0.1:10819}"
if "$VENV/bin/python" - "$PROXY" <<'PYCHECK'
import socket, sys
from urllib.parse import urlsplit
u = urlsplit(sys.argv[1])
socket.create_connection((u.hostname, u.port or 80), timeout=3).close()
PYCHECK
then
  echo "Прокси $PROXY отвечает."
else
  echo "Прокси $PROXY не отвечает: без него ig-scout не отправит ни одного запроса."
  echo "Включите прокси или задайте другой: export IG_SCOUT_PROXY=http://хост:порт"
fi

echo
echo "ВСЁ ГОТОВО. Проверка: $BIN/ig-scout ig search \"компас\" --limit 24"
