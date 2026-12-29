"""Probe the existing 4399 login route without persisting credentials.

Raw, short lived entry URLs and optional page bodies stay in captures/, which
is gitignored. The normal console output contains only URL structure.
"""

from __future__ import annotations

import argparse
from getpass import getpass
import http.cookiejar
from pathlib import Path
import sys
from urllib.parse import parse_qs, urlsplit, urlunsplit
from urllib.request import HTTPCookieProcessor, Request, build_opener


ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT / "toolbox", ROOT / "services" / "engine"):
    _s = str(_p)
    if _s not in sys.path:
        sys.path.insert(0, _s)
import quick_login  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sid", type=int, default=5, help="4399 server ID (5 = 联通二区)")
    parser.add_argument("--capture-response", action="store_true")
    parser.add_argument("--reuse-entry", action="store_true",
                        help="replay the local short lived URL without entering credentials")
    args = parser.parse_args()
    if args.sid not in quick_login.SERVER_BY_SID:
        parser.error("unknown server ID")

    if args.reuse_entry:
        result = (Path(__file__).parent / "captures" / "entry_url.txt").read_text(
            encoding="utf-8").strip()
        ok, captcha = True, False
    else:
        username = input("4399 account: ").strip()
        password = getpass("4399 password: ")
        try:
            ok, result, captcha = quick_login.get_login_url(username, password, args.sid)
        finally:
            password = ""
    if not ok:
        print("Login failed; captcha required:", bool(captcha))
        print("Reason:", result)
        return 1

    parts = urlsplit(result)
    print("Authenticated for:", quick_login.SERVER_BY_SID[args.sid])
    print("Entry origin:", parts.scheme + "://" + (parts.hostname or ""))
    print("Entry path:", parts.path)
    print("Entry query keys:", ", ".join(sorted(parse_qs(parts.query))))

    if args.capture_response:
        dest = Path(__file__).parent / "captures"
        dest.mkdir(exist_ok=True)
        # The URL is a bearer credential. Keep it only for local protocol work.
        (dest / "entry_url.txt").write_text(result, encoding="utf-8")
        req = Request(result, headers={"User-Agent": quick_login.UA})
        jar = http.cookiejar.CookieJar()
        opener = build_opener(HTTPCookieProcessor(jar))
        try:
            with opener.open(req, timeout=20) as response:
                body = response.read(2 * 1024 * 1024)
                final = urlsplit(response.url)
                print("Response status:", response.status)
                print("Response origin:", final.scheme + "://" + (final.hostname or ""))
                print("Response path:", final.path)
                print("Response query keys:", ", ".join(sorted(parse_qs(final.query))))
                print("HTTP cookie names:", ", ".join(sorted(c.name for c in jar)))
                print("Response bytes:", len(body))
                (dest / "entry_response.bin").write_bytes(body)
                if final.path.endswith("/lobby.php"):
                    target = urlunsplit((final.scheme, final.netloc,
                                        final.path[:-9] + "lobby_truly.php",
                                        final.query, ""))
                    with opener.open(Request(target, headers={
                        "User-Agent": quick_login.UA,
                        "Referer": response.url,
                    }), timeout=20) as lobby:
                        lobby_body = lobby.read(4 * 1024 * 1024)
                        print("Lobby status:", lobby.status)
                        print("Lobby bytes:", len(lobby_body))
                        (dest / "lobby_response.bin").write_bytes(lobby_body)
        except Exception as exc:
            print("Entry fetch failed:", type(exc).__name__)
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
