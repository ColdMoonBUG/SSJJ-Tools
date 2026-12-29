# -*- coding: utf-8 -*-
"""蓝奏云自动登录与上传脚本（支持账号密码自动获取 Cookie + 上传到指定文件夹）。

用法示例:
    # 1. 设置环境变量（避免密码写死在脚本里）
    $env:LANZOU_USER="你的蓝奏云账号"
    $env:LANZOU_PASS="your_password"

    # 2. 查看网盘文件夹列表
    python tools/lanzou_upload.py --list-folders

    # 3. 查看本体 / 安装器目录里的文件
    python tools/lanzou_upload.py --list-files main
    python tools/lanzou_upload.py --list-files install

    # 4. 上传本体 EXE 到 SSJJtool (14325385)
    python tools/lanzou_upload.py --folder main --file versions\\v2.4.0\\dist\\生死狙击工具箱.exe

    # 5. 上传安装器 EXE 到 生死狙击toolinstall (14646130)
    python tools/lanzou_upload.py --folder install --file installer\\dist\\SSJJ工具箱第三方1.0内测.exe

    # 也支持自定义上传名（例如自动带版本号）:
    python tools/lanzou_upload.py --folder main --file versions\\v2.4.0\\dist\\生死狙击工具箱.exe --remote-name 生死狙击工具箱-v2.4.0.exe
"""

from __future__ import annotations

import argparse
import gzip
import http.cookiejar
import json
import os
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from email.utils import formatdate
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "toolbox") not in sys.path:
    sys.path.insert(0, str(ROOT / "toolbox"))

import lanzou_update  # noqa: E402

LOGIN_PAGE_URL = "https://accounts.woozooo.com/accounts.php?action=login&ref=pc.woozooo.com"
LOGIN_POST_URL = "https://accounts.woozooo.com/accounts.php"
INDEX_URL = "https://pc.woozooo.com/mydisk.php?item=files&action=index"
DOUPLOAD_URL = "https://pc.woozooo.com/doupload.php"
HTML5UP_URL = "https://pc.woozooo.com/html5up.php"

FOLDER_ALIASES = {
    "root": "-1",
    "main": "14325385",     # SSJJtool (https://lyhc.lanzouc.com/s/ssjjtool)
    "ssjjtool": "14325385",
    "install": "14646130",  # 生死狙击toolinstall (https://lyhc.lanzouc.com/s/ssjjtoolinstall)
    "installer": "14646130",
    "ssjjtoolinstall": "14646130",
}

DEFAULT_COOKIE_CACHE = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "ssjj-toolbox" / "lanzou_cookies.json"


