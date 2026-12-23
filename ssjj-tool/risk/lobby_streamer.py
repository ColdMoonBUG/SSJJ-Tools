"""Prepare a version-checked, standalone experimental streamer lobby.

This is deliberately a preparation API: it does not update paras.dat, start
the game, or claim the experimental AIR code has passed runtime testing.
"""
import bz2
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

import swf_fps


_BASE_SHA256 = "52bc2fbb3150c2b0dc194c51aabe4d15953137eddd8ac52eff3a251a8af321ce"
_TEMPLATE_SHA256 = "591237d015ca324c9c634ab29d89b79e47660171417918907a2fd6723b3b9a92"
_PLACEHOLDER = b"C:\\__SSJJ_STREAMER_CONFIG__|" + b"~" * 512
CONFIG_ENDPOINT = "http://cdn.4399ssjj.com/__ssjj_streamer_config__.json"
_DATA_DIR = Path(__file__).resolve().parent / "data"
_DELTA = _DATA_DIR / "lobby_streamer_50e06a54_report.bsdiff"

# 兼容历史与不同区服同步节奏的大厅版本，防止缓存或延迟更新区服失效
_LEGACY_TARGETS = {
    # 2026-12-17 (Lobby_74dce453ed9f8ff02c9953a0d1f0d908.swf, 如 s4)
    "3525adee1a5f983193850ef83bab1595e6b5b22483d2203a2801c433e6db9c77": (
        "22596343f146a294c66e00f40d807bac5cc0213a6761ffef7f375bcfccdf7830",
        _DATA_DIR / "lobby_streamer_74dce453_report.bsdiff",
    ),
    # 2026-12-14 (Lobby_9cb12ebb9fd9ad56456b88274b842abb.swf)
    "93fab375304d9567a6b5f275779406914b301b23558bf330de2356ef2928f5ba": (
        "c449a98a8f9521a78d0dbe48e349c772c234f0e90ab42bd86517872f2ae0a549",
        _DATA_DIR / "lobby_streamer_9cb12ebb_report.bsdiff",
    ),
    # 早期基线 (Lobby_233fffe94db6bd2338e9e2c5c230889d.swf)
    "eccd118a33474dc495104d416493b21b42e8ab69c141d062b5097b60678adef3": (
        "4104bf3cc2ac51c64d75fb6c5e9256a4b1de94ab6319f1e2f3f80e44ccc9ee5b",
        _DATA_DIR / "lobby_streamer_eccd118a_report.bsdiff",
    ),
}


def _lookup_target(body_sha256):
    if body_sha256 == _BASE_SHA256:
        return _TEMPLATE_SHA256, _DELTA
    return _LEGACY_TARGETS.get(body_sha256)


def _known_template_hashes():
    hashes = {_TEMPLATE_SHA256}
    for tpl_hash, _delta_path in _LEGACY_TARGETS.values():
        hashes.add(tpl_hash)
    return hashes


def _template_hash_for_source(source):
    try:
        body, _sig = swf_fps.decode(Path(source).read_bytes())
        hit = _lookup_target(hashlib.sha256(body).hexdigest())
        if hit:
            return hit[0]
    except Exception:
        pass
    return _TEMPLATE_SHA256


_SUPPORT_CACHE = {}


def is_supported_lobby(source):
    """检查指定大厅 SWF 是否受直播补丁支持（或本身已是已补丁版本）。"""
    p = Path(source)
    try:
        st = p.stat()
    except OSError:
        return False, "missing"
    if not p.is_file():
        return False, "missing"
    cache_key = (str(p), st.st_mtime_ns, st.st_size)
    cached = _SUPPORT_CACHE.get(cache_key)
    if cached is not None:
        return cached
    try:
        body, _sig = swf_fps.decode(p.read_bytes())
    except Exception:
        result = (False, "invalid-swf")
        _SUPPORT_CACHE[cache_key] = result
        return result
    digest = hashlib.sha256(body).hexdigest()
    if _lookup_target(digest) is not None:
        result = (True, "supported")
    elif CONFIG_ENDPOINT.encode("ascii") in body:
        result = (True, "already-patched")
    else:
        result = (False, "unsupported:" + digest[:12])
    _SUPPORT_CACHE[cache_key] = result
    return result


def read_config_payload(config_path):
    """Return the local streamer config JSON bytes, or {} if absent/unreadable."""
    try:
        data = _read_json(config_path)
        if isinstance(data, dict):
            return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    except (OSError, ValueError, TypeError):
        pass
    return b"{}"


