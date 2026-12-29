# -*- coding: utf-8 -*-
"""Check Lanzou releases; retain legacy GitHub download helpers for compatibility."""
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import os
import re
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

try:
    import lanzou_update
except ModuleNotFoundError:
    from toolbox import lanzou_update

APP_VERSION = "2.4.1"
GITHUB_OWNER = "ColdMoonBUG"
GITHUB_REPO = "SSJJ-Tools"
RELEASES_API = "https://api.github.com/repos/%s/%s/releases/latest" % (GITHUB_OWNER, GITHUB_REPO)
RELEASES_PAGE = "https://github.com/%s/%s/releases" % (GITHUB_OWNER, GITHUB_REPO)
RELEASES_LATEST_WEB = "https://github.com/%s/%s/releases/latest" % (GITHUB_OWNER, GITHUB_REPO)
UA = "SSJJ-Toolbox/%s" % APP_VERSION

CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008
PYI_STRIP_ENV = (
    "_PYI_APPLICATION_HOME_DIR",
    "_PYI_PARENT_PROCESS_LEVEL",
    "_PYI_SPLASH_IPC",
    "_PYI_ARCHIVE_FILE",
    "_MEIPASS",
    "_MEIPASS2",
)
LAST_DOWNLOAD_META = {}

# 中国大陆专属 GitHub Release 加速镜像列表（默认只走国内加速，测速选最快）
CHINA_DOWNLOAD_MIRRORS = [
    ("国内加速1 · gh-proxy.org", "https://gh-proxy.org/"),
    ("国内加速2 · gh.catmak.name", "https://gh.catmak.name/"),
    ("香港加速 · hk.gh-proxy.org", "https://hk.gh-proxy.org/"),
    ("国内加速3 · gh-proxy.com", "https://gh-proxy.com/"),
]
# 仅在所有国内镜像均不可达时作为最后兜底
DOWNLOAD_MIRRORS = CHINA_DOWNLOAD_MIRRORS + [
    ("GitHub 直连（兜底）", ""),
]


class _DownloadCancelled(Exception):
    pass


class _IntegrityError(RuntimeError):
    pass


def parse_version(text):
    """把 'v1.1.4' / '生死狙击工具箱-1.1.4.exe' 解析成整数元组 (1, 1, 4)。"""
    m = re.search(r"(\d+(?:\.\d+){1,3})", str(text or ""))
    if not m:
        return (0,)
    try:
        return tuple(int(x) for x in m.group(1).split("."))
    except ValueError:
        return (0,)


def is_newer(remote_ver, current_ver=None):
    if current_ver is None:
        current_ver = APP_VERSION
    rv = parse_version(remote_ver)
    cv = parse_version(current_ver)
    n = max(len(rv), len(cv))
    rv = rv + (0,) * (n - len(rv))
    cv = cv + (0,) * (n - len(cv))
    return rv > cv


def extract_sha256(text):
    """从 Release 正文中提取 SHA256（支持中英文冒号与 Markdown 反引号）。"""
    m = re.search(r"SHA256[：:\s`*]+([0-9A-Fa-f]{64})", str(text or ""), re.IGNORECASE)
    return m.group(1).upper() if m else ""


def build_mirror_urls(url, mirrors=None):
    """根据原始 GitHub 下载链接构造有序候选镜像列表 [(mirror_name, candidate_url), ...]。"""
    raw = str(url or "").strip()
    if not raw:
        return []
    m_list = DOWNLOAD_MIRRORS if mirrors is None else list(mirrors)
    is_gh = raw.lower().startswith("https://github.com/") or raw.lower().startswith("http://github.com/")
    out = []
    seen = set()
    for name, prefix in m_list:
        if prefix and is_gh:
            cand = prefix.rstrip("/") + "/" + raw
        else:
            cand = raw
        if cand not in seen:
            seen.add(cand)
            out.append((name, cand))
    return out


def _curl_get(url, headers=None, timeout=12):
    """通过 Windows 自带 curl.exe 发起 GET，返回 (http_code, text_body, err_msg)。"""
    cmd = [
        "curl.exe", "-sS", "-L",
        "--connect-timeout", str(min(8, max(3, int(timeout)))),
        "--max-time", str(max(4, int(timeout))),
        "-A", UA,
        "-w", "\n%{http_code}",
    ]
    for k, v in (headers or {}).items():
        cmd += ["-H", "%s: %s" % (k, v)]
    cmd.append(url)
    try:
        r = subprocess.run(
            cmd,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            creationflags=CREATE_NO_WINDOW,
        )
    except Exception as e:
        return 0, "", str(e)
    if r.returncode != 0:
        return 0, "", (r.stderr.strip() or ("curl 退出码 %d" % r.returncode))
    body, _, code_str = r.stdout.rpartition("\n")
    code = int(code_str.strip()) if code_str.strip().isdigit() else 0
    return code, body, ""