class LanzouSession:
    def __init__(self, cookie_cache: Path | None = DEFAULT_COOKIE_CACHE):
        self.cj = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cj))
        self.cookie_cache = cookie_cache

    def _set_cookie(self, domain: str, name: str, value: str, expires: int | None = None) -> None:
        self.cj.set_cookie(http.cookiejar.Cookie(
            version=0, name=name, value=value, port=None, port_specified=False,
            domain=domain, domain_specified=True, domain_initial_dot=domain.startswith("."),
            path="/", path_specified=True, secure=True,
            expires=expires or (int(time.time()) + 86400 * 7),
            discard=False, comment=None, comment_url=None, rest={}, rfc2109=False,
        ))

    def request(self, url: str, data: dict | None = None, referer: str = "",
                xhr: bool = False, timeout: int = 20) -> str:
        headers = {
            "User-Agent": lanzou_update.USER_AGENT,
            "Accept-Encoding": "gzip, identity",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        }
        if referer:
            headers["Referer"] = referer
        body = None
        if data is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            if xhr:
                headers["X-Requested-With"] = "XMLHttpRequest"
            body = urllib.parse.urlencode(data).encode("utf-8")
        host = urllib.parse.urlsplit(url).hostname or ""
        text = ""
        for _ in range(3):
            req = urllib.request.Request(url, data=body, headers=headers)
            with self.opener.open(req, timeout=timeout) as resp:
                raw = resp.read(500_000)
                if raw[:2] == b"\x1f\x8b" or "gzip" in (resp.headers.get("Content-Encoding") or "").lower():
                    try:
                        raw = gzip.decompress(raw)
                    except OSError:
                        pass
                text = raw.decode("utf-8", "replace")
            acw = lanzou_update._acw_cookie(text)
            if acw and len(text) < 20000:
                self._set_cookie(host, "acw_sc__v2", acw, int(time.time()) + 1800)
                continue
            return text
        return text

    def save_cookies(self) -> None:
        if not self.cookie_cache:
            return
        self.cookie_cache.parent.mkdir(parents=True, exist_ok=True)
        items = [
            {"domain": c.domain, "name": c.name, "value": c.value, "expires": c.expires}
            for c in self.cj
            if c.name in ("ylogin", "ylogins", "phpdisk_info", "lanzou_ifo", "PHPSESSID", "uag", "acw_sc__v2")
        ]
        self.cookie_cache.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")

    def load_cookies(self) -> bool:
        if not self.cookie_cache or not self.cookie_cache.is_file():
            return False
        try:
            items = json.loads(self.cookie_cache.read_text(encoding="utf-8"))
        except Exception:
            return False
        loaded = False
        for it in items:
            if isinstance(it, dict) and it.get("name") and it.get("value") and it.get("domain"):
                self._set_cookie(it["domain"], it["name"], it["value"], it.get("expires"))
                loaded = True
        return loaded

    def is_logged_in(self) -> bool:
        try:
            raw = self.request(DOUPLOAD_URL, {"task": "47", "folder_id": "-1"}, referer=INDEX_URL, xhr=True)
            res = json.loads(raw)
            return str(res.get("zt")) == "1"
        except Exception:
            return False

    def login(self, username: str, password: str) -> None:
        if not username or not password:
            raise RuntimeError("缺少蓝奏云账号或密码（请传 --user / --password 或设置 LANZOU_USER / LANZOU_PASS）")
        self.request(LOGIN_PAGE_URL)
        raw = self.request(
            LOGIN_POST_URL,
            {"task": "uselogin", "username": username, "password": password, "ref": "pc.woozooo.com"},
            referer=LOGIN_PAGE_URL,
            xhr=True,
        )
        res = json.loads(raw)
        if str(res.get("zt")) != "1" or not res.get("msgs"):
            raise RuntimeError("蓝奏云登录失败：%s" % (res.get("msgs") or raw[:200]))
        self.request(str(res["msgs"]), referer=LOGIN_PAGE_URL)
        self.request(INDEX_URL, referer="https://pc.woozooo.com/")
        if not self.is_logged_in():
            raise RuntimeError("登录后校验会话失败，请检查账号密码或是否触发风控")
        self.save_cookies()

    def cookie_header(self, host: str = "pc.woozooo.com") -> str:
        pairs = {}
        for c in self.cj:
            dom = c.domain.lstrip(".").lower()
            if host.lower() == dom or host.lower().endswith("." + dom):
                pairs[c.name] = c.value
        return "; ".join(f"{k}={v}" for k, v in pairs.items())

    def list_folders(self, parent_id: str = "-1") -> list[dict]:
        raw = self.request(DOUPLOAD_URL, {"task": "47", "folder_id": str(parent_id)}, referer=INDEX_URL, xhr=True)
        res = json.loads(raw)
        if str(res.get("zt")) != "1":
            raise RuntimeError("获取文件夹失败：%s" % (res.get("info") or raw[:200]))
        return [x for x in (res.get("text") or []) if isinstance(x, dict)]

    def list_files(self, folder_id: str, page: int = 1) -> list[dict]:
        raw = self.request(
            DOUPLOAD_URL,
            {"task": "5", "folder_id": str(folder_id), "pg": str(page)},
            referer=INDEX_URL,
            xhr=True,
        )
        res = json.loads(raw)
        if str(res.get("zt")) not in ("1", "2"):
            raise RuntimeError("获取文件列表失败：%s" % (res.get("info") or raw[:200]))
        return [x for x in (res.get("text") or []) if isinstance(x, dict)]

    def upload_file(self, file_path: Path, folder_id: str, remote_name: str = "") -> dict:
        if not file_path.is_file():
            raise RuntimeError(f"找不到待上传文件：{file_path}")
        size = file_path.stat().st_size
        if size > 100 * 1024 * 1024:
            raise RuntimeError(f"文件超过当前蓝奏云单文件 100MB 限制：{size / 1048576:.2f} MB")
        upload_name = remote_name.strip() or file_path.name
        # 刷新一次 pc.woozooo.com 挑战 Cookie
        self.request(INDEX_URL, referer="https://pc.woozooo.com/")
        cookie_str = self.cookie_header("pc.woozooo.com")
        if "phpdisk_info=" not in cookie_str or "ylogin=" not in cookie_str:
            raise RuntimeError("Cookie 缺少 ylogin / phpdisk_info，请重新登录")

        cmd = [
            "curl.exe", "-sS", "--fail-with-body",
            "-X", "POST",
            "-A", lanzou_update.USER_AGENT,
            "-H", f"Referer: {INDEX_URL}",
            "-H", f"Cookie: {cookie_str}",
            "-H", "Origin: https://pc.woozooo.com",
            "-F", "task=1",
            "-F", "vie=2",
            "-F", "ve=2",
            "-F", "id=WU_FILE_0",
            "-F", f"name={upload_name}",
            "-F", "type=application/octet-stream",
            "-F", f"lastModifiedDate={formatdate(file_path.stat().st_mtime, usegmt=False)}",
            "-F", f"size={size}",
            "-F", f"folder_id_bb_n={folder_id}",
            "-F", f"upload_file=@{file_path};filename={upload_name}",
            HTML5UP_URL,
        ]
        print(f"[*] 正在上传 {file_path.name} ({size / 1048576:.2f} MB) -> folder_id={folder_id} (远端名: {upload_name})")
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        body = (proc.stdout or "").strip()
        if proc.returncode != 0:
            raise RuntimeError(f"curl 上传失败 (rc={proc.returncode}): {proc.stderr or body[:300]}")
        try:
            res = json.loads(body)
        except ValueError as exc:
            raise RuntimeError(f"上传接口返回非 JSON：{body[:300]}") from exc
        if str(res.get("zt")) != "1":
            raise RuntimeError(f"蓝奏云拒绝上传：{res.get('info') or body[:300]}")
        return res