def _number(data):
    if len(data) != 8:
        raise ValueError("补丁整数不完整")
    value = int.from_bytes(data, "little") & ((1 << 63) - 1)
    return -value if data[7] & 0x80 else value


def _apply_delta(old, patch):
    """Apply BSDIFF40 data, including ranges outside the original file."""
    if len(patch) < 32 or patch[:8] != b"BSDIFF40":
        raise ValueError("大厅实验补丁格式错误")
    control_size = _number(patch[8:16])
    diff_size = _number(patch[16:24])
    new_size = _number(patch[24:32])
    if (min(control_size, diff_size, new_size) < 0 or new_size > 64 * 1024 * 1024
            or 32 + control_size + diff_size > len(patch)):
        raise ValueError("大厅实验补丁长度错误")
    try:
        control = bz2.decompress(patch[32:32 + control_size])
        diff = bz2.decompress(patch[32 + control_size:32 + control_size + diff_size])
        extra = bz2.decompress(patch[32 + control_size + diff_size:])
    except (OSError, EOFError) as exc:
        raise ValueError("大厅实验补丁解压失败") from exc
    out = bytearray()
    oldpos = cpos = dpos = epos = 0
    while len(out) < new_size:
        if cpos + 24 > len(control):
            raise ValueError("大厅实验补丁控制数据不完整")
        x = _number(control[cpos:cpos + 8])
        y = _number(control[cpos + 8:cpos + 16])
        z = _number(control[cpos + 16:cpos + 24])
        cpos += 24
        if (x < 0 or y < 0 or x + y == 0 or len(out) + x + y > new_size
                or dpos + x > len(diff) or epos + y > len(extra)):
            raise ValueError("大厅实验补丁控制数据错误")
        part = diff[dpos:dpos + x]
        if oldpos >= 0 and oldpos + x <= len(old) and not any(part):
            out.extend(old[oldpos:oldpos + x])
        else:
            block = bytearray(part)
            start, end = max(0, -oldpos), min(x, len(old) - oldpos)
            for i in range(start, max(start, end)):
                block[i] = (block[i] + old[oldpos + i]) & 255
            out.extend(block)
        out.extend(extra[epos:epos + y])
        dpos += x
        epos += y
        oldpos += x + z
    return bytes(out)


def prepare_variant(source, output_dir, config_path):
    """Build an isolated variant for the known lobby; return its path."""
    source, output_dir = Path(source), Path(output_dir)
    config_path = Path(config_path)
    if not config_path.is_absolute():
        raise ValueError("直播配置路径必须为绝对路径")
    config_bytes = str(config_path).encode("utf-8")
    if b"|" in config_bytes or b"\x00" in config_bytes or len(config_bytes) >= len(_PLACEHOLDER):
        raise ValueError("直播配置路径过长或包含不支持的字符")

    blob = source.read_bytes()
    body, signature = swf_fps.decode(blob)
    target = _lookup_target(hashlib.sha256(body).hexdigest())
    if target is None:
        raise ValueError("大厅版本不匹配，未生成直播实验版")
    expected_template_sha256, delta_path = target
    template = _apply_delta(body, delta_path.read_bytes())
    if hashlib.sha256(template).hexdigest() != expected_template_sha256:
        raise ValueError("直播实验补丁校验失败")
    endpoint_bytes = CONFIG_ENDPOINT.encode("ascii")
    if template.count(_PLACEHOLDER) == 1:
        replacement = endpoint_bytes + b"|" + b"~" * (len(_PLACEHOLDER) - len(endpoint_bytes) - 1)
        patched = template.replace(_PLACEHOLDER, replacement, 1)
    elif template.count(endpoint_bytes) == 1:
        patched = template
    else:
        raise ValueError("直播配置入口校验失败")
    props = blob[12:17] if signature == "ZWS" else None
    result = swf_fps.encode(patched, signature.encode(), blob[3], props)
    checked, _ = swf_fps.decode(result)
    if checked != patched:
        raise ValueError("大厅实验文件校验失败")
    name = "Lobby_%s.swf" % hashlib.md5(result).hexdigest()
    destination = output_dir / name
    if destination.resolve() == source.resolve():
        raise ValueError("实验文件不能覆盖源大厅")
    output_dir.mkdir(parents=True, exist_ok=True)
    try:
        with destination.open("xb") as handle:
            handle.write(result)
    except FileExistsError:
        if destination.read_bytes() != result:
            raise ValueError("同名大厅文件内容不一致")
    return destination


