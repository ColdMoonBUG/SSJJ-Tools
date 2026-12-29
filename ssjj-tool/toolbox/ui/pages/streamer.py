# -*- coding: utf-8 -*-
"""直播模式与画面净化页：昵称/区服/战队/VIP伪装 + 战斗画面净化开关。"""
from __future__ import annotations

from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QGridLayout,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QPushButton, QSpinBox)

import backend
import quick_login
from ui.widgets import Badge, Card, ScrollPage, dim, page_header


class StreamerPage(ScrollPage):
    TITLE = "直播与净化"

    def __init__(self, app):
        super().__init__(app)
        self._refreshing = False

        self.root.addWidget(page_header(
            "直播模式与画面净化",
            "保护直播隐私（本地伪装昵称、区服、战队与 VIP 等级），并可按需隐藏战斗中遮挡视野的标记。"))

        # ---------------- 直播模式卡片
        sc = Card("直播模式（隐私伪装）",
                  "纯本地展示层替换，不修改服务器数据。开启大厅覆写后将在登录与微端标题栏同步生效。",
                  glyph="\uE714")
        self.badge_streamer = Badge("未开启")
        sc.add_header_widget(self.badge_streamer)

        self.chk_enabled = QCheckBox("启用直播模式")
        self.chk_lobby = QCheckBox("同时覆写大厅昵称 / 战绩昵称与微端标题栏（推荐）")
        sc.add(self.chk_enabled)
        sc.add(self.chk_lobby)

        g = QGridLayout()
        g.setHorizontalSpacing(14)
        g.setVerticalSpacing(10)

        self.ed_name = QLineEdit()
        self.ed_name.setPlaceholderText("例如：神秘玩家")
        self.cmb_server = QComboBox()
        self.cmb_server.setEditable(True)
        self.cmb_server.addItem("保持原区服（不伪装）", "")
        for sv in quick_login.SERVERS:
            sname = sv[0] if isinstance(sv, (tuple, list)) else (sv.get("name") if isinstance(sv, dict) else str(sv))
            self.cmb_server.addItem(sname, sname)
        self.ed_team = QLineEdit()
        self.ed_team.setPlaceholderText("留空则不修改战队名")
        self.sp_vip = QSpinBox()
        self.sp_vip.setRange(-1, 18)
        self.sp_vip.setSpecialValueText("不修改 VIP")
        self.sp_vip.setValue(-1)

        g.addWidget(dim("伪装昵称"), 0, 0)
        g.addWidget(self.ed_name, 0, 1)
        g.addWidget(dim("伪装区服"), 0, 2)
        g.addWidget(self.cmb_server, 0, 3)
        g.addWidget(dim("伪装战队"), 1, 0)
        g.addWidget(self.ed_team, 1, 1)
        g.addWidget(dim("VIP 等级"), 1, 2)
        g.addWidget(self.sp_vip, 1, 3)
        g.setColumnStretch(1, 1)
        g.setColumnStretch(3, 1)
        sc.add_layout(g)

        btns = QHBoxLayout()
        btns.setSpacing(8)
        self.btn_save = QPushButton("保存并应用直播配置")
        self.btn_save.setObjectName("Primary")
        self.btn_save.clicked.connect(self._save_streamer)
        self.btn_reset_lobby = QPushButton("恢复大厅默认显示")
        self.btn_reset_lobby.clicked.connect(self._restore_lobby)
        btns.addWidget(self.btn_save)
        btns.addWidget(self.btn_reset_lobby)
        btns.addStretch(1)
        sc.add_layout(btns)

        self.lb_streamer_msg = dim("", small=True)
        self.lb_streamer_msg.setWordWrap(True)
        sc.add(self.lb_streamer_msg)
        self.lb_patch_state = dim("大厅补丁状态：检查中…", small=True)
        self.lb_patch_state.setWordWrap(True)
        sc.add(self.lb_patch_state)
        self.root.addWidget(sc)

        # ---------------- 画面净化卡片
        cc = Card("战斗画面净化",
                  "只改变本机画面显示，不影响游戏判定；勾选后退出并重进战斗端生效。",
                  glyph="\uE727")
        self.switches = {}
        for key, label, tip in (
            ("bomb_sites", "隐藏 A/B 包点白色场景标记", "隐藏包点世界范围和屏幕图标，保留正常下包区域判定。"),
            ("teammate_names", "隐藏队友头顶名字", "仅隐藏角色头顶名字，不影响 Tab 计分板与玩家资料。"),
        ):
            cb = QCheckBox(label)
            cb.setToolTip(tip)
            cb.toggled.connect(lambda checked, k=key: self._save_cleanse(k, checked))
            self.switches[key] = cb
            cc.add(cb)
            cc.add(dim(tip, small=True))
        self.lb_cleanse_msg = dim("两个开关相互独立，默认全部关闭。", small=True)
        cc.add(self.lb_cleanse_msg)
        self.root.addWidget(cc)

        # ---------------- 对局发言屏蔽卡片
        self.root.addWidget(self._build_chat_mute_card())

        self.root.addStretch(1)

    def on_show(self):
        self.refresh()

    def refresh(self):
        if self._refreshing:
            return
        self._refreshing = True

        def job(_w):
            cfg = backend.streamer_load_config() or {}
            ps = {}
            try:
                from services import risk as risk_svc
                ps = risk_svc.streamer_patch_status() or {}
            except Exception:
                ps = {}
            mitm_hint = ""
            try:
                if cfg.get("enabled") and cfg.get("lobby_overlay"):
                    rcfg = backend.risk_config() or {}
                    accel_on = bool(backend.accel_running(timeout=0.3))
                    mitm_on = bool((rcfg.get("mitm") or {}).get("enabled"))
                    if not (accel_on and mitm_on):
                        mitm_hint = " · 提示：大厅 ID/VIP 伪装需保持「本地加速」与「HTTPS 拦截」开启后重新登录大厅"
            except Exception:
                pass
            st = backend.visual_cleanse_state() or {}
            mute_cfg = backend.chat_mute_load() or {}
            recent = backend.chat_mute_recent_players() or []
            return {
                "cfg": cfg,
                "ps": ps,
                "mitm_hint": mitm_hint,
                "cleanse": st,
                "mute_cfg": mute_cfg,
                "recent": recent,
            }

        def done(d):
            self._refreshing = False
            if not d:
                return
            cfg = d["cfg"]
            self.chk_enabled.setChecked(bool(cfg.get("enabled")))
            self.chk_lobby.setChecked(bool(cfg.get("lobby_overlay", True)))
            self.ed_name.setText(str(cfg.get("fake_name") or "神秘玩家"))
            self.ed_team.setText(str(cfg.get("fake_team") or ""))
            self.sp_vip.setValue(int(cfg.get("vip_level", -1)))
            sv = str(cfg.get("fake_server") or "")
            idx = self.cmb_server.findData(sv)
            if idx >= 0:
                self.cmb_server.setCurrentIndex(idx)
            else:
                self.cmb_server.setCurrentText(sv)
            self.badge_streamer.set_state("已开启" if cfg.get("enabled") else "未开启",
                                          "ok" if cfg.get("enabled") else "")
            ps = d["ps"] or {}
            if ps:
                patched = bool(ps.get("patched") or ps.get("active"))
                supported = bool(ps.get("supported"))
                cur_swf = ps.get("current_lobby") or ps.get("lobbyFileName") or ""
                if patched:
                    state_txt = "已就绪"
                elif supported:
                    state_txt = "已适配当前大厅（点「保存并应用」或下次登录自动生成）"
                elif cur_swf:
                    state_txt = "待更新（%s）" % (ps.get("support_reason") or "版本未匹配")
                else:
                    state_txt = "将在登录大厅时自动准备"
                self.lb_patch_state.setText(
                    "大厅补丁：%s%s%s"
                    % (state_txt, ("（%s）" % cur_swf) if cur_swf else "", d["mitm_hint"])
                )
            else:
                self.lb_patch_state.setText("大厅补丁：将在启用直播覆写并登录大厅时自动准备")

            st = d["cleanse"] or {}
            for key, cb in self.switches.items():
                cb.blockSignals(True)
                cb.setChecked(bool(st.get(key, False)))
                cb.blockSignals(False)
            self._refresh_chat_mute_ui(cfg=d["mute_cfg"], recent=d["recent"])

        run_fn = getattr(self.app, "run", None)
        if callable(run_fn):
            run_fn(job, on_done=done, quiet=True)
        else:
            done(job(None))

    def _save_streamer(self):
        enabled = self.chk_enabled.isChecked()
        lobby = self.chk_lobby.isChecked()
        fake_name = self.ed_name.text().strip() or "神秘玩家"
        fake_server = self.cmb_server.currentData()
        if fake_server is None:
            txt = self.cmb_server.currentText().strip()
            fake_server = "" if txt.startswith("保持原区服") else txt
        fake_team = self.ed_team.text().strip()
        vip = self.sp_vip.value()

        def job(_w):
            ok, msg = backend.streamer_save_config(
                enabled=enabled,
                fake_name=fake_name,
                lobby_overlay=lobby,
                fake_server=fake_server,
                fake_team=fake_team,
                vip_level=vip,
            )
            extra = ""
            if ok:
                try:
                    res = backend.streamer_lobby_experiment(install=(enabled and lobby))
                    if isinstance(res, dict) and res.get("pending"):
                        extra = "（大厅缓存将在下次登录时自动准备）"
                except Exception as exc:
                    extra = "（大厅同步提示：%s）" % exc
            return ok, str(msg) + extra

        def done(res):
            if res:
                ok, msg = res
                self.lb_streamer_msg.setText(msg)
                self.app.notify("直播配置已保存" if ok else "保存失败")
            self.refresh()

        self.app.run(job, on_done=done)

    def _restore_lobby(self):
        def job(_w):
            return backend.streamer_lobby_experiment(install=False)

        def done(_res):
            self.lb_streamer_msg.setText("已恢复大厅与微端默认显示")
            self.app.notify("大厅显示已恢复默认")

        self.app.run(job, on_done=done)

    def _save_cleanse(self, key, enabled):
        try:
            backend.visual_cleanse_set(key, enabled)
            self.lb_cleanse_msg.setText("已保存。退出并重新进入战斗端后生效。")
            self.app.notify("画面净化开关已保存")
        except Exception as exc:
            self.lb_cleanse_msg.setText("保存失败：%s" % exc)
            self.refresh()

    # ---------------------------------------------------------------- 对局发言屏蔽
    def _build_chat_mute_card(self):
        card = Card(
            "对局发言屏蔽",
            "在聊天解析前直接丢弃屏蔽玩家的发言，聊天栏完全不加载；局内约 0.5 秒热更新，无需重进对局。",
            glyph="\uE74F",
        )
        self.badge_chat_mute = Badge("未开启")
        card.add_header_widget(self.badge_chat_mute)

        self.chk_chat_mute = QCheckBox("启用对局发言屏蔽")
        self.chk_chat_mute.toggled.connect(self._chat_mute_toggle)
        card.add(self.chk_chat_mute)

        add_row = QHBoxLayout()
        add_row.setSpacing(8)
        self.ed_mute_name = QLineEdit()
        self.ed_mute_name.setPlaceholderText("输入要屏蔽的玩家昵称（支持带或不带 [电6] 区服前缀）")
        self.ed_mute_name.returnPressed.connect(self._chat_mute_add_from_input)
        self.btn_mute_add = QPushButton("添加屏蔽")
        self.btn_mute_add.setObjectName("Primary")
        self.btn_mute_add.clicked.connect(self._chat_mute_add_from_input)
        self.btn_mute_clear = QPushButton("清空名单")
        self.btn_mute_clear.clicked.connect(self._chat_mute_clear)
        add_row.addWidget(self.ed_mute_name, 1)
        add_row.addWidget(self.btn_mute_add)
        add_row.addWidget(self.btn_mute_clear)
        card.add_layout(add_row)

        pick_row = QHBoxLayout()
        pick_row.setSpacing(8)
        pick_row.addWidget(dim("本局玩家"))
        self.cmb_battle_players = QComboBox()
        self.cmb_battle_players.setPlaceholderText("进入对局后点右侧刷新获取本局玩家")
        self.btn_mute_pick = QPushButton("屏蔽所选")
        self.btn_mute_pick.clicked.connect(self._chat_mute_add_from_picker)
        self.btn_refresh_battle_players = QPushButton("刷新本局玩家")
        self.btn_refresh_battle_players.clicked.connect(self._refresh_chat_mute_ui)
        pick_row.addWidget(self.cmb_battle_players, 1)
        pick_row.addWidget(self.btn_mute_pick)
        pick_row.addWidget(self.btn_refresh_battle_players)
        card.add_layout(pick_row)

        self.lst_muted = QListWidget()
        self.lst_muted.setMinimumHeight(96)
        self.lst_muted.setMaximumHeight(140)
        self.lst_muted.itemDoubleClicked.connect(lambda _item: self._chat_mute_remove_selected())
        card.add(self.lst_muted)

        act_row = QHBoxLayout()
        act_row.setSpacing(8)
        self.btn_mute_remove = QPushButton("取消屏蔽选中")
        self.btn_mute_remove.clicked.connect(self._chat_mute_remove_selected)
        act_row.addWidget(self.btn_mute_remove)
        act_row.addWidget(dim("提示：双击列表项也可取消屏蔽；不影响系统与连杀通报。", small=True), 1)
        card.add_layout(act_row)

        self.lb_chat_mute_msg = dim("添加玩家后自动开启屏蔽，进入对局后随时增删均会实时生效。", small=True)
        self.lb_chat_mute_msg.setWordWrap(True)
        card.add(self.lb_chat_mute_msg)
        return card

    def _refresh_chat_mute_ui(self, cfg=None, recent=None):
        if cfg is None:
            cfg = backend.chat_mute_load() or {}
        enabled = bool(cfg.get("enabled", False))
        muted = list(cfg.get("muted_players") or [])

        self.chk_chat_mute.blockSignals(True)
        self.chk_chat_mute.setChecked(enabled)
        self.chk_chat_mute.blockSignals(False)

        self.lst_muted.clear()
        for name in muted:
            self.lst_muted.addItem(name)

        if enabled:
            self.badge_chat_mute.set_state("已开启 · %d 人" % len(muted), "ok")
        else:
            self.badge_chat_mute.set_state("未开启" if not muted else "已暂停 · %d 人" % len(muted), "")

        if recent is None:
            recent = backend.chat_mute_recent_players() or []
        import chat_mute as CM
        muted_keys = {m.casefold() for m in muted} | {CM.strip_server_tag(m).casefold() for m in muted}
        prev = self.cmb_battle_players.currentData()
        self.cmb_battle_players.clear()
        if recent:
            for name in recent:
                is_m = name.casefold() in muted_keys or CM.strip_server_tag(name).casefold() in muted_keys
                label = name + ("（已屏蔽）" if is_m else "")
                self.cmb_battle_players.addItem(label, name)
            idx = self.cmb_battle_players.findData(prev) if prev else 0
            self.cmb_battle_players.setCurrentIndex(idx if idx >= 0 else 0)
        else:
            self.cmb_battle_players.addItem("暂无对局玩家记录（进入战斗后点击刷新）", "")
            self.cmb_battle_players.setCurrentIndex(0)

    def _chat_mute_toggle(self, enabled):
        try:
            backend.chat_mute_set_enabled(bool(enabled))
            self.lb_chat_mute_msg.setText(
                "已开启对局发言屏蔽（约 0.5 秒热生效）。" if enabled else "已暂停对局发言屏蔽（名单仍保留）。"
            )
            self._refresh_chat_mute_ui()
        except Exception as exc:
            self.lb_chat_mute_msg.setText("保存失败：%s" % exc)
            self._refresh_chat_mute_ui()

    def _chat_mute_add_from_input(self):
        name = (self.ed_mute_name.text() or "").strip()
        ok, msg, _cfg = backend.chat_mute_add(name)
        if ok:
            self.ed_mute_name.clear()
            self.app.notify(msg)
        self.lb_chat_mute_msg.setText(msg)
        self._refresh_chat_mute_ui()

    def _chat_mute_add_from_picker(self):
        name = self.cmb_battle_players.currentData() or ""
        if not name:
            self.lb_chat_mute_msg.setText("当前没有可选择的本局玩家，请进入战斗后点「刷新本局玩家」或手动输入昵称。")
            return
        ok, msg, _cfg = backend.chat_mute_add(name)
        if ok:
            self.app.notify(msg)
        self.lb_chat_mute_msg.setText(msg)
        self._refresh_chat_mute_ui()

    def _chat_mute_remove_selected(self):
        item = self.lst_muted.currentItem()
        if item is None:
            self.lb_chat_mute_msg.setText("请先在屏蔽名单中选中一名玩家。")
            return
        ok, msg, _cfg = backend.chat_mute_remove(item.text())
        if ok:
            self.app.notify(msg)
        self.lb_chat_mute_msg.setText(msg)
        self._refresh_chat_mute_ui()

    def _chat_mute_clear(self):
        backend.chat_mute_clear()
        self.lb_chat_mute_msg.setText("已清空对局发言屏蔽名单。")
        self.app.notify("已清空屏蔽名单")
        self._refresh_chat_mute_ui()

    # ---------------------------------------------------------------- 自定义背景图（启动器 / 大厅 / 加载）
    def _build_bg_card(self):
        card = Card("自定义背景图（启动器 / 大厅 / 加载）",
                    "支持本地图片或填入随机图/图床 API 接口地址。配置自动保存在本机，加载背景图会在检测到 SingleSkinMod 时同步写入。",
                    glyph="\uEB9F")
        self._bg_controls = {}
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)
        for row_idx, (slot, label) in enumerate((
            ("launcher", "启动器背景图"),
            ("lobby", "大厅背景图"),
            ("loading", "加载背景图"),
        )):
            chk = QCheckBox(label)
            chk.toggled.connect(lambda on, s=slot: self._bg_toggle(s, on))
            ed = QLineEdit()
            ed.setPlaceholderText("填入图片直链 / 图片 API 接口（https://...）")
            btn_url = QPushButton("拉取接口")
            btn_url.clicked.connect(lambda _c=False, s=slot: self._bg_fetch_url(s))
            btn_pick = QPushButton("选择图片")
            btn_pick.clicked.connect(lambda _c=False, s=slot: self._bg_pick_local(s))
            btn_clear = QPushButton("恢复默认")
            btn_clear.clicked.connect(lambda _c=False, s=slot: self._bg_clear(s))
            grid.addWidget(chk, row_idx, 0)
            grid.addWidget(ed, row_idx, 1)
            grid.addWidget(btn_url, row_idx, 2)
            grid.addWidget(btn_pick, row_idx, 3)
            grid.addWidget(btn_clear, row_idx, 4)
            self._bg_controls[slot] = (chk, ed)
        grid.setColumnStretch(1, 1)
        card.add_layout(grid)
        self.lb_bg_msg = dim("提示：可直接选择本地图片或填入返回图片内容的 HTTPS 接口地址。", small=True)
        self.lb_bg_msg.setWordWrap(True)
        card.add(self.lb_bg_msg)
        return card

    def _refresh_bg_ui(self, force_text=False, cfg=None):
        if cfg is None:
            cfg = backend.bg_mod_load() or {}
        parts = []
        for slot, label in (("launcher", "启动器"), ("lobby", "大厅"), ("loading", "加载")):
            item = cfg.get(slot) or {}
            chk, ed = self._bg_controls[slot]
            chk.blockSignals(True)
            chk.setChecked(bool(item.get("enabled")))
            chk.blockSignals(False)
            display_val = str(
                item.get("image_url")
                or item.get("source_path")
                or item.get("image_path")
                or ""
            )
            if force_text or not ed.hasFocus():
                ed.setText(display_val)
            if item.get("image_path"):
                cnt = int(item.get("applied_count") or 0)
                st_txt = "已应用(%d)" % cnt if (item.get("enabled") and cnt > 0) else ("已开启" if item.get("enabled") else "已关闭")
                parts.append("%s:%s" % (label, st_txt))
        if parts:
            self.lb_bg_msg.setText("当前背景状态：" + " · ".join(parts))

    def _bg_toggle(self, slot, enabled):
        _ok, msg, _cfg = backend.bg_mod_set_enabled(slot, enabled)
        self.lb_bg_msg.setText(msg)
        self._refresh_bg_ui(force_text=False)

    def _bg_pick_local(self, slot):
        p, _ = QFileDialog.getOpenFileName(
            self, "选择背景图片", "",
            "图片文件 (*.png *.jpg *.jpeg *.webp *.bmp *.gif);;所有文件 (*.*)",
        )
        if not p:
            return
        _ok, msg, _cfg = backend.bg_mod_set_local(slot, p)
        self._refresh_bg_ui(force_text=True)
        self.lb_bg_msg.setText(msg)
        self.app.notify(msg)

    def _bg_fetch_url(self, slot):
        _chk, ed = self._bg_controls[slot]
        url = (ed.text() or "").strip()
        if not url:
            self.lb_bg_msg.setText("请先输入图片直链或 API 接口地址")
            return
        self.lb_bg_msg.setText("正在从接口拉取背景图…")

        def job(_w):
            return backend.bg_mod_set_url(slot, url)

        def done(res):
            if isinstance(res, tuple) and len(res) == 3:
                _ok, msg, _cfg = res
                self._refresh_bg_ui(force_text=True)
                self.lb_bg_msg.setText(msg)
                self.app.notify(msg)

        self.app.run(job, on_done=done)

    def _bg_clear(self, slot):
        _ok, msg, _cfg = backend.bg_mod_clear(slot)
        self._refresh_bg_ui(force_text=True)
        self.lb_bg_msg.setText(msg)
        self.app.notify(msg)
