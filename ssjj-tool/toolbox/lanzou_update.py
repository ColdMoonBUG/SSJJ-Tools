"""Read a password-protected Lanzou folder and resolve its newest file on demand.

The folder and file request flow follows 5ime/Lanzou_API. Download URLs are
short lived, so callers must resolve them when the user clicks Open Update.
"""

import html
import gzip
import http.cookiejar
import json
import re
import time
import urllib.parse
import urllib.error
import urllib.request


FOLDER_URL = "https://lyhc.lanzouc.com/s/ssjjtool"
FOLDER_PASSWORD = ""
INSTALLER_FOLDER_URL = "https://lyhc.lanzouc.com/s/ssjjtoolinstall"
INSTALLER_FOLDER_PASSWORD = ""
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
    base_headers = {"User-Agent": USER_AGENT,
                    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                    "Accept-Encoding": "gzip, identity"}
    if referer:
        base_headers["Referer"] = referer
    body_bytes = None
    if data is not None:
        base_headers["Content-Type"] = "application/x-www-form-urlencoded"
        body_bytes = urllib.parse.urlencode(data).encode("utf-8")
    acw_cookie = ""
    text = ""
    for _ in range(3):
        headers = dict(base_headers)
        if acw_cookie:
            headers["Cookie"] = "acw_sc__v2=" + acw_cookie
        request = urllib.request.Request(url, data=body_bytes, headers=headers)
        try:
            with opener.open(request, timeout=timeout) as response:
                raw = response.read(1_000_000)
                if raw[:2] == b"\x1f\x8b" or "gzip" in (response.headers.get("Content-Encoding") or "").lower():
                    try:
                        raw = gzip.decompress(raw)
                    except OSError:
                        pass
                text = raw.decode("utf-8", "replace")
        except Exception as exc:
            raise LanzouError("无法连接蓝奏云：%s" % exc) from exc
        cookie = _acw_cookie(text)
        if cookie and cookie != acw_cookie and len(text) < 20000:
            acw_cookie = cookie
            continue
        return text
    return text


def _same_host_url(base, path):
    url = urllib.parse.urljoin(base, path)
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname != urllib.parse.urlsplit(base).hostname:
        raise LanzouError("蓝奏云返回了非预期文件地址")
    return url


def _folder_fields(page, password=None):
    fid = _required(r"filemoreajax\.php\?file=(\d+)", page, "文件夹编号")
    t_var = _required(r"'t'\s*:\s*(\w+)", page, "文件夹令牌")
    k_var = _required(r"'k'\s*:\s*(\w+)", page, "文件夹校验码")
    t = _required(r"var\s+" + re.escape(t_var) + r"\s*=\s*'([^']+)'", page, "文件夹令牌值")
    k = _required(r"var\s+" + re.escape(k_var) + r"\s*=\s*'([^']+)'", page, "文件夹校验值")
    uid = _required(r"'uid'\s*:\s*'?(\d+)'?", page, "用户编号")
    puid = re.search(r"'puid'\s*:\s*'([^']*)'", page)
    lx = re.search(r"'lx'\s*:\s*(\d+)", page)
    pwd = FOLDER_PASSWORD if password is None else str(password)
    fields = {"lx": lx.group(1) if lx else "2", "fid": fid, "uid": uid,
              "pg": "1", "rep": "0", "t": t, "k": k, "up": "1", "ls": "1",
              "pwd": pwd}
    if puid:
        fields["puid"] = puid.group(1)
    return fid, fields


def list_folder(timeout=15, folder_url=None, password=None):
    """Return file entries (newest page first) from a share folder."""
    base_url = str(folder_url or FOLDER_URL)
    opener = _opener()
    page = _read(opener, base_url, timeout=timeout)
    fid, fields = _folder_fields(page, password=password)
    endpoint = _same_host_url(base_url, "/filemoreajax.php?file=" + fid)
    files = []
    for page_number in range(1, 11):
        fields["pg"] = str(page_number)
        raw = _read(opener, endpoint, fields, base_url, timeout)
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
                files.append({"name": name, "url": _same_host_url(base_url, "/" + ident.lstrip("/")),
                              "size": str(item.get("size") or ""), "time": str(item.get("time") or "")})
        if len(entries) < 50:
            break
    return files


def list_installer_folder(timeout=15):
    """Return file entries from the dedicated installer share folder."""
    return list_folder(timeout=timeout, folder_url=INSTALLER_FOLDER_URL,
                       password=INSTALLER_FOLDER_PASSWORD)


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


def _solve_confirm_page(opener, page_url, html_text, acw_cookie, timeout):
    """Handle Lanzou's 'down_r(el)' ajax.php confirmation page (requires ~2s wait + XHR header)."""
    fm = re.search(r"'file'\s*:\s*'([^']+)'", html_text)
    sm = re.search(r"'sign'\s*:\s*'([^']+)'", html_text)
    if not fm or not sm or "ajax.php" not in html_text:
        return ""
    time.sleep(2.2)
    ajax_url = urllib.parse.urljoin(page_url, "ajax.php")
    data = urllib.parse.urlencode({"file": fm.group(1), "el": "2", "sign": sm.group(1)}).encode("utf-8")
    headers = {
        "User-Agent": USER_AGENT,
        "Referer": page_url,
        "Content-Type": "application/x-www-form-urlencoded",
        "X-Requested-With": "XMLHttpRequest",
        "Accept-Encoding": "gzip, identity",
    }
    if acw_cookie:
        headers["Cookie"] = "acw_sc__v2=" + acw_cookie
    try:
        response = opener.open(urllib.request.Request(ajax_url, data=data, headers=headers), timeout=timeout)
        with response:
            raw = response.read(16000)
            if raw[:2] == b"\x1f\x8b":
                raw = gzip.decompress(raw)
            res = json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        return ""
    target = str(res.get("url") or "")
    parsed = urllib.parse.urlsplit(target)
    return target if (str(res.get("zt")) == "1" and parsed.scheme == "https" and parsed.hostname) else ""


def _final_redirect(direct, referer, timeout):
    """Follow redirects and solve acw_sc__v2 / ajax.php confirm page without downloading the EXE."""
    opener = urllib.request.build_opener(_NoRedirect())
    cookie = ""
    for _ in range(3):
        headers = {"User-Agent": USER_AGENT, "Referer": referer,
                   "Accept-Encoding": "gzip, identity"}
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
            body = response.read(16000)
            if body[:2] == b"\x1f\x8b":
                try:
                    body = gzip.decompress(body)
                except OSError:
                    return ""
            html_text = body.decode("utf-8", "replace")
            new_cookie = _acw_cookie(html_text)
            if new_cookie:
                cookie = new_cookie
                continue
            confirmed = _solve_confirm_page(opener, direct, html_text, cookie, timeout)
            if confirmed:
                return confirmed
            return ""
    return ""
