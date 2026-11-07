#!/usr/bin/env python3
"""Собрать переносимый плагин из неизменяемого Git-коммита без установки."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import tempfile
from typing import Any
import zipfile

SCHEMA = "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"
RUNTIME_FILES = {
    "plugin.json", "DEPENDENCIES.json", "LICENSE", "README.md",
    "START_HERE.md", "PROMPTS.md", "install.sh", ".claude-plugin/plugin.json",
}
RUNTIME_DIRECTORIES = {"skills", "templates", "examples", "tests", "docs"}
BLOCKED_PARTS = {
    ".git", ".ssh", ".claude", ".codex", ".agents",
    "node_modules", "__pycache__", ".venv",
}
BLOCKED_NAMES = {
    ".app.json", ".mcp.json", "mcp.json", "creds", "credentials",
    "credentials.json", "auth.json", "secrets.json", "settings.local.json",
    ".netrc", ".npmrc", ".pypirc", ".git-credentials",
}
SECRET_PATTERNS = [
    re.compile(r"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----"),
    re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]+|sk-[A-Za-z0-9_-]{20,})"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{15,}"),
    re.compile(r"\bAKIA[A-Z0-9]{16}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"),
    re.compile(r"https?://[^\s/@:]+:[^\s/@]+@"),
    re.compile(r"(?i)(?:Bearer|Basic)\s+[A-Za-z0-9+/_.=-]{20,}"),
    re.compile(r"(?i)[?&](?:access_token|api_key|client_secret)=[A-Za-z0-9_.-]{8,}"),
    re.compile(
        r"(?im)^\s*(?:export\s+)?[\"']?(?:[A-Za-z_][A-Za-z0-9_]*_)?"
        r"(?:API_KEY|ACCESS_TOKEN|AUTH_TOKEN|CLIENT_SECRET|PASSWORD|PASSWD|SECRET|TOKEN)"
        r"[\"']?\s*[:=]\s*[\"']"
        r"(?!YOUR_|EXAMPLE|PLACEHOLDER|REPLACE|CHANGEME|DUMMY)"
        r"[A-Za-z0-9/+_.=!@#$%^&*()-]{8,}[\"']"
    ),
]


class BuildError(Exception):
    """Ошибка входных данных или проверки установочного пакета."""


def sha256(data: bytes) -> str:
    """Вернуть SHA-256 содержимого."""
    return hashlib.sha256(data).hexdigest()


def git(repo: Path, *args: str) -> bytes:
    """Выполнить только переданную локальную команду чтения Git."""
    result = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, check=False
    )
    if result.returncode:
        raise BuildError("Не удалось прочитать локальный Git-репозиторий.")
    return result.stdout


def safe_path(name: str) -> PurePosixPath:
    """Проверить относительный путь и исключить конфигурации доступа."""
    path = PurePosixPath(name)
    if not name or name != path.as_posix() or path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise BuildError("Небезопасный путь в источнике или архиве.")
    if "\\" in name or any(part in BLOCKED_PARTS for part in path.parts):
        raise BuildError("Запрещённый путь в источнике или архиве.")
    if path.name in BLOCKED_NAMES or path.name.startswith(".env"):
        raise BuildError("Конфигурация доступа исключена из сборки.")
    if path.suffix.lower() in {".pem", ".key", ".p12", ".pfx", ".pyc"}:
        raise BuildError("Файл ключа или кэша исключён из сборки.")
    return path


def scan_content(name: str, data: bytes) -> None:
    """Остановить сборку при распознанном секрете без вывода его значения."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise BuildError("Ожидался текстовый UTF-8 ресурс: " + name) from error
    if any(pattern.search(text) for pattern in SECRET_PATTERNS):
        raise BuildError("Нужна проверка возможного секрета в файле: " + name)


def runtime_path(name: str) -> bool:
    """Определить файлы плагина без инструментов сборки и конфигураций доступа."""
    path = PurePosixPath(name)
    if path.name == "marketplace.json":
        return False
    return name in RUNTIME_FILES or bool(path.parts and path.parts[0] in RUNTIME_DIRECTORIES)


def snapshot_files(repo: Path) -> dict[str, str]:
    """Запомнить хеши только включаемых рабочих файлов для проверки сохранности."""
    tracked = git(repo, "ls-files", "-z").decode().split("\0")
    result: dict[str, str] = {}
    for name in sorted(name for name in tracked if name and runtime_path(name)):
        safe_path(name)
        path = repo / name
        if path.is_file() and not path.is_symlink():
            result[name] = sha256(path.read_bytes())
    return result


