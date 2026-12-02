# 子代理 A 证据报告：深度静态 ECS 布局与 Mono 符号导出（第二轮）

- **目标构建**：`SSJJ_BattleClient_Unity.exe`（`battle\10_64`，`patch_version = 1.0.1.698`，Unity `2019.4.14f1` x64 Mono）
- **解析源**：
  - `SSJJEntitas_Library.dll`（`SHA256: 0F4F93C3FE93EC5DD0EB7028BDA556AD4FA784D0955F2F63136C1614C4A16FBF`）
  - `Entitas.dll`
  - `SSJJ.Contract.dll`
  - `MonoBleedingEdge\EmbedRuntime\mono-2.0-bdwgc.dll`（`SHA256: A101BB4194EDFEC0E4D556057C48A681AD5FA894B58F465822A4B906BBBB6114`）
- **状态说明**：以下全部字段名、字段类型、继承关系、常量索引与导出 RVA 均直接解析自未加密 PE/CLI 元数据与导出表（**已证实静态结构**；运行时内存偏移需由子代理 B 通过 Mono 元数据 API 或内存抽样进一步确认）。

---

## 1. 核心 Entitas 基类布局（`Entitas.dll`）

### 1.1 `Entitas.Context<TEntity>`（基类：`Entitas.IContext<TEntity>`）
| 字段名 | 字段类型 | 用途说明 |
|---|---|---|
| `_totalComponents` | `Int32` | 组件槽位总数 |
| `_componentPools` | `Stack<Entitas.IComponent>[]` | 组件对象池 |
| `_contextInfo` | `Entitas.ContextInfo` | 上下文元信息 |
| `_aercFactory` | `Func<IEntity, IAERC>` | 引用计数工厂 |
| `_reusableEntities` | `Stack<TEntity>` | 可复用实体栈 |
| `_retainedEntities` | `HashSet<TEntity>` | 活跃/持有实体集合（核心遍历候选） |
| `_groups` | `Dictionary<IMatcher<TEntity>, IGroup<TEntity>>` | 匹配器分组缓存 |
| `_groupsForIndex` | `List<IGroup<TEntity>>[]` | 按组件索引分组 |
| `_entityIndices` | `Dictionary<String, IEntityIndex>` | 实体索引表（如 `EntityId`） |
| `_creationIndex` | `Int32` | 创建递增索引 |
| `_entitiesCache` | `List<Entitas.IEntity>` | 实体列表缓存（遍历候选） |

### 1.2 `Entitas.Entity`（基类：`System.Object`）
| 字段名 | 字段类型 | 用途说明 |
|---|---|---|
| `OnComponentAdded` / `Removed` / `Replaced` / `OnEntityReleased` / `OnDestroyEntity` | `Entitas.Entity*` 委托 | 事件回调 |
| `_creationIndex` | `Int32` | 实体创建序号 |
| `_isEnabled` | `Boolean` | 实体是否启用/有效 |
| `_totalComponents` | `Int32` | 组件数组长度 |
| **`_components`** | **`Entitas.IComponent[]`** | **核心组件数组：按 `ComponentsLookup` 常量索引直接下标访问** |
| `_componentPools` | `Stack<Entitas.IComponent>[]` | 组件池 |
| `_componentsCache` | `Entitas.IComponent[]` | 非空组件缓存 |
| `_componentIndicesCache` | `Int32[]` | 非空组件索引缓存 |

---

## 2. 全局入口与上下文类（`SSJJEntitas_Library.dll`）

### 2.1 `Contexts : System.Object`
| 修饰 | 字段名 | 字段类型 |
|---|---|---|
| `static` | **`_sharedInstance`** | **`Contexts`**（全局单例入口） |
| instance | `<battleRoom>k__BackingField` | `BattleRoomContext` |
| instance | `<battleServer>k__BackingField` | `BattleServerContext` |
| instance | `<chat>k__BackingField` | `ChatContext` |
| instance | `<cross>k__BackingField` | `CrossContext` |
| instance | `<gameRule>k__BackingField` | `GameRuleContext` |
| instance | `<message>k__BackingField` | `MessageContext` |
| instance | **`<player>k__BackingField`** | **`PlayerContext`** |
| instance | `<playerBag>k__BackingField` | `PlayerBagContext` |
| instance | `<sceneObject>k__BackingField` | `SceneObjectContext` |
| instance | `<snapshot>k__BackingField` | `SnapshotContext` |
| instance | `<time>k__BackingField` | `TimeContext` |
| instance | `<unload>k__BackingField` | `UnloadContext` |
| instance | `<userCommand>k__BackingField` | `UserCommandContext` |
| instance | `<utility>k__BackingField` | `UtilityContext` |
| instance | `<weapon>k__BackingField` | `WeaponContext` |
| instance | **`<worldCamera>k__BackingField`** | **`WorldCameraContext`** |

