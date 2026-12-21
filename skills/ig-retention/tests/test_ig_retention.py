"""Без сети и без настоящего входа: ответы Instagram здесь вымышлены."""

import base64
import contextlib
import http.server
import io
import json
import shutil
import stat
import struct
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import ig_retention as ig  # noqa: E402
from ig_retention import Guard, IgError, Refused  # noqa: E402

SESSION = "123:FAKE-TEST-ONLY:7"


def body(points=None, media="42_123", **insights):
    points = [1.0, 0.8, 0.7, 1.05] if points is None else points
    curve = [{"index": i, "1fvalue": v} for i, v in enumerate(points)]
    node = {
        "id": media,
        "basel_media_level_insights": {
            "reels_retentions": curve,
            "skip_rate": {"1fvalue": 0.25},
            "play_count": 100,
            **insights,
        },
    }
    return json.dumps({"data": {"1$xig_fetch_media(id:$media_id)": node}}).encode()


class Api(unittest.TestCase):
    def test_media_id(self):
        for value in (
            "https://www.instagram.com/reel/Bq/?igsh=x",
            "106",
            "106_9",
            "https://www.instagram.com/some.name/reel/Bq/",
        ):
            self.assertEqual(ig.media_id(value), "106")
        for value in (
            "http://instagram.com/reel/Bq",
            "https://instagram.com.evil/reel/Bq",
            "https://instagram.com@evil/reel/Bq",
            "текст",
        ):
            with self.subTest(value), self.assertRaises(IgError):
                ig.media_id(value)

    def test_request_goes_only_to_instagram(self):
        request = ig.build_request(SESSION, "42")
        self.assertEqual(request.full_url, "https://i.instagram.com/graphql_www")
        form = parse_qs(request.data.decode())
        self.assertEqual(form["fb_api_req_friendly_name"], ["BaselReelDetailsQuery"])
        self.assertEqual(
            json.loads(form["variables"][0]), {"media_id": "42", "include_creative_tools": False}
        )
        token = request.get_header("Authorization").removeprefix("Bearer IGT:2:")
        self.assertEqual(json.loads(base64.b64decode(token))["sessionid"], SESSION)
        self.assertNotIn("FAKE", request.data.decode() + request.full_url)

    def test_redirect_is_not_followed(self):
        seen = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                seen.append(self.path)
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(302)
                self.send_header("Location", "/other")
                self.send_header("Content-Length", "0")
                self.end_headers()

            do_GET = do_POST

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        request = urllib.request.Request(f"http://127.0.0.1:{server.server_port}/first", b"x")
        status, answer = ig.send(request, 5)
        self.assertEqual((status, seen), (302, ["/first"]))
        with self.assertRaises(Refused):
            ig.check_answer(status, answer)

    def test_parse(self):
        got = ig.parse(body(), "42", "123")
        self.assertEqual(got["points"], [[0, 1.0], [1, 0.8], [2, 0.7], [3, 1.05]])
        self.assertEqual((got["skip_rate"], got["play_count"]), (0.25, 100))
        self.assertEqual(ig.parse(body([]), "42", "123")["points"], [])
        self.assertEqual(ig.parse(body([1, None, 0]), "42", "123")["points"], [[0, 1], [2, 0]])

    def test_parse_rejects_foreign_and_unknown(self):
        gap = [{"index": 0, "value": 1}, {"index": 5, "value": 1}]
        for raw in (
            body(media="42_999"),
            body(media="43_123"),
            b"<html>",
            b'{"data":{}}',
            b"[]",
            b'{"errors":[{}]}',
            body(reels_retentions=gap),
            body(reels_retentions={"a": 1}),
        ):
            with self.subTest(raw[:60]), self.assertRaises(IgError):
                ig.parse(raw, "42", "123")

    def test_refusals(self):
        for status, raw in (
            (429, b""),
            (401, b""),
            (302, b""),
            (400, b'{"message":"challenge_required","status":"fail"}'),
            (200, b'{"message":"login_required", "status": "fail"}'),
        ):
            with self.subTest(status), self.assertRaises(Refused):
                ig.check_answer(status, raw)
        with self.assertRaises(IgError) as caught:
            ig.check_answer(500, b"")
        self.assertNotIsInstance(caught.exception, Refused)
        ig.check_answer(200, body())

    def test_session(self):
        self.assertEqual(ig.clean_session(" 123%3AFAKE%3A7\n"), "123:FAKE:7")
        for bad in ("", "FAKE-SECRET", '123:a" -x', "123:a b", "123:a\n-x"):
            with self.subTest(bad), self.assertRaises(IgError) as caught:
                ig.clean_session(bad)
            self.assertNotIn("SECRET", str(caught.exception))


