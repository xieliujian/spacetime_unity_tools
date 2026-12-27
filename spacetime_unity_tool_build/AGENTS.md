# AGENTS.md

本仓库用于重新实现 SE 项目的 Unity 构建系统，主要语言为 Python。

## 当前状态

- 第一阶段工程骨架和第二阶段纯 Python 领域内核已经实现并通过质量门禁。
- 第三阶段旧客户端兼容协议的纯 Python DTO、Writer、Parser 和合成 Golden 已实现，真实历史
  双跑和旧客户端解析验收仍为 PENDING；资源构建第三层公共模型和自动化任务契约已实现；
  application/CLI 的请求状态、TOML Profile、覆盖、preflight、CAS 记录、资源/发布/包体/操作
  薄用例、命令树、退出码、脱敏输出和延迟入口已实现，真实 Unity、发布、平台打包或迁移命令
  仍不可宣称可用。
- iOS/Windows 的部分纯 Python 包体计划、IL2CPP 归档/规划/验证、SDK descriptor/catalog/规划
  以及 branch Task 1-7 已实现并有自动化测试；IL2CPP/SDK 执行、installer/平台验证、branch
  后续 apply、art 和真实平台验收仍为 PENDING。
- 总体设计见 `readme/version_build/00_全新构建系统设计.md`。
- 第一阶段计划见 `readme/version_build/12_第一阶段实施计划.md`。
- 第二阶段记录见 `readme/version_build/13_第二阶段领域模型与DAG实施计划.md`。
- 第三阶段计划见 `readme/version_build/14_第三阶段兼容协议实施计划.md`。
- 尚未实现的命令不得写入本文档或宣称可用。
- 资源热更新第一层协议与离线发布核心、第二层私有 GitHub CDN 发布与 COS 镜像、Jenkins Upload、localpatchserver、Core 多入口回退、Android/iOS 打包输入和 LaunchShell 静态资源更新面板已实现。Android、iOS 旧版本的本机与 COS 双入口真机验收仍待执行，文档必须继续区分自动化测试和真机能力。

## 迁移边界

- `F:\proj_se\develop\client\tools\build` 是只读参考源。
- 禁止修改参考源中的任何文件。
- 禁止直接从参考源运行可能写入文件、提交 SVN 或上传资源的入口。
- 如需旧系统双跑，必须先复制到隔离工作区，并使用输入快照。
- 新代码和文档只写入当前仓库。

## Python 结构

- 最低版本：Python 3.10。
- 各功能域直接作为顶级导入包，不增加工程名或构建系统名包裹层。
- 源码采用 `src/<domain>/` 布局，当前已实现 `src/core/`、`src/release/`、`src/compatibility/`、
  `src/resource/`、`src/application/`、`src/cli/`、部分 `src/package/platforms/`、`src/services/il2cpp/`、
  `src/sdk/` 和 `src/branch/`。
- 核心领域层不得依赖 SVN、Unity、Jenkins 或具体 CDN 实现。
- 外部系统通过 Protocol 和适配器接入。
- 构建产物模型与发布模型必须分离。
- 旧客户端协议只能由 `compatibility` 模块生成。
- 资源热更新领域代码未来放入 `src/resource_hotupdate/`，不得把 Git、GitHub、Jenkins、SVN、文件系统提交或网络副作用写进纯协议和发布规划模型。

## 命名规范

- 包和模块：`snake_case`。
- 类和异常：`PascalCase`。
- 函数、方法、变量和参数：`snake_case`。
- 常量：`UPPER_SNAKE_CASE`。
- 内部 API：单下划线前缀。
- 路径使用 `pathlib.Path`，客户端逻辑路径统一使用 `/`。

## 中文注释

- 每个 Python 模块必须有详细中文模块 docstring。
- 每个类、异常、函数和方法必须有详细中文 docstring。
- docstring 应说明职责、参数、返回值、异常、约束和副作用。
- 复杂算法、协议边界、异常分支和外部副作用必须添加中文行内注释。
- 注释重点解释原因和不变量，不要逐行复述代码。
- 测试代码同样使用中文 docstring 或 Given/When/Then 注释说明验证目标。

## 实现规则