### 2.2 `PlayerContext` / `PlayerEntity` / `WorldCameraContext` / `WorldCameraEntity`
- `PlayerContext : Entitas.Context<PlayerEntity>`（无额外实例字段）
- `PlayerEntity : Entitas.Entity`（无额外实例字段；包含多个 `static` Flag 单例字段，如 `cameraOwnerComponent`、`friendlyComponent`、`myPlayerComponent`、`hideComponent`、`destroyComponent` 等，实际挂载在 `Entitas.Entity._components[index]` 中）
- `WorldCameraContext : Entitas.Context<WorldCameraEntity>`（无额外实例字段）
- `WorldCameraEntity : Entitas.Entity`（无额外实例字段）

---

## 3. Entitas 组件索引常量表（`ComponentsLookup`）

### 3.1 `PlayerComponentsLookup`（`TotalComponents = 118`，核心索引节选）
| 组件名 | 索引常量 (`Int32`) | 对应组件/用途 |
|---|---:|---|
| `Destroy` | `1` | 销毁标记 |
| `EntityId` | `2` | `EntityIdComponent` |
| **`HitBox`** | **`3`** | `HitBoxComponent`（受击盒与骨骼 Transform 字典） |
| **`Life`** | **`4`** | `LifeComponent`（`IsDead`） |
| **`Orientation`** | **`6`** | `OrientationComponent`（`Yaw`, `Pitch`, `Roll`） |
| **`BasicInfo`** | **`17`** | `BasicInfoComponent`（含 `Current: NetData.PlayerEntityData`） |
| **`CameraOwner`** | **`34`** | 当前相机归属玩家 Flag |
| **`Friendly`** | **`38`** | 友军 Flag（非空即友军） |
| `Hide` | `39` | 隐藏 Flag |
| **`MyPlayer`** | **`44`** | 本地玩家 Flag |
| `Fpos` | `52` | `FposComponent`（`SSJJBase.Obscure.Change`） |
| `HpShow` | `55` | `HpShowComponent` |
| **`TeamName`** | **`83`** | `TeamNameComponent`（`TeamName`） |
| `ThirdBoneCache` | `85` | 第三人称骨骼缓存 |
| `ThirdPersonUnityObjects` | `107` | 第三人称 Unity 对象 |
| `ViewHeight` | `113` | 视角高度 |
| `Visiable` | `115` | 可见性 |

### 3.2 `WorldCameraComponentsLookup`（`TotalComponents = 10`，全量）
| 组件名 | 索引常量 (`Int32`) |
|---|---:|
| `CameraData` | `0` |
| `CameraEffect` | `1` |
| `CameraLogic` | `2` |
| `CameraMode` | `3` |
| **`CameraTransform`** | **`4`** |
| `CameraValue` | `5` |
| **`UnityObjects`** | **`6`** |
| `PosGroupChange` | `7` |
| `SceneCameraInfo` | `8` |
| `ScenemapPosition` | `9` |

---

## 4. 核心组件字段表