def _http_get_json(url, timeout=12):
    """优先 curl.exe（兼容 Windows Schannel 与系统代理），失败再回退 urllib。"""
    headers = {"Accept": "application/vnd.github+json"}
    code, body, err = _curl_get(url, headers=headers, timeout=timeout)
    if code == 404:
        return {"_not_found": True}
    if code == 403:
        raise RuntimeError("GitHub API 限流（HTTP 403）")
    if 200 <= code < 300 and body.strip():
        data = json.loads(body)
        if isinstance(data, dict) and data.get("message") == "Not Found":
            return {"_not_found": True}
        return data

    # 回退 urllib
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": UA,
        },
    )
    try:
        ctx = ssl.create_default_context()
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return {"_not_found": True}
        raise RuntimeError("GitHub 接口 HTTP %d" % e.code)
    except Exception as e:
        raise RuntimeError("无法连接 GitHub（%s）" % (err or str(e) or "网络超时"))


def _pick_exe_asset(assets):
    """选择最适合热更新覆盖运行的 .exe 资产（优先便携版，排除安装程序）。"""
    exes = [a for a in (assets or [])
            if str(a.get("name") or "").lower().endswith(".exe") and a.get("browser_download_url")]
    if not exes:
        return None
    def _rank(a):
        name = str(a.get("name") or "").lower()
        is_setup = any(k in name for k in ("setup", "installer", "安装程序", "安装包"))
        is_portable = "portable" in name or "便携" in name
        # 优先 portable (2)，其次普通 exe (1)，最后 installer (0)
        kind_score = 2 if is_portable else (0 if is_setup else 1)
        return (kind_score, int(a.get("size") or 0))
    exes.sort(key=_rank, reverse=True)
    return exes[0]


def _parse_human_size(text):
    m = re.search(r"(\d+(?:\.\d+)?)\s*(KB|MB|GB|K|M|G|B)\b", str(text or ""), re.IGNORECASE)
    if not m:
        return 0
    val = float(m.group(1))
    unit = m.group(2).upper()
    mult = {"B": 1, "K": 1024, "KB": 1024,
            "M": 1024 * 1024, "MB": 1024 * 1024,
            "G": 1024 * 1024 * 1024, "GB": 1024 * 1024 * 1024}.get(unit, 1)
    return int(val * mult)


def _check_update_web_fallback(timeout=12):
    """免 API 限流通道：跟随 /releases/latest 302 取 tag，再解析 expanded_assets 页面。"""
    # 1. 获取最新 tag（国内加速镜像优先，官方直连兜底）
    tag = ""
    effective_urls = [
        p.rstrip("/") + "/" + RELEASES_LATEST_WEB for _n, p in DOWNLOAD_MIRRORS if p
    ] + [RELEASES_LATEST_WEB]
    for target in effective_urls:
        try:
            r = subprocess.run(
                [
                    "curl.exe", "-sS", "-L",
                    "--connect-timeout", str(min(6, max(3, int(timeout)))),
                    "--max-time", str(max(6, int(timeout))),
                    "-A", UA,
                    "-o", os.devnull,
                    "-w", "%{http_code} %{url_effective}",
                    target,
                ],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                creationflags=CREATE_NO_WINDOW,
            )
            if r.returncode == 0 and r.stdout.strip():
                parts = r.stdout.strip().split(" ", 1)
                eff = parts[1] if len(parts) > 1 else ""
                m = re.search(r"/releases/tag/([^/?#]+)", eff)
                if m:
                    tag = m.group(1).strip()
                    break
        except Exception:
            continue

    if not tag:
        return None

    # 2. 拉取 expanded_assets HTML 提取 .exe 资产
    exp_url = "https://github.com/%s/%s/releases/expanded_assets/%s" % (GITHUB_OWNER, GITHUB_REPO, tag)
    asset_name = ""
    asset_url = ""
    asset_size = 0
    for target in [p.rstrip("/") + "/" + exp_url for _n, p in DOWNLOAD_MIRRORS if p] + [exp_url]:
        code, html, _err = _curl_get(target, timeout=timeout)
        if not (200 <= code < 300 and html):
            continue
        hrefs = re.findall(
            r'href="(/[^"]*/releases/download/[^"]+?\.exe)"',
            html, re.IGNORECASE,
        )
        if hrefs:
            # 优先挑选便携版 exe，排除 setup/installer
            def _href_rank(h):
                hl = h.lower()
                if "portable" in hl or "便携" in hl:
                    return 2
                if any(k in hl for k in ("setup", "installer", "安装程序", "安装包")):
                    return 0
                return 1
            rel_href = sorted(hrefs, key=_href_rank, reverse=True)[0]
            asset_name = os.path.basename(rel_href)
            asset_url = "https://github.com" + rel_href
            idx = html.find(rel_href)
            if idx >= 0:
                snippet = html[idx:idx + 600]
                asset_size = _parse_human_size(snippet)
            break

    # 若 expanded_assets 未解析出具体文件名，按仓库标准命名兜底
    if not asset_url:
        ver_clean = tag.lstrip("vV")
        asset_name = "SSJJ-Toolbox-%s.exe" % ver_clean
        asset_url = "https://github.com/%s/%s/releases/download/%s/%s" % (
            GITHUB_OWNER, GITHUB_REPO, tag, asset_name
        )

    return {
        "tag_name": tag,
        "name": "生死狙击工具箱 %s" % tag,
        "body": "",
        "html_url": "https://github.com/%s/%s/releases/tag/%s" % (GITHUB_OWNER, GITHUB_REPO, tag),
        "assets": [{
            "name": asset_name,
            "size": asset_size,
            "browser_download_url": asset_url,
        }],
        "_source": "web",
    }


