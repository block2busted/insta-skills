# Обновление Claude и ChatGPT из одного репозитория

Общие инструкции и ресурсы находятся в `skills/`. Манифесты Claude лежат в `.claude-plugin/`, переносимый манифест ChatGPT — в корневом `plugin.json`. Версия и имя плагина в обоих манифестах должны совпадать.

## Обновление исходников

Получите изменения из `block2busted/insta-skills` и выберите проверенный коммит. Для нового рабочего каталога с настроенной GitHub-аутентификацией подойдёт следующая команда.

```bash
git clone git@github.com:block2busted/insta-skills.git
cd insta-skills
git rev-parse HEAD
```

Claude получает плагин из marketplace этого же репозитория. Обновление ChatGPT выполняется через новый ZIP, собранный из выбранного коммита, и загрузку новой версии существующего личного плагина.

## Сборка ZIP

Сначала сохраните проверенные изменения исходников в Git-коммите. Сборщик читает содержимое выбранного `--ref` из Git, поэтому ZIP соответствует указанному коммиту.

Из корня репозитория создайте отдельное окружение сборки.

```bash
python3 -m venv /tmp/insta-plugin-builder
/tmp/insta-plugin-builder/bin/python -m pip install -r requirements-build.txt
```

Создайте новый выходной каталог вне репозитория и запустите сборку.

```bash
plugin_build_dir="$(mktemp -d)"
PYTHONDONTWRITEBYTECODE=1 /tmp/insta-plugin-builder/bin/python \
  scripts/build_plugin.py \
  --source-repo . \
  --ref HEAD \
  --output-dir "$plugin_build_dir"
```

В результате появятся ZIP, `source-manifest.json`, `build-report.json` и контрольная сумма. Сборщик читает корневые `plugin.json` и `DEPENDENCIES.json`, проверяет манифесты, frontmatter скиллов, ресурсы, пути архива и распознаваемые секреты. Он включает только содержимое установочного пакета по явному списку.

Внешние зависимости среды перечислены в `DEPENDENCIES.json`. Их версии в исходном установщике монтажа не закреплены, поэтому одинаковый ZIP сам по себе не фиксирует версии FFmpeg, Whisper и весов моделей.

## Проверка распакованного пакета

Существующие тесты запускаются отдельным шагом. Каждый из пяти запусков должен завершиться кодом 0 до загрузки обновления. Юнит-тестам `ig-scout` нужны `httpx` и `pytest` в окружении сборки; сеть они не используют.

```bash
plugin_verify_dir="$(mktemp -d)"
unzip "$plugin_build_dir"/insta-skills-chatgpt-*.zip -d "$plugin_verify_dir"
PYTHONDONTWRITEBYTECODE=1 /tmp/insta-plugin-builder/bin/python \
  "$plugin_verify_dir/blog/tests/run_tests.py"
PYTHONDONTWRITEBYTECODE=1 /tmp/insta-plugin-builder/bin/python \
  "$plugin_verify_dir/blog/tests/test_edit.py"
PYTHONDONTWRITEBYTECODE=1 /tmp/insta-plugin-builder/bin/python \
  "$plugin_verify_dir/blog/tests/test_vault.py"
PYTHONDONTWRITEBYTECODE=1 /tmp/insta-plugin-builder/bin/python \
  "$plugin_verify_dir/blog/tests/test_script.py"
/tmp/insta-plugin-builder/bin/python -m pip install "httpx>=0.27" "pytest>=8"
(cd "$plugin_verify_dir/blog/skills/ig-scout" && PYTHONDONTWRITEBYTECODE=1 \
  /tmp/insta-plugin-builder/bin/python -m pytest -q -p no:cacheprovider)
```

Дополнительно сверьте `source-manifest.json` с выбранным SHA коммита и убедитесь, что ZIP содержит все ожидаемые skills. Проверка полноценного монтажа требует среды Mac и тестового видео.

## Готовый ZIP в репозитории

После успешных проверок обновите распространяемый пакет и его происхождение.

```bash
mkdir -p packages
cp "$plugin_build_dir"/insta-skills-chatgpt-*.zip packages/blog-chatgpt.zip
cp "$plugin_build_dir/source-manifest.json" packages/source-manifest.json
shasum -a 256 packages/blog-chatgpt.zip > packages/SHA256SUMS
```

Проверьте изменения и сохраните `packages/` отдельным коммитом. `packages/source-manifest.json` указывает на коммит исходников, использованный при сборке. Готовый ZIP доступен по постоянной ссылке из README.

## Личный ChatGPT Plus

Скачайте обновлённый ZIP и загрузите его как новую версию существующего плагина, выбрав его проверенный plugin ID. После импорта проверьте список всех skills, аудиторию, подключения и работу нового чата. Сохраните предыдущий ZIP и его commit SHA для возможности загрузить прежнюю версию.

Поддержка автоматической GitHub-синхронизации личного плагина Plus в изученной официальной документации не подтверждена. Доступы хранятся в средствах авторизации аккаунта.

## GitHub-синхронизация workspace

OpenAI документирует импорт marketplace из публичных и приватных GitHub-репозиториев для администраторов workspace. Доступны выбор ветки, тега или коммита, ежедневная синхронизация и команда Sync now. Marketplace может ссылаться на существующий плагин через его `pluginId`. Доступ к GitHub и аудитория плагина настраиваются отдельно. [Импорт и синхронизация GitHub](https://learn.chatgpt.com/docs/enterprise/plugin-management)

Для этого сценария исходный `.claude-plugin/marketplace.json` остаётся в репозитории как marketplace. В установочный ZIP входит один плагин.