def _read_json(path):
    path = Path(path)
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _write_json(path, data, bom=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".streamer-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8-sig" if bom else "utf-8",
                       newline="\n") as handle:
            json.dump(data, handle, ensure_ascii=False, separators=(",", ":"))
        os.replace(temporary, path)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def install(paras_path, cache_dir, manifest_path, config_path):
    """Prepare an experimental lobby without changing the game's parameters."""
    paras_path, cache_dir, manifest_path = map(Path, (paras_path, cache_dir, manifest_path))
    paras = _read_json(paras_path)
    current = paras.get("lobbyFileName")
    if not isinstance(current, str) or not current or current != os.path.basename(current):
        raise ValueError("paras.dat 没有有效的大厅文件名")
    if manifest_path.exists():
        manifest = _read_json(manifest_path)
        if current in (manifest.get("variant"), manifest.get("original"), manifest.get("previous_variant")):
            if manifest.get("config_path") != str(Path(config_path)):
                raise ValueError("实验大厅使用的配置路径已变化，请先恢复大厅")
            original_name = manifest.get("original")
            if not isinstance(original_name, str) or original_name != os.path.basename(original_name):
                raise ValueError("实验大厅原文件名无效")
            expected_tpl = _template_hash_for_source(cache_dir / original_name)
            if (manifest.get("template_sha256") != expected_tpl
                    or manifest.get("config_endpoint") != CONFIG_ENDPOINT):
                variant = prepare_variant(cache_dir / original_name, cache_dir, config_path)
                if (_read_json(paras_path).get("lobbyFileName") != current
                        or _read_json(manifest_path) != manifest):
                    raise ValueError("构建期间大厅配置发生变化，请重试")
                new_manifest = dict(manifest, variant=variant.name,
                                    template_sha256=expected_tpl,
                                    config_endpoint=CONFIG_ENDPOINT)
                if current != original_name:
                    new_manifest["previous_variant"] = current
                _write_json(manifest_path, new_manifest)
                return {"original": original_name, "variant": variant.name, "already_active": False}
            variant_name = manifest["variant"]
            if not re.fullmatch(r"Lobby_[0-9a-f]{32}\.swf", variant_name):
                raise ValueError("实验大厅文件名无效")
            variant_file = cache_dir / variant_name
            expected = "Lobby_%s.swf" % hashlib.md5(variant_file.read_bytes()).hexdigest()
            if variant_name != expected:
                raise ValueError("实验大厅文件校验失败，请先恢复大厅")
            return {"original": manifest["original"], "variant": variant_name, "already_active": True}
        # 官方大厅已随版本更新为新文件（paras.dat 不再指向上一版或其实验变体）时，
        # 自动按当前官方大厅重新生成补丁，避免旧记录卡死升级。
        original = cache_dir / current
        variant = prepare_variant(original, cache_dir, config_path)
        if _read_json(paras_path).get("lobbyFileName") != current:
            raise ValueError("构建期间大厅配置发生变化，请重试")
        new_manifest = {
            "original": current,
            "variant": variant.name,
            "config_path": str(Path(config_path)),
            "template_sha256": _template_hash_for_source(original),
            "config_endpoint": CONFIG_ENDPOINT,
        }
        _write_json(manifest_path, new_manifest)
        return {"original": current, "variant": variant.name, "already_active": False}
    original = cache_dir / current
    variant = prepare_variant(original, cache_dir, config_path)
    if _read_json(paras_path).get("lobbyFileName") != current:
        raise ValueError("构建期间大厅配置发生变化，请重试")
    manifest = {"original": current, "variant": variant.name, "config_path": str(Path(config_path)),
                "template_sha256": _template_hash_for_source(original), "config_endpoint": CONFIG_ENDPOINT}
    _write_json(manifest_path, manifest)
    return {"original": current, "variant": variant.name, "already_active": False}


_BOOTSTRAP_PATH = re.compile(r"^/s[0-9]+/lobby_truly\.php$", re.IGNORECASE)
_LOBBY_NAME = re.compile(r"^Lobby_[0-9a-f]{32}\.swf$")
_BOOTSTRAP_FIELD = re.compile(
    rb"""(?i)(?:\b|%22)lobbyFileName(?:\\?["']|%22)?\s*"""
    rb"""(?::|=|%3a)\s*(?:\\?["']|%22)(Lobby_[0-9a-f]{32}\.swf)"""
)