def check_update_github(timeout=12):
    """查询 GitHub 最新 Release（API + 免限流 Web 双通道），返回结构化字典。"""
    base = {
        "ok": False,
        "has_update": False,
        "current": APP_VERSION,
        "latest": APP_VERSION,
        "tag": "",
        "title": "",
        "notes": "",
        "asset_name": "",
        "asset_size": 0,
        "asset_sha256": "",
        "download_url": "",
        "asset_url": "",
        "html_url": RELEASES_PAGE,
        "release_url": RELEASES_PAGE,
        "source": "",
        "error": "",
    }
    rel = None
    api_err = ""
    api_candidates = [
        p.rstrip("/") + "/" + RELEASES_API for _n, p in DOWNLOAD_MIRRORS if p
    ] + [RELEASES_API]
    for api_url in api_candidates:
        try:
            got = _http_get_json(api_url, timeout=timeout)
            if isinstance(got, dict) and (got.get("_not_found") or got.get("tag_name")):
                rel = got
                break
            if isinstance(got, dict) and got.get("message"):
                api_err = "GitHub 接口返回：%s" % got.get("message")
        except Exception as e:
            api_err = str(e)

    # API 全部失败、限流或返回无 tag_name 的错误对象时，自动回退免限流 Web 通道
    if rel is None or (isinstance(rel, dict) and not rel.get("_not_found") and not rel.get("tag_name")):
        web_rel = _check_update_web_fallback(timeout=timeout)
        if web_rel is not None:
            rel = web_rel
        else:
            base["error"] = "检查更新失败：%s" % (api_err or "网络超时")
            return base

    if not isinstance(rel, dict) or rel.get("_not_found"):
        base["ok"] = True
        base["error"] = "仓库尚未发布任何 Release"
        return base

    tag = str(rel.get("tag_name") or "").strip()
    title = str(rel.get("name") or tag).strip()
    notes = str(rel.get("body") or "").strip()
    asset = _pick_exe_asset(rel.get("assets"))
    ver_str = tag.lstrip("vV") or (asset.get("name") if asset else "")
    latest_ver = ".".join(str(x) for x in parse_version(ver_str)) if parse_version(ver_str) != (0,) else tag
    dl_url = str(asset.get("browser_download_url") or "") if asset else ""
    rel_url = str(rel.get("html_url") or RELEASES_PAGE)
    sha256 = extract_sha256(notes)

    base.update({
        "ok": True,
        "has_update": is_newer(latest_ver, APP_VERSION),
        "latest": latest_ver or APP_VERSION,
        "tag": tag,
        "title": title,
        "notes": notes,
        "asset_name": str(asset.get("name") or "") if asset else "",
        "asset_size": int(asset.get("size") or 0) if asset else 0,
        "asset_sha256": sha256,
        "download_url": dl_url,
        "asset_url": dl_url,
        "html_url": rel_url,
        "release_url": rel_url,
        "source": str(rel.get("_source") or "api"),
    })
    return base


def check_update(timeout=15):
    """默认走蓝奏云会员高速直链检查更新，失败时自动兜底 GitHub Release。"""
    lz = check_update_lanzou(timeout=timeout)
    if lz.get("ok"):
        return lz
    gh = check_update_github(timeout=min(12, timeout))
    if gh.get("ok"):
        return gh
    return lz


def _is_lanzou_url(url):
    host = (urllib.parse.urlsplit(str(url or "")).hostname or "").lower()
    if not host:
        return False
    cfg_host = (urllib.parse.urlsplit(lanzou_update.FOLDER_URL).hostname or "").lower()
    return host == cfg_host or ("lanzou" in host and host.endswith(".com"))