- 使用测试驱动开发：先写失败测试，再写最小实现。
- 领域模型优先使用不可变 `dataclass`。
- 所有公开 API 必须有完整类型标注。
- 禁止 `from ... import *`。
- 禁止模块导入时执行构建或产生外部副作用。
- 业务层禁止直接调用 `os.system`。
- 不得用递归方式重启完整构建流水线。
- Manifest、缓存键和协议输出必须确定性生成。
- 客户端协议变更必须有 Golden 测试和旧客户端解析验证。

## UI 图集构建规则

- UI 面板控件图的图集源目录固定为 `Assets/UI/AtlasResources/<图集名>`，`package_ui.py` 会把其中的 PNG 交给 TexturePacker，并输出到 `Assets/UI/Atlas/<图集名>.png` 与同名 `.tpsheet`。
- 每个图集源目录维护 `<图集名>SpritesData.asset`。UIBuilder 每次打包都会按源 PNG 自动刷新源清单，再按打包图集生成运行时清单、Atlas Prefab 并归入 `ui/atlas/<图集名>` Bundle；`package_ui.py` 在构建后恢复源清单与 `.meta`，构建期新增的临时清单会被删除。
- `LoginFormalPanel` 使用 `Assets/UI/AtlasResources/LoginPanel`。全屏登录背景属于动态纹理 Bundle，存放在 `Assets/UI/Texture/bg/login`，不得送入 TexturePacker。
- `Assets/UI/Atlas` 的 PNG、`.tpsheet` 和 Unity `.meta` 是打包前本地生成产物，不提交 Git；只保留 `Atlas.meta` 与 `.gitkeep` 维持 Unity 目录。干净工作区必须先执行 `package_ui.py` 的图集生成阶段再打包 UI Bundle。
- 面板预制体放在 `Assets/UI/PanelUI/<模块>`，UI 扩展材质放在 `Assets/UI/Extend/Material`，共享字体放在 `Assets/UI/Font`，全屏背景放在 `Assets/UI/Texture/bg/<模块>`；`UIBuilder` 按预制体文件名映射 `ui/prefab/<小写文件名>`，扫描 `Extend` 将其中资源统一打入 `ui/extend` Bundle，按纹理目录映射 `ui/texture/<相对目录>`，字体继续使用显式 `ui/font/<字体名>` Bundle。
- Prefab 在编辑状态继续引用散图源文件；仅在 Unity UI Bundle 构建阶段临时重绑到同名 Atlas Sprite，构建结束后还原 Prefab。背包道具图标继续按 `Assets/UI/Texture/icon/item` 独立打包。

## 登录区服配表规则

- 登录区服源表固定为 `design/table/login/login_server.xlsx`，字段为 `Id`、`Name`、`Ip`、`Port`、`LoadState`、`IsNew`；配置任务生成 `BuildRes/config/login_server.txt` 与 `.bytes`，C# 模式生成 `TD_LoginServer` 和 `TD_LoginServerTable`。
- `login_server` 通过 `TableModule` 在启动阶段加载并随资源热更重载，不得再放入 `Assets/UI` 或打成 `ui/internal/login/login_servers` UI Bundle。
- C# 配表生成模板必须保留字段和公开成员注释，使用显式类型和块状条件语句；布尔文本字段通过 `bool.Parse` 读取，不得在文本解析中使用 `ToLower()` 产生临时字符串。

## 客户端兼容约束

必须保持兼容：

- AssetBundle 相对路径；
- `assetbundledb_*.txt`；
- 六字段文件列表；
- Redirect 名称、偏移和长度；
- 分包 bit flag；
- CDN 版本目录和版本入口语义。

## 资源热更新实现规则

