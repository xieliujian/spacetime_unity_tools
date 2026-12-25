# 资源热更新构建与发布设计

> 状态：分层实施中。协议与离线发布、Git 发布及 Jenkins Upload、`localpatchserver`、Core 运行时、Android/iOS 打包输入和 LaunchShell 已实现。Android 手动/自动发布与回读、iOS `version_1` Upload、Mac mini 镜像同步及 iOS Debug 空逻辑基线的 38 个资源全量下载与重启复用已完成真机验收；安全凭据模式、真实 Android APK 端到端更新和其他异常场景仍待完成，不能把整体方案视为生产可用。

## 文档索引

1. [总体设计](00_资源热更总体设计.md)
2. [资源构建与增量发布](01_资源构建与增量发布.md)
3. [本地补丁服务器同步](02_本地补丁服务器同步.md)
4. [旧系统迁移边界与验收](03_旧系统迁移边界与验收.md)
5. [本地多入口与 COS 双写](05_本地多入口与COS双写.md)

## 当前范围

- Android、iOS 使用同一种移动端发行形态，即 CDN 资源热更包。
- 客户端资源版本始终来自受配置的资源入口和服务器完整清单。
- Upload 先写私有 GitHub CDN 仓库，成功后把同一版本按相同目录镜像到腾讯云 COS；COS 只改写入口绝对基础地址，不创建额外目录。
- 客户端按“家里本地、公司本地、COS”顺序探测入口，第一个成功解析的入口决定本次版本来源。
- Windows 只构建或拉取本地 `BuildRes`，不进入热更发布链路。
- 本阶段只处理资源，包含 AssetBundle、配表、纹理、音频、视频、Shader 和加载依赖库。
- 首版不启用 VFS Redirect，AssetBundle 保持构建后的独立文件，依赖数据库不改写 Redirect 行。
- 本阶段不处理 Lua、Struct、Android Bin、Windows 补丁等代码热更。

## 明确不做

- 完整资源测试包和离线运行模式。
- `OFFLINE_FULL_RESOURCES` 或等价的客户端离线开关。
- 提审包、新手包、低清包、按目标体积智能裁剪等打包模式。
- 子包、场景包、后台静默下载和按分包 ID 调度。
- `BUILD_SAMPLE_PACKAGE` 的目录裁剪行为。

## Windows 程序更新模式参考（单 exe 更新与启动器更新）

当前阶段 Windows 只构建或拉取本地 `BuildRes`，不进入热更发布链路。以下记录 Windows 程序本体（exe、dll、UnityPlayer.dll、game_Data 等）更新的文件锁约束和两种常见参考模式；这些能力尚未实现，也不属于当前运行时资源热更范围。

### Windows 文件锁约束

- 正在运行的 exe 不能删除、不能原地覆盖，但可以在同目录内重命名。
- 已加载的 dll 同样不能删除或覆盖，但可以在同目录内重命名；未加载的 dll 可以直接替换。
- `game.exe`、`UnityPlayer.dll`、CEF 相关文件（如 `CEFSubProcess.exe`、`libcef.dll`）只能“先下载校验，退出后替换，重启生效”，不能在运行中原地热替换。

### 单 exe 更新（改名法）

- 预下载：将新版下载为 `game.exe.new` / `*.dll.new`，完成大小、哈希与代码签名校验后写入 `pending` 标记。
- 旧进程替换：运行中将 `game.exe` 改名为 `game.exe.old`（同目录改名允许），将 `game.exe.new` 放回原位为 `game.exe`，再用 `CreateProcess` 拉起 `game.exe --post-update`，随后旧进程退出。
- 新进程收尾：删除 `*.old`；删除失败则下次启动再删，然后正常进入游戏。
- 回滚：替换或拉起失败时把 `.old` 改回原名即可回滚；部分旧包也会附带类似 `del /a /f /q *.old` 的清理脚本。

### 启动器更新（独立启动器 / 临时 updater）

更稳妥的做法是让未处于被替换文件集合中的外部进程执行替换：

