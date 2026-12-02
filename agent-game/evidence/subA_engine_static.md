# 子代理 A 证据报告：引擎与静态分析（第一轮）

- **目标游戏**：《生死狙击》（SSJJ-4399 / Wooduan 微端）
- **安装根目录**：`C:\Program Files (x86)\Wooduan\SSJJ-4399`
- **操作性质**：只读目录盘点、PE/SHA256 指纹采集、Unity 元数据与托管程序集静态解析（未改动任何游戏原文件）
- **采集时间**：2026-11-27

---

## 1. 目录结构与组件关系盘点

`C:\Program Files (x86)\Wooduan\SSJJ-4399` 顶层包含以下核心目录与入口：

| 组件角色 | 路径 | 说明 |
|---|---|---|
| 主启动器 | `WDlauncher.exe` | Wooduan 启动器（x86，版本 `1.0.1.477`，根 `patch_version.conf = 1.0.1.477`） |
| 64 位微端外壳 | `MicroClient64\MicroClient.exe` | 64 位微端主程序（x64，版本 `1.0.1.477`） |
| 旧版/预加载大厅 | `Lobby\AirLobbyPreloader.exe` | Air 大厅预加载器（x86） |
| Unity 大厅 | `UnityLobby\<id>\UnityLobby.exe` | 多实例/多渠道目录（`2, 3, 5, 8, 9, 14, 16` 等），32 位 Unity 2019.4.14f1 + Mono |
| **Unity 战斗客户端** | `battle\<id>_64\SSJJ_BattleClient_Unity.exe` | 共 9 个子目录（`2_64, 3_64, 5_64, 8_64, 9_64, 10_64, 11_64, 12_64, 16_64`），经比对**全部 9 个目录的 `patch_version.conf`（`1.0.1.698`）、`SSJJ_BattleClient_Unity.exe` 及 `Assembly-CSharp.dll` SHA256 完全一致** |

以下以 `battle\10_64` 作为代表目录（其余 `*_64` 二进制完全一致）记录完整指纹。

---

## 2. 关键可执行文件与核心模块指纹