- 总体设计、目录布局、Jenkins 来源记录和验收矩阵见 `readme/resource_hotupdate/`。实现前先读对应文档，完成能力后同步更新“规划中/已实现”状态，不得把规划能力写成可用。
- 通用 `compatibility` 层继续兼容六字段和分包字段语义。资源热更新当前协议固定 `FileSubpackID = 0`，解析和发布入口必须拒绝非零值，不能借用通用层默认值绕过约束。
- 复用 `compatibility.file_list_*` 的严格解析和确定性输出，以及 `release.version_layout` 的 `VersionEntry`。不要修改这些通用模块来硬编码当前四个仓库路径。
- 当前 `VersionEntry` 的客户端清单位置为 `{file_list_base_url}/version_{FileListNo}/file_list.txt.zip`。`FileSize` 表示最终传输大小，zip 对象记录 zip 大小；`FileMD5` 表示解压后原始文件 MD5。
- `file_list.txt.zip` 每版都生成并上传到 CDN，但它是版本控制文件，不进入资源新增、变化、未变化或删除统计。比较只读取压缩包中的普通资源行，按 `FileName` 和原始 `FileMD5` 判定；清单结构、版本、URL 和对象引用仍须严格校验。
- 发布端必须与 Core 保持事务保留路径一致：`FileName` 首段大小写不敏感禁止 `external_file_list.txt`、`external_file_list.txt.tmp`、`WritingBin.txt`、`WritingBin.txt.tmp`、`hotupdate_active_version.txt`、`hotupdate_active_version.txt.tmp`，任一路径段大小写不敏感禁止以 `.hotupdate.install.tmp` 结尾。BuildRes 扫描须校验压缩前逻辑路径，清单解析、URL 生成和发布校验都不得放行。
- Git 发布由 `ports.git_repository` 契约、`integrations.git_repository` 命令行适配器和 `resource_hotupdate.git_publish` 编排组成，目标为私有 GitHub CDN 仓库。领域编排不直接执行 `git push`；克隆必须清除 `GIT_DIR` 等仓库覆盖变量、关闭行尾转换并拒绝会改写字节的 `eol`/`filter`/`ident` 属性。
- 每次移动端 Upload 在私有 GitHub CDN 提交成功后调用 `resource_hotupdate.cos_mirror`，把同一版本按相同目录镜像到 COS；COS 凭据只从环境读取，镜像失败时 Upload 仍返回失败，重试同一构建按幂等对象复用。`localpatchserver` 继续同步私有 GitHub CDN，COS 只作为客户端第二来源。
- 自动上传必须校验 `PLATFORM`、`RESOURCE_COMMIT`、`SOURCE_JOB` 和 `SOURCE_BUILD_NO`。领域入口不得接受仅凭 `BUILD_DEC` 推断来源的调用。
- 发布状态和 CDN 仓库都是独立 Git 仓库。提交失败后不得宣称发布完成，也不得通过覆盖已有版本目录修复。比较状态可以从活动 CDN 清单重建，重建规则必须有测试。
- 输出必须确定性生成：同名、同内容、同平台输入得到相同清单、元数据字节和排序。所有写入先进入暂存区，完整校验后原子替换或提交。
- 资源热更新测试使用 `tests/resource_hotupdate/` 或与现有结构一致的独立测试目录，覆盖首次发布、无变化发布、单文件变化、增量对象目录、历史版本引用、非法清单、非零子包字段、来源不一致、推送失败和比较状态修复。
- Android、iOS Jenkins 打包先由 `jenkins/package_release.py` 从同一 CDN 提交的当前入口与对应 `release.json` 解析固定资源输入，页面不提供资源身份文本参数。原 Android/iOS 打包脚本仍显式接收 `RESOURCE_COMMIT`、`RESOURCE_VERSION` 和 `HOTUPDATE_ENTRY_URL`，不得静默使用资源仓库最新 `main` 或 Jenkins 最后一次成功上传。Android、iOS 安装包必须由 `resource_hotupdate.package_inputs` 扫描最终写入 `StreamingAssets` 的资源生成 `internal_file_list.txt` 和 `hotupdate.json`；两个文件不得进入 CDN 资源清单。资源必须通过 `git archive` 从固定提交导出到隔离目录，拒绝归档中的符号链接；旧忽略文件不得进入包，目标目录只能在导出成功后清理。入口不得包含凭据、查询或片段，Release 包只允许 HTTPS。
- 当前只迁移资源构建、zip、六字段和增量比较相关能力。保留原始 AssetBundle 独立文件形态，不在本次资源热更链路启用 VFS Redirect，也不要搬入旧 `res_controller.py` 的 Windows、低清、分包、配置内部包、代码补丁和强制整包上传分支。

## Git

- 未经用户明确要求，不创建 commit。
- 不修改或覆盖用户已有改动。
- 禁止使用破坏性 Git 命令。

## 文档

- 人类可读文档位于 `readme/`。
- 文档必须与已实现代码一致。
- 未完成能力必须明确标记为规划中，不得写成已经可用。
- 每个主要模块文档应说明职责、输入、输出、失败场景和排查方式。