def check_update_lanzou(timeout=15):
    """Read the newest version from the owner's Lanzou folder (backup source)."""
    base = {
        "ok": False, "has_update": False, "current": APP_VERSION,
        "latest": APP_VERSION, "tag": "", "title": "", "notes": "",
        "asset_name": "", "asset_size": 0, "asset_sha256": "",
        "download_url": "", "asset_url": "", "file_share_url": "",
        "html_url": lanzou_update.FOLDER_URL,
        "release_url": lanzou_update.FOLDER_URL,
        "source": "lanzou", "error": "",
    }
    try:
        entries = [entry for entry in lanzou_update.list_folder(timeout=timeout)
                   if entry["name"].lower().endswith(".exe") and
                   parse_version(entry["name"]) != (0,)]
    except Exception as exc:
        base["error"] = "检查蓝奏云更新失败：%s" % exc
        return base
    if not entries:
        base["error"] = "蓝奏云目录中没有带版本号的 EXE"
        return base
    latest = max(entries, key=lambda entry: parse_version(entry["name"]))
    version = ".".join(str(x) for x in parse_version(latest["name"]))
    base.update({
        "ok": True, "has_update": is_newer(version, APP_VERSION),
        "latest": version, "tag": "v" + version,
        "title": latest["name"], "asset_name": latest["name"],
        "asset_size": _parse_human_size(latest.get("size")),
        "file_share_url": latest["url"], "asset_url": latest["url"],
    })
    return base


def list_update_files(timeout=15):
    """列出蓝奏云备用更新目录中的全部文件。"""
    try:
        files = lanzou_update.list_folder(timeout=timeout)
        return {"ok": True, "files": files, "error": ""}
    except Exception as exc:
        return {"ok": False, "files": [], "error": str(exc)}


def update_open_url(info=None):
    """Resolve a fresh file link when clicked; fall back to the share page."""
    fresh = check_update_lanzou()
    info = fresh if fresh.get("file_share_url") else (info or {})
    share = str(info.get("file_share_url") or "")
    if not share:
        return lanzou_update.FOLDER_URL, "已打开蓝奏云目录；如需密码请输入 %s" % lanzou_update.FOLDER_PASSWORD
    try:
        return lanzou_update.resolve_file_url(share), "已打开蓝奏云更新链接；如需验证请按网页提示操作"
    except Exception:
        return share, "直链暂不可用，已打开文件页"


def _resolve_target_dir():
    """返回 (target_dir: Path, is_fallback_appdata: bool)。"""
    if getattr(sys, "frozen", False):
        cand = Path(sys.executable).resolve().parent
        try:
            probe = cand / ".ssjj_update_probe"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            return cand, False
        except Exception:
            pass
    local = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "ssjj-toolbox" / "updates"
    local.mkdir(parents=True, exist_ok=True)
    return local, True


def _writable_target_dir():
    target_dir, _fallback = _resolve_target_dir()
    return target_dir


def _clean_spawn_env():
    """剥离 PyInstaller 单文件临时目录环境变量，防止拉起的新版 exe 误复用旧 _MEI 目录而静默崩溃。"""
    env = os.environ.copy()
    for k in list(env.keys()):
        ku = k.upper()
        if k in PYI_STRIP_ENV or ku.startswith("_PYI_") or ku.startswith("_MEIPASS"):
            env.pop(k, None)
    return env


def _probe_single_mirror(name, url, timeout=5.0, probe_bytes=65535):
    """发 Range 测速请求（默认 64KB）测量延迟与真实下载速度，返回 (ok, elapsed_sec, bps, name, url)。"""
    t0 = time.monotonic()
    cmd = [
        "curl.exe", "-sS", "-L", "--fail",
        "--range", "0-%d" % max(1023, int(probe_bytes)),
        "--connect-timeout", str(min(3, max(1, int(timeout)))),
        "--max-time", str(max(3, int(timeout))),
        "-A", UA,
        "-o", os.devnull,
        "-w", "%{http_code} %{size_download} %{speed_download}",
        url,
    ]
    try:
        r = subprocess.run(
            cmd,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            creationflags=CREATE_NO_WINDOW,
        )
        parts = (r.stdout or "").strip().split()
        code = int(parts[0]) if parts and parts[0].isdigit() else 0
        speed_bps = float(parts[2]) if len(parts) >= 3 else 0.0
        dt = max(0.001, time.monotonic() - t0)
        if r.returncode == 0 and code in (200, 206):
            return True, dt, speed_bps, name, url
    except Exception:
        pass
    return False, 999.0, 0.0, name, url