class Work(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name) / "data"
        self.state = self.data / "state.json"

    def get(self, status=200, raw=None):
        calls = []

        def transport(request, timeout):
            calls.append(request)
            return status, body() if raw is None else raw

        with patch.object(ig, "load_login", return_value=SESSION):
            try:
                return ig.get("42", self.data, transport), calls
            except IgError as error:
                return error, calls

    def test_saves_private_file_without_login(self):
        (result, path), _ = self.get()
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        for file in self.data.rglob("*.*"):
            self.assertNotIn("FAKE", file.read_text())
        self.assertIn("80.0 %", ig.table(result))
        self.assertIn("<polyline", path.with_suffix(".svg").read_text())

    def test_refusal_stops_everything_until_resume(self):
        error, calls = self.get(429, b"")
        self.assertIsInstance(error, Refused)
        self.assertEqual(len(calls), 1)
        error, calls = self.get()
        self.assertIn("Остановлено", str(error))
        self.assertEqual(calls, [])
        Guard(self.state).resume()
        self.assertIsNone(Guard(self.state).read()["stopped"])

    def test_limits(self):
        guard = Guard(self.state)
        guard.take(1000)
        with self.assertRaises(IgError):
            guard.take(1030)
        for i in range(1, 60):  # предела на сутки нет, только минута между запросами
            guard.take(1000 + i * 100)

    def test_broken_state_blocks(self):
        self.data.mkdir()
        self.state.write_text("{")
        error, calls = self.get()
        self.assertIsInstance(error, IgError)
        self.assertEqual(calls, [])

    def test_keychain_never_puts_login_in_arguments(self):
        runs = []

        def run(args, **kwargs):
            runs.append((args, kwargs.get("input")))
            return type("Done", (), {"returncode": 0, "stdout": SESSION + "\n"})

        with patch.object(ig.subprocess, "run", run):
            ig.save_login(SESSION)
        self.assertNotIn(SESSION, " ".join(a for args, _ in runs for a in args))
        self.assertIn(SESSION, runs[0][1])

    def test_locked_keychain_is_named(self):
        done = type("Done", (), {"returncode": 36, "stdout": ""})
        with patch.object(ig.subprocess, "run", return_value=done):
            for action in (lambda: ig.save_login(SESSION), ig.load_login):
                with self.assertRaisesRegex(IgError, "закрыта"):
                    action()

    def test_first_run_opens_window_then_fetches(self):
        with (
            patch.object(ig, "load_login", side_effect=ig.NoLogin("нет")),
            patch.object(ig, "login", return_value=SESSION) as window,
        ):
            result, _ = ig.get("42", self.data, lambda *a: (200, body()))
        window.assert_called_once_with()
        self.assertEqual(len(result["points"]), 4)

    def test_locked_keychain_stops_before_window(self):
        done = type("Done", (), {"returncode": 36, "stdout": ""})
        with (
            patch.object(ig.subprocess, "run", return_value=done),
            patch.object(ig, "login_window") as window,
            self.assertRaisesRegex(IgError, "закрыта"),
        ):
            ig.login()
        window.assert_not_called()

    def test_share_link_leads_to_reel(self):
        share = "https://www.instagram.com/share/BAKcUe4JuH"
        with patch.object(ig, "follow_share") as follow:
            follow.return_value = "https://www.instagram.com/reel/Bq/?fqnt=x"
            self.assertEqual(ig.media_id(share), "106")
            follow.assert_called_once_with(share)
            follow.return_value = share  # страница ошибки: перехода не было
            with self.assertRaises(IgError):
                ig.media_id(share)
            follow.reset_mock()
            for bad in ("http://www.instagram.com/share/x", "https://evil.com/share/x"):
                with self.assertRaises(IgError):
                    ig.media_id(bad)
            follow.assert_not_called()

    def test_numbers_keep_everything_but_curve(self):
        insights = {
            "reels_retentions": [{"index": 0, "value": 1}],
            "follow_count": 3,
            "is_paid": True,
            "surfaces": [{"name": "EXPLORE", "value": 7}, {"value": 2}],
        }
        self.assertEqual(
            ig.numbers(insights),
            {"follow_count": 3, "surfaces[EXPLORE].value": 7, "surfaces[1].value": 2},
        )

    def test_json_mode_for_programs(self):
        def run(**kinds):
            out, err = io.StringIO(), io.StringIO()
            with (
                patch.object(ig, "DATA", self.data),
                patch.object(ig, "login") as window,
                patch.object(ig, "get", **kinds) if kinds else contextlib.nullcontext(),
                patch.object(ig, "load_login", side_effect=ig.NoLogin("нет входа")),
                contextlib.redirect_stdout(out),
                contextlib.redirect_stderr(err),
            ):
                code = ig.main(["--json", "42"])
            window.assert_not_called()
            return code, out.getvalue()

        self.assertEqual(run()[0], 5)
        code, out = run(return_value=({"points": [[0, 1.0]]}, Path("x")))
        self.assertEqual((code, json.loads(out)), (0, {"points": [[0, 1.0]]}))
        for error, expected in ((Refused("x"), 3), (ig.Stopped("x"), 4), (IgError("x"), 1)):
            self.assertEqual(run(side_effect=error)[0], expected)

    def test_empty_curve_has_no_chart(self):
        (result, path), _ = self.get(raw=body([]))
        self.assertEqual(result["points"], [])
        self.assertFalse(path.with_suffix(".svg").exists())

    def test_errors_go_to_stderr(self):
        out = io.StringIO()
        with contextlib.redirect_stderr(out):
            self.assertEqual(ig.main(["не ссылка"]), 1)
        self.assertIn("Нужна ссылка", out.getvalue())