| 模块 / 文件 | 完整路径 | 大小 (Bytes) | PE 架构 | 文件/产品版本 | SHA256 |
|---|---|---:|---|---|---|
| 启动器 | `C:\Program Files (x86)\Wooduan\SSJJ-4399\WDlauncher.exe` | 2,494,568 | x86 (`0x014c`) | `1.0.1.477` | `C6AA381C4481C8E5DAC49020C365B376B56B0A067B49966ACD971AC70ED1C9D5` |
| 微端外壳 | `C:\Program Files (x86)\Wooduan\SSJJ-4399\MicroClient64\MicroClient.exe` | 5,250,664 | x64 (`0x8664`) | `1.0.1.477` | `37A10148E146CB3E62E4234E9865AB9161989655BBCE5D43BA34AAE8860FB746` |
| Air 大厅预加载 | `C:\Program Files (x86)\Wooduan\SSJJ-4399\Lobby\AirLobbyPreloader.exe` | 138,856 | x86 (`0x014c`) | 无 | `F59D1FB6A1D7410F58D596DB82BAC236539702E0E4755EDD11CB94FBA590815B` |
| Unity 大厅 | `C:\Program Files (x86)\Wooduan\SSJJ-4399\UnityLobby\16\UnityLobby.exe` | 651,880 | x86 (`0x014c`) | `2019.4.14.4208613` | `561C0336A2E6BCA99F3B6B906F63E823FCB6DDB090C827CC27B70C82A9084589` |
| Unity 大厅引擎 | `C:\Program Files (x86)\Wooduan\SSJJ-4399\UnityLobby\16\UnityPlayer.dll` | 20,090,984 | x86 (`0x014c`) | `2019.4.14.4208613` | `77699E9B0FD76AB760DAEA78B88F150EE4E827901F3B8BECAAE4D5AE98CD6FE8` |
| **战斗客户端 EXE** | `C:\Program Files (x86)\Wooduan\SSJJ-4399\battle\10_64\SSJJ_BattleClient_Unity.exe` | 662,632 | **x64 (`0x8664`)** | `2019.4.14.4208613` | `60643AB829D7FA7BE17C1569269F1DEE0DB276F23AD1E8E94B952E959DD5892E` |
| **战斗引擎核心** | `C:\Program Files (x86)\Wooduan\SSJJ-4399\battle\10_64\UnityPlayer.dll` | 25,927,992 | **x64 (`0x8664`)** | `2019.4.14.4208613` | `99023E248F50B35CA5CE254D9567317603D32B85BD3DF8DD916A68CAF083A43F` |
| **Mono 运行时** | `C:\Program Files (x86)\Wooduan\SSJJ-4399\battle\10_64\MonoBleedingEdge\EmbedRuntime\mono-2.0-bdwgc.dll` | 4,977,256 | **x64 (`0x8664`)** | 无 | `A101BB4194EDFEC0E4D556057C48A681AD5FA894B58F465822A4B906BBBB6114` |
| 同目录 `hid.dll` | `C:\Program Files (x86)\Wooduan\SSJJ-4399\battle\10_64\hid.dll` | 113,152 | x64 (`0x8664`) | 无 | `84AFC66F82F240AF6FAF359B48D646A4B5723B4C380874B2ACF8D5BEA80DF6ED` |
| 崩溃处理程序 | `C:\Program Files (x86)\Wooduan\SSJJ-4399\battle\10_64\UnityCrashHandler64.exe` | 1,097,528 | x64 (`0x8664`) | 无 | `38DAEF69EC251AACE02588AAC27E32E0A77D3EDDC68088131AD6356FF5ED34AD` |
| **主游戏托管集（加密）** | `...\battle\10_64\SSJJ_BattleClient_Unity_Data\Managed\Assembly-CSharp.dll` | 9,454,080 | **非标准 PE（磁盘加密）** | 无 | `6C590747CA885588A55F612C75F1428B30C70DB2A0F0A4E4A8B5BF2C52108295` |
| 托管集 firstpass | `...\Managed\Assembly-CSharp-firstpass.dll` | 87,656 | IL/AnyCPU (`0x014c`) | `0.0.0.0` | `3F153CBA6C277EAC89193BAC08B085C453790AA63919CFE23DBB81FDBD85F003` |
| **Entitas ECS 库** | `...\Managed\SSJJEntitas_Library.dll` | 730,216 | IL/AnyCPU (`0x014c`) | — | `0F4F93C3FE93EC5DD0EB7028BDA556AD4FA784D0955F2F63136C1614C4A16FBF` |
| 协议/契约库 | `...\Managed\SSJJ.Contract.dll` | 1,390,184 | IL/AnyCPU (`0x014c`) | — | 见脚本输出 |
| 基础库 | `...\Managed\SSJJBase_Library.dll` | 178,792 | IL/AnyCPU (`0x014c`) | — | `AA99CCEA6984E68AF0E119CE4BB14CABCE5FCFCBCA0B0F80C91B34B5E9B77DE7` |
| 动画与骨骼库 | `...\Managed\SSJJAnim_Library.dll` | 76,904 | IL/AnyCPU (`0x014c`) | — | `F1B8DA6B48E7E9722EC46A4026622C605BF6C83B03DB15E5C8564565AA7BC179` |

### 关键原生插件（`SSJJ_BattleClient_Unity_Data\Plugins\`）
共 18 个原生 DLL，值得关注的有：`AcePackage.dll`（23,656 B，ACE 相关封装）、`AccessProcessMemory.dll`（23,144 B）、`SSJJ1Plugin.dll`（142,440 B）、`WizzardEngine.dll`（1,094,248 B）、`PhysX3_x64.dll` 等。

---