def probe_mirrors(candidates, timeout=5.0, cancel_event=None, return_stats=False):
    """并发测速全部候选国内加速线路，按真实速度/延迟排序。

    return_stats=False: 返回 [(name, url), ...]（兼容旧调用）
    return_stats=True:  返回 (ordered_pairs, stats_list)
    """
    stats = []
    if len(candidates) <= 1 or (cancel_event is not None and cancel_event.is_set()):
        if return_stats:
            return list(candidates), stats
        return list(candidates)
    ok_list = []
    failed_list = []
    with ThreadPoolExecutor(max_workers=len(candidates)) as ex:
        futs = {ex.submit(_probe_single_mirror, name, url, timeout): (idx, name, url)
                for idx, (name, url) in enumerate(candidates)}
        for fut in as_completed(futs):
            idx, name, url = futs[fut]
            try:
                res = fut.result()
                if len(res) == 5:
                    ok, dt, bps, _n, _u = res
                else:
                    # 兼容单元测试 mock 返回 4 元组 (ok, dt, name, url)
                    ok, dt, _n, _u = res
                    bps = (1024.0 / dt) if (ok and dt > 0) else 0.0
            except Exception:
                ok, dt, bps = False, 999.0, 0.0
            stats.append({
                "name": name,
                "url": url,
                "ok": bool(ok),
                "latency_ms": int(round(dt * 1000)) if ok else -1,
                "speed_bps": float(bps) if ok else 0.0,
            })
            if ok:
                # 优先按真实带宽降序，其次按延迟升序
                ok_list.append((-bps, dt, idx, name, url))
            else:
                failed_list.append((idx, name, url))
    ok_list.sort()
    failed_list.sort(key=lambda x: x[0])
    stats.sort(key=lambda s: (0 if s["ok"] else 1, -s["speed_bps"], s["latency_ms"] if s["ok"] else 999999))
    ordered = [(n, u) for _nb, _dt, _i, n, u in ok_list] + [(n, u) for _i, n, u in failed_list]
    if return_stats:
        return ordered, stats
    return ordered


def probe_release_mirrors(download_url, timeout=5.0):
    """对外测速接口：仅测中国专属加速镜像，返回排序后的 stats 列表。"""
    candidates = build_mirror_urls(download_url, mirrors=CHINA_DOWNLOAD_MIRRORS)
    _ordered, stats = probe_mirrors(candidates, timeout=timeout, return_stats=True)
    return stats


def _emit_status(progress_cb, status_cb, got, total, speed=0.0, eta=-1.0,
                 mirror="", stage="downloading", extra=None):
    if progress_cb:
        try:
            progress_cb(got, total)
        except Exception:
            pass
    if status_cb:
        pct = min(100, int(got * 100 / total)) if total > 0 else 0
        payload = {
            "pct": pct,
            "got": int(got or 0),
            "total": int(total or 0),
            "speed": float(speed or 0.0),
            "eta": float(eta if eta is not None else -1.0),
            "mirror": str(mirror or ""),
            "stage": str(stage or "downloading"),
        }
        if isinstance(extra, dict):
            payload.update(extra)
        try:
            status_cb(payload)
        except Exception:
            pass


def _download_via_curl(url, tmp_path, mirror_name, expected_size=0,
                       progress_cb=None, status_cb=None, cancel_event=None,
                       referer="", user_agent=""):
    """使用 Popen(curl.exe -C -) 断点续传下载，每 0.15s 轮询文件大小计算实时速度与 ETA。"""
    cmd = [
        "curl.exe", "-sS", "-L", "--fail",
        "-C", "-",
        "--connect-timeout", "10",
        "--speed-limit", "10240",
        "--speed-time", "20",
        "-A", user_agent or UA,
    ]
    if referer:
        cmd += ["-H", "Referer: " + referer]
    cmd += [
        "-o", str(tmp_path),
        url,
    ]
    start_sz = tmp_path.stat().st_size if tmp_path.is_file() else 0
    _emit_status(progress_cb, status_cb, start_sz, expected_size, 0.0, -1.0, mirror_name, "downloading")

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        creationflags=CREATE_NO_WINDOW,
    )
    samples = [(time.monotonic(), start_sz)]
    try:
        while proc.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                try:
                    proc.terminate()
                    proc.wait(timeout=2)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
                raise _DownloadCancelled("用户取消下载")
            time.sleep(0.15)
            now = time.monotonic()
            got = tmp_path.stat().st_size if tmp_path.is_file() else 0
            samples.append((now, got))
            # 保留近 1.5s 采样窗口计算平滑速度
            while len(samples) > 2 and (now - samples[0][0]) > 1.5:
                samples.pop(0)
            dt = now - samples[0][0]
            dg = max(0, got - samples[0][1])
            speed = (dg / dt) if dt > 0.05 else 0.0
            eta = ((expected_size - got) / speed) if (expected_size > got and speed > 1.0) else -1.0
            _emit_status(progress_cb, status_cb, got, expected_size, speed, eta, mirror_name, "downloading")
    except _DownloadCancelled:
        raise
    finally:
        stderr_bytes = b""
        if proc.stderr is not None:
            try:
                stderr_bytes = proc.stderr.read() or b""
            except Exception:
                pass
            try:
                proc.stderr.close()
            except Exception:
                pass

    rc = proc.returncode
    got = tmp_path.stat().st_size if tmp_path.is_file() else 0
    if rc != 0:
        err_text = stderr_bytes.decode("utf-8", "replace").strip()
        raise RuntimeError("%s 下载中断：%s" % (mirror_name, err_text or ("curl 退出码 %d" % rc)))
    _emit_status(progress_cb, status_cb, got, expected_size or got, 0.0, 0.0, mirror_name, "verifying")


