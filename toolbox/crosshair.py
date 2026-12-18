# -*- coding: utf-8 -*-
"""准星与手感设置读写（生死狙击战斗端 PlayerPrefs → Windows 注册表）。

原理（官方反编译源码实证）：
  - `Assets.Sources.Config.ConfigData` 里定义了准星相关字段：
    `CrossColorIndex` / `CrossTypeIndex` / `StaticCross`，以及手感/反馈字段
    `Weapon1~4Offset` / `DamageAlpha` / `DamagePercentage` / `DamageSize` 等；
  - `GameSetting.GetSavedConfig()` 用 `PlayerPrefs.GetInt(fieldInfo.Name)` 读取——
    **key 名就是字段名**；
  - Unity PlayerPrefs 在 Windows 上存于
    `HKCU\\Software\\Wooduan\\生死狙击微端战斗`，实际键名为 `<字段>_h<hash>`，
    且每个字段另有一个 `<字段>Version_h<hash>` 版本号（不匹配会被丢弃重置）。

写入后需**重启战斗端**才生效。
"""
from __future__ import annotations

import sys

try:
    import winreg
except ImportError:  # 非 Windows 平台
    winreg = None  # type: ignore[assignment]

REG_PATH = r"Software\Wooduan\生死狙击微端战斗"

# 字段名 -> (值键名, 版本键名, 最小, 最大, 中文说明)
# 键名末尾的 _hXXXXXXXXXX 是 Unity PlayerPrefs 对 key 名做的哈希，必须原样使用。
FIELDS: dict[str, tuple[str, str, int, int, str]] = {
    # ---- 准星
    "CrossColorIndex": ("CrossColorIndex_h3940072600",
                        "CrossColorIndexVersion_h4221236450", 0, 3,
                        "准星颜色 0绿/1黄/2红/3青"),
    "CrossTypeIndex": ("CrossTypeIndex_h2528895293",
                       "CrossTypeIndexVersion_h4224869223", 0, 9,
                       "准星样式索引"),
    "StaticCross": ("StaticCross_h2593916867",
                    "StaticCrossVersion_h1253045593", 0, 1,
                    "静态准星 1=不随扩散变化"),
    # ---- 武器视角偏移
    "Weapon1Offset": ("Weapon1Offset_h3190576315",
                      "Weapon1OffsetVersion_h3891830049", 0, 100,
                      "1 号武器视角偏移"),
    "Weapon2Offset": ("Weapon2Offset_h1265307640",
                      "Weapon2OffsetVersion_h1933906882", 0, 100,
                      "2 号武器视角偏移"),
    "Weapon3Offset": ("Weapon3Offset_h49810361",
                      "Weapon3OffsetVersion_h1585908835", 0, 100,
                      "3 号武器视角偏移"),
    "Weapon4Offset": ("Weapon4Offset_h3839052030",
                      "Weapon4OffsetVersion_h2533049860", 0, 100,
                      "4 号武器视角偏移"),
    # ---- 命中反馈
    "DamageShowLevel": ("DamageShowLevel_h438892219",
                        "DamageShowLevelVersion_h422248225", 0, 3,
                        "伤害数字显示等级"),
    "DamageSize": ("DamageSize_h3581746347",
                   "DamageSizeVersion_h3968936753", 0, 200,
                   "伤害数字大小"),
    "DamageAlpha": ("DamageAlpha_h2212435322",
                    "DamageAlphaVersion_h3059044608", 0, 100,
                    "伤害数字透明度"),
    "DamageAlphaLerp": ("DamageAlphaLerp_h3760367121",
                        "DamageAlphaLerpVersion_h1730555211", 0, 100,
                        "伤害数字淡出速度"),
    "DamagePercentage": ("DamagePercentage_h1931580438",
                         "DamagePercentageVersion_h4164391084", 0, 100,
                         "伤害占比显示"),
    "DamageUpMove": ("DamageUpMove_h459032634",
                     "DamageUpMoveVersion_h273390656", 0, 100,
                     "伤害数字上浮距离"),
    "PVPHitTextShow": ("PVPHitTextShow_h4069508472",
                       "PVPHitTextShowVersion_h3595999554", 0, 1,
                       "PVP 命中文字开关"),
    # ---- 弹道/弹孔
    "OpenBulletBlood": ("OpenBulletBlood_h3014997821",
                        "OpenBulletBloodVersion_h3291412839", 0, 1,
                        "弹血特效"),
    "OpenBulletHole": ("OpenBulletHole_h2043827481",
                       "OpenBulletHoleVersion_h3364446531", 0, 1,
                       "弹孔贴花"),
    "OpenBulletRail": ("OpenBulletRail_h2043043489",
                       "OpenBulletRailVersion_h813981819", 0, 1,
                       "弹道轨迹"),
    # ---- 鼠标手感
    "MouseSensitivity": ("MouseSensitivity_h2921938665",
                         "MouseSensitivityVersion_h535129395", 0, 100,
                         "鼠标灵敏度(0-100)"),
    "MouseSmooth": ("MouseSmooth_h1807794118",
                    "MouseSmoothVersion_h2329066236", 0, 100,
                    "鼠标平滑度"),
    "MouseSmoothSwitch": ("MouseSmoothSwitch_h683331668",
                          "MouseSmoothSwitchVersion_h4141583790", 0, 1,
                          "鼠标平滑开关"),
    "MouseReversal": ("MouseReversal_h4014253676",
                      "MouseReversalVersion_h293327318", 0, 1,
                      "鼠标反转"),
}

