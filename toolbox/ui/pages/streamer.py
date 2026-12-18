# -*- coding: utf-8 -*-
"""直播模式与画面净化页：昵称/区服/战队/VIP伪装 + 战斗画面净化开关。"""
from __future__ import annotations

from PySide6.QtWidgets import (QCheckBox, QComboBox, QGridLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QSpinBox)

import backend
import quick_login
from ui.widgets import Badge, Card, ScrollPage, dim, page_header


class StreamerPage(ScrollPage):
    TITLE = "直播与净化"

    def __init__(self, app):
        super().__init__(app)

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

        self.root.addStretch(1)

    def on_show(self):
        self.refresh()

    def refresh(self):
        cfg = backend.streamer_load_config() or {}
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
        try:
            from services import risk as risk_svc
            ps = risk_svc.streamer_patch_status() or {}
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
                mitm_hint = ""
                try:
                    if cfg.get("enabled") and cfg.get("lobby_overlay"):
                        rcfg = backend.risk_config() or {}
                        accel_on = bool(backend.accel_running())
                        mitm_on = bool((rcfg.get("mitm") or {}).get("enabled"))
                        if not (accel_on and mitm_on):
                            mitm_hint = " · 提示：大厅 ID/VIP 伪装需保持「本地加速」与「HTTPS 拦截」开启后重新登录大厅"
                except Exception:
                    pass
                self.lb_patch_state.setText(
                    "大厅补丁：%s%s%s"
                    % (state_txt, ("（%s）" % cur_swf) if cur_swf else "", mitm_hint)
                )
            else:
                self.lb_patch_state.setText("大厅补丁：将在启用直播覆写并登录大厅时自动准备")
        except Exception:
            self.lb_patch_state.setText("大厅补丁：将在启用直播覆写并登录大厅时自动准备")

        st = backend.visual_cleanse_state() or {}
        for key, cb in self.switches.items():
            cb.blockSignals(True)
            cb.setChecked(bool(st.get(key, False)))
            cb.blockSignals(False)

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
