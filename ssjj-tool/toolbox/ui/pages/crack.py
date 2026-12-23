# -*- coding: utf-8 -*-
"""密码房爆破页（极简版）：只需选「频道」和「房间」两个下拉，其余参数内部固定。

设计取舍：
  - 账号密码直接取工具箱已保存的登录档案（quick_login），不再让用户重复输入；
  - 速率/批量/重连等参数按 §16.4 实测结论固定在安全区（batch=8, max_rate=80,
    每 700 请求主动重连），不暴露给用户，避免误设触发服务端限流；
  - 候选顺序 = 常见弱口令 → 1~5 位纯数字 → 6 位纯数字（覆盖“六位以内纯数字”）。
"""
from __future__ import annotations

import threading

from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QVBoxLayout)

import room_crack
from ui.widgets import Badge, Card, LogBox, ScrollPage, dim, page_header

# 内部固定参数（实测安全区，见 KB §16.4）
FIXED_BATCH = 8
FIXED_MAX_RATE = 80          # req/s
FIXED_RECONNECT = 700        # 每 700 请求主动重连


class CrackPage(ScrollPage):
    TITLE = "密码房爆破"

    def __init__(self, app):
        super().__init__(app)
        self._stop = threading.Event()
        self._busy = False
        self._loaded = False
        self._lobby = None          # 复用的大厅会话（登录一次，切频道不再重登）

        root = self.root
        root.setSpacing(14)

        self.badge = Badge("待命")
        root.addWidget(page_header(
            "密码房爆破",
            "选频道 → 选房间 → 点开始。账号用工具箱已保存的登录档案；"
            "速率已按实测安全区锁定，不会触发服务端限流。",
            extra=self.badge))

        # ---------------- 两个下拉
        card = Card("选择目标", "频道名与房间号；房间列表只列有密码的房")
        g = QVBoxLayout()
        g.setSpacing(10)

        row1 = QHBoxLayout()
        row1.setSpacing(10)
        self.cb_channel = QComboBox()
        self.cb_channel.setMinimumWidth(260)
        self.cb_channel.addItem("（先点刷新）", 0)
        self.cb_channel.currentIndexChanged.connect(self._on_channel_changed)
        self.btn_refresh = QPushButton("刷新频道")
        self.btn_refresh.clicked.connect(self._refresh)
        row1.addWidget(dim("频道"))
        row1.addWidget(self.cb_channel, 1)
        row1.addWidget(self.btn_refresh)
        g.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(10)
        self.cb_room = QComboBox()
        self.cb_room.setMinimumWidth(260)
        self.cb_room.addItem("（先选频道）", 0)
        row2.addWidget(dim("房间"))
        row2.addWidget(self.cb_room, 1)
        g.addLayout(row2)

        card.add_layout(g)
        root.addWidget(card)

        # ---------------- 操作
        act = QHBoxLayout()
        act.setSpacing(10)
        self.btn_start = QPushButton("开始爆破")
        self.btn_start.clicked.connect(self._start)
        self.btn_stop = QPushButton("停止")
        self.btn_stop.clicked.connect(self._stop_clicked)
        self.btn_stop.setEnabled(False)
        self.lb_state = QLabel("待命")
        self.lb_state.setObjectName("Dim")
        act.addWidget(self.btn_start)
        act.addWidget(self.btn_stop)
        act.addWidget(self.lb_state, 1)
        root.addLayout(act)

        # ---------------- 结果
        card2 = Card("结果", "命中后请回游戏内验证一次")
        r = QHBoxLayout()
        r.setSpacing(10)
        self.ed_result = QLineEdit()
        self.ed_result.setPlaceholderText("尚未命中")
        self.ed_result.setReadOnly(True)
        self.btn_copy = QPushButton("复制")
        self.btn_copy.clicked.connect(self._copy)
        r.addWidget(dim("密码"))
        r.addWidget(self.ed_result, 1)
        r.addWidget(self.btn_copy)
        card2.add_layout(r)
        root.addWidget(card2)

        # ---------------- 日志
        self.log = LogBox()
        root.addWidget(self.log)

        # 进页面自动尝试加载一次
        self._auto_load()

    # ---------------- 加载
    def _get_lobby(self, user: str, pwd: str, sid: int):
        """取共享大厅会话（与「一键启动」共用，避免单点登录互相顶掉）。"""
        import backend
        try:
            lb = backend.get_lobby_session(user, pwd, sid, server_name="联通二区")
        except Exception as exc:  # noqa: BLE001
            msg = str(exc)
            if "captcha" in msg.lower():
                self._set_cooldown()
                raise RuntimeError(
                    "4399 要求图形验证码（登录太频繁）。已进入 10 分钟冷却，"
                    "期间请勿反复点刷新") from exc
            raise
        self._lobby = lb
        self._clear_cooldown()          # 登录成功 → 解除冷却
        return lb

    def _close_lobby(self) -> None:
        """只清引用，**不关闭会话**——它是和「一键启动」共用的。"""
        self._lobby = None

    # ---------------- 限流冷却（4399 ptlogin 频繁登录要图形验证码）
    @staticmethod
    def _cooldown_file():
        import os
        from pathlib import Path
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        folder = base / "ssjj-toolbox"
        folder.mkdir(parents=True, exist_ok=True)
        return folder / "login_cooldown.txt"

    def _cooldown_left(self) -> int:
        """距上次触发验证码还剩多少秒（<=0 表示可以登录）。"""
        try:
            import time
            ts = float(self._cooldown_file().read_text(encoding="utf-8").strip() or 0)
        except Exception:  # noqa: BLE001
            return 0
        return max(0, int(ts + 600 - time.time()))       # 冷却 10 分钟

    def _set_cooldown(self) -> None:
        try:
            import time
            self._cooldown_file().write_text(str(int(time.time())), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass

    def _clear_cooldown(self) -> None:
        try:
            self._cooldown_file().unlink(missing_ok=True)
        except Exception:  # noqa: BLE001
            pass

    def _auto_load(self) -> None:
        """打开页面时只做提示，**不自动登录**。

        以前这里直接 _refresh()，导致每进一次页面就走一次 ptlogin，
        连续几次就会触发 4399 的图形验证码限流。改成用户主动点「刷新频道」。
        """
        try:
            from toolbox import quick_login  # type: ignore
            prof = quick_login.load_profile() or {}
        except Exception:  # noqa: BLE001
            prof = {}
        if not prof.get("username") or not prof.get("password"):
            self.lb_state.setText("未找到已保存的账号，请先在「快速启动」里登录一次")
            return
        wait = self._cooldown_left()
        if wait > 0:
            self.lb_state.setText(
                "上次触发图形验证码，请 %d 分 %d 秒后再点「刷新频道」" % (wait // 60, wait % 60))
            return
        self.lb_state.setText("已就绪，点「刷新频道」开始（不会自动登录，避免限流）")

    def _refresh(self) -> None:
        if self._busy:
            return
        wait = self._cooldown_left()
        if wait > 0:
            self.lb_state.setText(
                "上次触发图形验证码，请 %d 分 %d 秒后再试" % (wait // 60, wait % 60))
            return
        try:
            from toolbox import quick_login  # type: ignore
            prof = quick_login.load_profile() or {}
        except Exception:  # noqa: BLE001
            prof = {}
        user = str(prof.get("username") or "")
        pwd = str(prof.get("password") or "")
        sid = int(prof.get("sid") or 5)
        if not user or not pwd:
            self.lb_state.setText("未找到已保存的账号，请先在「快速启动」里登录一次")
            return
        self._set_busy(True, "加载中")
        self.lb_state.setText("正在登录并拉取频道…")

        def job(_w):
            try:
                lb = self._get_lobby(user, pwd, sid)
                chans = lb.get_channels() or {}
            except Exception as exc:  # noqa: BLE001
                msg = str(exc)
                if "captcha" in msg.lower():
                    self._set_cooldown()
                    return ("ERR", "4399 要求图形验证码（登录太频繁）。"
                                   "已进入 10 分钟冷却，期间请勿反复点刷新；"
                                   "也可以直接在游戏里用官方登录一次。")
                if "callChannelList" in msg or "BlockFunction" in msg:
                    return ("ERR", "账号可能被限制（服务器只回了封禁检查），"
                                   "请在「快速启动」换成可用账号后重试")
                return ("ERR", "加载失败：%s" % msg[:120])
            # 一次性把第一个频道的房间也拉回来，避免随后切频道再登一次
            first = sorted(chans)[0] if chans else 0
            rows = []
            if first:
                try:
                    rows = lb.list_channel_rooms(first)
                except Exception:  # noqa: BLE001
                    rows = []
            return ("OK", chans, first, rows)

        def done(res):
            self._set_busy(False)
            if not res:
                self.lb_state.setText("没拿到频道列表")
                return
            if res[0] == "ERR":
                self.lb_state.setText(res[1])
                self.log.line("[错误] " + res[1])
                return
            _, chans, first, rows = res
            if not chans:
                self.lb_state.setText("没拿到频道列表")
                return
            self.cb_channel.blockSignals(True)
            self.cb_channel.clear()
            for cid in sorted(chans):
                info = chans.get(cid) or {}
                name = str(info.get("name") or "").strip() or "频道%s" % cid
                self.cb_channel.addItem("%s (%s)" % (name, cid), int(cid))
            self.cb_channel.blockSignals(False)
            self._loaded = True
            idx = self.cb_channel.findData(first)
            if idx >= 0:
                self.cb_channel.blockSignals(True)
                self.cb_channel.setCurrentIndex(idx)
                self.cb_channel.blockSignals(False)
            self._fill_rooms(rows)
            self.lb_state.setText("已加载 %d 个频道；当前频道有密码房 %d 间" % (
                len(chans), self.cb_room.count()))

        self.run(job, on_done=done, log=self.log.line)

    def _fill_rooms(self, rows) -> None:
        enc = [r for r in (rows or [])
               if str(r.get("isEncrypt")).lower() in ("true", "1")]
        enc.sort(key=lambda r: int(r.get("roomDisplayId") or 0))
        self.cb_room.clear()
        # 下拉展示房号(roomDisplayId)；进房实际要用 roomId（大整数）。
        # 按房号保留完整行，调用 joinRoom 前再取一次真实 roomId。
        self._room_rows = {}
        if not enc:
            self.cb_room.addItem("该频道当前没有密码房", 0)
            return
        for r in enc:
            did = int(r.get("roomDisplayId") or 0)
            self._room_rows[did] = dict(r)
            self.cb_room.addItem("房号 %s ｜ 模式 %s ｜ %s/%s 人" % (
                did, r.get("raceType"), r.get("accessNumber"),
                r.get("limitNumber")), did)

    def _on_channel_changed(self) -> None:
        """选频道后只拉该频道的房间（复用已登录会话，不再重新登录）。"""
        if not self._loaded or self._busy:
            return
        ch = self._channel_id()
        if not ch:
            return
        try:
            from toolbox import quick_login  # type: ignore
            prof = quick_login.load_profile() or {}
        except Exception:  # noqa: BLE001
            prof = {}
        user = str(prof.get("username") or "")
        pwd = str(prof.get("password") or "")
        sid = int(prof.get("sid") or 5)

        self.cb_room.clear()
        self.cb_room.addItem("加载中…", 0)
        self.lb_state.setText("正在拉取该频道的房间…")

        def job(_w):
            lb = self._get_lobby(user, pwd, sid)
            return lb.list_channel_rooms(ch)

        def done(rows):
            self._fill_rooms(rows)
            self.lb_state.setText("该频道有密码房 %d 间" % max(0, self.cb_room.count()
                                                          if self.cb_room.currentData() else 0))

        self.run(job, on_done=done, log=lambda m: None)

    # ---------------- 交互
    def _set_busy(self, busy: bool, text: str | None = None) -> None:
        self._busy = busy
        self.btn_start.setEnabled(not busy)
        self.btn_stop.setEnabled(busy)
        self.btn_refresh.setEnabled(not busy)
        self.cb_channel.setEnabled(not busy)
        self.cb_room.setEnabled(not busy)
        self.badge.setText(text or ("运行中" if busy else "待命"))

    def _combo_id(self, combo) -> int:
        data = combo.currentData()
        return int(data) if isinstance(data, int) else 0

    def _channel_id(self) -> int:
        return self._combo_id(self.cb_channel)

    def _copied(self) -> None:
        self.log.line("[复制] 已复制到剪贴板")

    def _copy(self) -> None:
        text = self.ed_result.text().strip()
        if not text:
            return
        try:
            from PySide6.QtWidgets import QApplication
            QApplication.clipboard().setText(text)
            self.log.line("[复制] 密码已复制：%s" % text)
        except Exception:  # noqa: BLE001
            pass

    def _stop_clicked(self) -> None:
        self._stop.set()
        self.lb_state.setText("正在停止…")

    def _start(self) -> None:
        if self._busy:
            return
        ch = self._channel_id()
        room = self._combo_id(self.cb_room)
        if not ch or not room:
            self.log.line("[提示] 请先选择频道和房间")
            return
        try:
            from toolbox import quick_login  # type: ignore
            prof = quick_login.load_profile() or {}
        except Exception:  # noqa: BLE001
            prof = {}
        user = str(prof.get("username") or "")
        pwd = str(prof.get("password") or "")
        sid = int(prof.get("sid") or 5)
        if not user or not pwd:
            self.log.line("[提示] 未找到已保存的账号，请先在「快速启动」里登录一次")
            return

        self._stop.clear()
        self._set_busy(True, "爆破中")
        self.log.clear_all()
        self.ed_result.clear()
        self.lb_state.setText("爆破中（速率已限制在安全区）…")

        def job(_w):
            # 先拿到共享会话，再交给 crack 复用（避免重复登录把一键启动顶掉）
            try:
                shared = self._get_lobby(user, pwd, sid)
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "reason": str(exc)[:150], "password": None,
                        "room": None, "tried": 0}
            # 下拉 data 存的是房号(displayId)；真实 roomId 在 _room_rows 里。
            # 两个都传：先按房号现查当前真实 roomId，再发起 joinRoom。
            row = (getattr(self, "_room_rows", {}) or {}).get(room)
            real_rid = int((row or {}).get("roomId") or 0) or 0
            return room_crack.crack(
                username=user, password=pwd, sid=sid, server_name="联通二区",
                channel=ch, display_id=room, room_id=(real_rid or room),
                mode="all",
                batch=FIXED_BATCH, max_rate=FIXED_MAX_RATE,
                reconnect_every=FIXED_RECONNECT, lobby_in=shared,
                stop_event=self._stop, log=self.log.line,
                progress=lambda tried, total, rate, eta: self.lb_state.setText(
                    "已试 %d ｜ %.0f 次/秒 ｜ 预计 %.1f 小时" % (tried, rate, eta)),
            )

        def done(res):
            self._set_busy(False)
            if not res:
                return
            if res.get("ok"):
                self.ed_result.setText(str(res.get("password") or ""))
                self.lb_state.setText("命中：%s（试了 %d 次）" % (
                    res.get("password"), res.get("tried") or 0))
                self.badge.setText("已命中")
                self.log.line("[命中] 密码 = %s" % res.get("password"))
            else:
                self.lb_state.setText("未命中：%s" % (res.get("reason") or "未知"))
                self.badge.setText("未命中")

        self.run(job, on_done=done, log=self.log.line)