## 3. 引擎版本、渲染接口与脚本后端交叉确认

1. **Unity 引擎版本（已证实）**：`2019.4.14f1`（构建哈希 `4037e52648cd`）
   - 证据 1：`SSJJ_BattleClient_Unity.exe` 与 `UnityPlayer.dll` 文件版本均为 `2019.4.14.4208613`。
   - 证据 2：`SSJJ_BattleClient_Unity_Data\globalgamemanagers` 文件头 ASCII 明确包含 `2019.4.14f1`。
   - 证据 3：`C:\Users\Administrator\AppData\LocalLow\Wooduan\生死狙击微端战斗\Player.log` 记录 `Initialize engine version: 2019.4.14f1 (4037e52648cd)`。
2. **渲染接口（已证实）**：**Direct3D 11**（`Direct3D 11.0 [level 11.1]`）
   - 证据：`Player.log` 记录 `Forcing GfxDevice: Direct3D 11`、`GfxDevice: creating device client; threaded=1`、`Renderer: NVIDIA GeForce GTX 1650 (ID=0x1f0a)`。
   - `boot.config` 配置：`gfx-enable-gfx-jobs=1`、`gfx-enable-native-gfx-jobs=1`、`wait-for-native-debugger=0`、`vr-enabled=0`。
3. **脚本后端（已证实）**：**Mono（MonoBleedingEdge / x64）**
   - 证据：存在 `MonoBleedingEdge\EmbedRuntime\mono-2.0-bdwgc.dll`（x64），不存在 `GameAssembly.dll` 或 `global-metadata.dat`（非 IL2CPP）。
