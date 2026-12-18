r"""直播模式「大厅更新后失效」的应急修复工具。

背景：`lobby_streamer` 的补丁是**按旧版大厅 SWF 反编译后重新编译**的产物（delta 改写整段
ABC 区），所以每次大厅更新（paras.dat 的 lobbyFileName 变化）补丁都会失效，左上角昵称/
VIP/战队恢复真实值。这是一个版本锁定的设计问题，不是配置丢了。

本工具提供：
  status            看当前状态（paras 指向、补丁记录、可用旧变体）
  rollback --apply  把 paras 指回**仍然可用的旧版补丁大厅**（应急恢复伪装）
  restore --apply   用备份还原 paras.dat

注意：rollback 让客户端跑旧大厅，服务器可能提示版本更新/功能缺失，属于**临时**方案；
长期方案是把显示改写挪到 MITM 响应层（risk/mitm.py），与大厅版本无关。
"""

from __future__ import annotations

import argparse
import json
import pathlib
import shutil
import sys
import time

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    except Exception:
        pass

HERE = pathlib.Path(__file__).resolve().parent
for _p in (HERE.parent, HERE.parent / "toolbox", HERE.parent / "services" / "engine"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import ssjj_paths as P  # noqa: E402

PARAS = pathlib.Path(P.PARAS)


def _cache_dir() -> pathlib.Path:
    """大厅缓存目录：优先用户自选/实时 CACHE_DIR，其次 core.paths.lobby_cache()。"""
    cand = pathlib.Path(P.CACHE_DIR)
    if cand.is_dir():
        return cand
    try:
        from core.paths import lobby_cache

        path = lobby_cache()
        if path.is_dir():
            return path
    except Exception:
        pass
    return pathlib.Path(P.GAME_DIR) / "_local" / "lobby_res_cache"


CACHE = _cache_dir()
BACKUP = pathlib.Path.home() / "ssjj-toolbox" / "paras_backup.json"


def _read(path: pathlib.Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _write(path: pathlib.Path, data: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def status() -> dict:
    paras = _read(PARAS) if PARAS.is_file() else {}
    current = paras.get("lobbyFileName", "")
    version = paras.get("version", "")
    cache = _cache_dir()
    variants = sorted(p.name for p in cache.glob("Lobby_*.swf")) if cache.is_dir() else []
    streamer_cfg = pathlib.Path.home() / "AppData/Local/ssjj-toolbox/streamer_mode.json"
    enabled = False
    if streamer_cfg.is_file():
        try:
            enabled = bool(_read(streamer_cfg).get("enabled"))
        except Exception:
            enabled = False
    supported = False
    support_reason = "missing"
    try:
        from risk import lobby_streamer

        if current and (cache / current).is_file():
            supported, support_reason = lobby_streamer.is_supported_lobby(cache / current)
    except Exception as exc:
        support_reason = repr(exc)

    variant_ready = False
    active_variant = ""
    try:
        from risk.paths import DATA_ROOT

        rec_path = pathlib.Path(DATA_ROOT) / "streamer_lobby_experiment.json"
        if rec_path.is_file():
            rec = _read(rec_path)
            if rec.get("original") == current and rec.get("variant"):
                vname = str(rec["variant"])
                if (cache / vname).is_file():
                    variant_ready = True
                    active_variant = vname
    except Exception:
        pass

    patched_candidates = [v for v in variants if v != current]
    return {
        "paras": str(PARAS),
        "cache_dir": str(cache),
        "lobbyFileName": current,
        "current_lobby": current,
        "current_exists": bool(current and (cache / current).is_file()),
        "client_version": version,
        "streamer_enabled": enabled,
        "supported": supported,
        "support_reason": support_reason,
        "patched": bool(variant_ready or support_reason == "already-patched"),
        "variant": active_variant,
        "cached_lobbies": len(variants),
        "patched_candidates": patched_candidates[-6:],
        "backup": str(BACKUP) if BACKUP.is_file() else "",
    }


def rollback(apply: bool = False, prefer: str = "") -> dict:
    paras = _read(PARAS)
    current = paras.get("lobbyFileName", "")
    if prefer:
        target = prefer if prefer.endswith(".swf") else prefer + ".swf"
    else:
        cands = [p.name for p in CACHE.glob("Lobby_*.swf") if p.name != current]
        if not cands:
            return {"ok": False, "error": "缓存里没有可回退的大厅"}
        # 优先选打过直播补丁的旧变体（记录里已知）
        known = ["Lobby_68ee67a4f50b4a9908039b2776bf4e60.swf",
                 "Lobby_b7568c282f1a8c4858e681507f64bac6.swf"]
        target = next((k for k in known if (CACHE / k).is_file()), cands[-1])
    if not (CACHE / target).is_file():
        return {"ok": False, "error": "目标大厅不在缓存：%s" % target}
    if not apply:
        return {"ok": True, "dry_run": True, "from": current, "to": target}
    BACKUP.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(PARAS, BACKUP)
    paras["lobbyFileName"] = target
    _write(PARAS, paras)
    return {"ok": True, "applied": True, "from": current, "to": target,
            "backup": str(BACKUP)}


def restore(apply: bool = False) -> dict:
    if not BACKUP.is_file():
        return {"ok": False, "error": "没有备份可还原"}
    backup = _read(BACKUP)
    if not apply:
        return {"ok": True, "dry_run": True,
                "backup_lobby": backup.get("lobbyFileName", "")}
    shutil.copy2(BACKUP, PARAS)
    return {"ok": True, "restored": True, "lobby": backup.get("lobbyFileName", "")}


def install_variant(name: str, apply: bool = False) -> dict:
    """把 paras 指向指定的（重新打补丁的）大厅文件；文件名必须是内容的 md5。"""
    path = CACHE / name
    if not path.is_file():
        return {"ok": False, "error": "文件不存在：%s" % path}
    import hashlib

    md5 = hashlib.md5(path.read_bytes()).hexdigest().upper()
    expected = "Lobby_%s.swf" % md5
    if name.upper() != expected.upper():
        target = CACHE / expected
        if target.exists():
            return {"ok": False, "error": "md5 命名不一致且目标已存在：%s" % target.name}
        if apply:
            path.rename(target)
        return {"ok": True, "renamed_to": expected, "applied": bool(apply),
                "hint": "文件名与内容 md5 不符，已按 md5 重命名"}
    paras = _read(PARAS)
    current = paras.get("lobbyFileName", "")
    if not apply:
        return {"ok": True, "dry_run": True, "from": current, "to": name}
    BACKUP.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(PARAS, BACKUP)
    paras["lobbyFileName"] = name
    _write(PARAS, paras)
    # 同步直播实验记录，供 UI 显示
    try:
        record = pathlib.Path(P.DATA_ROOT) / "streamer_lobby_experiment.json"
        _write(record, {"original": current, "variant": name,
                        "config_path": str(pathlib.Path.home() / "AppData/Local/ssjj-toolbox/streamer_mode.json"),
                        "template_sha256": "", "config_endpoint":
                        "http://cdn.4399ssjj.com/__ssjj_streamer_config__.json"})
    except Exception:
        pass
    return {"ok": True, "applied": True, "from": current, "to": name,
            "backup": str(BACKUP)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="streamer_fix")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status")
    p_rb = sub.add_parser("rollback")
    p_rb.add_argument("--apply", action="store_true")
    p_rb.add_argument("--prefer", default="")
    p_rs = sub.add_parser("restore")
    p_rs.add_argument("--apply", action="store_true")
    p_iv = sub.add_parser("install")
    p_iv.add_argument("--file", required=True, help="缓存里的大厅文件名（或未按 md5 命名的新文件）")
    p_iv.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)

    if args.command == "status":
        print(json.dumps(status(), ensure_ascii=False, indent=1))
        return 0
    if args.command == "rollback":
        print(json.dumps(rollback(apply=args.apply, prefer=args.prefer),
                         ensure_ascii=False, indent=1))
        return 0
    if args.command == "restore":
        print(json.dumps(restore(apply=args.apply), ensure_ascii=False, indent=1))
        return 0
    if args.command == "install":
        print(json.dumps(install_variant(args.file, apply=args.apply),
                         ensure_ascii=False, indent=1))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