def safari_file(*cookies):
    """Cookies.binarycookies с одной страницей: (сайт, имя, значение, срок)."""
    items = []
    for domain, name, value, expires in cookies:
        texts = [x.encode() + b"\0" for x in (domain, name, "/", value)]
        offsets = [56 + sum(map(len, texts[:i])) for i in range(4)]
        head = struct.pack(
            "<4I4I8x2d", 56 + sum(map(len, texts)), 0, 5, 0, *offsets, expires - ig.APPLE_EPOCH, 0
        )
        items.append(head + b"".join(texts))
    first = 8 + 4 * len(items) + 4
    starts = [first + sum(map(len, items[:i])) for i in range(len(items))]
    page = struct.pack(f"<4sI{len(items)}I4x", b"\0\0\1\0", len(items), *starts) + b"".join(items)
    return b"cook" + struct.pack(">2I", 1, len(page)) + page


class Safari(unittest.TestCase):
    def read(self, raw):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "c"
            path.write_bytes(raw)
            return ig.safari_session(path, now=2e9)

    def test_takes_only_live_instagram_login(self):
        raw = safari_file(
            (".example.com", "sessionid", "1:OTHER", 3e9),
            (".instagram.com", "csrftoken", "2:OTHER", 3e9),
            (".instagram.com", "sessionid", "3:OLD", 1e9),
            (".instagram.com", "sessionid", "123%3AFAKE%3A7", 3e9),
        )
        self.assertEqual(self.read(raw), "123:FAKE:7")

    def test_no_login_or_unknown_format(self):
        for raw in (
            safari_file((".example.com", "sessionid", "1:OTHER", 3e9)),
            b"",
            b"cook\0",
            b"other",
            safari_file((".instagram.com", "sessionid", "1:OLD", 1e9)),
        ):
            with self.subTest(raw[:8]), self.assertRaises(IgError) as caught:
                self.read(raw)
            self.assertNotIn("OTHER", str(caught.exception))


@unittest.skipUnless(Path(ig.CHROME).exists(), "нет Google Chrome")
class Window(unittest.TestCase):
    """Настоящий Chrome без окна, пустая страница, вымышленный вход."""

    def open(self):
        chrome = ig.Chrome("about:blank", "--headless=new", "--use-mock-keychain")
        self.addCleanup(shutil.rmtree, chrome.profile, ignore_errors=True)
        return chrome

    def put(self, chrome, domain, value):
        cookie = {"name": "sessionid", "value": value, "domain": domain, "path": "/"}
        chrome.call("Storage.setCookies", cookies=[{**cookie, "secure": True, "httpOnly": True}])

    def test_takes_only_instagram_login_and_cleans_up(self):
        chrome = self.open()
        try:
            self.put(chrome, "example.com", "1:OTHER")
            self.put(chrome, "instagram.com.example.com", "2:OTHER")
            self.assertIsNone(chrome.session())
            self.put(chrome, ".instagram.com", "123%3AFAKE%3A7")
            self.assertEqual(ig.clean_session(chrome.session()), "123:FAKE:7")
        finally:
            chrome.close()
        self.assertFalse(Path(chrome.profile).exists())
        self.assertIsNotNone(chrome.process.poll())

    def test_closed_window_is_an_error(self):
        chrome = self.open()
        chrome.session()
        chrome.process.terminate()
        chrome.process.wait(10)
        with self.assertRaisesRegex(IgError, "Окно закрыто"):
            chrome.session()
        chrome.close()


if __name__ == "__main__":
    unittest.main()
