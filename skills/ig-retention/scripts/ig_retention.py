#!/opt/homebrew/bin/python3
"""График удержания своего рила Instagram: один запрос на чтение, файл с графиком, выход.

  ig_retention.py <ссылка на рил>   забрать кривую (нет входа — откроет окно Chrome)
  ig_retention.py --json <ссылка>   для программ: ответ в JSON, окно входа не открывается;
                                    код 3 — Instagram отказал, 4 — остановлено раньше, 5 — нет входа
  ig_retention.py --status          есть ли вход, сколько запросов за сутки, нет ли остановки
  ig_retention.py --login           войти заново в окне Chrome
  ig_retention.py --safari          взять вход из Safari, если канал там открыт
  ig_retention.py --paste           вставить sessionid руками, без окна
  ig_retention.py --resume          снять остановку после отказа Instagram
  ig_retention.py --forget          удалить вход

Запрос неофициальный: так статистику рила читает приложение Edits. Instagram может изменить его в
любой день, поэтому незнакомый ответ — ошибка, а не догадка. Вход отправляется только на HOST:
адрес не настраивается, перенаправления запрещены.

Вид запроса и ответа — из instagram-edits-sdk 0.2.2 (MIT, © 2026 Oleg Lupikov and Instagram Edits
SDK contributors), код написан заново.
"""

from __future__ import annotations

import argparse
import base64
import getpass
import json
import math
import os
import re
import select
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DATA = Path.home() / ".ig-blog" / "retention"


# --- ошибки ---


class IgError(Exception):
    """Ошибка, текст которой можно показать: входа в аккаунт в нём нет."""


class Refused(IgError):
    """Instagram отказал (вход, проверка, лимит): дальше запросы не идут до команды --resume."""


class NoLogin(IgError):
    """Входа в Связке ключей нет."""


class Later(IgError):
    """Свой предел запросов: рил ни при чём, спросить можно позже."""


class Stopped(IgError):
    """Instagram отказал раньше: запрос не отправлялся."""


# --- запрос и ответ ---

HOST = "i.instagram.com"
QUERY = "BaselReelDetailsQuery"
DOC_ID = "3261342854360971614358769315"
APP_ID = "954255173121948"
USER_AGENT = "Instagram 1.0 Android"
TIMEOUT = 30.0
MAX_BYTES = 8 * 1024 * 1024
ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
SESSION = re.compile(r"[0-9]+:[A-Za-z0-9:_\-]+")
REFUSALS = ("challenge_required", "checkpoint_required", "login_required", "feedback_required",
            "consent_required", "rate_limit")  # fmt: skip

Transport = Callable[[urllib.request.Request, float], tuple[int, bytes]]


def follow_share(url: str) -> str:
    """Куда ведёт ссылка «Поделиться». Открывается без входа и без cookie, как обычная страница."""
    try:
        with urllib.request.urlopen(url, timeout=TIMEOUT) as response:
            return str(response.geturl())
    except (OSError, ValueError):
        raise IgError("Не открылась ссылка «Поделиться»: пришли ссылку на сам рил.") from None


def media_id(value: str) -> str:
    """Числовой id рила, id вида «рил_владелец» или ссылка instagram.com/reel/…"""
    if re.fullmatch(r"[0-9]+(_[0-9]+)?", value):
        return value.split("_")[0]
    url = urllib.parse.urlsplit(value)
    if (
        url.scheme == "https"
        and url.netloc in ("instagram.com", "www.instagram.com")
        and re.fullmatch(r"/share/(?:reel/)?[A-Za-z0-9_-]{1,40}/?", url.path)
    ):
        url = urllib.parse.urlsplit(follow_share(f"https://www.instagram.com{url.path}"))
    found = re.fullmatch(r"/(?:[\w.]+/)?(?:reel|reels|p)/([A-Za-z0-9_-]{1,20})/?", url.path)
    if (
        url.scheme != "https"
        or url.netloc not in ("instagram.com", "www.instagram.com")
        or not found
    ):
        raise IgError("Нужна ссылка https://www.instagram.com/reel/… или числовой id рила.")
    number = 0
    for char in found[1]:
        number = number * 64 + ALPHABET.index(char)
    return str(number)