def _file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def _verify_downloaded_exe(tmp_path, expected_size=0, expected_sha256=""):
    """严格校验下载产物：精确大小 + >=1MB + MZ 头 + 可选 SHA256。"""
    sz = tmp_path.stat().st_size if tmp_path.is_file() else 0
    if expected_size > 0 and sz != expected_size:
        raise _IntegrityError("文件大小不完整（实得 %d / 期望 %d 字节）" % (sz, expected_size))
    if sz < 1024 * 1024:
        raise _IntegrityError("下载的文件过小（%d 字节），可能不完整" % sz)
    with open(tmp_path, "rb") as f:
        magic = f.read(2)
    if magic != b"MZ":
        raise _IntegrityError("下载的文件不是有效的 Windows 可执行程序")
    want_sha = str(expected_sha256 or "").strip().upper()
    if want_sha and len(want_sha) == 64:
        actual_sha = _file_sha256(tmp_path)
        if actual_sha != want_sha:
            raise _IntegrityError("SHA256 校验不匹配（实得 %s... / 期望 %s...）" % (actual_sha[:12], want_sha[:12]))


def _write_replace_script(staged_path, final_path, same_as_running):
    """生成 UTF-8 BOM PowerShell 替换启动脚本：清理 _PYI_*，等待旧子/父 PID 退出，落盘日志并在失败时打开所在目录兜底。"""
    fd, ps1_path = tempfile.mkstemp(prefix="ssjj_update_", suffix=".ps1")
    os.close(fd)
    old_pid = os.getpid()
    wait_pids = [old_pid]
    if getattr(sys, "frozen", False):
        try:
            ppid = os.getppid()
            if ppid and ppid != old_pid:
                wait_pids.append(ppid)
        except Exception:
            pass

    log_dir = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "ssjj-toolbox"
    log_path = log_dir / "update_launch.log"
    launch_path = final_path if same_as_running else staged_path
    work_dir = str(Path(launch_path).resolve().parent)

    def _ps_quote(s):
        return "'" + str(s).replace("'", "''") + "'"

    staged_q = _ps_quote(staged_path)
    final_q = _ps_quote(final_path)
    work_q = _ps_quote(work_dir)
    log_dir_q = _ps_quote(log_dir)
    log_q = _ps_quote(log_path)
    pids_expr = "@(" + ", ".join(str(p) for p in wait_pids) + ")"

    lines = [
        "Remove-Item Env:_PYI_* -ErrorAction SilentlyContinue",
        "Remove-Item Env:_MEIPASS* -ErrorAction SilentlyContinue",
        "$logDir = %s" % log_dir_q,
        "$logFile = %s" % log_q,
        "New-Item -ItemType Directory -Path $logDir -Force -ErrorAction SilentlyContinue | Out-Null",
        "function Write-UpdLog([string]$msg) {",
        "    $ts = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'",
        "    try { Add-Content -LiteralPath $logFile -Value \"$ts  $msg\" -Encoding UTF8 } catch {}",
        "}",
        "$waitPids = %s" % pids_expr,
        "$staged = %s" % staged_q,
        "$target = %s" % final_q,
        "$workDir = %s" % work_q,
        "Write-UpdLog \"start same_as_running=%s waitPids=$($waitPids -join ',') staged=$staged target=$target\"" % (
            "true" if same_as_running else "false"
        ),
        "for ($i = 0; $i -lt 60; $i++) {",
        "    $alive = @()",
        "    foreach ($pidItem in $waitPids) {",
        "        if (Get-Process -Id $pidItem -ErrorAction SilentlyContinue) { $alive += $pidItem }",
        "    }",
        "    if ($alive.Count -eq 0) { break }",
        "    Start-Sleep -Milliseconds 500",
        "}",
        "Write-UpdLog \"wait_done elapsed_ticks=$i\"",
    ]
    if same_as_running:
        lines += [
            "$moved = $false",
            "for ($j = 0; $j -lt 15; $j++) {",
            "    try {",
            "        Move-Item -LiteralPath $staged -Destination $target -Force -ErrorAction Stop",
            "        $moved = $true",
            "        Write-UpdLog \"move_ok attempt=$($j + 1)\"",
            "        break",
            "    } catch {",
            "        Write-UpdLog \"move_retry attempt=$($j + 1) err=$($_.Exception.Message)\"",
            "        Start-Sleep -Milliseconds 300",
            "    }",
            "}",
            "$launchExe = if ($moved -or (Test-Path -LiteralPath $target)) { $target } else { $staged }",
        ]
    else:
        lines += [
            "$launchExe = $staged",
        ]
    lines += [
        "$launched = $false",
        "if (Test-Path -LiteralPath $launchExe) {",
        "    try {",
        "        $p = Start-Process -FilePath $launchExe -WorkingDirectory $workDir -PassThru -ErrorAction Stop",
        "        $launched = $true",
        "        Write-UpdLog \"launch_ok pid=$($p.Id) exe=$launchExe\"",
        "    } catch {",
        "        Write-UpdLog \"launch_fail exe=$launchExe err=$($_.Exception.Message)\"",
        "    }",
        "} else {",
        "    Write-UpdLog \"launch_missing exe=$launchExe\"",
        "}",
        "if (-not $launched) {",
        "    try {",
        "        if (Test-Path -LiteralPath $launchExe) {",
        "            Start-Process -FilePath 'explorer.exe' -ArgumentList @(\"/select,$launchExe\") -ErrorAction SilentlyContinue",
        "        } elseif (Test-Path -LiteralPath $workDir) {",
        "            Start-Process -FilePath 'explorer.exe' -ArgumentList @($workDir) -ErrorAction SilentlyContinue",
        "        }",
        "        Write-UpdLog \"fallback_explorer_opened\"",
        "    } catch {}",
        "}",
        "Remove-Item -LiteralPath $PSCommandPath -Force -ErrorAction SilentlyContinue",
    ]
    Path(ps1_path).write_text("\r\n".join(lines) + "\r\n", encoding="utf-8-sig")
    return ps1_path