def _resolve_folder_id(value: str) -> str:
    key = value.strip().lower()
    if key in FOLDER_ALIASES:
        return FOLDER_ALIASES[key]
    if value.strip().lstrip("-").isdigit():
        return value.strip()
    raise RuntimeError(f"未知文件夹别名：{value}（可用 main / install / root 或数字 folder_id）")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="蓝奏云自动登录与上传工具")
    parser.add_argument("--user", default=os.environ.get("LANZOU_USER", ""), help="蓝奏云账号（或环境变量 LANZOU_USER）")
    parser.add_argument("--password", default=os.environ.get("LANZOU_PASS", ""), help="蓝奏云密码（或环境变量 LANZOU_PASS）")
    parser.add_argument("--force-login", action="store_true", help="忽略本地 Cookie 缓存，强制重新登录")
    parser.add_argument("--no-cache", action="store_true", help="不读写本地 Cookie 缓存")
    parser.add_argument("--list-folders", action="store_true", help="列出网盘根目录文件夹")
    parser.add_argument("--list-files", metavar="FOLDER", help="列出指定文件夹下的文件（main / install / folder_id）")
    parser.add_argument("--folder", default="main", help="上传目标文件夹（main / install / folder_id）")
    parser.add_argument("--file", type=Path, help="要上传的本地文件路径")
    parser.add_argument("--remote-name", default="", help="上传到蓝奏云后的文件名（可选）")
    args = parser.parse_args(argv)

    sess = LanzouSession(cookie_cache=None if args.no_cache else DEFAULT_COOKIE_CACHE)
    authed = False
    if not args.force_login and sess.load_cookies():
        authed = sess.is_logged_in()
        if authed:
            print("[OK] 已复用本地缓存 Cookie")
    if not authed:
        print("[*] 正在通过账号密码登录蓝奏云获取 Cookie…")
        sess.login(args.user, args.password)
        print("[OK] 登录成功，已获取 ylogin / phpdisk_info")

    if args.list_folders:
        folders = sess.list_folders()
        for f in folders:
            print(f"  {f.get('fol_id'):>10} | {f.get('name')} | {f.get('folder_des', '')}")
        if not args.list_files and not args.file:
            return 0

    if args.list_files:
        fid = _resolve_folder_id(args.list_files)
        files = sess.list_files(fid)
        print(f"[OK] folder_id={fid} 共 {len(files)} 个文件:")
        for it in files:
            print(f"  {it.get('id'):>10} | {it.get('name_all') or it.get('name')} | {it.get('size')} | {it.get('time')}")
        if not args.file:
            return 0

    if args.file:
        fid = _resolve_folder_id(args.folder)
        res = sess.upload_file(args.file, fid, remote_name=args.remote_name)
        print("[OK] 上传成功：", json.dumps(res, ensure_ascii=False))
        return 0

    if not args.list_folders and not args.list_files:
        parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
