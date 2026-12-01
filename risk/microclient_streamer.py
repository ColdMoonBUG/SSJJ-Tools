"""Replace only the MicroClient game window's local account/server caption.

The login values and launch parameters are never changed. A byte-for-byte copy
of the original skin is retained for a guarded restore.
"""
import base64
import hashlib
import html
import json
import os
import re
import tempfile
from pathlib import Path


_CAPTION = re.compile(rb'<Label\b(?=[^>]*\bname="lblUserName")[^>]*/>', re.DOTALL)


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _atomic(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temp = tempfile.mkstemp(prefix=".streamer-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
        os.replace(temp, path)
    finally:
        try:
            os.unlink(temp)
        except FileNotFoundError:
            pass


def _read_record(record_path, target):
    record_path = Path(record_path)
    if not record_path.exists():
        return None
    record = json.loads(record_path.read_text(encoding="utf-8"))
    if record.get("target") != str(Path(target).resolve()):
        raise ValueError("微端显示恢复记录属于其他安装目录")
    original = base64.b64decode(record["original"], validate=True)
    if _sha(original) != record.get("original_sha256"):
        raise ValueError("微端显示恢复记录校验失败")
    return record, original


def _md5(data):
    return hashlib.md5(data).hexdigest().encode("ascii")


def _manifest_paths(game_dir):
    micro_dir = Path(game_dir) / "MicroClient64"
    version = (micro_dir / "patch_version.conf").read_text(encoding="ascii").strip()
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+){3}", version):
        raise ValueError("微端版本号格式异常")
    manifest = micro_dir / "md5cache" / (version + ".md5.list")
    return manifest, Path(str(manifest) + ".md5")


def _manifest_variant(original, original_xml, patched_xml):
    entry = re.compile(rb"(?m)^(skin\\zh-CN\\GameBoxFrame\.xml,)([0-9a-fA-F]{32})(\r?)$")
    matches = list(entry.finditer(original))
    if len(matches) != 1 or matches[0].group(2).lower() != _md5(original_xml):
        raise ValueError("微端校验清单与原始窗口布局不匹配")
    match = matches[0]
    return (original[:match.start(2)] + _md5(patched_xml) + original[match.end(2):])


def _record_bytes(record, key, path):
    if record.get(key + "_path") != str(path.resolve()):
        raise ValueError("微端校验恢复记录属于其他版本或安装目录")
    original = base64.b64decode(record[key + "_original"], validate=True)
    if _sha(original) != record.get(key + "_original_sha256"):
        raise ValueError("微端校验恢复记录校验失败")
    return original


def _variant(original, fake_name, fake_server):
    matches = list(_CAPTION.finditer(original))
    if len(matches) != 1:
        raise ValueError("微端窗口布局与预期版本不一致")
    name = str(fake_name or "神秘玩家").strip() or "神秘玩家"
    server = str(fake_server or "").strip().strip("[]")
    if len(server) >= 2 and server[0] in "联电双" and server[1:] in tuple(str(i) for i in range(1, 11)):
        server = server[0] + "一二三四五六七八九十"[int(server[1:]) - 1]
    if len(server) == 2 and server[0] in "联电双" and server[1] in "一二三四五六七八九十":
        server = {"联": "联通", "电": "电信", "双": "双线"}[server[0]] + server[1] + "区"
    caption = name + ("  " + server if server else "")
    safe = html.escape(caption, quote=True).encode("utf-8")
    old = matches[0].group()
    hidden = old
    for attribute in (b'width="0"', b'height="0"'):
        key = attribute.split(b"=", 1)[0]
        hidden = re.sub(rb'\b' + key + rb'="[^"]*"', attribute, hidden, count=1)
    if b'visible="' in hidden:
        hidden = re.sub(rb'\bvisible="[^"]*"', b'visible="false"', hidden, count=1)
    else:
        hidden = hidden[:-2] + b' visible="false"/>'
    shown = (b'<Label name="streamerDisplayLabel" width="300" height="18" '
             b'padding="10,9,0,0" align="left" tooltip="" text="' + safe +
             b'" textcolor="#FFffffff" endellipsis="true" font="0"/>')
    return original[:matches[0].start()] + hidden + b'\n\t\t\t\t' + shown + original[matches[0].end():]


def install(game_dir, record_path, fake_name, fake_server):
    target = Path(game_dir) / "MicroClient64" / "skin" / "zh-CN" / "GameBoxFrame.xml"
    if not target.is_file():
        raise FileNotFoundError("未找到微端游戏窗口布局：%s" % target)
    current = target.read_bytes()
    previous = _read_record(record_path, target)
    manifest, digest = _manifest_paths(game_dir)
    current_manifest, current_digest = manifest.read_bytes(), digest.read_bytes()
    if previous:
        record, original = previous
        if _sha(current) not in (record["applied_sha256"], record["original_sha256"]):
            raise ValueError("微端窗口布局已被其他更新改动，未覆盖")
        if "manifest_path" in record:
            original_manifest = _record_bytes(record, "manifest", manifest)
            original_digest = _record_bytes(record, "digest", digest)
            if _sha(current_manifest) not in (record["manifest_applied_sha256"], record["manifest_original_sha256"]):
                raise ValueError("微端校验清单已被其他更新改动，未覆盖")
            if _sha(current_digest) not in (record["digest_applied_sha256"], record["digest_original_sha256"]):
                raise ValueError("微端校验摘要已被其他更新改动，未覆盖")
        else:
            # Upgrade a record written by older toolbox versions.
            if current_digest.strip().lower() != _md5(current_manifest):
                raise ValueError("微端现有校验清单的摘要不匹配")
            entry = re.compile(rb"(?m)^(skin\\zh-CN\\GameBoxFrame\.xml,)([0-9a-fA-F]{32})(\r?)$")
            matches = list(entry.finditer(current_manifest))
            if len(matches) != 1:
                raise ValueError("微端校验清单没有唯一的窗口布局条目")
            match = matches[0]
            original_manifest = (current_manifest[:match.start(2)] + _md5(original)
                                 + current_manifest[match.end(2):])
            original_digest = _md5(original_manifest)
    else:
        original = current
        original_manifest, original_digest = current_manifest, current_digest
    if original_digest.strip().lower() != _md5(original_manifest):
        raise ValueError("微端原始校验清单的摘要不匹配")
    patched = _variant(original, fake_name, fake_server)
    patched_manifest = _manifest_variant(original_manifest, original, patched)
    patched_digest = _md5(patched_manifest)
    if (current, current_manifest, current_digest) == (patched, patched_manifest, patched_digest):
        return False
    record = {
        "target": str(target.resolve()),
        "original": base64.b64encode(original).decode("ascii"),
        "original_sha256": _sha(original),
        "applied_sha256": _sha(patched),
        "manifest_path": str(manifest.resolve()),
        "manifest_original": base64.b64encode(original_manifest).decode("ascii"),
        "manifest_original_sha256": _sha(original_manifest),
        "manifest_applied_sha256": _sha(patched_manifest),
        "digest_path": str(digest.resolve()),
        "digest_original": base64.b64encode(original_digest).decode("ascii"),
        "digest_original_sha256": _sha(original_digest),
        "digest_applied_sha256": _sha(patched_digest),
    }
    prior_record = Path(record_path).read_bytes() if Path(record_path).exists() else None
    try:
        _atomic(record_path, json.dumps(record, ensure_ascii=False).encode("utf-8"))
        _atomic(target, patched)
        _atomic(manifest, patched_manifest)
        _atomic(digest, patched_digest)
    except Exception:
        for path, data in ((target, current), (manifest, current_manifest), (digest, current_digest)):
            _atomic(path, data)
        if prior_record is None:
            Path(record_path).unlink(missing_ok=True)
        else:
            _atomic(record_path, prior_record)
        raise
    return True


def restore(game_dir, record_path):
    target = Path(game_dir) / "MicroClient64" / "skin" / "zh-CN" / "GameBoxFrame.xml"
    previous = _read_record(record_path, target)
    if not previous:
        return False
    record, original = previous
    files = [(target, original, "", "微端窗口布局")]
    if "manifest_path" in record:
        manifest, digest = _manifest_paths(game_dir)
        files += [(manifest, _record_bytes(record, "manifest", manifest), "manifest_", "微端校验清单"),
                  (digest, _record_bytes(record, "digest", digest), "digest_", "微端校验摘要")]
    for path, _original, prefix, label in files:
        if _sha(path.read_bytes()) not in (record[prefix + "applied_sha256"], record[prefix + "original_sha256"]):
            raise ValueError(label + "已被其他更新改动，未覆盖")
    for path, original_bytes, _prefix, _label in files:
        if path.read_bytes() != original_bytes:
            _atomic(path, original_bytes)
    Path(record_path).unlink()
    return True
