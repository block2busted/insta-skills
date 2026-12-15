#!/usr/bin/env bash
# Установка скиллов блога в Claude Code как ОТДЕЛЬНОГО плагина «blog».
# По умолчанию плагин включается только в папке блога (~/Blog): в ваших
# рабочих проектах его нет вообще - ни в списке скиллов, ни в токенах.
#
#   bash install.sh                          - из этой папки, включить в ~/Blog
#   bash install.sh --repo owner/repo        - из приватного GitHub-репозитория
#   bash install.sh --blog-dir ~/Projects/blog
#   bash install.sh --everywhere             - включить во всех проектах
#
# Если вы добавили репозиторий в claude.ai (Customize > Plugins > Add marketplace),
# плагин сам придёт в Claude Code как blog@synced - тогда запускайте с --synced:
# скрипт не будет ставить вторую копию, а только ограничит её папкой блога.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$HERE"
BLOG="$HOME/Blog"
EVERYWHERE=0
SYNCED=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --repo) SRC="$2"; shift 2 ;;
    --blog-dir) BLOG="${2/#\~/$HOME}"; shift 2 ;;
    --everywhere) EVERYWHERE=1; shift ;;
    --synced) SYNCED=1; shift ;;
    *) echo "неизвестный параметр: $1"; exit 1 ;;
  esac
done

command -v claude >/dev/null 2>&1 || {
  echo "Не найден Claude Code (команда claude). Установка: https://code.claude.com/docs"; exit 1; }

# Прошлая версия ставила скиллы прямо в ~/.claude/skills - уберём, чтобы не было дублей.
OLD=$(ls -d "$HOME"/.claude/skills/ig-* 2>/dev/null || true)
if [[ -n "$OLD" ]]; then
  BK="$HOME/.claude/ig-skills-backup-$(date +%Y%m%d%H%M%S)"
  mkdir -p "$BK"
  mv $OLD "$BK"/
  echo "Старые копии ig-* из ~/.claude/skills перенесены в $BK"
fi

if [[ $SYNCED -eq 1 ]]; then
  ID="blog@synced"
else
  claude plugin marketplace add "$SRC"
  claude plugin install blog@blog-skills
  ID="blog@blog-skills"
fi

mkdir -p "$BLOG/reels"
if [[ $EVERYWHERE -eq 0 ]]; then
  claude plugin disable "$ID" --scope user
  (cd "$BLOG" && claude plugin enable "$ID" --scope local)
  echo "Плагин включён только в $BLOG (в остальных проектах выключен)."
fi
[[ -e "$BLOG/CLAUDE.md" ]] || sed "s#{{BLOG}}#$BLOG#g" "$HERE/templates/CLAUDE.md" > "$BLOG/CLAUDE.md"

DATA="$HOME/.claude/instagram"
mkdir -p "$DATA"
if [[ ! -e "$DATA/voice.md" ]]; then
  cp "$HERE/templates/voice.md" "$DATA/voice.md"
  echo "Шаблон голоса: $DATA/voice.md (если подключите архив Obsidian - он переедет туда)"
fi

python3 "$HERE/tests/run_tests.py" | tail -1
python3 "$HERE/tests/test_edit.py" | tail -1
python3 "$HERE/tests/test_vault.py" | tail -1
python3 "$HERE/tests/test_script.py" | tail -1
echo
echo "Готово. Работа с блогом: cd \"$BLOG\" && claude"
echo "Скиллы: /blog:ig-reel, /blog:ig-script, /blog:ig-edit, /blog:ig-vault, /blog:ig-scout ... или просто задачей словами."
echo "Для монтажа один раз: bash \"$HERE/skills/ig-edit/setup_mac.sh\""
echo "Для поиска референсов один раз: bash \"$HERE/skills/ig-scout/setup.sh\" --proxy http://127.0.0.1:PORT (адрес вашего прокси)"
