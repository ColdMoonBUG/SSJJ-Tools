"""Read a password-protected Lanzou folder and resolve its newest file on demand.

The folder and file request flow follows 5ime/Lanzou_API. Download URLs are
short lived, so callers must resolve them when the user clicks Open Update.
"""

import html
import gzip
import http.cookiejar
import json
import re
import urllib.parse
import urllib.error
import urllib.request


FOLDER_URL = "https://lyhc.lanzouc.com/b0umplw4f"
FOLDER_PASSWORD = "75ne"
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
              "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36")


class LanzouError(RuntimeError):
    pass


def _required(pattern, content, label):
    match = re.search(pattern, content, re.I | re.S)
    if not match:
        raise LanzouError("蓝奏云页面缺少%s，请稍后重试" % label)
    return match.group(1)


def _opener():
    return urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def _read(opener, url, data=None, referer="", timeout=15):
    headers = {"User-Agent": USER_AGENT,
               "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"}
    if referer:
        headers["Referer"] = referer
    if data is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        data = urllib.parse.urlencode(data).encode("utf-8")
    request = urllib.request.Request(url, data=data, headers=headers)
    try:
        with opener.open(request, timeout=timeout) as response:
            return response.read(1_000_000).decode("utf-8", "replace")
    except Exception as exc:
        raise LanzouError("无法连接蓝奏云：%s" % exc) from exc


def _same_host_url(base, path):
    url = urllib.parse.urljoin(base, path)
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname != urllib.parse.urlsplit(base).hostname:
        raise LanzouError("蓝奏云返回了非预期文件地址")
    return url


def _folder_fields(page):
    fid = _required(r"filemoreajax\.php\?file=(\d+)", page, "文件夹编号")
    t_var = _required(r"'t'\s*:\s*(\w+)", page, "文件夹令牌")
    k_var = _required(r"'k'\s*:\s*(\w+)", page, "文件夹校验码")
    t = _required(r"var\s+" + re.escape(t_var) + r"\s*=\s*'([^']+)'", page, "文件夹令牌值")
    k = _required(r"var\s+" + re.escape(k_var) + r"\s*=\s*'([^']+)'", page, "文件夹校验值")
    uid = _required(r"'uid'\s*:\s*'?(\d+)'?", page, "用户编号")
    puid = re.search(r"'puid'\s*:\s*'([^']*)'", page)
    lx = re.search(r"'lx'\s*:\s*(\d+)", page)
    fields = {"lx": lx.group(1) if lx else "2", "fid": fid, "uid": uid,
              "pg": "1", "rep": "0", "t": t, "k": k, "up": "1", "ls": "1",
              "pwd": FOLDER_PASSWORD}
    if puid:
        fields["puid"] = puid.group(1)
    return fid, fields


def list_folder(timeout=15):
    """Return file entries (newest page first) from the configured share folder."""
    opener = _opener()
    page = _read(opener, FOLDER_URL, timeout=timeout)
    fid, fields = _folder_fields(page)
    endpoint = _same_host_url(FOLDER_URL, "/filemoreajax.php?file=" + fid)
    files = []
    for page_number in range(1, 11):
        fields["pg"] = str(page_number)
        raw = _read(opener, endpoint, fields, FOLDER_URL, timeout)
        try:
            result = json.loads(raw)
        except ValueError as exc:
            raise LanzouError("蓝奏云文件列表不是有效 JSON") from exc
        if str(result.get("zt")) == "2":
            break
        if str(result.get("zt")) != "1":
            raise LanzouError("蓝奏云文件列表获取失败：%s" % (result.get("info") or result.get("msg") or "未知错误"))
        entries = result.get("text") or []
        for item in entries:
            if not isinstance(item, dict) or str(item.get("t")) == "1":
                continue
            ident = str(item.get("id") or item.get("id_") or "")
            name = html.unescape(re.sub(r"<[^>]+>", "", str(item.get("name_all") or item.get("name") or ""))).strip()
            if ident and name:
                files.append({"name": name, "url": _same_host_url(FOLDER_URL, "/" + ident.lstrip("/")),
                              "size": str(item.get("size") or ""), "time": str(item.get("time") or "")})
        if len(entries) < 50:
            break
    return files