def _prepare_bootstrap_variant(original, manifest_path, cache_dir, config_path,
                               fetch_source=None):
    """Rebuild a missing/stale display variant for the lobby named by login."""
    cache_dir, manifest_path = Path(cache_dir), Path(manifest_path)
    source = cache_dir / original
    if not source.is_file():
        if fetch_source is None:
            return "source-missing"
        data = fetch_source(original)
        if (not isinstance(data, bytes) or len(data) > 16 * 1024 * 1024
                or hashlib.md5(data).hexdigest() != original[6:-4]):
            return "invalid-source"
        cache_dir.mkdir(parents=True, exist_ok=True)
        try:
            with source.open("xb") as handle:
                handle.write(data)
        except FileExistsError:
            pass
    variant = prepare_variant(source, cache_dir, config_path)
    manifest = {"original": original, "variant": variant.name,
                "config_path": str(Path(config_path)),
                "template_sha256": _template_hash_for_source(source),
                "config_endpoint": CONFIG_ENDPOINT}
    _write_json(manifest_path, manifest)
    return "prepared"


def rewrite_bootstrap(path, body, headers, manifest_path, cache_dir, config_path,
                      fetch_source=None):
    """Replace one unambiguous lobby filename in the login page, or leave it intact."""
    if not _BOOTSTRAP_PATH.fullmatch(path.split("?", 1)[0]):
        return body, "not-target"
    try:
        cfg = _read_json(config_path)
        if not cfg.get("enabled") or not cfg.get("lobby_overlay", True):
            return body, "disabled"
        if any(k.lower() == "content-encoding" and v.lower().strip() not in ("", "identity")
               for k, v in headers):
            return body, "encoded-response"
        matches = list(_BOOTSTRAP_FIELD.finditer(body))
        if len(matches) != 1:
            return body, "field-count-%d" % len(matches)
        advertised = matches[0].group(1).decode("ascii")
        try:
            manifest = _read_json(manifest_path)
        except FileNotFoundError:
            manifest = {}
        if (manifest.get("original") != advertised
                or manifest.get("config_path") != str(Path(config_path))
                or manifest.get("template_sha256") not in _known_template_hashes()
                or manifest.get("config_endpoint") != CONFIG_ENDPOINT
                or not isinstance(manifest.get("variant"), str)
                or not (Path(cache_dir) / manifest["variant"]).is_file()):
            state = _prepare_bootstrap_variant(
                advertised, manifest_path, cache_dir, config_path, fetch_source)
            if state != "prepared":
                return body, state
            manifest = _read_json(manifest_path)
        original, variant = manifest["original"], manifest["variant"]
        if (not isinstance(original, str) or not _LOBBY_NAME.fullmatch(original)
                or not isinstance(variant, str) or not _LOBBY_NAME.fullmatch(variant)
                or manifest.get("config_path") != str(Path(config_path))):
            return body, "invalid-record"
        data = (Path(cache_dir) / variant).read_bytes()
        if hashlib.md5(data).hexdigest() != variant[6:-4]:
            return body, "invalid-variant"
        start, end = matches[0].span(1)
        return body[:start] + variant.encode("ascii") + body[end:], "rewritten"
    except (OSError, ValueError, TypeError, KeyError):
        return body, "unavailable"


def restore(paras_path, manifest_path):
    """Restore only if paras.dat still names the experiment we installed."""
    paras_path, manifest_path = Path(paras_path), Path(manifest_path)
    if not manifest_path.exists():
        return False
    manifest = _read_json(manifest_path)
    original, variant = manifest.get("original"), manifest.get("variant")
    if not all(isinstance(x, str) and x and x == os.path.basename(x) for x in (original, variant)):
        raise ValueError("实验大厅恢复记录无效")
    paras = _read_json(paras_path)
    current = paras.get("lobbyFileName")
    previous = manifest.get("previous_variant")
    if previous is not None and (not isinstance(previous, str) or not previous
                                 or previous != os.path.basename(previous)):
        raise ValueError("实验大厅恢复记录无效")
    if current == variant or (previous is not None and current == previous):
        bom = paras_path.read_bytes().startswith(b"\xef\xbb\xbf")
        paras["lobbyFileName"] = original
        _write_json(paras_path, paras, bom=bom)
    elif current != original:
        raise ValueError("大厅文件已被其他操作修改，未覆盖当前设置")
    manifest_path.unlink()
    return True