def clean_session(raw: str) -> str:
    """Значение cookie sessionid, раскодированное; ошибка не повторяет введённое."""
    value = urllib.parse.unquote(raw.strip().strip('"'))
    if not SESSION.fullmatch(value):
        raise IgError("Это не похоже на sessionid: он начинается с цифр и двоеточия.")
    return value


def build_request(session: str, pk: str) -> urllib.request.Request:
    user = session.split(":", 1)[0]
    envelope = {"ds_user_id": user, "sessionid": session, "should_use_header_over_cookies": True}
    token = base64.b64encode(json.dumps(envelope, separators=(",", ":")).encode()).decode()
    form = {
        "method": "post", "pretty": "false", "format": "json", "server_timestamps": "true",
        "locale": "user", "fb_api_req_friendly_name": QUERY, "purpose": "fetch",
        "enable_canonical_naming": "true", "enable_canonical_variable_overrides": "true",
        "enable_canonical_naming_ambiguous_type_prefixing": "true", "client_doc_id": DOC_ID,
        "variables": json.dumps({"media_id": pk, "include_creative_tools": False},
                                separators=(",", ":")),
    }  # fmt: skip
    headers = {
        "Authorization": f"Bearer IGT:2:{token}", "User-Agent": USER_AGENT, "X-IG-App-ID": APP_ID,
        "IG-Intended-User-ID": user, "IG-U-DS-User-ID": user, "X-FB-Friendly-Name": QUERY,
        "X-Client-Doc-Id": DOC_ID, "Accept": "application/json", "Accept-Encoding": "identity",
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
    }  # fmt: skip
    body = urllib.parse.urlencode(form).encode()
    return urllib.request.Request(f"https://{HOST}/graphql_www", body, headers, method="POST")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any) -> None:
        return None


def send(request: urllib.request.Request, timeout: float) -> tuple[int, bytes]:
    """Один запрос без повторов. Прокси берётся из системы: он видит адрес, но не содержимое."""
    try:
        response = urllib.request.build_opener(NoRedirect()).open(request, timeout=timeout)
    except urllib.error.HTTPError as error:
        response = error
    except OSError as error:
        raise IgError(
            f"Нет связи с Instagram ({type(error).__name__}). Запрос не повторялся."
        ) from None
    body = bytearray()
    with response:
        try:
            while chunk := response.read1(65536):
                body += chunk
                if len(body) > MAX_BYTES:
                    raise IgError("Ответ Instagram слишком большой.")
                # Сервер может не закрывать соединение после полного ответа.
                if chunk.rstrip().endswith(b"}") and _is_json(body):
                    break
        except OSError:
            raise IgError("Связь оборвалась посреди ответа. Запрос не повторялся.") from None
        return response.status, bytes(body)


def _is_json(body: bytes | bytearray) -> bool:
    try:
        json.loads(body)
    except ValueError:
        return False
    return True


def _field(node: Any, name: str) -> Any:
    """Поле по имени: сервер отдаёт его как «value», «1fvalue» или «1$name(id:$media_id)»."""
    if not isinstance(node, dict):
        return None
    if name in node:
        return node[name]
    keys = [k for k in node if re.fullmatch(rf"[0-9]+[f$]{re.escape(name)}(\(.*\))?", k)]
    if len(keys) > 1:
        raise IgError(f"Формат ответа изменился: поле {name} встретилось несколько раз.")
    return node[keys[0]] if keys else None


def _number(value: Any) -> float | None:
    value = _field(value, "value") if isinstance(value, dict) else value
    ok = isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)
    return value if ok else None


def check_answer(status: int, body: bytes) -> None:
    """Отказ Instagram — Refused, прочая неудача — IgError."""
    head = body[:20000].decode("utf-8", "replace")
    reason = next((word for word in REFUSALS if word in head), None)
    if reason and (status != 200 or '"status":"fail"' in head.replace(" ", "")):
        raise Refused(f"Instagram отказал: {reason} (HTTP {status}).")
    if status in (401, 403, 429) or 300 <= status < 400:
        raise Refused(f"Instagram отказал: HTTP {status}.")
    if status != 200:
        raise IgError(f"Instagram ответил HTTP {status}. Запрос не повторялся.")


