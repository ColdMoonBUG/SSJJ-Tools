# -*- coding: utf-8 -*-
"""SSJJ 工具箱图形安装向导（支持自动识别游戏目录与已有安装位置 + CLI 模式转发）。"""
from __future__ import annotations

import ctypes
import datetime
import json
import os
import queue
import shutil
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import setup as S


def _enable_dpi_awareness() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


class InstallerApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.version = S.asset_version()
        self.title("生死狙击工具箱 v%s 安装程序" % self.version)
        self.geometry("700x600")
        self.minsize(640, 540)
        self.logq: "queue.Queue[str]" = queue.Queue()
        self.worker: threading.Thread | None = None

        found_inst, inst_note = S.detect_install()
        found_game, game_note = S.detect_game_dir()

        self.var_inst_path = tk.StringVar(value=found_inst)
        self.inst_note = inst_note
        self.var_game_path = tk.StringVar(value=str(found_game) if found_game else "")
        self.game_note = game_note

        self.var_desktop = tk.BooleanVar(value=True)
        self.var_startmenu = tk.BooleanVar(value=True)
        self.var_clean_old = tk.BooleanVar(value=True)
        self.var_proxy = tk.BooleanVar(value=True)
        self.var_launch = tk.BooleanVar(value=True)
        self.var_uninstall = tk.BooleanVar(value=False)

        self._build()
        self.after(100, self._drain)

    def _build(self) -> None:
        pad = {"padx": 16, "pady": 6}

        head = ttk.Frame(self)
        head.pack(fill="x", padx=16, pady=(14, 4))
        ttk.Label(head, text="生死狙击工具箱 v%s" % self.version,
                  font=("Microsoft YaHei UI", 16, "bold")).pack(anchor="w")
        ttk.Label(head, text="基于 v1.2.26 稳定基线 · 自动识别目录 · 清理旧版异常残留与冲突代理",
                  foreground="#555").pack(anchor="w", pady=(2, 0))

        # ---------------- 工具箱安装目录
        box_inst = ttk.LabelFrame(self, text="工具箱安装位置 · %s" % self.inst_note)
        box_inst.pack(fill="x", **pad)
        r1 = ttk.Frame(box_inst)
        r1.pack(fill="x", padx=10, pady=8)
        ttk.Entry(r1, textvariable=self.var_inst_path).pack(side="left", fill="x", expand=True)
        ttk.Button(r1, text="浏览…", command=self._browse_install).pack(side="left", padx=(8, 0))

        # ---------------- 游戏目录（自动识别）
        box_game = ttk.LabelFrame(self, text="4399 生死狙击游戏目录 · 自动识别：%s" % self.game_note)
        box_game.pack(fill="x", **pad)
        r2 = ttk.Frame(box_game)
        r2.pack(fill="x", padx=10, pady=8)
        ttk.Entry(r2, textvariable=self.var_game_path).pack(side="left", fill="x", expand=True)
        ttk.Button(r2, text="重新识别", command=self._redetect_game).pack(side="left", padx=(8, 0))
        ttk.Button(r2, text="浏览…", command=self._browse_game).pack(side="left", padx=(6, 0))

        # ---------------- 选项
        comp = ttk.LabelFrame(self, text="安装与维护选项")
        comp.pack(fill="x", **pad)
        opts = (
            ("结束旧版本进程并清理旧版异常残留文件（推荐）", self.var_clean_old),
            ("清理战斗目录冲突 DLL 并部署 v1.2.26 基线代理（推荐）", self.var_proxy),
            ("创建桌面快捷方式", self.var_desktop),
            ("创建开始菜单快捷方式", self.var_startmenu),
            ("安装完成后立即启动工具箱", self.var_launch),
            ("卸载模式：彻底删除已安装程序并清理全部注入 DLL", self.var_uninstall),
        )
        for text, var in opts:
            ttk.Checkbutton(comp, text=text, variable=var, command=self._sync_btn_label).pack(
                anchor="w", padx=10, pady=2
            )

        self.lb_info = ttk.Label(self, text="", foreground="#444")
        self.lb_info.pack(anchor="w", padx=16, pady=(2, 0))
        self._refresh_info()

        btns = ttk.Frame(self)
        btns.pack(fill="x", **pad)
        self.btn_go = ttk.Button(btns, text="开始安装", command=self._start)
        self.btn_go.pack(side="right")
        ttk.Button(btns, text="退出", command=self.destroy).pack(side="right", padx=(0, 8))

        logbox = ttk.LabelFrame(self, text="安装进度")
        logbox.pack(fill="both", expand=True, **pad)
        self.txt = tk.Text(logbox, height=11, wrap="word", state="disabled", font=("Consolas", 9))
        self.txt.pack(fill="both", expand=True, padx=8, pady=8)

    def _sync_btn_label(self) -> None:
        if self.worker and self.worker.is_alive():
            return
        self.btn_go.config(text="开始卸载" if self.var_uninstall.get() else "开始安装")

    def _refresh_info(self) -> None:
        src = S.assets_dir() / S.TOOLBOX_EXE
        hid = S.assets_dir() / S.HID_NAME
        parts = []
        if src.is_file():
            parts.append("主程序 %.1f MB" % (src.stat().st_size / 1024 / 1024))
        else:
            parts.append("缺少主程序素材")
        if hid.is_file():
            try:
                digest = S._md5(hid)
                ok = hid.stat().st_size == S.CANON_SIZE and digest == S.CANON_MD5
                parts.append("基线代理 %s（%s）" % (digest[:8], "v1.2.26 校验通过" if ok else "校验不符"))
            except OSError:
                parts.append("代理读取失败")
        self.lb_info.config(text="  ·  ".join(parts))

    def _browse_install(self) -> None:
        d = filedialog.askdirectory(initialdir=self.var_inst_path.get() or str(Path.home()))
        if not d:
            return
        p = Path(d)
        if p.name.lower() != S.APP_NAME.lower() and not (p / S.TOOLBOX_EXE).is_file():
            p = p / S.APP_NAME
        self.var_inst_path.set(str(p))

    def _browse_game(self) -> None:
        d = filedialog.askdirectory(initialdir=self.var_game_path.get() or "C:\\")
        if not d:
            return
        gd = S.normalize_game_dir(d)
        if not gd:
            messagebox.showwarning("目录无效", "所选目录中未找到 WDlauncher.exe 或 MicroClient.exe。")
            return
        self.var_game_path.set(str(gd))
        self._emit("[*] 已手动指定游戏目录: %s" % gd)

    def _redetect_game(self) -> None:
        gd, note = S.detect_game_dir()
        if gd:
            self.var_game_path.set(str(gd))
            self._emit("[*] 自动识别到游戏目录 (%s): %s" % (note, gd))
        else:
            messagebox.showinfo("未找到游戏目录", "未自动检测到 4399 生死狙击目录，请点击「浏览…」手动选择。")

    def _append(self, text: str) -> None:
        self.txt.config(state="normal")
        self.txt.insert("end", text + "\n")
        self.txt.see("end")
        self.txt.config(state="disabled")

    def _drain(self) -> None:
        try:
            while True:
                msg = self.logq.get_nowait()
                if msg == "__DONE__":
                    self.btn_go.config(state="normal")
                    self._sync_btn_label()
                else:
                    self._append(msg)
        except queue.Empty:
            pass
        self.after(100, self._drain)

    def _emit(self, text: str) -> None:
        self.logq.put(str(text))

    def _start(self) -> None:
        inst_str = self.var_inst_path.get().strip()
        if not inst_str:
            messagebox.showwarning("提示", "请选择工具箱安装路径")
            return
        target = Path(inst_str)
        game_str = self.var_game_path.get().strip()
        game_root = S.normalize_game_dir(game_str) if game_str else None
        if not self.var_uninstall.get() and game_str and not game_root:
            messagebox.showwarning("游戏目录无效", "填写的游戏目录中未找到官方客户端，请重新选择或留空。")
            return
        if self.var_uninstall.get():
            if not messagebox.askyesno("确认卸载", "将删除工具箱程序并清理所有战斗目录中的注入 DLL，是否继续？"):
                return
        self.btn_go.config(state="disabled", text="处理中…")
        self.worker = threading.Thread(target=self._run, args=(target, game_root), daemon=True)
        self.worker.start()

    def _run(self, target: Path, game_root: Path | None) -> None:
        try:
            if self.var_uninstall.get():
                self._run_uninstall(target, game_root)
            else:
                self._run_install(target, game_root)
        except Exception as exc:
            self._emit("[!] 操作异常: %r" % (exc,))
        finally:
            self.logq.put("__DONE__")

    def _run_install(self, target: Path, game_root: Path | None) -> None:
        S.log = self._emit
        self._emit("=== 开始安装 生死狙击工具箱 v%s ===" % self.version)
        if self.var_clean_old.get():
            S.kill_running(emit=self._emit)
            S.clean_local_abnormal(emit=self._emit)
        else:
            S.kill_running(emit=self._emit)

        if game_root:
            S.save_game_dir_config(game_root, emit=self._emit)
            if self.var_proxy.get():
                S.clean_inject(game_root, emit=self._emit)
        else:
            self._emit("[!] 未指定游戏目录：跳过战斗目录代理预部署（启动工具箱后可在「系统维护」页补设）")

        src = S.assets_dir() / S.TOOLBOX_EXE
        if not src.is_file():
            self._emit("[!] 安装包内缺少主程序素材，安装中止")
            return

        target.mkdir(parents=True, exist_ok=True)
        dst = target / S.TOOLBOX_EXE
        time.sleep(0.8)
        if not S.replace_file(src, dst, emit=self._emit):
            self._emit("[!] 主程序写入失败，安装中止")
            return
        self._emit("[*] 主程序已写入: %s（%.1f MB）" % (dst, dst.stat().st_size / 1024 / 1024))

        if game_root and self.var_proxy.get():
            S.deploy_hid(game_root, emit=self._emit)

        S.make_shortcuts(
            dst,
            desktop=self.var_desktop.get(),
            startmenu=self.var_startmenu.get(),
            emit=self._emit,
        )
        (target / "install.json").write_text(json.dumps({
            "app": S.APP_NAME,
            "version": self.version,
            "installed_at": datetime.datetime.now().isoformat(timespec="seconds"),
            "proxy_md5": S.CANON_MD5,
            "game_dir": str(game_root) if game_root else "",
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        S.write_uninstall_registry(dst, self.version, emit=self._emit)

        self._emit("")
        self._emit("安装完成！主程序：%s" % dst)
        if self.var_launch.get():
            self._emit("[*] 正在启动生死狙击工具箱…")
            try:
                os.startfile(str(dst))  # noqa: S606
            except Exception as exc:
                self._emit("[!] 自动启动失败，请手动双击桌面快捷方式: %r" % (exc,))

    def _run_uninstall(self, target: Path, game_root: Path | None) -> None:
        self._emit("=== 开始彻底卸载 ===")
        S.kill_running(emit=self._emit)
        S.remove_shortcuts()
        S.remove_registry()
        S.clean_local_abnormal(emit=self._emit)
        removed = S.clean_inject(game_root, emit=self._emit)
        if target.is_dir():
            try:
                shutil.rmtree(target)
                self._emit("[*] 已删除安装目录: %s" % target)
            except OSError as exc:
                self._emit("[!] 删除安装目录失败: %r" % (exc,))
        self._emit("卸载完成，已清理注入文件 %d 个。" % len(removed))


def main() -> int:
    # 若带命令行参数（install / uninstall / status / --uninstall），直接走 CLI 模式
    if len(sys.argv) > 1:
        return S.main(sys.argv[1:])
    _enable_dpi_awareness()
    app = InstallerApp()
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