| 组件全名 | 基类 | 字段类型与字段名 |
|---|---|---|
| `Assets.Sources.Components.Common.PositionComponent` | `System.Object` | `UnityEngine.Vector3 Origin` |
| `Assets.Sources.Components.Common.LifeComponent` | `System.Object` | `Boolean IsDead` |
| `Assets.Sources.Components.Player.Flags.FriendlyComponent` | `System.Object` | （空 Flag 组件；以 `_components[38] != null` 判定） |
| `Assets.Sources.Components.Player.TeamNameComponent` | `System.Object` | `String TeamName` |
| `Assets.Sources.Components.Player.BasicInfoComponent` | `System.Object` | `NetData.PlayerEntityData Current`<br>`NetData.PlayerEntityData Next`<br>`IViewAnimStateInfo ViewAnimInfo`<br>`ICareerInfo CareerInfo`<br>`String SkinName`<br>`Int32 SnapsotServerTime`<br>`Boolean IsPart` |
| `Assets.Sources.Components.Common.HitBoxComponent` | `System.Object` | `List<physics.data.HitBox> HitBoxList`<br>`physics.data.HitPreliminaryGeo HitPreliminaryGeo`<br>`Dictionary<Int32, UnityEngine.Transform> BonetTransform`<br>`Boolean HitBoxBrushDirty`<br>`List<physics.data.HitBoxBrush> HitBoxBrush` |
| `Assets.Sources.Components.Common.OrientationComponent` | `System.Object` | `Single Yaw`, `Single Pitch`, `Single Roll`<br>`Single MoveYaw`, `Single MovePitch`, `Single MoveRoll`<br>`Single ActThirdMoveInterYaw` |
| `Assets.Sources.Components.Camera.CameraTransformComponent` | `System.Object` | `Single Yaw`, `Single Pitch`, `Single Roll`<br>`UnityEngine.Vector3 position`<br>`Single Fov` |
| `Assets.Sources.Components.Camera.UnityObjectsComponent` | `System.Object` | `UnityEngine.GameObject nodeEye`, `nodeEye1`, `nodeEye2`<br>`UnityEngine.Camera mainCamera` |

### 4.1 关键嵌套数据：`NetData.PlayerEntityData`（`SSJJ.Contract.dll`，由 `BasicInfoComponent.Current` 持有）
核心字段（均为 `System.Nullable<T>`）：
- `Nullable<Int32> _id`
- `Nullable<Single> _x`, `_y`, `_z`（世界坐标）
- `Nullable<Boolean> _isDead`
- `Nullable<Single> _hp`, `_maxHp`, `_zhuangjia`（血量/最大血量/护甲）
- `Nullable<Int32> _team`, `_teamId`（阵营/队伍 ID）
- `Nullable<Boolean> _armorHead`, `_armorBody`

---

## 5. `mono-2.0-bdwgc.dll` 导出函数表核对（共 1,150 个命名导出）

`mono-2.0-bdwgc.dll` 完整保留了标准 Mono 嵌入式 C API 导出符号（未剥离），可供运行时或外部解析 Mono 根域、程序集映像、类表与静态字段数据：

| 导出符号 | RVA（相对 `mono-2.0-bdwgc.dll` 基址） | 用途 |
|---|---:|---|
| `mono_get_root_domain` | `0x0002CF50` | 获取 `MonoDomain*` 根域（函数内引用静态全局变量 `mono_root_domain`） |
| `mono_domain_get` | `0x0002CB60` | 获取当前线程域 |
| `mono_domain_foreach` | `0x0002C420` | 遍历所有域 |
| `mono_assembly_foreach` | `0x0002FCF0` | 遍历已加载程序集 |
| `mono_assembly_get_image` | `0x0002FE70` | 获取 `MonoImage*` |
| `mono_image_get_name` | `0x0006C2B0` | 获取映像名（如 `SSJJEntitas_Library`） |
| `mono_image_get_table_info` | `0x0006C420` | 获取元数据表信息 |
| `mono_table_info_get_rows` | `0x0006E020` | 获取表行数 |
| `mono_class_from_name` | `0x000385A0` | 按命名空间与类名查找 `MonoClass*` |
| `mono_class_get` | `0x00039130` | 按 token 获取 `MonoClass*` |
| `mono_class_get_fields` | `0x00039C30` | 遍历类字段 |
| `mono_class_get_field_from_name` | `0x00039840` | 按名查找字段 |
| `mono_field_get_offset` | `0x000429A0` | 获取字段实例/静态偏移 |
| `mono_class_vtable` | `0x000B6350` | 获取 `MonoVTable*` |
| `mono_vtable_get_static_field_data` | `0x000BE530` | 获取静态字段数据区指针（定位 `Contexts._sharedInstance`） |
| `mono_field_static_get_value` | `0x000B7190` | 读取静态字段值 |
| `mono_thread_attach` | `0x000D2C60` | 附加线程到 Mono 域 |

> **外部解析线索**：若采用外部内存读取，可通过反汇编 `mono_get_root_domain`（`RVA 0x2CF50`）中的 RIP 相对寻址直接定位 `mono_root_domain` 静态指针，再沿 `MonoDomain -> domain_assemblies -> MonoAssembly -> MonoImage -> class_cache -> MonoClass("Contexts") -> runtime_info -> MonoVTable -> static_field_data -> _sharedInstance` 逐级读取全部 ECS 数据。
