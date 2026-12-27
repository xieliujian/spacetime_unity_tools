# 项目规则

## 文档输出规范

- 后续新生成或重写的说明、设计、方案、验收、排查、调研等文档统一输出为自包含的 HTML 文件（`.html`），不再新增 Markdown 文档。
- 仓库规则文件 `AGENTS.md` 保持现有格式；已有 Markdown 文档仅在原文件做必要维护，除非任务明确要求，否则不批量迁移。

## Git 提交规范

- 所有 git 提交信息使用简体中文，标题和正文都使用中文。
- 标题统一使用 `[模块] 说明` 格式，例如 `[GM] 新增 GM 模块和面板`、`[UGUI] 同步参考工程顶点颜色处理`。
- 不再使用 `feat(...)`、`fix(...)`、`chore(...)` 这类 Conventional Commits 前缀。
- 代码标识符、文件路径、命令和日志原文可以保持原样。
- 不使用英文句子作为提交标题。

## Shader 属性组织规范

- Shader（包括 `SceneObjLit.shader`）的 LWGUI `Properties` 按 `[Main(...)]` 功能组组织。
- 每组只在组前写一条总注释，说明该组共同职责。
- 组内每个参数默认将属性标签与参数声明合并在同一行，并在行尾写 `//` 注释；仅当单行过长影响阅读时才拆行，注释仍放在最终参数声明行尾。
- 同组参数连续排列，不在参数之间留空行；不同组之间保留一行空行。

## Unity 编辑器菜单规范

- spacetime 代码新增的 Unity 顶部菜单项只能挂在 `SpaceTime/` 顶级菜单下，禁止新增 `ST`、`ST.Core`、`Tools`、`MHT` 等其他顶级菜单，也不得挂到 `Assets/...`、`GameObject/...` 等非 `SpaceTime` 菜单路径。
- 当前项目只保留一个顶部菜单入口：`SpaceTime/ResTools/ResRulePanel`（规则工具）；其余项目自定义顶部菜单保持注释状态，不删除原处理方法。
- 编辑器面板内部使用的 `CONTEXT/...` 上下文菜单不属于顶部菜单，不受此限。

## 类拆分与常量规范

- 新增或改写的类如果过长或职责较多（如资源构建器 `ResourceBuilderBase` 的子类），必须使用 `partial` 类声明（`public partial class Xxx : Base`），按职责拆分为多个 `Xxx_职责.cs` 文件，保持单文件短小易读。
- 类中使用的常量（路径前缀、目录名、Bundle 名尾段、扩展名集合、命令行参数、日志模板等）统一在 Define 类（`BuildDefine`）等常量定义类中定义，不得在业务类内重复声明。

## 代码注释规范

- 生成或新写的代码必须带注释：每个类型、枚举、枚举值、成员变量、常量、属性、方法、关键分支、状态转换和非直观操作都要写注释，说明职责、意图或原因。
- 公共 API 使用 XML 文档注释（`<summary>`，需要时补 `<param>` / `<returns>`）；内部成员与逻辑使用简明的单行或行尾注释。
- 修改既有代码时，为新引入或实质改动的代码块补注释，并保留与本次改动无关的原有注释。
- 注释只说明职责、意图与原因，不要写无信息量的复述（例如“给变量赋值”）。

## 资源热更新工具规则

