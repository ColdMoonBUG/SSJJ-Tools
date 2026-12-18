r"""战斗端模型包的**资产级**索引：每个 ``<代码>_<md5>`` 里到底有什么。

WeaponTable 的 CSV 不在客户端（已核实），所以模型/动画绑定改为从包里直接读：
  对象类型统计 + GameObject/Mesh/AnimationClip/Texture2D 名字。

可增量：默认跳过已扫描过的代码，``--force`` 重扫，``--limit`` 限制本次数量。
产物：``data/weapon_assets.json``。
"""
from __future__ import annotations

import argparse
import collections
import json
import pathlib
import sys
import time

sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")

_REPO = pathlib.Path(__file__).resolve().parents[2]

try:
    from core import paths as core_paths
except Exception:  # 源码直接跑时的兜底
    core_paths = None


def _data_dir() -> pathlib.Path:
    if core_paths is not None:
        return core_paths.data_dir()
    return _REPO / "ssjj-tool" / "data"


def _model_dir() -> pathlib.Path:
    if core_paths is not None:
        return core_paths.weapon_model_dir()
    return _REPO / "ssjj-tool" / "_local" / "lobby_res_cache" / "Windows" / "weapon"


NAME_TYPES = ("GameObject", "Mesh", "AnimationClip", "Texture2D", "Material", "MonoBehaviour",
              "SkinnedMeshRenderer", "MeshRenderer", "Avatar", "Animator")


def scan_one(path: pathlib.Path) -> dict:
    import UnityPy

    env = UnityPy.load(path.read_bytes())
    types = collections.Counter()
    names: dict[str, list[str]] = {t: [] for t in NAME_TYPES}
    text_assets: list[str] = []
    for obj in env.objects:
        tname = obj.type.name
        types[tname] += 1
        if tname == "TextAsset":
            try:
                data = obj.read()
                name = getattr(data, "m_Name", "") or ""
            except Exception:  # noqa: BLE001
                name = ""
            if name and name not in text_assets:
                text_assets.append(name)
            continue
        if tname not in names:
            continue
        try:
            data = obj.read()
            name = getattr(data, "m_Name", None) or getattr(data, "name", None)
        except Exception:  # noqa: BLE001
            continue
        if isinstance(name, str) and name and name not in names[tname]:
            names[tname].append(name)

    # 把包内文件名按用途归类（这就是"模型/动画/特效/UI"的实际绑定）
    models = [n for n in text_assets if n.lower().endswith((".wmdl", ".dae")) or "model" in n.lower()]
    anims = [n for n in text_assets if n.lower().endswith((".anm", ".action"))]
    configs = [n for n in text_assets if n not in models and n not in anims]

    return {
        "types": dict(types),
        "names": {k: v[:40] for k, v in names.items() if v},
        "files": text_assets,
        "models": models,
        "animations": anims,
        "configs": configs,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="weapon_assets")
    parser.add_argument("--limit", type=int, default=0, help="本次最多扫几个（0=不限）")
    parser.add_argument("--force", action="store_true", help="重扫已有条目")
    parser.add_argument("--code", default="", help="只扫某个代码（含 skin_<code>_*）")
    args = parser.parse_args(argv)

    model_dir = _model_dir()
    out_path = _data_dir() / "weapon_assets.json"
    data: dict = {}
    if out_path.is_file():
        try:
            data = json.loads(out_path.read_text(encoding="utf-8-sig"))
        except json.JSONDecodeError:
            data = {}

    files = sorted((p for p in model_dir.rglob("*") if p.is_file()),
                   key=lambda p: -p.stat().st_size)
    if args.code:
        files = [p for p in files if p.name.startswith(args.code)]
    todo = []
    for path in files:
        code = path.name.rsplit("_", 1)[0]
        if not args.force and code in data:
            continue
        todo.append((code, path))
    if args.limit:
        todo = todo[: args.limit]

    print("待扫 %d / 总计 %d，目录 %s" % (len(todo), len(files), model_dir), flush=True)
    t0 = time.time()
    done = 0
    for code, path in todo:
        try:
            info = scan_one(path)
        except Exception as exc:  # noqa: BLE001
            data[code] = {"error": repr(exc), "bundle": path.name,
                          "size": path.stat().st_size}
            continue
        info.update({"bundle": path.name, "size": path.stat().st_size,
                     "md5": path.name.rsplit("_", 1)[-1]})
        data[code] = info
        done += 1
        if done % 10 == 0:
            print("  ... %d/%d  %.0fs" % (done, len(todo), time.time() - t0), flush=True)

    # 原子写
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(out_path)
    print("扫描完成 %d 个，累计 %d 条 -> %s（%.0fs）"
          % (done, len(data), out_path, time.time() - t0))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