def numbers(node: Any, path: str = "") -> dict[str, float]:
    """Все числа статистики рила, кроме кривой: подписки, охват и прочее, чего нет в Graph API."""
    out: dict[str, float] = {}
    if isinstance(node, dict):
        for key, value in node.items():
            if key != "reels_retentions":
                out.update(numbers(value, f"{path}.{key}" if path else str(key)))
    elif isinstance(node, list):
        for place, value in enumerate(node[:50]):
            # Разбивка: подпись строки вместо номера, если она есть.
            label = (
                next((v for v in value.values() if isinstance(v, str)), place)
                if isinstance(value, dict)
                else place
            )
            out.update(numbers(value, f"{path}[{label}]"))
    elif isinstance(node, (int, float)) and not isinstance(node, bool):
        out[path] = node
    return out


def parse(body: bytes, pk: str, owner: str) -> dict[str, Any]:
    """Кривая [[секунда, доля], …] и числа рила. Доля 1.0 — 100 %, бывает больше (повторы)."""
    try:
        answer = json.loads(body)
    except ValueError:
        raise IgError("Формат ответа изменился: это не JSON.") from None
    if not isinstance(answer, dict) or answer.get("errors") or answer.get("status") == "fail":
        raise IgError("Instagram вернул ошибку вместо статистики.")
    media = _field(answer.get("data"), "xig_fetch_media")
    if not isinstance(media, dict):
        raise IgError("В ответе нет рила: он удалён или принадлежит другому аккаунту.")
    got, _, suffix = str(media.get("pk") or media.get("id") or "").partition("_")
    user = media.get("user")
    got_owner = str((user.get("pk") or user.get("id") or "") if isinstance(user, dict) else "")
    if got and got != pk:
        raise IgError("Instagram вернул другой рил.")
    if (got_owner or suffix) and (got_owner or suffix) != owner:
        raise IgError("Этот рил принадлежит другому аккаунту.")
    insights = media.get("basel_media_level_insights")
    if not isinstance(insights, dict):
        raise IgError("В ответе нет статистики рила.")
    raw = insights.get("reels_retentions") or []
    if not isinstance(raw, list):
        raise IgError("Формат ответа изменился: кривая не список.")
    points = []
    for place, point in enumerate(raw):
        # Номер точки — секунда, только пока номера идут подряд с нуля.
        if not isinstance(point, dict) or point.get("index") != place:
            raise IgError("Формат ответа изменился: точки кривой идут не по секундам.")
        share = _number(_field(point, "value"))
        if share is not None:
            points.append([place, round(share, 4)])
    return {
        "media_id": pk,
        "axis": "seconds",
        "points": points,
        "skip_rate": _number(insights.get("skip_rate")),
        "average_watch_time": _number(insights.get("average_watch_time")),
        "play_count": _number(insights.get("play_count")),
        "numbers": numbers(insights),
    }


def fetch(session: str, pk: str, transport: Transport = send) -> dict[str, Any]:
    status, body = transport(build_request(session, pk), TIMEOUT)
    check_answer(status, body)
    return parse(body, pk, session.split(":", 1)[0])


# --- вход: только в Связке ключей macOS, не в файлах и не в аргументах команд ---

SERVICE = "ig-retention"
ACCOUNT = "sessionid"
MISSING = 44  # errSecItemNotFound
LOCKED = "Связка ключей закрыта (так бывает по SSH). Запусти команду в Терминале на самом Mac."


def _security(*args: str, text: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["/usr/bin/security", *args], input=text, capture_output=True, text=True,
                          timeout=60, check=False)  # fmt: skip


def save_login(session: str) -> None:
    # Команда уходит через stdin: в списке процессов значения не видно. Кавычек и пробелов
    # в session нет — это проверяет clean_session.
    line = f'add-generic-password -U -s {SERVICE} -a {ACCOUNT} -w "{session}"\n'
    if _security("-i", text=line).returncode:
        raise IgError(LOCKED)
    if load_login() != session:
        raise IgError("Связка ключей не сохранила вход.")


def load_login() -> str:
    done = _security("find-generic-password", "-s", SERVICE, "-a", ACCOUNT, "-w")
    if done.returncode == MISSING:
        raise NoLogin("Входа нет. Запусти в Терминале на Mac с ключом --login.")
    if done.returncode:
        raise IgError(LOCKED)
    return done.stdout.strip()


def forget_login() -> bool:
    return _security("delete-generic-password", "-s", SERVICE, "-a", ACCOUNT).returncode == 0