COLOR_NAMES = ["绿色 (0.07, 1.00, 0.00)",
               "黄色 (1.00, 0.99, 0.00)",
               "红色 (0.95, 0.31, 0.31)",
               "青色 (0.00, 0.85, 1.00)"]


def available() -> bool:
    return winreg is not None


def _open(write: bool = False):
    if winreg is None:
        raise RuntimeError("需要 Windows 环境（winreg）")
    access = winreg.KEY_READ | (winreg.KEY_WRITE if write else 0)
    return winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_PATH, 0, access)


def read_field(field: str) -> int | None:
    """读单个字段；不存在或读失败返回 None。"""
    spec = FIELDS.get(field)
    if not spec or winreg is None:
        return None
    try:
        with _open() as k:
            val, _ = winreg.QueryValueEx(k, spec[0])
            return int(val)
    except OSError:
        return None


def read_all() -> dict[str, int | None]:
    out: dict[str, int | None] = {}
    if winreg is None:
        return {f: None for f in FIELDS}
    try:
        with _open() as k:
            for field, spec in FIELDS.items():
                try:
                    val, _ = winreg.QueryValueEx(k, spec[0])
                    out[field] = int(val)
                except OSError:
                    out[field] = None
    except OSError:
        return {f: None for f in FIELDS}
    return out


def write_field(field: str, value: int) -> bool:
    """写单个字段，并把版本键归零（否则游戏可能按版本丢弃该设置）。"""
    spec = FIELDS.get(field)
    if not spec or winreg is None:
        return False
    key, ver_key, lo, hi, _ = spec
    value = max(lo, min(hi, int(value)))
    try:
        with _open(write=True) as k:
            winreg.SetValueEx(k, key, 0, winreg.REG_DWORD, value)
            try:
                winreg.SetValueEx(k, ver_key, 0, winreg.REG_DWORD, 0)
            except OSError:
                pass
        return True
    except OSError:
        return False


def write_many(values: dict[str, int]) -> int:
    """批量写，返回成功条数。"""
    ok = 0
    for field, val in values.items():
        if write_field(field, val):
            ok += 1
    return ok


def describe(field: str, value: int | None) -> str:
    if value is None:
        return "未设置"
    if field == "CrossColorIndex" and 0 <= value < len(COLOR_NAMES):
        return COLOR_NAMES[value]
    if field.endswith("Cross") or field.endswith("Switch") or field in (
            "PVPHitTextShow", "OpenBulletBlood", "OpenBulletHole", "OpenBulletRail",
            "MouseReversal"):
        return "开 (1)" if value == 1 else "关 (0)"
    return str(value)


def show_text() -> str:
    """生成一段可读的当前设置摘要。"""
    if winreg is None:
        return "当前平台不支持注册表读取（仅 Windows）"
    vals = read_all()
    lines = ["准星与手感设置（%s）:" % REG_PATH]
    for field, (key, _v, lo, hi, desc) in FIELDS.items():
        v = vals.get(field)
        lines.append("  %-20s = %-6s  %s" % (field, v if v is not None else "-", desc))
    lines.append("（修改后需重启战斗端生效）")
    return "\n".join(lines)


if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "set":
        sys.exit(0 if write_field(sys.argv[2], int(sys.argv[3])) else 1)
    print(show_text())
