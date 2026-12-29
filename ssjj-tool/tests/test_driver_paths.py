import os
from pathlib import Path

from risk import driver


def test_paths_ascii_localappdata():
    local = str(Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"))
    if not local.isascii():
        return
    _tb, dst, flag = driver._paths()
    assert dst.parent == Path(local) / "ssjj-toolbox" / "driver"
    assert dst.name == "Drive.vmp.sys"
    assert flag == Path(local) / "ssjj-toolbox" / "driver_on.txt"


def test_paths_chinese_username_falls_back_to_programdata(monkeypatch):
    monkeypatch.delenv("SSJJ_DRIVER_DIR", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", r"C:\Users\张三\AppData\Local")
    monkeypatch.setenv("PROGRAMDATA", r"C:\ProgramData")
    _tb, dst, flag = driver._paths()
    assert str(dst) == r"C:\ProgramData\SSJJ-Toolbox\driver\Drive.vmp.sys"
    assert str(flag) == r"C:\Users\张三\AppData\Local\ssjj-toolbox\driver_on.txt"


def test_paths_override(monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", r"C:\Users\张三\AppData\Local")
    monkeypatch.setenv("PROGRAMDATA", r"C:\ProgramData")
    monkeypatch.setenv("SSJJ_DRIVER_DIR", r"D:\SSJJDriver")
    _tb, dst, _flag = driver._paths()
    assert str(dst) == r"D:\SSJJDriver\Drive.vmp.sys"


def test_status_does_not_raise_on_chinese_username(monkeypatch):
    monkeypatch.delenv("SSJJ_DRIVER_DIR", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", r"C:\Users\张三\AppData\Local")
    monkeypatch.setenv("PROGRAMDATA", r"C:\ProgramData")
    st = driver.status()
    assert "driver_dir_source" in st
    assert "environment" in st
    assert str(st["deployed_path"]).isascii()