def source_files(repo: Path, commit: str) -> tuple[dict[str, bytes], dict[str, int]]:
    """Прочитать отслеживаемые файлы непосредственно из выбранного коммита."""
    files: dict[str, bytes] = {}
    modes: dict[str, int] = {}
    for entry in git(repo, "ls-tree", "-r", "-z", "--full-tree", commit).split(b"\0"):
        if not entry:
            continue
        metadata, raw_name = entry.split(b"\t", 1)
        mode, kind, object_id = metadata.decode().split()
        name = raw_name.decode("utf-8")
        if not runtime_path(name):
            continue
        if mode == "120000" or kind != "blob":
            raise BuildError("Ссылки и вложенные Git-репозитории не поддерживаются.")
        safe_path(name)
        data = git(repo, "cat-file", "blob", object_id)
        scan_content(name, data)
        files[name] = data
        modes[name] = 0o755 if mode == "100755" else 0o644
    return files, modes


def json_bytes(value: Any) -> bytes:
    """Сериализовать воспроизводимый JSON в UTF-8."""
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()


def validate_files(files: dict[str, bytes]) -> list[str]:
    """Проверить применимые требования формата и все skills."""
    try:
        import yaml
    except ImportError as error:
        raise BuildError(
            "Для проверки SKILL.md нужен PyYAML. Установите зависимости из requirements-build.txt в отдельное окружение."
        ) from error
    manifest = json.loads(files["plugin.json"])
    claude_manifest = json.loads(files[".claude-plugin/plugin.json"])
    dependency_manifest = json.loads(files["DEPENDENCIES.json"])
    if not all(isinstance(value, dict) for value in (manifest, claude_manifest, dependency_manifest)):
        raise BuildError("Манифесты должны содержать JSON-объекты.")
    if any(manifest.get(key) != claude_manifest.get(key) for key in ("name", "version")):
        raise BuildError("Имя и версия манифестов Claude и ChatGPT должны совпадать.")
    if manifest.get("$schema") != SCHEMA:
        raise BuildError("Неверная схема переносимого манифеста.")
    name = manifest.get("name")
    if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]{0,62}[a-z0-9])?", name) or "--" in name or ".." in name:
        raise BuildError("Неверное имя плагина.")
    if not isinstance(manifest.get("version"), str) or not re.fullmatch(r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?", manifest["version"]):
        raise BuildError("Неверная семантическая версия.")
    if {"skills", "mcpServers", "apps", "interface"}.intersection(manifest):
        raise BuildError("Непереносимые поля манифеста.")
    interface = manifest["extensions"]["com.openai"]["interface"]
    for key in ["displayName", "shortDescription", "longDescription", "developerName", "category", "defaultPrompt"]:
        if not isinstance(interface.get(key), str) or not interface[key].strip():
            raise BuildError("Некорректное поле интерфейса: " + key)
    if len(interface["shortDescription"]) > 30 or interface["category"] != "Productivity":
        raise BuildError("Некорректная категория или длина подзаголовка.")
    if interface["capabilities"] != []:
        raise BuildError("В этом пакете не объявляются внешние возможности.")
    skills: list[str] = []
    for path, data in files.items():
        safe_path(path)
        scan_content(path, data)
        if path.endswith(".json"):
            json.loads(data)
        if re.fullmatch(r"skills/[^/]+/SKILL\.md", path):
            text = data.decode("utf-8")
            if len(data) > 1024 * 1024 or not text.startswith("---\n"):
                raise BuildError("Неверный формат SKILL.md: " + path)
            try:
                metadata = yaml.safe_load(text.split("---", 2)[1])
            except yaml.YAMLError as error:
                raise BuildError("Некорректный YAML: " + path) from error
            expected = PurePosixPath(path).parent.name
            if not isinstance(metadata, dict) or metadata.get("name") != expected or not isinstance(metadata.get("description"), str) or not metadata["description"].strip():
                raise BuildError("Некорректный frontmatter: " + path)
            skills.append(expected)
    if len(skills) != len(set(skills)) or not skills:
        raise BuildError("Пустой пакет или повторяющиеся имена skills.")
    return sorted(skills)


def write_package(output: Path, files: dict[str, bytes], modes: dict[str, int], name: str) -> None:
    """Записать каталог сборки, сохраняя любые посторонние файлы от перезаписи."""
    destination = output / name
    previous = output / "source-manifest.json"
    if destination.exists():
        if destination.is_symlink() or not previous.exists():
            raise BuildError("Существующий каталог пакета не принадлежит этой сборке.")
        expected = json.loads(previous.read_text())["package_files"]
        actual = {str(p.relative_to(destination)): sha256(p.read_bytes()) for p in destination.rglob("*") if p.is_file()}
        if any(p.is_symlink() for p in destination.rglob("*")) or actual != expected:
            raise BuildError("Каталог предыдущей сборки изменён; выберите новый output-dir.")
    with tempfile.TemporaryDirectory(prefix=".blog-build-", dir=str(output)) as temporary:
        prepared = Path(temporary) / name
        prepared.mkdir()
        for path, data in files.items():
            target = prepared / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            target.chmod(modes.get(path, 0o644))
        if destination.exists():
            shutil.rmtree(destination)
        os.replace(prepared, destination)


def main() -> None:
    """Прочитать источник, проверить ресурсы и создать ZIP с отчётами."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-repo", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--ref", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    repo = args.source_repo.expanduser().resolve()
    output = args.output_dir.expanduser().resolve()
    if output == repo or repo in output.parents or output in repo.parents:
        raise BuildError("Каталог сборки должен находиться вне исходного репозитория.")
    before = snapshot_files(repo)
    commit = git(repo, "rev-parse", "--verify", "--end-of-options", args.ref + "^{commit}").decode().strip()
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit):
        raise BuildError("Не удалось однозначно определить Git-коммит.")
    files, modes = source_files(repo, commit)
    origins = {name: {"kind": "git", "commit": commit, "sha256": sha256(data)} for name, data in files.items()}
    required = {"plugin.json", "DEPENDENCIES.json", ".claude-plugin/plugin.json", "LICENSE"}
    missing = required.difference(files)
    if missing:
        raise BuildError("В выбранном коммите отсутствуют обязательные файлы: " + ", ".join(sorted(missing)))
    if "install.sh" in files and "templates/CLAUDE.md" not in files:
        raise BuildError("Исходному install.sh нужен tracked templates/CLAUDE.md в выбранном коммите.")
    manifest = json.loads(files["plugin.json"])
    skills = validate_files(files)
    output.mkdir(parents=True, exist_ok=True)
    name = manifest["name"]
    write_package(output, files, modes, name)
    archive = output / f"insta-skills-chatgpt-{manifest['version']}-{commit[:7]}.zip"
    with tempfile.NamedTemporaryFile(prefix=".archive-", dir=str(output), delete=False) as temporary:
        temporary_name = Path(temporary.name)
    try:
        with zipfile.ZipFile(temporary_name, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as package:
            for path in sorted(files):
                entry = zipfile.ZipInfo(name + "/" + path, date_time=(2026, 1, 1, 0, 0, 0))
                entry.create_system = 3
                entry.external_attr = (stat.S_IFREG | modes.get(path, 0o644)) << 16
                entry.compress_type = zipfile.ZIP_DEFLATED
                package.writestr(entry, files[path])
        with zipfile.ZipFile(temporary_name) as package:
            if package.testzip() is not None:
                raise BuildError("Ошибка контрольной суммы ZIP.")
            names = package.namelist()
            if len(names) != len(set(names)) or set(names) != {name + "/" + path for path in files}:
                raise BuildError("Комплектность ZIP нарушена.")
            for path, data in files.items():
                if package.read(name + "/" + path) != data:
                    raise BuildError("Содержимое ZIP отличается от проверенной сборки.")
        os.replace(temporary_name, archive)
    finally:
        temporary_name.unlink(missing_ok=True)
    after = snapshot_files(repo)
    if before != after:
        raise BuildError("Исходные рабочие файлы изменились во время сборки.")
    package_hashes = {path: sha256(data) for path, data in sorted(files.items())}
    provenance = {
        "repository": "block2busted/insta-skills", "source_commit": commit,
        "source_files": origins, "package_files": package_hashes,
        "excluded_git_files": sorted(
            name for name in git(repo, "ls-tree", "-r", "--name-only", "-z", commit).decode().split("\0")
            if name and not runtime_path(name)
        ), "source_worktree_before": before,
        "source_worktree_after": after,
    }
    (output / "source-manifest.json").write_bytes(json_bytes(provenance))
    report = {
        "archive": archive.name, "archive_sha256": sha256(archive.read_bytes()),
        "archive_bytes": archive.stat().st_size, "source_commit": commit,
        "plugin_name": name, "version": manifest["version"], "skills": skills,
        "skill_count": len(skills), "git_source_file_count": sum(v["kind"] == "git" for v in origins.values()),
        "local_supplements": [],
        "package_file_count": len(files), "all_source_bytes_preserved": all(files[p] == git(repo, "show", commit + ":" + p) for p, v in origins.items() if v["kind"] == "git"),
        "source_worktree_unchanged": before == after, "archive_paths_safe": True,
        "archive_no_symlinks": True, "archive_no_access_configuration": True,
        "secret_pattern_scan": "Распознанные секреты не найдены; это проверка набора известных шаблонов, а не доказательство отсутствия любых секретов.",
        "validation": "Локальные проверки применимых полей Agent Plugins 1.0, JSON, YAML, структуры архива и побайтного соответствия. Полная удалённая JSON Schema не загружалась.",
        "runtime_tests": "Существующие тесты будут запущены отдельно из распакованного архива.",
        "account_upload": "Не выполнялась", "public_publication": "Не выполнялась",
    }
    (output / "build-report.json").write_bytes(json_bytes(report))
    (output / "SHA256SUMS").write_text(report["archive_sha256"] + "  " + archive.name + "\n")
    print(json.dumps({"archive": str(archive), "skills": len(skills), "files": len(files), "source_unchanged": before == after}, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (BuildError, OSError, ValueError, KeyError, TypeError) as error:
        raise SystemExit("Сборка остановлена. " + str(error)) from error