- 独立启动器：由固定的 `Launcher.exe` 作为入口，检查版本并下载新版本到暂存目录（如 `update\`），校验哈希与签名；确认游戏主进程及子进程（如 `CEFSubProcess.exe`）全部退出后，备份并替换 `game.exe`、`UnityPlayer.dll`、dll 和 `game_Data` 等文件，再拉起游戏；新版本成功启动一次后清理备份，失败则按备份回滚。该模式还便于安装、修复、完整性校验和多产品统一入口。
- 临时 updater（新版 exe 当 updater）：旧 exe 先把新版下载到 `update\` 或 `game_new.exe`，等待子进程退出后启动 `game_new.exe --apply-update <安装目录>`（或把一个小更新器复制到 `%TEMP%` 运行），随后旧 exe 退出；更新器等待旧进程真正结束后再替换 `game.exe` 和各个 dll，替换前备份，成功启动一次后清理，失败就回滚。
- 启动器自身需要更新时，同样采用上述单 exe 改名法，或在外层保留一个极小的引导器。

## 核心原则

```text
资源构建
  -> 生成平台资源与包内清单
  -> 读取比较仓库当前完整服务端清单
  -> 按 MD5 计算差异
  -> 准备 version_N 增量对象目录与完整清单
  -> 生成新的完整服务端清单和来源记录
  -> 最后发布版本入口
  -> 更新比较仓库
  -> localpatchserver 同步
  -> 客户端增量更新
```

当前 BuildRes、发布比较状态和客户端可下载对象必须分开管理。比较仓库记录上传比较数据，CDN 仓库记录各版增量对象、每版完整清单和入口。`file_list.txt.zip` 不参与资源差异统计，但每版都必须生成、上传并接受结构及对象引用校验。正式发布时先保证对象和清单已经完整可用，最后再更新版本入口。任何中间步骤失败都不能让入口指向半成品版本。

## 实现状态

已实现：

- `src/resource_hotupdate/protocol.py`：当前版本六字段清单严格约束和确定性读写。
- `src/resource_hotupdate/layout.py`：平台、`version_N`、清单、入口和对象 URL 路径。
- `src/resource_hotupdate/release_metadata.py`：自动、手动上传来源记录和严格 JSON 编解码。
- `src/resource_hotupdate/snapshot.py`：BuildRes 扫描、排除、配表与依赖库 zip、增量对象写入、历史行复用和确定性压缩。
- `src/resource_hotupdate/publisher.py`：历史清单比较、离线增量版本、来源、入口和比较状态写入。
- `src/resource_hotupdate/git_publish.py`：固定 BuildRes 提交物化、CDN 活动版本校验、版本分配、双仓库提交推送、回读确认、状态修复，以及当前或历史同一 Upload 重试幂等且不回退入口。
- `src/resource_hotupdate/cos_mirror.py`、`src/integrations/cos.py`：Git 版本到 COS 的幂等同构镜像、入口最后切换、失败保护与一次性导入。
- `src/ports/git_repository.py` 与 `src/integrations/git_repository.py`：Git 分支/提交引用、隔离克隆、固定身份提交、非强制推送、有限超时和远端回读；克隆清除仓库覆盖变量、关闭行尾转换并拒绝会改写字节的 Git 属性。
- `src/resource_hotupdate/jenkins_upload.py`、`src/resource_hotupdate/jenkins_trigger.py`、`jenkins/run_upload_res.py` 与 `jenkins/auto_upload.py`：Upload 参数解析、来源绑定、Jenkins 描述/控制台摘要、CSRF 触发和移动端资源完成后自动通知。
- `jenkins/job_setup.py`：新增 Android、iOS 两个关闭并发的 Upload 任务预设，参数和仓库地址来自 Jenkins 参数与 `platforms.toml`。
- `src/compatibility/file_list_dto.py` 的公开严格行工厂，供新协议复用兼容 Writer。
- `spacetime_unity_tool_localpatchserver/internal/hotupdate/`：GitHub CDN 同步、严格协议校验、历史对象镜像、Android/iOS 路由、入口地址改写、last-good 缓存、健康状态和 Windows/macOS 运行包构建。

尚未实现：

- 跨平台并发、安全凭据模式和 iOS 包体 release/CDN 正式链路的真实验收。
- 真实 Android APK 端到端资源更新、Release 包与正式 CDN、安全凭据模式；静态面板只完成代码编译和 prefab 校验，完整视觉验收仍待进行。
