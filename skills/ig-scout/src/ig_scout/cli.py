import argparse
import json
import sys
import time
from datetime import datetime, timezone

import httpx

from .errors import ScoutError
from .http import DEFAULT_CACHE_DIR, Http, direct_requested, resolve_proxy
from .instagram import Instagram, normalize_keyword
from .tiktok import TikTok


def _fmt_int(v):
    return "-" if v is None else f"{v:,}".replace(",", " ")


def print_table(videos, out=sys.stdout):
    print(f"{'дата':10}  {'просмотры':>11}  {'лайки':>8}  {'комм.':>6}  {'сек':>5}  {'автор':22}  ссылка | подпись",
          file=out)
    for v in videos:
        cap = (v.caption or "").replace("\n", " ")[:70]
        dur = "-" if v.duration is None else f"{v.duration:.0f}"
        print(f"{v.date or '-':10}  {_fmt_int(v.views):>11}  {_fmt_int(v.likes):>8}  {_fmt_int(v.comments):>6}  "
              f"{dur:>5}  {(v.author or '-')[:22]:22}  {v.url} | {cap}", file=out)


def emit(args, videos, extra=None):
    if args.json:
        payload = {"videos": [v.to_dict() for v in videos], **(extra or {})}
        print(json.dumps(payload, ensure_ascii=False, indent=1))
    elif args.jsonl:
        for v in videos:
            print(json.dumps(v.to_dict(), ensure_ascii=False))
    else:
        print_table(videos)