- 资源热更新设计以 `spacetime_unity_tool_build/readme/resource_hotupdate/` 为准。实现不得静默偏离文档中的仓库职责、目录布局、协议字段和发布顺序，变更方案时同步更新文档。
- 当前测试环境使用 Android、iOS `BuildRes` 仓库，以及私有的 GitHub CDN、发布状态仓库；`localpatchserver` 同步私有 GitHub CDN，COS 是同一发布版本的第二个客户端来源。
- `res_android`、`res_ios` 的 `main` 保存当前平台 `BuildRes`。发布状态仓库保存 `android/`、`ios/` 比较基线、依赖映射和构建增量数据，只供上传器使用。私有 `res_cdn` 保存各 `{platform}/version_N` 增量对象目录、完整清单、`release.json` 和 `versions/{platform}/entry.json`。每次 Upload 成功后把同一版本按相同目录镜像到腾讯云 COS；只有 COS 入口里的 `file_list_base_url` 改写为绝对平台地址，不创建额外的 `internal/` 目录。
- `file_list.txt.zip` 每版都生成并上传到 CDN，供客户端和 `localpatchserver` 获取完整资源集合；它不参与资源新增、变化、未变化或删除统计。比较以清单内普通资源行的 `FileName` 和原始 `FileMD5` 为准。
- 每次发布生成完整清单，但 `version_N` 目录只写本次新增或变化对象。未变化行保留最后一次变化时的 `FileVersion` 和 `FileUrl`，继续引用历史版本目录。只要活动清单仍引用历史目录，就不得删除该目录。
- Jenkins Upload 自动任务必须绑定 `RESOURCE_COMMIT`、`SOURCE_JOB`、`SOURCE_BUILD_NO`，并在拿到平台锁后检出指定提交。`BUILD_DEC` 只用于人类可读描述，不能作为快照身份。
- Android、iOS、微信小游戏 Jenkins 打包任务不要求人工填写资源提交、版本号或入口。`package_release.py` 从同一个已发布 CDN 提交读取当前入口和对应 `release.json`，校验后把固定输入显式交给原打包脚本；微信必须解析 `wechat/` 目录且只使用 COS 公网 HTTPS 入口；不得改用 BuildRes 最新 `main` 或 Jenkins 最后一次成功构建来拼接包内资源。
- 同一平台发布必须串行化。私有 GitHub CDN 负责版本分配与完整校验，发布状态仓库是派生比较缓存；COS 必须在入口切换前回读校验同一版本对象，并且不得回退已有更高版本。
- 上传任务必须写入 `release.json`，并在 Jenkins 描述、控制台摘要和 Git 提交正文记录平台、`FileListNo`、BuildRes SHA、来源任务、来源构建号、Upload 任务和 Upload 构建号。
- 当前客户端只做 Android、iOS 与微信小游戏的 CDN 资源热更包。不得实现完整离线包、`OFFLINE_FULL_RESOURCES`、子包、静默下载、低清、提审、新手、智能体积裁剪或 `BUILD_SAMPLE_PACKAGE`。
- 微信 Pkg 不把物理 BuildRes 拷入代码包，固定资源版本和提交用于校验与记录；构建前把 `hotupdate.json` 和零字节 `internal_file_list.txt` 写入 `Resources/Internal/Launch/HotUpdate/`，使运行时首启从 COS 全量下载。转换后必须校验必需文件、AppID、禁止文件、4 MiB 主包和 30 MiB 总包限制；使用 `miniprogram-ci` 上传开发版时必须把私钥放在仓库外的受限文件或 Jenkins Credentials，禁止记录私钥内容、AppSecret 或上传签名 URL。
- 当前只热更资源。不得实现 Lua、XLua、Struct、Android Bin 或 Windows Bin 等代码和原生补丁链路。Windows 只生成或拉取本地 `BuildRes`。
- 工具发布端与 Core 运行时使用同一套客户端事务保留路径规则：`FileName` 首段大小写不敏感禁止 `external_file_list.txt`、`external_file_list.txt.tmp`、`WritingBin.txt`、`WritingBin.txt.tmp`，任一路径段大小写不敏感禁止以 `.hotupdate.install.tmp` 结尾。扫描必须在压缩前校验逻辑路径，清单解析和发布校验也不得放行。
- 新实现通过配置和环境变量接收仓库地址、分支、路径和凭据。禁止把账号、令牌或密钥写入源码、配置样例或日志。
- `spacetime_unity_tool_build` 和 `spacetime_unity_tool_localpatchserver` 分别验证各自边界。单测不得访问真实 GitHub、Jenkins、CDN 或生产资源仓库。