def resolve_file_url(share_url, timeout=15):
    """Resolve one file share to a fresh direct download URL."""
    share_url = _same_host_url(FOLDER_URL, share_url)
    opener = _opener()
    page = _read(opener, share_url, timeout=timeout)
    iframe = _required(r'<iframe[^>]+src="([^"]+)"', page, "文件下载页")
    iframe_url = _same_host_url(FOLDER_URL, iframe)
    frame = _read(opener, iframe_url, referer=share_url, timeout=timeout)
    sign = _required(r"var\s+wp_sign\s*=\s*'([^']+)'", frame, "下载签名")
    signs = _required(r"var\s+ajaxdata\s*=\s*'([^']+)'", frame, "下载校验码")
    api = _required(r"url\s*:\s*'(/ajax(?:file|m)s?\.php\?file=\d+)'", frame, "下载接口")
    websign = re.search(r"'websign'\s*:\s*'([^']*)'", frame)
    payload = {"action": "downprocess", "websignkey": signs, "signs": signs,
               "sign": sign, "websign": websign.group(1) if websign else "2",
               "kd": "1", "ves": "1"}
    raw = _read(opener, _same_host_url(FOLDER_URL, api), payload, iframe_url, timeout)
    try:
        result = json.loads(raw)
    except ValueError as exc:
        raise LanzouError("蓝奏云下载接口不是有效 JSON") from exc
    if str(result.get("zt")) != "1" or not result.get("dom") or not result.get("url"):
        raise LanzouError("蓝奏云直链获取失败：%s" % (result.get("inf") or result.get("info") or "未知错误"))
    direct = str(result["dom"]).rstrip("/") + "/file/" + str(result["url"])
    parsed = urllib.parse.urlsplit(direct)
    if parsed.scheme != "https" or not parsed.hostname:
        raise LanzouError("蓝奏云返回了无效下载地址")
    return _final_redirect(direct, share_url, timeout) or direct


def _acw_cookie(page):
    """Translate the acw_sc__v2 challenge used by the referenced parser."""
    match = re.search(r"arg1='([0-9A-F]{40})'", page)
    if not match:
        return ""
    box = (15, 35, 29, 24, 33, 16, 1, 38, 10, 9, 19, 31, 40, 27, 22, 23,
           25, 13, 6, 11, 39, 18, 20, 8, 14, 21, 32, 26, 2, 30, 7, 4,
           17, 5, 3, 28, 34, 37, 12, 36)
    key = "3000176000856006061501533003690027800375"
    source = match.group(1)
    shuffled = "".join(source[pos - 1] for pos in box)
    return "".join("%02x" % (int(shuffled[i:i + 2], 16) ^ int(key[i:i + 2], 16))
                   for i in range(0, 40, 2))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


def _final_redirect(direct, referer, timeout):
    """Follow only the first redirect; never download the executable here."""
    opener = urllib.request.build_opener(_NoRedirect())
    cookie = ""
    for _ in range(3):
        headers = {"User-Agent": USER_AGENT, "Referer": referer,
                   "Accept-Encoding": "identity"}
        if cookie:
            headers["Cookie"] = "acw_sc__v2=" + cookie
        request = urllib.request.Request(direct, headers=headers)
        try:
            response = opener.open(request, timeout=timeout)
        except urllib.error.HTTPError as exc:
            response = exc
        except Exception:
            return ""
        with response:
            if 300 <= response.status < 400:
                target = urllib.parse.urljoin(direct, response.headers.get("Location") or "")
                parsed = urllib.parse.urlsplit(target)
                return target if parsed.scheme == "https" and parsed.hostname else ""
            if "text/html" not in response.headers.get("Content-Type", ""):
                return direct
            body = response.read(10000)
            if body[:2] == b"\x1f\x8b":
                try:
                    body = gzip.decompress(body)
                except OSError:
                    return ""
            cookie = _acw_cookie(body.decode("utf-8", "replace"))
            if not cookie:
                return ""
    return ""