def apply_filters(args, videos):
    if getattr(args, "min_views", None) is not None:
        videos = [v for v in videos if (v.views or 0) >= args.min_views]
    if getattr(args, "since", None):
        ts = datetime.strptime(args.since, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()
        videos = [v for v in videos if v.taken_at is None or v.taken_at >= ts]
    if getattr(args, "max_duration", None) is not None:
        videos = [v for v in videos if v.duration is None or v.duration <= args.max_duration]
    key = getattr(args, "sort", None)
    if key and key != "none":
        field = {"views": "views", "date": "taken_at", "likes": "likes"}[key]
        videos = sorted(videos, key=lambda v: getattr(v, field) or 0, reverse=True)
    return videos


def report_find(args, videos):
    for code in getattr(args, "find", None) or []:
        pos = next((i for i, v in enumerate(videos, 1) if v.id == code), None)
        where = f"позиция {pos}, источник {videos[pos - 1].source}" if pos else "не найден"
        print(f"[find] {code}: {where}", file=sys.stderr)


def cmd_ig_search(args, ig):
    keywords = [normalize_keyword(k) for k in args.keywords]
    queue, done, found, empty = list(keywords), set(), {}, []
    expanded = 0
    while queue:
        kw = queue.pop(0)
        if kw.lower() in done:
            continue
        done.add(kw.lower())
        page = ig.search(kw, limit=args.limit)
        if not page.videos:
            empty.append(kw)
        print(f"[search] «{kw}»: {len(page.videos)} роликов", file=sys.stderr)
        for v in page.videos:
            found.setdefault(v.id, v)
        if args.expand and expanded < args.expand:
            for rel in page.related:
                if expanded >= args.expand:
                    break
                if rel.lower() not in done and rel not in queue:
                    queue.append(rel)
                    expanded += 1
    if empty:
        print(f"[search] нет SEO-страницы /popular/ для: {', '.join(empty)}", file=sys.stderr)
    videos = list(found.values())
    if args.enrich:
        ranked = sorted(videos, key=lambda v: v.views or 0, reverse=True)
        for err in ig.enrich(ranked, args.enrich):
            print(f"[enrich] {err}", file=sys.stderr)
    videos = apply_filters(args, videos)
    report_find(args, videos)
    emit(args, videos, {"keywords": sorted(done), "empty_keywords": empty})


def cmd_ig_profile(args, ig):
    profile, videos = ig.profile_reels(args.username, limit=args.limit)
    print(f"[profile] @{profile.username}: подписчиков {_fmt_int(profile.followers)}, "
          f"роликов получено {len(videos)}", file=sys.stderr)
    if args.enrich:
        for err in ig.enrich(videos, args.enrich):
            print(f"[enrich] {err}", file=sys.stderr)
    videos = apply_filters(args, videos)
    report_find(args, videos)
    emit(args, videos, {"profile": profile.to_dict()})


def cmd_ig_post(args, ig):
    res = ig.post_details(args.code)
    v = res["video"]
    if args.json or args.jsonl:
        print(json.dumps({**v.to_dict(), "author_recent": res["author_recent"],
                          "comments_preview": res["comments"]}, ensure_ascii=False, indent=1))
        return
    print_table([v])
    print(f"темы: {', '.join(v.topics) or '-'}")
    print(f"последние ролики автора: {' '.join(res['author_recent'])}")
    for c in res["comments"][: args.comments]:
        print(f"  @{c['author']}: {(c['text'] or '').replace(chr(10), ' ')[:120]}")


def cmd_tt_profile(args, tt):
    profile, videos = tt.user_videos(args.username, limit=args.limit)
    print(f"[profile] @{profile.username}: подписчиков {_fmt_int(profile.followers)}, "
          f"роликов в аккаунте {_fmt_int(profile.media_count)}, получено {len(videos)}", file=sys.stderr)
    videos = apply_filters(args, videos)
    emit(args, videos, {"profile": profile.to_dict()})


def cmd_tt_video(args, tt):
    emit(args, [tt.video(args.url)])


def cmd_tt_search(args, tt):
    tt.search(" ".join(args.keywords))


def add_output(p):
    p.add_argument("--json", action="store_true", help="вывод JSON")
    p.add_argument("--jsonl", action="store_true", help="вывод JSON Lines")


def add_filters(p, sort_default="views"):
    p.add_argument("--min-views", type=int)
    p.add_argument("--since", help="не раньше даты YYYY-MM-DD (ролики без даты остаются)")
    p.add_argument("--max-duration", type=float, help="не длиннее N секунд (ролики без длительности остаются)")
    p.add_argument("--sort", choices=["views", "date", "likes", "none"], default=sort_default)
    p.add_argument("--find", action="append", help="проверить, есть ли shortcode в выдаче (можно повторять)")


def build_parser():
    ap = argparse.ArgumentParser(prog="ig-scout", description="Поиск Reels/TikTok без входа в аккаунт")
    ap.add_argument("--proxy", help="прокси для запросов к площадкам; иначе IG_SCOUT_PROXY или ~/.ig-blog/scout.env")
    ap.add_argument("--direct", action="store_true",
                    help="без прокси, только для облачных сред (Codex cloud, VPS); то же IG_SCOUT_DIRECT=1")
    ap.add_argument("--no-cache", action="store_true")
    ap.add_argument("--cache-dir", default=str(DEFAULT_CACHE_DIR))
    ap.add_argument("--cache-ttl", type=float, default=12, help="часы")
    ap.add_argument("--interval", type=float, default=3.0, help="минимальная пауза между запросами к хосту, с")
    ap.add_argument("-v", "--verbose", action="store_true", help="печатать каждый сетевой запрос")
    sub = ap.add_subparsers(dest="platform", required=True)

    ig = sub.add_parser("ig", help="Instagram").add_subparsers(dest="cmd", required=True)
    for name in ("search", "tag"):
        p = ig.add_parser(name, help="ролики по ключевым словам / хэштегам (SEO-страницы /popular/)")
        p.add_argument("keywords", nargs="+")
        p.add_argument("--limit", type=int, default=24, help="роликов на одно слово (страница = 24)")
        p.add_argument("--expand", type=int, default=0, help="добавить до N связанных ключевых слов")
        p.add_argument("--enrich", type=int, default=0, help="дозапросить лайки/комментарии/длительность для топ-N")
        add_filters(p)
        add_output(p)
        p.set_defaults(func=cmd_ig_search, client="ig")
    p = ig.add_parser("profile", help="Reels профиля с просмотрами/лайками/комментариями")
    p.add_argument("username")
    p.add_argument("--limit", type=int, default=36)
    p.add_argument("--enrich", type=int, default=0, help="дозапросить дату/подпись/длительность для первых N")
    add_filters(p, sort_default="none")
    add_output(p)
    p.set_defaults(func=cmd_ig_profile, client="ig")
    p = ig.add_parser("post", help="метаданные одного Reels по ссылке или shortcode")
    p.add_argument("code")
    p.add_argument("--comments", type=int, default=5)
    add_output(p)
    p.set_defaults(func=cmd_ig_post, client="ig")

    tt = sub.add_parser("tt", help="TikTok").add_subparsers(dest="cmd", required=True)
    p = tt.add_parser("profile", help="ролики аккаунта со статистикой")
    p.add_argument("username")
    p.add_argument("--limit", type=int, default=30)
    add_filters(p, sort_default="none")
    add_output(p)
    p.set_defaults(func=cmd_tt_profile, client="tt")
    p = tt.add_parser("video", help="метаданные ролика по ссылке")
    p.add_argument("url")
    add_output(p)
    p.set_defaults(func=cmd_tt_video, client="tt")
    for name in ("search", "tag"):
        p = tt.add_parser(name, help="недоступно без подписи запросов")
        p.add_argument("keywords", nargs="+")
        p.set_defaults(func=cmd_tt_search, client="tt")
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    t = time.time()
    code = 0
    http = None
    try:
        direct = direct_requested(args.direct)
        http = Http(cache_dir=None if args.no_cache else args.cache_dir, cache_ttl=args.cache_ttl * 3600,
                    min_interval=args.interval, verbose=args.verbose,
                    proxy=None if direct else resolve_proxy(args.proxy), direct=direct)
        client = Instagram(http) if args.client == "ig" else TikTok(http)
        args.func(args, client)
    except (ScoutError, httpx.HTTPError) as e:
        print(f"ошибка: {type(e).__name__}: {e}", file=sys.stderr)
        code = 2
    if http:
        s = http.stats
        print(f"[stats] сетевых запросов {s.network}, из кэша {s.cache}, повторов {s.retries}, "
              f"{time.time() - t:.1f} с", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
