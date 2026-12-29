# 生死狙击工具箱（SSJJ Toolbox v2.4.1）

面向《生死狙击》（4399 / Wooduan 微端）的桌面工具箱，集成换肤、磨损度与染色盘、直播净化、冒险模式 514 桥、第三方网页客户端与蓝奏云高速热更新。

## 下载地址

| 发行包 | 蓝奏云（免密码高速直链） | GitHub Releases | 说明 |
| --- | --- | --- | --- |
| **绿色便携版（本体）** | [ssjjtool](https://lyhc.lanzouc.com/s/ssjjtool) | [SSJJ-Toolbox-Portable-v2.4.1.exe](https://github.com/ColdMoonBUG/SSJJ-Tools/releases/latest) | 单文件免安装，日常软件内一键热更新 |
| **图形安装程序（Setup）** | [ssjjtoolinstall](https://lyhc.lanzouc.com/s/ssjjtoolinstall) | [SSJJ-Toolbox-Setup-v2.4.1.exe](https://github.com/ColdMoonBUG/SSJJ-Tools/releases/latest) | 首次安装或安装器大版本更新时使用 |

## v2.4.1 主要更新

- **蓝奏云会员高速直链热更新**：默认优先扫蓝奏云本体目录并实时解析直链（支持 `gzip` 解压、`acw_sc__v2` 挑战、`ajax.php` 确认与 `HTTP 206` 断点续传），GitHub 自动兜底。
- **启动速度与体积优化**：打包剔除无用 Qt/AVIF/iobj 二进制，便携版体积由 **80.3 MB 降至 59.4 MB（-26%）**；关闭安装器 UPX 压缩并移除启动冗余等待；清理任务异步化至窗口显示后执行。
- **第三方网页客户端优化**：房间号支持点击升降序排序、鼠标悬停显示房主信息、密码房弹窗融合一键密码爆破、个人仓库按品质与发布时间排序并标注已装备背包。
- **驱动诊断加固**：补充拷贝后校验、错误码中文提示、`hvci` / `driver_blocklist` 诊断与路径空格引号处理。
- **蓝奏云自动上传工具**：新增 `ssjj-tool/tools/lanzou_upload.py`，支持账号密码直登抓 Cookie 缓存及流式上传至本体/安装器双目录。

## 仓库目录

```text
SSJJ-Tools/
├── README.md                 # 项目主页说明（本文件）
├── docs/                     # 协议与架构文档
└── ssjj-tool/                # 主工程目录
    ├── build_exe.py          # 便携版 PyInstaller 瘦身构建入口
    ├── pyproject.toml        # 工程元数据与 pytest 配置
    ├── core/                 # Layer 0：路径 / 存储 / 日志 / 生命周期
    ├── services/             # Layer 1：514 桥 / CDN / 引擎 / 风险适配
    ├── features/             # Layer 2：业务模块注册表
    ├── toolbox/              # Layer 3：GUI 入口、更新器与蓝奏云直链解析
    ├── protocol_client/      # 第三方网页客户端与聊天中继
    ├── risk/                 # 托管载荷、代理封装与驱动管理
    ├── installer/            # Windows 图形安装向导
    ├── tools/lanzou_upload.py# 蓝奏云自动登录与上传 CLI
    └── tests/                # 单元测试与冒烟测试
```

## 开发与构建

```powershell
cd ssjj-tool

# 运行单元测试
python -m pytest -q

# 构建瘦身便携版 EXE
python build_exe.py --use-existing-proxy

# 查看更多说明
# 详见 ssjj-tool/README.md
```