def download_update(download_url, asset_name, expected_size=0, progress_cb=None,
                    cancel_event=None, status_cb=None, expected_sha256="", in_place=True,
                    source=""):
    """蓝奏云会员直链 / GitHub 国内多镜像测速 + 断点续传下载新版 .exe 并严格校验。"""
    if not download_url:
        return False, "该 Release 未附带 .exe 安装包", "", ""
    safe_name = os.path.basename(asset_name or "生死狙击工具箱-new.exe")
    if not safe_name.lower().endswith(".exe"):
        safe_name += ".exe"

    target_dir = _writable_target_dir()
    is_fallback = False
    if getattr(sys, "frozen", False):
        try:
            exe_parent = Path(sys.executable).resolve().parent
            is_fallback = os.path.normcase(str(Path(target_dir).resolve())) != os.path.normcase(str(exe_parent))
        except Exception:
            is_fallback = False
    else:
        is_fallback = True
    tmp_path = target_dir / (safe_name + ".downloading")
    final_path = (
        Path(os.path.abspath(sys.executable))
        if (in_place and getattr(sys, "frozen", False) and not is_fallback)
        else (target_dir / safe_name)
    )

    same_as_running = (
        getattr(sys, "frozen", False)
        and os.path.normcase(str(final_path)) == os.path.normcase(os.path.abspath(sys.executable))
    )
    save_mode = "replace" if same_as_running else ("fallback_appdata" if is_fallback else "side_by_side")
    staged_path = (target_dir / (safe_name + ".new")) if same_as_running else final_path

    is_lanzou = (str(source or "").lower() == "lanzou") or _is_lanzou_url(download_url)
    verify_size = 0 if is_lanzou else expected_size
    if is_lanzou:
        # 蓝奏云直链有效期短，下载前实时解析；如首条失败则重解析重试一次
        ordered = []
        probe_stats = []
    else:
        # 1. 先并发测速所有中国专属加速镜像，选择最快线路；全部不可达时再追加 GitHub 直连兜底
        cn_candidates = build_mirror_urls(download_url, mirrors=CHINA_DOWNLOAD_MIRRORS)
        _emit_status(progress_cb, status_cb, 0, expected_size, 0.0, -1.0, "国内多线路测速中", "probing")
        probe_res = probe_mirrors(cn_candidates, timeout=5.0, cancel_event=cancel_event, return_stats=True)
        if isinstance(probe_res, tuple) and len(probe_res) == 2:
            ordered, probe_stats = probe_res
        else:
            ordered, probe_stats = list(probe_res), []
        if probe_stats:
            _emit_status(
                progress_cb, status_cb, 0, expected_size, 0.0, -1.0,
                ordered[0][0] if ordered else "", "probed",
                extra={"probe_stats": probe_stats},
            )
        # 末尾追加直连兜底（仅当所有国内镜像都下载失败时才用到）
        direct_pairs = [p for p in build_mirror_urls(download_url, mirrors=[("GitHub 直连（兜底）", "")])
                        if p[1] not in {u for _n, u in ordered}]
        ordered = list(ordered) + direct_pairs

    if cancel_event is not None and cancel_event.is_set():
        return False, "已取消下载", "", ""

    # 若已有残留 .downloading 且超过期望大小（明显错乱），先清理
    if tmp_path.is_file() and expected_size > 0 and not is_lanzou:
        try:
            if tmp_path.stat().st_size > expected_size:
                tmp_path.unlink()
        except OSError:
            pass

    # 2. 按测速顺序依次尝试下载，网络中断保留 .downloading 走 -C - 断点续传；仅校验损坏时清理重下
    errors = []
    used_mirror = ""
    success = False
    if is_lanzou:
        for attempt in range(1, 3):
            if cancel_event is not None and cancel_event.is_set():
                return False, "已取消下载", "", ""
            label = "蓝奏云高速直链" if attempt == 1 else "蓝奏云高速直链（重试）"
            _emit_status(progress_cb, status_cb, 0, expected_size, 0.0, -1.0, "正在解析蓝奏云直链", "probing")
            try:
                direct_url = lanzou_update.resolve_file_url(download_url)
                _download_via_curl(
                    direct_url, tmp_path, label,
                    expected_size=expected_size,
                    progress_cb=progress_cb,
                    status_cb=status_cb,
                    cancel_event=cancel_event,
                    referer=download_url,
                    user_agent=lanzou_update.USER_AGENT,
                )
                _verify_downloaded_exe(tmp_path, expected_size=verify_size, expected_sha256=expected_sha256)
                os.replace(str(tmp_path), str(staged_path))
                used_mirror = label
                success = True
                break
            except _DownloadCancelled:
                return False, "已取消下载", "", ""
            except _IntegrityError as e:
                errors.append("%s: %s" % (label, e))
                try:
                    if tmp_path.exists():
                        tmp_path.unlink()
                except OSError:
                    pass
            except Exception as e:
                errors.append("%s: %s" % (label, e))
        ordered_count = 2
    else:
        ordered_count = len(ordered)
        for mirror_name, cand_url in ordered:
            if cancel_event is not None and cancel_event.is_set():
                return False, "已取消下载", "", ""
            try:
                _download_via_curl(
                    cand_url, tmp_path, mirror_name,
                    expected_size=expected_size,
                    progress_cb=progress_cb,
                    status_cb=status_cb,
                    cancel_event=cancel_event,
                )
                _verify_downloaded_exe(tmp_path, expected_size=verify_size, expected_sha256=expected_sha256)
                os.replace(str(tmp_path), str(staged_path))
                used_mirror = mirror_name
                success = True
                break
            except _DownloadCancelled:
                return False, "已取消下载", "", ""
            except _IntegrityError as e:
                errors.append("%s: %s" % (mirror_name, e))
                try:
                    if tmp_path.exists():
                        tmp_path.unlink()
                except OSError:
                    pass
            except Exception as e:
                errors.append("%s: %s" % (mirror_name, e))
                # 保留 .downloading 供下一条线路 -C - 断点续传；但若文件小于 1KB 且非 MZ（可能是错误 HTML），清理
                try:
                    if tmp_path.is_file():
                        sz_now = tmp_path.stat().st_size
                        if 0 < sz_now < 4096:
                            with open(tmp_path, "rb") as f:
                                if f.read(2) != b"MZ":
                                    tmp_path.unlink()
                except OSError:
                    pass

    if not success:
        detail = "；".join(errors[-2:]) if errors else "所有下载线路均失败"
        return False, "下载失败（已尝试 %d 条线路）：%s" % (ordered_count, detail), "", ""

    final_sz = staged_path.stat().st_size if staged_path.is_file() else expected_size
    script_path = ""
    if getattr(sys, "frozen", False):
        cur_exe = os.path.abspath(sys.executable)
        script_path = _write_replace_script(staged_path, cur_exe if same_as_running else final_path, same_as_running)

    LAST_DOWNLOAD_META.clear()
    LAST_DOWNLOAD_META.update({
        "saved_path": str(final_path),
        "save_mode": save_mode,
        "mirror": used_mirror,
        "script_path": script_path,
    })
    _emit_status(
        progress_cb, status_cb, final_sz, expected_size or final_sz,
        0.0, 0.0, used_mirror, "done",
        extra={"saved_path": str(final_path), "save_mode": save_mode},
    )

    mode_desc = {
        "replace": "重启后覆盖当前程序",
        "side_by_side": "已保存到当前目录",
        "fallback_appdata": "当前目录不可写，已保存到 AppData 更新目录",
    }.get(save_mode, "已保存")
    return True, "新版已通过 %s 下载完成（%s）：%s" % (used_mirror, mode_desc, final_path), str(final_path), script_path


def launch_update_script(script_path):
    if not script_path or not os.path.isfile(script_path):
        return False
    clean_env = _clean_spawn_env()
    if str(script_path).lower().endswith(".ps1"):
        subprocess.Popen(
            [
                "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                "-WindowStyle", "Hidden", "-File", script_path,
            ],
            creationflags=CREATE_NO_WINDOW | DETACHED_PROCESS,
            close_fds=True,
            env=clean_env,
        )
        return True
    subprocess.Popen(
        ["cmd.exe", "/c", script_path],
        creationflags=CREATE_NO_WINDOW | DETACHED_PROCESS,
        close_fds=True,
        env=clean_env,
    )
    return True
