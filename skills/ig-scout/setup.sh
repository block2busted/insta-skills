#!/usr/bin/env bash
# Установка поиска референсов (ig-scout): окружение Python + команда ~/.ig-blog/bin/ig-scout.
#   bash setup.sh                 - установить или обновить (перезапуск обновляет рабочую копию)
#   bash setup.sh --proxy URL     - то же и записать прокси в ~/.ig-blog/scout.env, если файла ещё нет
#   bash setup.sh --check         - то же плюс юнит-тесты без сети и проверка, что прокси задан и отвечает
# Прокси берётся из IG_SCOUT_PROXY или из ~/.ig-blog/scout.env (строка IG_SCOUT_PROXY=URL),
# значения по умолчанию нет. Файл локальный, в репозиторий не попадает.
# Всё ставится в ~/.ig-blog/ и не трогает ваши остальные скиллы и проекты.
set -euo pipefail
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
HERE="$(cd "$(dirname "$0")" && pwd)"
BASE="$HOME/.ig-blog"
VENV="$BASE/scout-venv"
SRC="$BASE/scout"
BIN="$BASE/bin"
CACHE="$BASE/scout-cache"
CONF="$BASE/scout.env"

CHECK=0
PROXY_ARG=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --check) CHECK=1 ;;
    --proxy)
      if [[ $# -lt 2 || -z "$2" ]]; then echo "--proxy требует адрес: --proxy http://хост:порт"; exit 1; fi
      PROXY_ARG="$2"; shift ;;
    --proxy=*) PROXY_ARG="${1#--proxy=}" ;;
    -h|--help) sed -n '2,8p' "$0"; exit 0 ;;
    *) echo "Неизвестный параметр: $1 (есть --proxy URL и --check)"; exit 1 ;;
  esac
  shift
done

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

valid_proxy() {
  "$VENV/bin/python" - "$1" <<'PYCHECK'
import sys
from urllib.parse import urlsplit
u = urlsplit(sys.argv[1])
try:
    ok = u.scheme in ("http", "https", "socks5", "socks5h") and u.hostname and u.port
except ValueError:
    ok = False
sys.exit(0 if ok else 1)
PYCHECK
}

if [[ -f "$CONF" ]]; then
  chmod 600 "$CONF"
  echo "Настройка прокси: $CONF (уже есть, не перезаписываю)"
  if [[ -n "$PROXY_ARG" ]]; then
    echo "  --proxy пропущен: чтобы сменить адрес, поправьте строку IG_SCOUT_PROXY= в $CONF"
  fi
else
  if [[ -z "$PROXY_ARG" && -z "${IG_SCOUT_PROXY:-}" && -t 0 ]]; then
    read -r -p "Адрес прокси для ig-scout (например http://127.0.0.1:PORT), Enter - пропустить: " PROXY_ARG || true
  fi
  if [[ -n "$PROXY_ARG" ]]; then
    if ! valid_proxy "$PROXY_ARG"; then
      echo "Не похоже на адрес прокси: нужен формат http://хост:порт (логин и пароль - перед хостом через @)"
      exit 1
    fi
    (umask 077 && printf '# Локальная настройка ig-scout, в репозиторий не попадает.\nIG_SCOUT_PROXY=%s\n' "$PROXY_ARG" > "$CONF")
    chmod 600 "$CONF"
    echo "Прокси записан в $CONF (права 600)."
  fi
fi

PROXY="$(PYTHONPATH="$SRC" "$VENV/bin/python" -c 'from ig_scout.http import resolve_proxy; print(resolve_proxy() or "")')"
DIRECT="$(PYTHONPATH="$SRC" "$VENV/bin/python" -c 'from ig_scout.http import direct_requested; print(int(direct_requested()))')"
PROXY_SHOWN="$("$VENV/bin/python" -c 'import sys; from urllib.parse import urlsplit; u = urlsplit(sys.argv[1]); print(f"{u.scheme}://{u.hostname}:{u.port}" if u.hostname else sys.argv[1])' "$PROXY" 2>/dev/null || echo "$PROXY")"

PROXY_OK=1
if [[ "$DIRECT" == "1" ]]; then
  echo "Режим без прокси (IG_SCOUT_DIRECT=1): только для облачных сред, проверка прокси пропущена."
elif [[ -z "$PROXY" ]]; then
  PROXY_OK=0
  echo "Прокси не задан: без него ig-scout не отправит ни одного запроса (ProxyRequired)."
  echo "Задайте один раз: bash $HERE/setup.sh --proxy http://127.0.0.1:PORT"
  echo "или export IG_SCOUT_PROXY=URL (формат http://хост:порт, логин и пароль - перед хостом через @)."
elif "$VENV/bin/python" - "$PROXY" <<'PYCHECK'
import socket, sys
from urllib.parse import urlsplit
u = urlsplit(sys.argv[1])
try:
    socket.create_connection((u.hostname, u.port or 80), timeout=3).close()
except OSError:
    sys.exit(1)
PYCHECK
then
  echo "Прокси $PROXY_SHOWN отвечает."
else
  PROXY_OK=0
  echo "Прокси $PROXY_SHOWN не отвечает: без него ig-scout не отправит ни одного запроса."
  echo "Включите прокси или поправьте адрес в $CONF (или IG_SCOUT_PROXY)."
fi

if [[ "$CHECK" == "1" ]]; then
  echo "Юнит-тесты (без сети)..."
  (cd "$HERE" && PYTHONDONTWRITEBYTECODE=1 "$VENV/bin/python" -m pytest -q -p no:cacheprovider)
  if [[ "$PROXY_OK" != "1" ]]; then
    echo "ПРОВЕРКА НЕ ПРОЙДЕНА: прокси не задан или не отвечает."
    exit 1
  fi
fi

echo
if [[ "$PROXY_OK" == "1" ]]; then
  echo "ВСЁ ГОТОВО. Проверка: $BIN/ig-scout ig search \"компас\" --limit 24"
else
  echo "Установлено, но поиск заработает после настройки прокси (см. выше)."
fi
