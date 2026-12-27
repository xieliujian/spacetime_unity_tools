# spacetime_build

本项目用于在不修改旧构建工具的前提下，重新实现 SE 项目的 Unity 构建系统。工程采用
Python 3.10+ 和 `src` 布局，各功能域直接作为顶级包；当前已实现 `core`、`release`、
`compatibility`、资源构建公共层 `resource`、application 编排层、CLI 纯解析层，以及部分
客户端平台、IL2CPP、SDK 和 branch 纯 Python 计划层。

当前已完成第一阶段工程骨架、第二阶段纯 Python 领域内核和第三阶段兼容协议纯 Python
实现，包括不可变产物模型、
确定性 BuildManifest、任务 DAG、恢复 Frontier、同步参考 Executor，以及协议无关的
ReleaseSnapshot、ReleaseManifest、ReleaseBundle 和激活状态机。

第三阶段已实现六字段文件列表和 `assetbundledb_*.txt` 的 DTO、Writer、Parser 及合成
Golden；资源层已实现固定输入、十二类任务契约、CAS 文件产物、显式聚合和结果包 framing。
真实历史输出双跑、真实 Unity/Gradle/Xcode/签名工具、供应商 CDN、完整 iOS/Windows 包体、
IL2CPP/SDK 执行、SVN 写操作和迁移验收尚未实现；CLI/application 的纯 Python 自动化基础已
完成，真实外部命令仍未装配。
因此当前版本可用于领域模型、兼容协议、规划执行逻辑和替身编排验证，但还不能执行真实
Unity 构建、上传、激活、回滚或客户端平台打包。`spacetime-build` 入口仅支持显式注入
composition services；未配置外部适配器时会返回配置错误。

阶段 3 至阶段 14 的设计与实施文档已经按模块写入 `readme/version_build/`，
17 至 31 号文档已完成独立审查，覆盖兼容协议、外部适配器、资源、发布、CLI、
Android、iOS、Windows、IL2CPP/SDK、分支、美术辅助和端到端迁移。
这些文档是后续 TDD 实施依据；已实现的纯 Python 切片不表示对应真实工具或平台能力已经可用。

当前验证基线为 Python 3.10.11：包含资源层的目标回归 470 项通过，排除已知进程树长时节点；
资源层独立覆盖率为 86%，Ruff、Pyright 和 compileall 检查通过。真实迁移证据仍保持 PENDING。

## 配置打包（本地与 Jenkins）

src/package_config.py 调用同级的 spacetime_unity_tool_table 导出 txt 与 STBL bytes，经 config 任务提交本地 CAS 后落盘；默认只产出表文件，加 --write-manifest 时才额外写出清单。

    python src/package_config.py --input ..\\..\\design\\table --output ..\\..\\client\\project\\BuildRes\\config

参数：

- --input：配表 xlsx 目录
- --output：配置输出目录，对应 BuildRes/config
- --platform：windows / android / ios，默认 windows
- --no-text：只输出 bytes
- --prune-orphans：清理输出目录中非本次产物的 txt 与 bytes
- --upload-url / --api-key / --upload-version：打包后上传到热更服务器

Jenkins 直接调用：

    python client/spacetime_unity_tools/spacetime_unity_tool_build/src/package_config.py --input design/table --output client/project/BuildRes/config

登录区服列表由 `design/table/login/login_server.xlsx` 维护，生成 `config/login_server.txt` 与 `.bytes`。该表在启动阶段通过 `TableModule` 加载，并随资源热更重载；不再作为 `Assets/UI` 下的 JSON 或 UI Bundle 资源维护。

## UI 图集打包

`package_ui.py` 在调用 Unity 前由 TexturePacker 扫描 `Assets/UI/AtlasResources/<图集名>`，把每个面板的控件图打包到本地 `Assets/UI/Atlas/<图集名>.png` 和同名 `.tpsheet`。`LoginPanel` 的控件图源目录为 `Assets/UI/AtlasResources/LoginPanel`；`Assets/UI/Texture/bg/login` 中的全屏登录背景按 `ui/texture/bg/login` Bundle 打包。

`Assets/UI/Atlas` 下的 PNG、`.tpsheet` 和 Unity `.meta` 属于本地生成产物，不提交 Git。面板预制体统一保存在 `Assets/UI/PanelUI/<模块>`，保持散图引用；Unity UI Bundle 构建阶段由 `UIBuilder` 临时重绑到同名 Atlas Sprite，完成后还原 Prefab。

## 版本构建资料

- [总体设计](readme/version_build/00_全新构建系统设计.md)
- [第一阶段实施计划](readme/version_build/12_第一阶段实施计划.md)
- [第二阶段领域模型与 DAG 实施计划](readme/version_build/13_第二阶段领域模型与DAG实施计划.md)
- [第三阶段兼容协议实施计划](readme/version_build/14_第三阶段兼容协议实施计划.md)
- [续作交接](readme/version_build/15_下月续作交接.md)
- [第三阶段兼容协议设计](readme/version_build/16_第三阶段兼容协议设计.md)
- [全系统实施总路线图](readme/version_build/17_全系统实施总路线图.md)
- [外部集成适配器设计与实施计划](readme/version_build/18_外部集成适配器设计与实施计划.md)
- [资源构建流水线设计](readme/version_build/19_资源构建流水线设计.md)
- [资源构建实施计划](readme/version_build/20_资源构建实施计划.md)
- [发布缓存与恢复实施计划](readme/version_build/21_发布缓存与恢复实施计划.md)
- [Android 客户端打包设计](readme/version_build/22_Android客户端打包设计.md)
- [Android 客户端打包实施计划](readme/version_build/23_Android客户端打包实施计划.md)
- [iOS 客户端打包设计](readme/version_build/24_iOS客户端打包设计.md)
- [iOS 客户端打包实施计划](readme/version_build/25_iOS客户端打包实施计划.md)
- [CLI 配置与运行编排实施计划](readme/version_build/26_CLI配置与运行编排实施计划.md)
- [Windows 客户端打包设计与实施计划](readme/version_build/27_Windows客户端打包设计与实施计划.md)
- [IL2CPP 与 SDK 实施计划](readme/version_build/28_IL2CPP与SDK实施计划.md)
- [分支构建能力实施计划](readme/version_build/29_分支构建能力实施计划.md)
- [美术辅助能力实施计划](readme/version_build/30_美术辅助能力实施计划.md)
- [端到端迁移与验收计划](readme/version_build/31_端到端迁移与验收计划.md)

## 正式版本制作资料

- [正式版本制作文档索引](readme/release_build/README.md)
- [正式版本资源构建与发布设计](readme/release_build/00_正式版本资源构建与发布设计.md)

该目录记录当前确认的十二个独立资源任务、Jenkins 外部编排、版本号、日志、
本地 CDN 和基础发布流程。资源公共层、发布纯 Python 规划/上传/CAS 模型以及 package
共享基础已开始实现，但完整端到端发布、真实平台构建和可执行命令仍处于规划中。

## 开发约束

- [协作与开发约束](AGENTS.md)
- [项目 Agent 技能](.agents/)

## 原生 SDK 模块

`spacetime_unity_tool_sdk` 保存 Android/iOS 原生模块，Python 编排在 `src/sdk/native/`，入口为 `spacetime-sdk`。

    python -m pytest tests/sdk_native -q
    $env:PYTHONPATH='src'
    python -m sdk.native.cli validate --catalog examples/sdk_modules.toml