# --- окно входа -----------------------------------------------------------------------------

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
LOGIN_URL = "https://www.instagram.com/accounts/login/"
LOGIN_WAIT = 600.0


class Chrome:
    """Отдельный Chrome с пустым временным профилем; команды идут по каналу процесса, порт не
    открывается. Основной Chrome владельца и его входы не затрагиваются."""

    def __init__(self, url: str, *flags: str):
        self.profile = tempfile.mkdtemp(prefix="ig-retention-")
        read_end, self._to = os.pipe()
        self._from, write_end = os.pipe()
        command = [
            CHROME,
            f"--user-data-dir={self.profile}",
            "--remote-debugging-pipe",
            "--no-first-run",
            "--no-default-browser-check",
            *flags,
            url,
        ]
        # Chrome ждёт команды на дескрипторе 3 и отвечает в 4.
        shell = f'exec "$0" "$@" 3<&{read_end} 4>&{write_end}'
        try:
            self.process = subprocess.Popen(
                ["/bin/bash", "-c", shell, *command],
                pass_fds=(read_end, write_end),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        finally:
            os.close(read_end)
            os.close(write_end)
        self._buffer = b""
        self._number = 0

    def call(self, method: str, timeout: float = 20, **params: Any) -> dict[str, Any]:
        self._number += 1
        message = {"id": self._number, "method": method, "params": params}
        until = time.monotonic() + timeout
        try:
            os.write(self._to, json.dumps(message).encode() + b"\0")
        except BrokenPipeError:
            raise IgError("Окно закрыто, вход не завершён.") from None
        while True:
            while b"\0" in self._buffer:
                raw, self._buffer = self._buffer.split(b"\0", 1)
                answer = json.loads(raw)
                if answer.get("id") == self._number:
                    return answer.get("result") or {}
            left = until - time.monotonic()
            if left <= 0 or not select.select([self._from], [], [], left)[0]:
                raise IgError("Chrome не отвечает.")
            chunk = os.read(self._from, 65536)
            if not chunk:
                raise IgError("Окно закрыто, вход не завершён.")
            self._buffer += chunk

    def session(self) -> str | None:
        """sessionid появляется, когда вход завершён вместе с кодом подтверждения."""
        for cookie in self.call("Storage.getCookies").get("cookies", []):
            domain = cookie["domain"].lstrip(".")
            if cookie["name"] == "sessionid" and domain in ("instagram.com", "www.instagram.com"):
                return cookie["value"] or None
        return None

    def close(self) -> None:
        try:
            self.call("Browser.close", timeout=5)
        except IgError:
            pass
        try:
            self.process.wait(10)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        os.close(self._to)
        os.close(self._from)
        # Профиль создан здесь же; вместе с ним стирается копия входа.
        shutil.rmtree(self.profile, ignore_errors=True)


def login_window(wait: float = LOGIN_WAIT) -> str:
    if not Path(CHROME).exists():
        raise IgError("Не найден Google Chrome. Можно вставить sessionid руками: --paste.")
    chrome = Chrome(LOGIN_URL)
    try:
        until = time.monotonic() + wait
        while time.monotonic() < until:
            if found := chrome.session():
                return clean_session(found)
            time.sleep(1)
        raise IgError("Вход не завершён за 10 минут, окно закрыто.")
    finally:
        chrome.close()


# --- вход из Safari -------------------------------------------------------------------------

SAFARI = (
    Path.home() / "Library/Containers/com.apple.Safari/Data/Library/Cookies/Cookies.binarycookies"
)
APPLE_EPOCH = 978307200  # 01.01.2001, от него считает время Safari


def safari_session(path: Path = SAFARI, now: float | None = None) -> str:
    """Вход Instagram из cookie Safari. Из файла берётся только sessionid сайта instagram.com."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        raise IgError("Cookie Safari не найдены.") from None
    except PermissionError:
        raise IgError("macOS не даёт читать cookie Safari. Войди в окне Chrome: --login.") from None
    now = time.time() if now is None else now
    try:
        found = [
            value
            for domain, name, value, expires in _safari_cookies(raw)
            if name == "sessionid"
            and domain.lstrip(".") in ("instagram.com", "www.instagram.com")
            and value
            and expires > now
        ]
    except (struct.error, ValueError, IndexError):
        raise IgError("Формат cookie Safari незнакомый. Войди в окне Chrome: --login.") from None
    if not found:
        raise IgError("В Safari нет входа в Instagram. Войди в окне Chrome: --login.")
    return clean_session(found[0])


def _safari_cookies(raw: bytes) -> list[tuple[str, str, str, float]]:
    """Записи Cookies.binarycookies: сайт, имя, значение, срок."""
    if raw[:4] != b"cook":
        raise ValueError
    count = struct.unpack_from(">I", raw, 4)[0]
    sizes = struct.unpack_from(f">{count}I", raw, 8)
    start = 8 + 4 * count
    out = []
    for size in sizes:
        page = raw[start : start + size]
        start += size
        amount = struct.unpack_from("<I", page, 4)[0]
        for offset in struct.unpack_from(f"<{amount}I", page, 8):
            length = struct.unpack_from("<I", page, offset)[0]
            item = page[offset : offset + length]
            domain, name, _, value = (
                item[at : item.index(b"\0", at)].decode("utf-8", "replace")
                for at in struct.unpack_from("<4I", item, 16)
            )
            out.append((domain, name, value, struct.unpack_from("<d", item, 40)[0] + APPLE_EPOCH))
    return out


# --- предохранитель: редкие запросы, остановка после отказа Instagram ---

MIN_GAP = 60
DAY = 86400


class Guard:
    def __init__(self, path: Path):
        self.path = path

    def read(self) -> dict:
        if not self.path.exists():
            return {"sent": [], "stopped": None}
        try:
            state = json.loads(self.path.read_text())
            return {"sent": [float(t) for t in state["sent"]], "stopped": state["stopped"]}
        except (ValueError, KeyError, TypeError):
            # Испорченный файл не должен снимать остановку.
            raise IgError(
                f"Не читается {self.path}. Проверь его и запусти с ключом --resume."
            ) from None

    def _write(self, state: dict) -> None:
        write_private(self.path, json.dumps(state, ensure_ascii=False))

    def take(self, now: float | None = None) -> None:
        """Разрешить один запрос и записать его до отправки."""
        now = time.time() if now is None else now
        state = self.read()
        if state["stopped"]:
            raise Stopped(f"Остановлено: {state['stopped']} Проверь аккаунт в приложении Instagram, "
                          "потом запусти с ключом --resume.")  # fmt: skip
        sent = [t for t in state["sent"] if now - t < DAY]
        if sent and now - max(sent) < MIN_GAP:
            raise Later(
                f"Между запросами нужна минута, осталось {MIN_GAP - int(now - max(sent))} с."
            )
        self._write({"sent": [*sent, now], "stopped": None})

    def stop(self, reason: str) -> None:
        self._write({**self.read(), "stopped": reason})

    def resume(self) -> None:
        try:
            sent = self.read()["sent"]
        except IgError:
            sent = []
        self._write({"sent": sent, "stopped": None})


def write_private(path: Path, text: str) -> None:
    """Файл только для владельца, замена целиком."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    draft = path.with_name(f".{path.name}.{os.getpid()}")
    with os.fdopen(os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as file:
        file.write(text)
    draft.replace(path)


# --- график ---------------------------------------------------------------------------------


def chart(result: dict[str, Any]) -> str:
    """График в SVG: по оси — секунды, по высоте — процент зрителей."""
    points = result["points"]
    end = max(points[-1][0], 1)
    top = max(1.0, *(share for _, share in points))

    def xy(sec: float, share: float) -> str:
        return f"{60 + sec / end * 800:.1f},{340 - share / top * 300:.1f}"

    out = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 900 390" font-family="sans-serif"'
           ' font-size="13" fill="#555"><rect width="900" height="390" fill="#fff"/>']  # fmt: skip
    for share in (0, 0.25, 0.5, 0.75, 1):
        a, b = xy(0, share), xy(end, share)
        out.append(f'<path d="M{a} L{b}" stroke="#e5e5e5"/>'
                   f'<text x="52" y="{float(a.split(",")[1]) + 4}" text-anchor="end">'
                   f"{share * 100:.0f}%</text>")  # fmt: skip
    for sec in range(0, end + 1, max(1, round(end / 12))):
        out.append(
            f'<text x="{xy(sec, 0).split(",")[0]}" y="362" text-anchor="middle">{sec}</text>'
        )
    if end >= 3:
        out.append(f'<path d="M{xy(3, 0)} L{xy(3, top)}" stroke="#d33" stroke-dasharray="4 4"/>')
    line = " ".join(xy(*point) for point in points)
    out.append(f'<polyline points="{line}" fill="none" stroke="#2563eb" stroke-width="2.5"/>')
    out.append('<text x="460" y="382" text-anchor="middle">секунды, красным — 3-я</text></svg>')
    return "".join(out)


def table(result: dict[str, Any]) -> str:
    points = result["points"]
    last = points[-1][0]
    marks = [p for p in points if p[0] in (0, 1, 2, 3, 5) or p[0] % 10 == 0 or p[0] == last]
    return "\n".join(f"{sec:>4} с  {share * 100:5.1f} %" for sec, share in marks)


# --- команда --------------------------------------------------------------------------------


def login(paste: bool = False, safari: bool = False) -> str:
    # Закрытая связка (SSH) — отказ до окна: иначе человек войдёт, а сохранить будет некуда.
    if _security("show-keychain-info").returncode:
        raise IgError(LOCKED)
    if paste:
        session = clean_session(getpass.getpass("sessionid (ввод не виден): "))
    elif safari:
        session = safari_session()
    else:
        print("Открываю окно Chrome: войди в Instagram, окно закроется само.", file=sys.stderr)
        session = login_window()
    save_login(session)
    return session


def get(
    link: str, data: Path = DATA, transport: Transport = send, window: bool = True
) -> tuple[dict[str, Any], Path]:
    pk = media_id(link)
    guard = Guard(data / "state.json")
    try:
        session = load_login()
    except NoLogin:
        if not window:
            raise
        session = login()
    guard.take()
    try:
        result = fetch(session, pk, transport)
    except Refused as error:
        guard.stop(str(error))
        raise
    now = datetime.now(UTC)
    result["fetched_at"] = now.isoformat(timespec="seconds")
    path = data / pk / f"{now:%Y%m%dT%H%M%SZ}.json"
    write_private(path, json.dumps(result, ensure_ascii=False, indent=1))
    if result["points"]:
        write_private(path.with_suffix(".svg"), chart(result))
    return result, path


def status(guard: Guard) -> str:
    state, now = guard.read(), time.time()
    try:
        load_login()
        entry = "есть"
    except NoLogin:
        entry = "нет, нужен --login"
    except IgError as error:
        entry = str(error)
    return (f"Вход: {entry}\nЗапросов за сутки: {sum(now - t < DAY for t in state['sent'])}"
            f"\nОстановка: {state['stopped'] or 'нет'}")  # fmt: skip


# Коды выхода для программ; прочие сбои — 1.
EXIT = {Refused: 3, Stopped: 4, NoLogin: 5, Later: 6}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="График удержания своего рила Instagram")
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument("reel", nargs="?", help="ссылка на рил или его id")
    for name, text in (("status", "вход, число запросов, остановка"), ("login", "войти в окне Chrome"), ("paste", "вставить sessionid"), ("safari", "взять вход из Safari"),
                       ("resume", "снять остановку"), ("forget", "удалить вход")):  # fmt: skip
        what.add_argument(f"--{name}", action="store_true", help=text)
    parser.add_argument("--json", action="store_true", help="ответ для программы")
    args = parser.parse_args(argv)
    guard = Guard(DATA / "state.json")
    try:
        if args.status:
            print(status(guard))
        elif args.login or args.paste or args.safari:
            login(paste=args.paste, safari=args.safari)
            print("Вход сохранён в Связке ключей.")
        elif args.resume:
            guard.resume()
            print("Остановка снята.")
        elif args.forget:
            print("Вход удалён." if forget_login() else "Входа в Связке ключей не было.")
        else:
            result, path = get(args.reel, window=not args.json)
            if args.json:
                print(json.dumps(result))
                return 0
            if result["points"]:
                print(table(result), f"График: {path.with_suffix('.svg')}", sep="\n")
            else:
                print("Кривой пока нет: Instagram отдаёт её не сразу и не для всех рилов.")
            print(f"Данные: {path}")
    except IgError as error:
        print(error, file=sys.stderr)
        return next((code for kind, code in EXIT.items() if isinstance(error, kind)), 1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
