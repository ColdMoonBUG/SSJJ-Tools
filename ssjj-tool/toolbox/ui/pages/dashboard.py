# -*- coding: utf-8 -*-
"""仪表盘与启动页：核心运行指标总览、双模式一键启动、快捷登录档案与实时操作日志。"""
from __future__ import annotations

import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QGridLayout,
                               QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
                               QPushButton, QStackedWidget, QVBoxLayout,
                               QWidget)

import backend
import oneclick
import quick_login
from ui.widgets import Badge, Card, LogBox, ScrollPage, StatTile, dim, glyph_icon


class DashboardPage(ScrollPage):
    TITLE = "仪表盘与启动"

    def __init__(self, app):
        super().__init__(app)
        self._busy = False
        self._profile_loaded = False
        self._refreshing = False

        # ========================================================== 1. Hero 启动横幅
        hero = QFrame()
        hero.setObjectName("LaunchPanel")
        hl = QVBoxLayout(hero)
        hl.setContentsMargins(24, 20, 24, 20)
        hl.setSpacing(10)

        top_row = QHBoxLayout()
        top_row.setSpacing(10)
        cap = QLabel("工作台 · 一键启动中心")
        cap.setObjectName("LaunchCaption")
        top_row.addWidget(cap)
        top_row.addStretch(1)
        self.badge_env = Badge("环境检测中")
        self.badge_admin = Badge("权限检测中")
        top_row.addWidget(self.badge_env)
        top_row.addWidget(self.badge_admin)
        hl.addLayout(top_row)

        title = QLabel("生死狙击")
        title.setObjectName("LaunchTitle")
        hl.addWidget(title)

        self.launch_context = QLabel("通过官方启动器登录")
        self.launch_context.setObjectName("LaunchContext")
        hl.addWidget(self.launch_context)

        act = QHBoxLayout()
        act.setSpacing(10)
        self.btn_start_swap = QPushButton("带换肤启动游戏")
        self.btn_start_swap.setObjectName("Primary")
        self.btn_start_swap.setIcon(glyph_icon("\uE768", "#05262A", 14))
        self.btn_start_swap.setToolTip("自动同步当前版本代理并启动游戏，使外观替换与直播伪装生效")
        self.btn_start_swap.clicked.connect(lambda: self._launch(swap=True))

        self.btn_start_relay = QPushButton("第三方启动")
        self.btn_start_relay.setToolTip("按下方所选聊天中继模式（观战小号跟房 / FRP 服务端 / 远程接收端）启动网页大厅")
        self.btn_start_relay.clicked.connect(self._launch_chat_relay)

        self.btn_goto_skins = QPushButton("配置外观规则")
        self.btn_goto_skins.clicked.connect(lambda: self.app.goto("skins"))

        self.btn_restore = QPushButton("一键还原外观")
        self.btn_restore.clicked.connect(self._restore)

        for btn in (self.btn_start_swap, self.btn_start_relay,
                    self.btn_goto_skins, self.btn_restore):
            act.addWidget(btn)
        act.addStretch(1)
        hl.addLayout(act)
        self.root.addWidget(hero)

        # ========================================================== 2. 4 个核心 KPI 指标块
        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(12)
        self.tile_game = StatTile("游戏安装目录", "探测中", "\uE8B7")
        self.tile_proxy = StatTile("代理基线状态", "校验中", "\uE72E")
        self.tile_rules = StatTile("外观替换规则", "0 条", "\uE790")
        self.tile_accel = StatTile("本地 CDN 加速", "检查中", "\uE896")
        for tile in (self.tile_game, self.tile_proxy, self.tile_rules, self.tile_accel):
            kpi_row.addWidget(tile, 1)
        self.root.addLayout(kpi_row)

        # ========================================================== 3. 快捷登录 + 实时操作日志
        cols = self.responsive_columns(860)

        acc = Card(
            "快捷登录档案",
            "保存区服与 4399 账号后，启动游戏或使用密码房助手将自动复用；留空则由官方启动器登录。",
            glyph="\uE77B",
        )
        btn_refresh = QPushButton("刷新状态")
        btn_refresh.clicked.connect(self.refresh)
        acc.add_header_widget(btn_refresh)

        g = QGridLayout()
        g.setHorizontalSpacing(12)
        g.setVerticalSpacing(8)
        self.cmb_server = QComboBox()
        for sv in quick_login.SERVERS:
            sname = sv[0] if isinstance(sv, (tuple, list)) else (sv.get("name") if isinstance(sv, dict) else str(sv))
            self.cmb_server.addItem(sname, sname)
        self.ed_user = QLineEdit()
        self.ed_user.setPlaceholderText("大号 4399 账号（可选）")
        self.ed_pwd = QLineEdit()
        self.ed_pwd.setPlaceholderText("大号密码（DPAPI 本机加密）")
        self.ed_pwd.setEchoMode(QLineEdit.Password)

        g.addWidget(dim("目标区服", small=True), 0, 0)
        g.addWidget(self.cmb_server, 0, 1)
        g.addWidget(dim("4399 账号", small=True), 1, 0)
        g.addWidget(self.ed_user, 1, 1)
        g.addWidget(dim("登录密码", small=True), 2, 0)
        g.addWidget(self.ed_pwd, 2, 1)
        g.setColumnStretch(1, 1)
        acc.add_layout(g)

        opt_row = QHBoxLayout()
        opt_row.setSpacing(10)
        self.chk_remember = QCheckBox("记住账号与密码（仅本机加密保存）")
        self.chk_remember.setChecked(True)
        self.btn_save_acc = QPushButton("保存配置")
        self.btn_save_acc.setObjectName("Primary")
        self.btn_save_acc.clicked.connect(self._save_profile)
        opt_row.addWidget(self.chk_remember, 1)
        opt_row.addWidget(self.btn_save_acc)
        acc.add_layout(opt_row)

        self.lb_main_hint = dim("", small=True)
        acc.add(self.lb_main_hint)
        cols.addWidget(acc, 5)

        log_card = Card("启动与维护日志", "展示代理同步、启动流程及快速清理的实时输出。", glyph="\uE756")
        btn_clean = QPushButton("清理旧版残留")
        btn_clean.clicked.connect(self._quick_clean)
        btn_clear_log = QPushButton("清空")
        log_card.add_header_widget(btn_clean)
        log_card.add_header_widget(btn_clear_log)
        self.log = LogBox()
        self.log.setPlaceholderText("点击「带换肤启动游戏」或「第三方启动」后，可在此查看执行记录。")
        self.log.setMinimumHeight(175)
        btn_clear_log.clicked.connect(self.log.clear_all)
        log_card.add(self.log, 1)
        cols.addWidget(log_card, 6)

        self.root.addLayout(cols)

        # ========================================================== 4. 观战小号跟房与 FRP 实时聊天中继
        relay_card = Card(
            "观战小号跟随 & FRP 实时聊天中继",
            "支持本机多小号自动跟房观战、FRP 端口分发给队友，或作为队友接收端从 FRP 实时拉取与代发房间消息。",
            glyph="\uE8BD",
        )
        top_mode_row = QHBoxLayout()
        top_mode_row.setSpacing(12)
        top_mode_row.addWidget(dim("工作角色", small=True))
        self.obs_mode = QComboBox()
        self.obs_mode.addItem("房主 / 中继提供端（本机小号自动跟房观战 + 开启 8765/FRP 共享端口 + 同步到大号画面）", "host_both")
        self.obs_mode.addItem("仅本机单人模式（小号自动跟房观战，聊天直接推入本机大号游戏左下角）", "host_local")
        self.obs_mode.addItem("车队队友接收端（不跑小号，直接从 FRP 服务器实时接收房间聊天并借观战小号发言）", "client_remote")
        top_mode_row.addWidget(self.obs_mode, 1)
        relay_card.add_layout(top_mode_row)

        self.relay_stack = QStackedWidget()

        # 页 0：房主 / 中继提供端（支持多小号备用池）
        host_page = QWidget()
        rg = QGridLayout(host_page)
        rg.setContentsMargins(0, 4, 0, 0)
        rg.setHorizontalSpacing(12)
        rg.setVerticalSpacing(8)

        self.lb_bound_main = QLabel("未填写（请在上方「快捷登录档案」填写跟随的大号）")
        self.obs_server = QComboBox()
        for sv in quick_login.SERVERS:
            sname = sv[0] if isinstance(sv, (tuple, list)) else (sv.get("name") if isinstance(sv, dict) else str(sv))
            self.obs_server.addItem(sname, sname)
        self.obs_user = QLineEdit()
        self.obs_user.setPlaceholderText("主用观战小号账号")
        self.obs_pwd = QLineEdit()
        self.obs_pwd.setPlaceholderText("主用小号密码（本机 DPAPI 加密保存）")
        self.obs_pwd.setEchoMode(QLineEdit.Password)
        self.obs_pool_edit = QPlainTextEdit()
        self.obs_pool_edit.setPlaceholderText(
            "可选：备用小号池（每行一个：账号 密码）。当第一个小号被占用或掉线时自动无缝切下一个小号。"
        )
        self.obs_pool_edit.setFixedHeight(56)
        self.obs_port = QLineEdit()
        self.obs_port.setPlaceholderText("本机监听端口，默认 8765（FRP 自动映射至 zjc.rainplay.cn:25578）")
        self.obs_members = QLineEdit()
        self.obs_members.setPlaceholderText(
            '可选：成员白名单 JSON（如 {"口令A":"张三(47247122)"}）；留空表示开放模式，队友直接带自己的游戏名(ID)收发'
        )

        rg.addWidget(dim("跟随大号", small=True), 0, 0)
        rg.addWidget(self.lb_bound_main, 0, 1, 1, 3)
        rg.addWidget(dim("小号区服", small=True), 1, 0)
        rg.addWidget(self.obs_server, 1, 1)
        rg.addWidget(dim("本机端口", small=True), 1, 2)
        rg.addWidget(self.obs_port, 1, 3)
        rg.addWidget(dim("主用小号", small=True), 2, 0)
        rg.addWidget(self.obs_user, 2, 1)
        rg.addWidget(dim("小号密码", small=True), 2, 2)
        rg.addWidget(self.obs_pwd, 2, 3)
        rg.addWidget(dim("备用小号池", small=True), 3, 0)
        rg.addWidget(self.obs_pool_edit, 3, 1, 1, 3)
        rg.addWidget(dim("成员白名单", small=True), 4, 0)
        rg.addWidget(self.obs_members, 4, 1, 1, 3)
        rg.setColumnStretch(1, 1)
        rg.setColumnStretch(3, 1)
        self.relay_stack.addWidget(host_page)

        # 页 1：车队队友接收端
        remote_page = QWidget()
        cg = QGridLayout(remote_page)
        cg.setContentsMargins(0, 4, 0, 0)
        cg.setHorizontalSpacing(12)
        cg.setVerticalSpacing(8)
        self.ed_remote_url = QLineEdit()
        self.ed_remote_url.setPlaceholderText("FRP 中继服务器地址，例如 http://zjc.rainplay.cn:25578")
        self.ed_remote_token = QLineEdit()
        self.ed_remote_token.setPlaceholderText("发言署名或成员口令（留空则自动使用你登录的大号 昵称(游戏ID)）")
        cg.addWidget(dim("FRP 中继地址", small=True), 0, 0)
        cg.addWidget(self.ed_remote_url, 0, 1)
        cg.addWidget(dim("发言署名/口令", small=True), 1, 0)
        cg.addWidget(self.ed_remote_token, 1, 1)
        cg.addWidget(
            dim("说明：启动网页大厅后自动连接该 FRP 地址，房间聊天将实时显示到网页悬浮窗与你的 Unity 游戏左下角；你在游戏内按回车打字也会自动通过观战小号发出。", small=True),
            2, 0, 1, 2,
        )
        cg.setColumnStretch(1, 1)
        self.relay_stack.addWidget(remote_page)

        relay_card.add(self.relay_stack)

        relay_opt = QHBoxLayout()
        relay_opt.setSpacing(10)
        self.btn_save_observer = QPushButton("保存聊天中继配置")
        self.btn_save_observer.clicked.connect(self._save_observer)
        self.btn_open_relay_web = QPushButton("浏览器打开本机聊天室页")
        self.btn_open_relay_web.clicked.connect(self._open_local_relay_browser)
        relay_opt.addWidget(self.btn_save_observer)
        relay_opt.addWidget(self.btn_open_relay_web)
        relay_opt.addStretch(1)
        relay_card.add_layout(relay_opt)
        self.lb_obs_hint = dim("", small=True)
        relay_card.add(self.lb_obs_hint)
        self.root.addWidget(relay_card)
        self.root.addStretch(1)

        self.obs_mode.currentIndexChanged.connect(self._sync_relay_mode_ui)
        self._load_profile()
        self._load_observer_profile()
        self._sync_relay_mode_ui()
        self.ed_user.textChanged.connect(self._update_launch_context)
        self.ed_pwd.textChanged.connect(self._update_launch_context)
        self.cmb_server.currentTextChanged.connect(self._update_launch_context)
        self._update_launch_context()

    def _sync_relay_mode_ui(self):
        mode = self.obs_mode.currentData()
        is_remote = (mode == "client_remote")
        self.relay_stack.setCurrentIndex(1 if is_remote else 0)
        is_local_only = (mode == "host_local")
        self.obs_port.setEnabled(not is_local_only)
        self.obs_members.setEnabled(not is_local_only)
        self.btn_open_relay_web.setVisible(not is_local_only)

    def _open_local_relay_browser(self):
        import webbrowser
        mode = self.obs_mode.currentData()
        if mode == "client_remote":
            url = self.ed_remote_url.text().strip() or "http://zjc.rainplay.cn:25578"
        else:
            port = self.obs_port.text().strip() or "8765"
            url = f"http://127.0.0.1:{port}/"
        if not url.startswith(("http://", "https://")):
            url = "http://" + url
        webbrowser.open(url)

    def _update_launch_context(self):
        u = self.ed_user.text().strip()
        srv = self.cmb_server.currentText()
        if u and self.ed_pwd.text():
            self.launch_context.setText(
                "已配置快捷登录档案 · 目标区服：%s（账号：%s）" % (srv, u)
            )
            if hasattr(self, "lb_bound_main"):
                self.lb_bound_main.setText(f"{u} · {srv}（小号将自动跟随此大号进房观战）")
        else:
            self.launch_context.setText("未填写账号密码 · 可拉起官方启动器或打开第三方网页大厅手动登录")
            if hasattr(self, "lb_bound_main"):
                self.lb_bound_main.setText("未填写（请在上方「快捷登录档案」填写大号，或在网页大厅登录后自动跟随）")

    def on_show(self):
        self.refresh()

    def _emit(self, text):
        self.log.append_line(str(text))

    def _set_busy(self, busy):
        self._busy = busy
        for b in (self.btn_start_swap, self.btn_start_relay,
                  self.btn_restore, self.btn_save_observer):
            b.setEnabled(not busy)

    def _load_profile(self):
        if self._profile_loaded:
            return
        self._profile_loaded = True
        try:
            prof = backend.quick_login_load() or {}
            self.ed_user.setText(str(prof.get("username") or ""))
            self.ed_pwd.setText(str(prof.get("password") or ""))
            self.chk_remember.setChecked(bool(prof.get("remember", True)))
            sv = str(prof.get("server") or "")
            if sv:
                idx = self.cmb_server.findData(sv)
                if idx >= 0:
                    self.cmb_server.setCurrentIndex(idx)
        except Exception:
            pass

    def _save_profile(self):
        try:
            backend.quick_login_save(
                self.ed_user.text().strip(),
                self.ed_pwd.text(),
                self.cmb_server.currentData() or self.cmb_server.currentText(),
                remember=self.chk_remember.isChecked(),
            )
            self.lb_main_hint.setText("已保存大号账号与目标区服配置")
            self.app.notify("快捷登录档案已保存")
        except Exception as exc:
            self.lb_main_hint.setText("保存失败：%s" % exc)

    def refresh(self):
        if self._refreshing:
            return
        self._refreshing = True

        def job(_w):
            gd = backend.game_dir()
            installed = backend.game_installed()
            pstat = backend.proxy_status_table()
            env_scan = backend.environment_scan()
            rules_cfg = backend.skin_load_rules()
            accel_on = backend.accel_running(timeout=0.3)
            return {
                "game_dir": gd,
                "installed": installed,
                "proxy": pstat,
                "env": env_scan,
                "rules": len(rules_cfg.get("rules") or []),
                "accel": accel_on,
                "admin": backend.is_admin(),
            }

        def done(d):
            self._refreshing = False
            if not d:
                return
            self.badge_admin.set_state(
                "管理员权限" if d["admin"] else "普通权限（建议提权）",
                "ok" if d["admin"] else "warn",
            )
            env_clean = bool((d["env"] or {}).get("clean"))
            if env_clean:
                self.badge_env.set_state("环境干净 · 基线正常", "ok")
            else:
                n_iss = len(d["env"].get("abnormal_local", [])) + len(d["env"].get("battle_issues", []))
                self.badge_env.set_state("发现 %d 项旧版残留" % n_iss, "warn")

            self.tile_game.set("已识别" if d["installed"] else "未找到目录")
            self.tile_game.setToolTip(d["game_dir"])

            p = d["proxy"] or {}
            rows = p.get("rows") or []
            ok_cnt = sum(1 for r in rows if r.get("ok") and r.get("hid") != "-")
            if p.get("canon_ok") and rows and ok_cnt == len(rows):
                self.tile_proxy.set("%d/%d 基线一致" % (ok_cnt, len(rows)))
            elif not rows:
                self.tile_proxy.set("待进局生成")
            else:
                self.tile_proxy.set("%d/%d 待同步" % (ok_cnt, len(rows)))

            self.tile_rules.set("%d 条" % d["rules"])
            self.btn_goto_skins.setText("外观规则 (%d)" % d["rules"])
            self.tile_accel.set("运行中" if d["accel"] else "未开启")

        self.app.run(job, on_done=done, quiet=True)

    def _quick_clean(self):
        if self._busy:
            return
        self._set_busy(True)
        self._emit("=== 开始深度清理旧版残留与冲突 DLL ===")

        def job(w):
            return backend.environment_deep_clean(emit=w.log.emit, kill_others=False, resync_proxy=True)

        def done(res):
            self._set_busy(False)
            if res:
                loc = res.get("local") or {}
                bat = res.get("battle") or {}
                self._emit(
                    "清理完成：本地异常 %d 文件 / %d 目录，战斗目录 %d 项"
                    % (
                        len(loc.get("removed_files", [])),
                        len(loc.get("removed_dirs", [])),
                        len(bat.get("removed", [])),
                    )
                )
                self.app.notify("环境清理并同步基线完成")
            self.refresh()

        self.run(job, on_done=done, log=self._emit)

    def _load_observer_profile(self):
        try:
            prof = backend.observer_profile_load() or {}
            self.obs_user.setText(str(prof.get("username") or ""))
            self.obs_pwd.setText(str(prof.get("password") or ""))
            srv = str(prof.get("server") or "联通二区")
            idx = self.obs_server.findData(srv)
            if idx >= 0:
                self.obs_server.setCurrentIndex(idx)
            accounts = prof.get("accounts") or []
            extra_lines = [
                f"{a['username']} {a['password']}"
                for a in accounts
                if isinstance(a, dict)
                and a.get("username")
                and a.get("password")
                and a.get("username") != prof.get("username")
            ]
            self.obs_pool_edit.setPlainText("\n".join(extra_lines))
            self.obs_port.setText(str(prof.get("relayPort") or 8765))
            members = prof.get("members") or {}
            self.obs_members.setText(json.dumps(members, ensure_ascii=False) if members else "")
            self.ed_remote_url.setText(str(prof.get("remoteUrl") or "http://zjc.rainplay.cn:25578"))
            self.ed_remote_token.setText(str(prof.get("remoteToken") or ""))
            if prof.get("remoteUrl") and not prof.get("username"):
                self.obs_mode.setCurrentIndex(2)
            elif prof.get("chatToGame") and not prof.get("relayPort"):
                self.obs_mode.setCurrentIndex(1)
            else:
                self.obs_mode.setCurrentIndex(0)
        except Exception as exc:
            self.lb_obs_hint.setText("读取小号配置失败：%s" % exc)

    def _observer_payload(self):
        mode = self.obs_mode.currentData()
        try:
            port = int(self.obs_port.text().strip() or 8765)
        except ValueError:
            raise ValueError("中继端口必须为数字")
        if not 1 <= port <= 65535:
            raise ValueError("中继端口须在 1–65535 之间")
        raw = self.obs_members.text().strip()
        members = {}
        if raw:
            try:
                members = json.loads(raw)
            except ValueError as exc:
                raise ValueError("成员白名单须为 JSON 对象（或留空使用开放模式）") from exc
            if not isinstance(members, dict):
                raise ValueError("成员白名单须为 JSON 对象")
            members = {
                str(name).strip(): str(label).strip()
                for name, label in members.items()
                if str(name).strip() and str(label).strip()
            }
        accounts = []
        seen = set()
        u0 = self.obs_user.text().strip()
        p0 = self.obs_pwd.text()
        if u0 and p0:
            accounts.append({"username": u0, "password": p0})
            seen.add(u0)
        for line in self.obs_pool_edit.toPlainText().splitlines():
            ln = line.strip()
            if not ln:
                continue
            parts = ln.replace("，", " ").replace(",", " ").replace("：", " ").replace(":", " ").split()
            if len(parts) < 2:
                raise ValueError(f"备用小号格式应为「账号 密码」：{ln}")
            u, p = parts[0].strip(), " ".join(parts[1:])
            if u and p and u not in seen:
                accounts.append({"username": u, "password": p})
                seen.add(u)
        if not u0 and accounts:
            u0, p0 = accounts[0]["username"], accounts[0]["password"]
        return {
            "mode": mode,
            "username": u0,
            "password": p0,
            "accounts": accounts,
            "server": self.obs_server.currentData() or self.obs_server.currentText(),
            "chatToGame": mode in ("host_both", "host_local"),
            "relayPort": port,
            "members": members,
            "remoteUrl": self.ed_remote_url.text().strip(),
            "remoteToken": self.ed_remote_token.text().strip(),
        }

    def _save_observer(self):
        try:
            obs = self._observer_payload()
            backend.observer_profile_save(
                obs["username"], obs["password"], obs["server"],
                chat_to_game=obs["chatToGame"], relay_port=obs["relayPort"],
                members=obs["members"], accounts=obs["accounts"],
                remote_url=obs["remoteUrl"], remote_token=obs["remoteToken"],
            )
            self.lb_obs_hint.setText(
                "已保存聊天中继配置（小号池 %d 个 · 端口 %d）" % (len(obs["accounts"]), obs["relayPort"])
            )
            self.app.notify("小号池与中继配置已保存")
        except Exception as exc:
            self.lb_obs_hint.setText("保存失败：%s" % exc)

    def _launch_third_party(self, observer=None):
        if self._busy:
            return
        self._set_busy(True)
        observer = {} if observer is None else observer
        user = self.ed_user.text().strip()
        pwd = self.ed_pwd.text()
        server = self.cmb_server.currentData() or self.cmb_server.currentText()
        remember = self.chk_remember.isChecked()
        self._emit("=== 第三方客户端启动（本地网页大厅 + 无感重连战斗协议） ===")

        def job(w):
            try:
                backend.proxy_sync_now(emit=w.log.emit)
            except Exception as exc:
                w.log.emit("[!] 代理同步提示：%s" % exc)
            return backend.launch_local_client(
                user, pwd, server,
                remember=remember,
                with_skin_inject=True,
                emit=w.log.emit,
                observer=observer,
            )

        def done(res):
            self._set_busy(False)
            if isinstance(res, tuple) and len(res) >= 2:
                ok, msg = res[0], res[1]
                self.app.notify(str(msg) if ok else "启动失败：" + str(msg))
            self.refresh()

        self.run(job, on_done=done, log=self._emit)

    def _launch_chat_relay(self):
        try:
            obs = self._observer_payload()
        except Exception as exc:
            self.lb_obs_hint.setText("配置错误：%s" % exc)
            self.app.notify("聊天中继配置错误：" + str(exc))
            return
        mode = obs["mode"]
        backend.observer_profile_save(
            obs["username"], obs["password"], obs["server"],
            chat_to_game=obs["chatToGame"], relay_port=obs["relayPort"],
            members=obs["members"], accounts=obs["accounts"],
            remote_url=obs["remoteUrl"], remote_token=obs["remoteToken"],
        )
        launch_obs = dict(obs)
        if mode == "client_remote":
            if not launch_obs["remoteUrl"]:
                self.app.notify("请先填写 FRP 中继服务器地址")
                return
            self._emit("=== 车队队友接收端启动（连接 FRP 实时收发房间聊天：%s） ===" % launch_obs["remoteUrl"])
            launch_obs["username"] = ""
            launch_obs["password"] = ""
            launch_obs["accounts"] = []
            launch_obs["relayPort"] = 0
            self._launch_third_party(observer=launch_obs)
        elif mode == "host_local":
            if not launch_obs["username"] or not launch_obs["password"]:
                self.app.notify("未填写观察小号，已按普通第三方启动（不开启聊天中继）")
                launch_obs["accounts"] = []
                self._launch_third_party(observer=launch_obs)
                return
            self._emit("=== 本机小号自动跟随模式（备用池 %d 个小号 · 同步到大号画面） ===" % len(launch_obs["accounts"]))
            launch_obs["relayPort"] = 0
            launch_obs["remoteUrl"] = ""
            self._launch_third_party(observer=launch_obs)
        else:
            if not launch_obs["username"] or not launch_obs["password"]:
                self.app.notify("未填写观察小号，已按普通第三方启动（不开启聊天中继）")
                launch_obs["accounts"] = []
                launch_obs["relayPort"] = 0
                self._launch_third_party(observer=launch_obs)
                return
            self._emit(
                "=== 房主中继服务端启动（小号池 %d 个自动跟房观战 + 端口 %d + FRP 同步） ==="
                % (len(launch_obs["accounts"]), launch_obs["relayPort"])
            )
            launch_obs["remoteUrl"] = ""
            self._launch_third_party(observer=launch_obs)

    def _launch(self, swap=True):
        if not swap:
            return self._launch_third_party()
        if self._busy:
            return
        self._set_busy(True)
        user = self.ed_user.text().strip()
        pwd = self.ed_pwd.text()
        server = self.cmb_server.currentData() or self.cmb_server.currentText()
        remember = self.chk_remember.isChecked()
        self._emit("=== 带换肤启动游戏 ===")

        def job(w):
            try:
                backend.proxy_sync_now(emit=w.log.emit)
            except Exception as exc:
                w.log.emit("[!] 代理同步提示：%s" % exc)
            if user and pwd:
                backend.quick_login_save(user, pwd, server, remember=remember)
                return backend.quick_login_launch(user, pwd, server, with_accel=False, emit=w.log.emit)
            ok, msg = backend.launch_game()
            w.log.emit(msg)
            return ok, msg

        def done(res):
            self._set_busy(False)
            if isinstance(res, tuple) and len(res) >= 2:
                ok, msg = res[0], res[1]
                self.app.notify(str(msg) if ok else "启动失败：" + str(msg))
            self.refresh()

        self.run(job, on_done=done, log=self._emit)

    def _restore(self):
        if self._busy:
            return
        self._set_busy(True)
        self._emit("=== 一键还原外观 ===")

        def job(w):
            return oneclick.restore(emit=w.log.emit)

        def done(res):
            self._set_busy(False)
            self._emit("还原完成" if res else "还原操作已结束")
            self.app.notify("已还原外观配置")
            self.refresh()

        self.run(job, on_done=done, log=self._emit)