4. **托管程序集静态解析评估**：
   - `Managed\` 目录共 160 个 DLL。
   - **仅 2 个 DLL 在磁盘上经过加密/变形**，无法直接以标准 PE/CLI 元数据解析：
     - `Assembly-CSharp.dll`（9,454,080 B）：文件头前 16 字节为 `4D E6 B5 BB 52 4E 4B 4B 47 47 4B 4B 56 97 A2 4B`（非标准 MZ/PE，且原 0x00 填充区呈现连续 `0x4B`，推测在 `mono-2.0-bdwgc.dll` 加载阶段解密）。
     - `Magic.dll`（5,120 B）：文件头魔数 `0xC64D`（非标准 MZ）。
   - **其余 158 个托管 DLL 均为未加密的标准 .NET 程序集**，可直接通过 `System.Reflection.Metadata` 完整静态解析，其中包括核心 ECS 数据模型 `SSJJEntitas_Library.dll`（723 个类型）、协议结构 `SSJJ.Contract.dll`、骨骼动画库 `SSJJAnim_Library.dll` 等。
   - **Dump 评估**：若后续需要查看 `Assembly-CSharp.dll` 中的业务系统/控制器逻辑，需在运行时从 Mono 内存或解密逻辑后导出明文 `Assembly-CSharp.dll`；但核心 ECS 实体/组件/相机/骨骼的数据结构定义已可直接从 `SSJJEntitas_Library.dll` 与 `SSJJAnim_Library.dll` 静态获取。

---

## 4. 候选类、字段与方法清单（均来自真实静态元数据解析，标注“候选”）

以下符号全部直接解析自 `SSJJEntitas_Library.dll`、`SSJJ.Contract.dll`、`SSJJAnim_Library.dll` 与 `SSJJBase_Library.dll`，作为阶段 2 运行时偏移与指针链定位的**候选**目标：

### 4.1 全局上下文与玩家实体列表（候选）
- `Contexts`（`SSJJEntitas_Library.dll`）
  - 静态单例字段：`_sharedInstance`
  - 上下文字段：`<player>k__BackingField`（`PlayerContext`）、`<worldCamera>k__BackingField`（`WorldCameraContext`）、`<battleRoom>k__BackingField`、`<weapon>k__BackingField`、`<sceneObject>k__BackingField`
- `PlayerContext` / `PlayerEntity` / `PlayerComponentsLookup`（`SSJJEntitas_Library.dll`）
  - `PlayerEntity` 标记字段：`cameraOwnerComponent`（本地玩家/相机归属候选）、`firstPersonViewComponent`、`friendlyComponent`（友军标记候选）、`hideComponent`、`destroyComponent`
  - `Assets.Sources.Components.Common.EntityIdComponent`：`Value`

### 4.2 阵营 / 队伍与基础信息（候选）
- `Assets.Sources.Components.Player.Flags.FriendlyComponent`（`PlayerEntity.friendlyComponent`，友军布尔/标记组件）
- `Assets.Sources.Components.Player.TeamNameComponent`：`TeamName`
- `Assets.Sources.Components.Player.BasicInfoComponent`：`Current`、`Next`、`ViewAnimInfo`、`CareerInfo`、`SkinName`、`IsPart`
- `NetData.KillPlayerInfoData`（`SSJJ.Contract.dll`）：`_killTeam`、`_bekillTeam`

### 4.3 生命值与存活状态（候选）
- `Assets.Sources.Components.Common.LifeComponent`：`IsDead`
- `Assets.Sources.Components.Common.LifeTimeComponent`：`CreateTime`、`LifeTime`
- `NetData.GeneralPveSceneItemEntityData`（`SSJJ.Contract.dll`）：`_hp`、`_maxHp`、`_x`、`_y`、`_z`、`_state`
- 注：`Assets.Sources.Components.BattleServer.HealthComponent` 字段为 `IsConnected, ReConnectCount, ReConnectStartTime`，属于网络连接健康度，**已排除**为角色血量。角色具体数值型 HP 字段预计位于 `BasicInfoComponent.Current` 对应数据结构或加密的 `Assembly-CSharp.dll` 中，待阶段 2 进一步核查。

### 4.4 3D 坐标、受击盒（HitBox）与骨骼（候选）
- `Assets.Sources.Components.Common.PositionComponent`：`Origin`
- `Assets.Sources.Components.Common.HitBoxComponent`：`HitBoxList`、`HitPreliminaryGeo`、`BonetTransform`、`HitBoxBrushDirty`、`HitBoxBrush`
- `NetData.HitBoxData`（`SSJJ.Contract.dll`）：`_x`、`_y`、`_z`、`_sizeX`、`_sizeY`、`_sizeZ`、`_rotationX`、`_rotationY`
- `SSJJAnim.GameObjectBoneMap`（`SSJJAnim_Library.dll`）：`BoneMap`
- `SSJJAnim.Player.SJAnimationPlayer`（`SSJJAnim_Library.dll`）：字段 `_bones`、`_maskBones`、`_boneOriginal`；方法 `GetBone`、`SetIsTpsAnim`

### 4.5 相机与视角 Pitch / Yaw（候选）
- `WorldCameraContext` / `WorldCameraEntity` / `WorldCameraComponentsLookup`（`SSJJEntitas_Library.dll`）
- `Assets.Sources.Components.Camera.CameraTransformComponent`：`Yaw`、`Pitch`、`Roll`、`position`、`Fov`
- `Assets.Sources.Components.Camera.CameraDataComponent`：`CameraYawAddValue`、`CameraPitchAddValue`、`CameraYawXP`、`CameraPitchXP`、`Fov`、`IsTps`
- `Assets.Sources.Components.Camera.UnityObjectsComponent`：`nodeEye`、`nodeEye1`、`nodeEye2`、`mainCamera`
- `Assets.Sources.Components.Common.OrientationComponent`：`Yaw`、`Pitch`、`Roll`、`MoveYaw`、`MovePitch`、`MoveRoll`、`ActThirdMoveInterYaw`
- `SSJJBase.Constant.PlayerCameraModeEnum`（`SSJJBase_Library.dll`）：`First`、`Third`
