# 本次改动说明（供复审）

> 这是收到时的改动记录，部分结论已被复审修正；现行状态见 [REVIEW.md](REVIEW.md)。

版本：v1.2.17（`versions\v1.2.17\dist\生死狙击工具箱.exe`）
改动时间：2026-12-02 晚

---

## 一、UI 改动（按需求逐条）

| 需求 | 文件 | 做法 |
|---|---|---|
| 一键启动不显示黄色「本地」 | `toolbox/ui/pages/home.py` | 删掉快捷卡 `本地资源库（效果一般，不推荐下载）`（warn 色那条） |
| 直播模式隐藏「保存并生效」 | `toolbox/ui/pages/oneclick.py` | `btn_streamer_apply.setVisible(False)` |
| 直播模式隐藏「准备大厅显示」 | `toolbox/ui/pages/oneclick.py` | `btn_streamer_lobby_test.setVisible(False)` |
| 直播模式「填了就默认全开」 | `toolbox/ui/pages/oneclick.py` | 新增 600ms 防抖 `QTimer`；任一字段变动即自动 `_save_streamer_config(source="auto")`，且有内容时自动勾选 `chk_streamer_mode` |
| 不显示「换服注入」 | `toolbox/ui/main_window.py` | `NAV` 里删除 `("换肤注入","risk")` 项（页面对象保留，只是不给入口） |
| 不显示「武器皮肤与加载图」 | `toolbox/ui/main_window.py` | `NAV` 里删除 `("武器皮肤与加载图","look")` 项 |
| 画面净化只保留前两个 | `toolbox/ui/pages/cleanse.py` | 删除第三个 `battle_loading_background`（隐藏战斗启动加载背景图）的开关定义 |
| 本地加速 + 资源下载合并 | `toolbox/ui/main_window.py` | `NAV` 里两条合成一条 `("加速与资源","accel")`；`res` 页面保留但不进导航，`accel.py` 里加了跳转辅助 `_open_resources(page)` |
| 本地客户端入口移除 | `toolbox/ssjj_toolbox.py` / `build_exe.py` | `--local-client-ui` 分支已改为直接返回；构建不再打包 `protocol_client` → 体积 102MB → 67MB |

## 二、检测相关

| 改动 | 文件 | 说明 |
|---|---|---|
| 强杀模式默认开 | `risk/payload/Loader.cs` `HardMode()` | 配置文件不存在时返回 `true`（只有显式写 `off` 才关）。对应 v1.2.5 时代那套「全部 hook 拦截」 |
| 移除 npgg 主动加载 | `risk/payload/Loader.cs` `NpggState()` | 删掉 `LoadLibraryA("npggNT64.des")`，只 `GetModuleHandleA` 探测。**已撤掉 `GET_MODULE_HANDLE_EX_FLAG_PIN`**（会让 npgg 无法自行卸载） |
| 画面净化默认关 | `%LOCALAPPDATA%\ssjj-toolbox\visual_cleanse.json` | 三个开关全部 `false`。它是 1.2.5 **不存在**的模块，装了 3 个 hook（含 `BattleLoadingViewModel.Start`），是目前锁定的头号检测嫌疑 |

## 三、进程生命周期

| 改动 | 文件 | 说明 |
|---|---|---|
| 启动暴力全杀 | `toolbox/ssjj_toolbox.py` `_force_kill_all()` | 启动时先杀：`SSJJ_BattleClient_Unity`、`MicroClient`、`AirLobbyPreloader`、`GameMon64.des`、`GameMon.des`、`npsc64.des`、`npsc.des`、旧工具箱同名进程。实测可正确结束并回报 PID |
| 清理逻辑增强 | `toolbox/ssjj_toolbox.py` `_kill_other_gui_instances` | 增加「同目录任意 exe」匹配；不再放过 `--local-client-ui` 残留 |
| 退出更快 | 同上 硬退线程 | 等待 20s → 4s |

## 四、历史结论（复审时请重点看这条）

`docs/np-234-and-detection-notes.md` 记录了完整实测：

1. **234 只发给「持大厅连接」的进程**。官方微端持大厅时，实测 184 秒零断线；自建大厅持连接时 153 秒必被踢。
2. **任何客户端伪造应答都无效**（`type=5` 空包/回显挑战/`type=4` 心跳，服务端不看内容）。
3. **Python 进程里加载 npgg 调导出是空转**（GameMon 不认宿主，`:2200` 零流量）。
4. **进程内同票重连走不通**（断开瞬间角色被摘，旧票重放被无视）。
5. 崩溃 `npggNT64.des_unloaded + 0xc0000005` 源于主动 `LoadLibraryA`。

## 五、未验证 / 存疑

- 强杀模式默认开后，是否与 npgg 冲突（v1.2.5 时代确实没有 `Shield.cs`，但当时也没有 open-close 检测）。
- `VisualCleanse` 关掉后是否就不再被检测——封号期间无法验证。
- `GGRelay.cs`（234 中继）保留但从未成功；如需精简可删。
