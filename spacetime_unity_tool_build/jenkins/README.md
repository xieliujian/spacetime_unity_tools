# Jenkins 资源打包

模板工程 Jenkins 的资源打包、平台打包和移动端 Upload 任务由本目录脚本维护，任务配置本身存在 Jenkins，脚本负责重建。

## 一键重建

双击 `setup_jenkins.bat`，或执行：

    python job_setup.py --preset all

只重建单个任务时用 `--preset config`、`--preset shader` 或 `--preset character`。

只部署 Android、iOS 或微信 WebGL 资源任务时用对应的 `--platform`：

    python job_setup.py --platform android
    python job_setup.py --platform ios --ios-node macos
    python job_setup.py --platform webgl

只重建视图标签页时执行：

    python job_setup.py --views-only

macOS 上可设置 `PYTHON_EXE` 后调用 `setup_jenkins_macos.sh`，其余参数会原样传给 `job_setup.py`。

## 平台视图标签页

顶部标签页由 `VIEWS` 维护，任务按平台归类。Mac Jenkins 不显示 Windows 页签，`--views-only` 会删除旧的 `Windows` 视图；在非 Windows 宿主执行默认 `--preset all` 也不会重新部署 Windows 任务。

- `Android`：包含 `spacetime_template_Android_Res_Audio`、`spacetime_template_Android_Res_Config`、`spacetime_template_Android_Res_Shader`、`spacetime_template_Android_Res_UI`、`spacetime_template_Android_Res_Upload`、`spacetime_template_Android_Pkg`。
- `iOS`：包含 `spacetime_template_iOS_Res_Audio`、`spacetime_template_iOS_Res_Config`、`spacetime_template_iOS_Res_Shader`、`spacetime_template_iOS_Res_UI`、`spacetime_template_iOS_Res_Upload`、`spacetime_template_iOS_Pkg`。
- `WeChat`：包含 `spacetime_template_WeChat_Res_Audio`、`spacetime_template_WeChat_Res_Config`、`spacetime_template_WeChat_Res_Shader`、`spacetime_template_WeChat_Res_UI`、`spacetime_template_WeChat_Res_Upload`、`spacetime_template_WeChat_Pkg`；资源任务按 `-resourcePlatform webgl` 构建独立 WebGL 资源，Audio 把 `Build/Web` 下的 FMOD 银行同步到微信资源仓库，Pkg 构建转换小游戏并上传开发版。

## Windows 角色任务

`spacetime_template_Windows_Res_Character`（`--preset character`）勾选 `BUILD_CHARACTER` 后由 `run_res.py` 调 `package_character.py`：先对 `client/art/character` 执行 `ST.Core.CharacterZoutExporter.Export` 导出 zout 程序资源，再执行 `ST.Core.Builder.Build -BUILD_CHARACTER` 把角色 Bundle 写入 `BuildRes`，提交 `character/**` 与 `assetbundledb_character.txt`。

## 微信小游戏准备状态

微信小游戏已具备独立的 Audio、Config、Shader、UI 四个 WebGL 资源任务、Upload 任务和 `spacetime_template_WeChat_Pkg`。配置位于 `platforms.toml` 的 `[webgl]` 节，含 AppID `wx80c263e85f4203e4`，资源产物写入 `BuildRes_wechat` 并提交到 `spacetime_game_template_res_wechat`。三个 Unity 工程均已引用 `com.qq.weixin.minigame` 本地包消费官方转换 SDK，上游固定为 `minigame-tuanjie-transform-sdk` 提交 `71c054b05ccde920898277fe9c8e8c2c5a3b8055`（包版本 `0.1.1`）。

微信资源 Upload 复用现有 Git CDN、发布状态和 COS 差异发布编排：资源版本目录、比较状态、入口和 COS 前缀统一使用 `wechat/`，新版本只保存新增或变化对象，未变化资源引用历史版本。该任务独立于 Android/iOS 的 Upload 任务和版本序列，不发布到内网 `localpatchserver`。`WeChat_Pkg` 构建、校验、归档 `minigame/` 后调用 `miniprogram-ci` 上传开发版；上传成功不等于提审，体验版设置、提审和正式发布仍由微信公众平台完成。

微信 Audio、Config、Shader、UI 四个资源任务成功提交并推送 `BuildRes_wechat` 后，会自动触发 `spacetime_template_WeChat_Res_Upload`，传入当前完整 `RESOURCE_COMMIT`、`PLATFORM=webgl` 与来源构建身份。上传任务分配微信独立版本并同步 Git CDN、发布状态仓库和 COS；后续 Pkg 从该已发布快照读取资源身份。`UPLOAD_WECHAT` 只控制代码包上传开发版，与资源自动 Upload 相互独立。

## 脚本分工

| 文件 | 作用 |
| --- | --- |
| run_res.py | Jenkins 构建入口：更新子模块，按参数调 package_res.py，Android、iOS、微信 WebGL 成功后触发 Upload |
| run_audio.py | 把 FMOD 银行同步到资源仓库，Android、iOS、微信成功后触发对应 Upload |
| auto_upload.py | 读取资源仓库 HEAD，通过 Jenkins REST 触发配置的 Upload 任务 |
| run_upload_res.py | Android、iOS、微信 WebGL Upload 入口：校验固定提交与来源，发布 CDN、比较状态与 COS |
| run_package_win.py | 构建 Windows 玩家包并提交发布仓库 |
| run_package_android.py | 导出 Android Gradle 工程，用 gradle assembleRelease 出 APK 并发布下载站 |
| run_package_ios.py | 在 macOS 导出 Unity Xcode 工程，用 xcodebuild 生成 IPA 并发布下载站 |
| run_package_wechat.py | 校验固定微信 BuildRes 提交，生成 Resources 热更输入，调用 Unity/微信转换 SDK，校验包体、归档并用 miniprogram-ci 上传开发版 |
| wechat_ci_upload.cjs | 调用持久安装的 miniprogram-ci 上传小游戏开发版，上传密钥只从受限文件路径读取 |
| package_release.py | 平台 Jenkins 打包入口：从当前已发布 CDN 快照解析固定资源输入，再调用 Android/iOS/微信打包脚本 |
| job_setup.py | 写入任务的源码管理、参数、构建命令、归档路径和构建描述规则 |
| setup_jenkins.bat | 双击入口，调用 job_setup.py --preset all |
| setup_jenkins_macos.sh | macOS 部署入口，可指定 PYTHON_EXE 并部署 Android、iOS 与微信 WebGL 资源任务 |
| download/server.rb | 本机局域网构建包下载站，提供 Android/iOS 时间版本目录与 Range 下载 |
| download/publish.rb | 发布 APK/IPA 到下载站时间目录并执行版本保留清理 |
| download/install_download_server_macos.sh | 在 macOS 用户目录安装下载站 LaunchAgent |

## 平台配置

平台差异集中放在 `config/platforms.toml`，由 `platform_config.py` 读取，入口脚本里不再写死仓库地址。

字段含义：

| 字段 | 作用 |
| --- | --- |
| `label` | 平台显示名 |
| `appid` | 微信小游戏 AppID，供转换和 CI 上传使用，不是密钥 |
| `resource_repo` | 该平台资源仓库地址 |
| `resource_dir` | 工作区里克隆资源仓库的目录名 |
| `audio_source` | FMOD 银行来源目录 |
| `build_target` | Unity 构建目标 |
| `cdn_repo` | 本机可写 Git CDN 仓库，仅移动端 Upload 使用 |
| `publish_state_repo` | 本机派生比较状态仓库，仅移动端 Upload 使用 |
| `hotupdate_branch` | CDN 与比较状态仓库分支 |
| `hotupdate_entry_url` | 默认本地入口，也是旧单入口配置的首项 |
| `hotupdate_local_entry_urls` | 逗号分隔的本地入口候选，按家庭、公司顺序探测 |
| `cos_bucket`、`cos_region`、`cos_file_list_base_url` | 上传后镜像的 COS 目标和安装包内兜底绝对基础地址 |
| `upload_job` | 资源构建成功后自动触发的 Jenkins Upload 任务名 |

当前内容：

| 平台 | 资源仓库 | 本地工作目录 |
| --- | --- | --- |
| `windows` | `spacetime_game_template_res_standalone` | 工作区 `BuildRes` |
| `android` | `spacetime_game_template_res_android` | 工作区 `BuildRes_android` |
| `ios` | `spacetime_game_template_res_ios` | 工作区 `BuildRes_ios` |
| `webgl` | `spacetime_game_template_res_wechat` | 工作区 `BuildRes_wechat` |

构建命令用 `RES_PLATFORM` 选择平台，新增平台时在 TOML 里加一节同名配置即可。
Android 与 iOS 音效都取 `client/art/fmod/default/Build/Mobile`，微信音效取 `client/art/fmod/default/Build/Web`；这些目录分别对应 FMOD Studio 的移动端和 WebGL 银行导出，缺失时任务直接报失败。

## 资源热更 Upload

Android、iOS、微信 WebGL 各有一个 Upload 任务，均关闭 Jenkins 并发构建。资源打包任务成功推送后，`auto_upload.py` 会把资源仓库当前 HEAD 作为 `RESOURCE_COMMIT`，连同 `PLATFORM`、`SOURCE_JOB`、`SOURCE_BUILD_NO` 触发对应 Upload 任务。手动执行时，`SOURCE_JOB` 与 `SOURCE_BUILD_NO` 留空，但必须填写完整的 `RESOURCE_COMMIT`。构建历史使用绿色 `✅ UI#1119`、`✅ Config#2` 或红色 `❌` 来源标记，把模块构建号放在最前面；Jenkins 当前为纯文本描述格式，因此这些标记不依赖 HTML 或全局渲染设置。完整任务名、构建号、提交和版本仍同时写入 `release.json`、控制台结构化摘要和详情描述。

Upload 任务从 `platforms.toml` 读取 BuildRes、CDN、发布状态仓库及分支，先校验 CDN 活动版本，再生成只含新增或变化对象的 `version_N` 目录和引用历史版本的完整清单。Jenkins 描述和控制台会输出平台、`FileListNo`、BuildRes 提交、Source 与 Upload 任务/构建号。

自动触发依赖以下环境：

- `JENKINS_URL`、`JOB_NAME`、`BUILD_NUMBER`：Jenkins 自动提供。
- `JENKINS_USER`、`JENKINS_API_TOKEN`：开启 Jenkins 安全校验时成对配置，建议使用 Jenkins 凭据绑定；关闭校验的本地 Jenkins 可以都不配置。

开启安全校验时，在 Jenkins 中创建 Username with password 类型凭据，再通过任务部署参数绑定到 `JENKINS_USER` 与 `JENKINS_API_TOKEN`：

    python job_setup.py --preset android_upload --jenkins-credential-id <凭据ID>
    python job_setup.py --preset ios_upload --jenkins-credential-id <凭据ID>

`--jenkins-credential-id` 只写入 Jenkins 任务绑定配置，不进入源码仓库。关闭安全校验的本地 Jenkins 可省略该参数。

本地直接运行资源脚本且不存在 Jenkins 上下文时跳过自动触发。Jenkins 环境下任一必需变量缺失，或资源仓库本地 HEAD 未推送到 `origin/main`，任务失败并在控制台说明原因。Git 推送认证沿用 Jenkins 本机已配置的 Git 凭据助手或 SSH 配置，不写入任务脚本。

Android 打包的 gradle 按顺序解析：导出工程里的 `gradlew`/`gradlew.bat`、环境变量 `GRADLE_EXE`、Windows 默认路径、PATH 上的 `gradle`。

Android、iOS 的 Jenkins 打包页面只保留打包开关、Debug 和空基线测试开关，不再要求填写资源身份。Jenkins 命令先执行 `package_release.py`，它从私有 `cdn_repo` 的 `hotupdate_branch` 固定已发布提交并读取 `versions/<platform>/entry.json` 和对应 `release.json`，再核对 COS 同路径入口与来源记录属于同一版本和同一 BuildRes 提交。生成的 `hotupdate.json.entryUrls` 依次保存本地候选与 COS，Debug 保留 HTTP 本地入口，Release 只保留 HTTPS。

`package_release.py` 随后把解析结果显式传给原打包入口，底层脚本仍严格接收以下固定输入：

- `RESOURCE_COMMIT`：入包 Android BuildRes 仓库的完整 40 位 Git 提交 SHA。
- `RESOURCE_VERSION`：入包资源对应的正 `FileListNo`，写入 `hotupdate.json`。
- `HOTUPDATE_ENTRY_URL`：客户端可达的 `entry.json` 完整地址，例如内网 localpatchserver 地址。

原打包脚本按这个固定提交通过 `git archive` 导出到隔离目录，拒绝符号链接；导出成功后清空旧 `StreamingAssets` 再复制，因此工作副本的未跟踪或忽略文件不会进入安装包。随后从最终包内文件生成 `internal_file_list.txt` 和 `hotupdate.json`。`HOTUPDATE_ENTRY_URL` 不允许凭据、查询或片段，`BUILD_DEBUG=false` 的 Release 包只允许 HTTPS。直接调用原脚本而缺少三个固定输入时仍会失败；Jenkins 自动解析不读取 BuildRes 最新 `main`，也不查询“最后一次成功上传”，入口和来源记录始终来自同一个 CDN 提交。

iOS 打包任务另有默认关闭的布尔参数 `HOTUPDATE_TEST_EMPTY_BASELINE`。仅在 `BUILD_DEBUG=true` 时可勾选：打包仍保留完整物理资源用于启动兜底，但写出 `packageVersion=0`、零字节 `internal_file_list.txt` 和 `allowEmptyBaselineForDebug=true`，使客户端把 CDN 当前完整清单全部判定为需要下载。Release 勾选该参数会直接失败；未勾选时按正常包内基线生成清单。

生成的 `hotupdate.json` 还包含默认关闭的 `enableShaderVariantCollectionWarmup: false`。该字段只控制 ShaderBundle 内 `ShaderVariantCollection.WarmUp()`；缺省时跳过变体集合预热，仍执行全量 Shader 预热。后续接入有效变体集合产物后再由构建输入显式开启。

## 微信小游戏 Pkg 与开发版上传

`spacetime_template_WeChat_Pkg` 默认提供 `BUILD_WECHAT=true`、`BUILD_DEBUG=true`、`UPLOAD_WECHAT=true`。构建入口先执行 `package_release.py`，从 Git CDN 的 `versions/wechat/entry.json` 与 `wechat/version_N/release.json` 解析固定资源提交、版本，再与 COS 同路径入口和私有来源记录核对。传给打包脚本的 `HOTUPDATE_ENTRY_URL` 只能是 COS 公网 HTTPS 入口，不使用 Android/iOS 的内网候选。

微信 Pkg 不把 BuildRes 物理文件放入小游戏代码包。脚本先把固定 `BuildRes_wechat` 提交导出到临时目录验证完整性和无符号链接，再在 `client/project/Assets/Resources/Internal/Launch/HotUpdate/` 生成含固定 `packageVersion` 的 `hotupdate.json` 和零字节 `internal_file_list.txt`。Core 的 `InstallWeChat` 从 Resources 读取这两份输入并显式允许空包内清单，首次启动按 `entryUrls` 从 COS 下载全部资源；Android/iOS 继续使用真实包内资源基线，不受影响。

Unity 通过 `ST.Core.PlayerBuilder.BuildWeChat` 调用 `com.qq.weixin.minigame` 转换 SDK，输出到 `client/project/Builds/WeChatPkg/minigame`，随后复制到工作区 `out/wechat/minigame` 并清理临时转换目录。校验包括必需文件、`project.config.json` 的 `compileType=game` 与 AppID、禁止文件（`.bank`、`.key`、`.pem`、`.p12`、`.mobileprovision`）、4 MiB 主包上限和 30 MiB 总包上限；`out/wechat/pkg_info.json` 记录代码版本、资源版本与提交、包体大小和上传状态，Jenkins 归档 `out/wechat/minigame/**`、`pkg_info.json` 与 `log/**`。

微信转换 SDK 的 `loadingPage` 保留官方默认阶段文案和绿色进度条动画，仅隐藏 Unity Logo。启动封面背景使用 `Assets/UI/Internal/Splash/wechat_loading_background.jpg`（1920×886，位于不参与 UI AssetBundle 的闪屏源图目录）；`PlayerBuilder_WeChat` 导出时把该文件原样复制到 `wx-game-kit/images/loading_background.jpg` 并写入运行配置，不采用构建时缩放生成，也不把专用背景放入 `Resources`。主包校验包含该图片；它只是 SDK 启动封面资源，不进入资源热更清单。

微信 Pkg 的 `BUILD_DEBUG` 与 Windows、Android、iOS 使用同一 `DEBUG_MODE` 契约：Debug 导出前临时写入 `client/project/Assets/csc.rsp` 的 `-define:DEBUG_MODE`，启用 GM、调试信息面板及调试日志；Release 导出时临时过滤已有 `DEBUG_MODE`，确保发布包关闭这些能力。Unity 进程结束后恢复原始 `csc.rsp`，不把构建宏留在工作区。

`UPLOAD_WECHAT=true` 时脚本通过 Node.js 调用官方 `miniprogram-ci` 上传开发版。当前本机准备方式：

- Node.js 22.14.0 位于 `/Users/xieliujian/jenkins/tools/node-v22.14.0-darwin-arm64`，已链接为 Jenkins `bin/node`、`bin/npm`、`bin/npx`。
- `miniprogram-ci@2.1.31` 持久安装在 `/Users/xieliujian/jenkins/wechat-ci/node_modules/miniprogram-ci`。
- 代码上传私钥放在仓库外 `/Users/xieliujian/jenkins/wechat-upload.key`，权限 `600`，不提交、不进构建日志；也可用 `WECHAT_UPLOAD_PRIVATE_KEY_PATH` 指向 Jenkins Credentials 绑定生成的临时路径。
- 微信公众平台「开发管理 → 开发设置 → 小程序代码上传」必须启用 IP 白名单，加入 Jenkins 公网出口 IPv4。私钥和 AppSecret 不是同一凭据，CI 上传只需要代码上传私钥，不需要 AppSecret。
- 其他机器可用 npm 将 `miniprogram-ci@2.1.31` 安装到 `~/jenkins/wechat-ci`，或通过 `MINIPROGRAM_CI_MODULE`、`NODE_EXE` 指定位置。

上传成功后开发版进入微信公众平台版本管理，脚本不会自动提审或发布。`UPLOAD_WECHAT=false` 可用于只构建、校验和归档；上传失败时产物仍保留，但 Jenkins 任务失败并输出明确原因。

## 任务内容

- 源码管理：模板仓库 main，检出到 src，检出阶段不递归子模块
- 参数：资源与平台打包任务提供各自主开关；Windows、Android、iOS、微信包额外提供默认勾选的 `BUILD_DEBUG`；iOS 包提供默认关闭的 `HOTUPDATE_TEST_EMPTY_BASELINE`；微信 Pkg 提供默认开启的 `UPLOAD_WECHAT`；Android、iOS、微信包不提供资源身份文本参数，由 `package_release.py` 从已发布 CDN 快照解析；Upload 任务提供 `PLATFORM`、`RESOURCE_COMMIT`、`SOURCE_JOB`、`SOURCE_BUILD_NO` 四个文本参数
- 编译宏：Windows、Android、iOS、微信包在 Unity 启动前临时管理 `Assets/csc.rsp`，Debug 包附加 `-define:DEBUG_MODE`，Release 移除已有定义，构建后恢复原文件
- 构建命令：chcp 65001、设置 PYTHON_EXE、更新两个子模块、执行本目录的 run_res.py
- 归档：Config 为 BuildRes/config/**，Shader 为 BuildRes/depend/**、BuildRes/*.txt 与 log/**
- 构建描述：提取控制台的 [结果] 行；拉取超时用兜底文案
- 跨平台执行：Windows 任务使用批处理；iOS 打包任务固定使用 Shell 并锁定 `--ios-node` 指定的 macOS 节点标签（默认 `macos`）；Android 打包任务在 macOS/Linux 控制器上自动改用 Shell；Android、iOS Upload 只执行 Python 与 Git，不锁定 macOS 节点，按 Jenkins 控制器系统选择批处理或 Shell
- APK/IPA 发布：打包成功后生成 `game_YYYY_MM_DD_HHMMSS.apk` / `.ipa`，同时写入下载站 `<下载根目录>/<platform>/<时间目录>/`，每平台保留最近 10 个版本
- iOS Xcode 导出：`out/ios/<时间目录>/project`（以及仅导出工程模式生成的 `game_<时间目录>_xcode.zip`）默认只保留当前构建的一份；设置 `IOS_XCODE_MAX_VERSIONS` 为正整数可调整保留数量
- iOS Jenkins 归档：每轮先清空 `jenkins_artifacts/ios`，只暂存本次生成的 IPA 或 Xcode 工程压缩包；归档规则只扫描该目录和 `log/**`，不再扫描会保留导出工程的 `out/ios`
- iOS 签名：默认 `IOS_SIGNING_MODE=unsigned` 生成可下载的未签名 IPA；Jenkins 注入 `IOS_TEAM_ID` 等凭据后可设置 `IOS_SIGNING_MODE=signed` 走 archive/exportArchive

## Shader 日志

Unity 日志写到工作区 `log/` 目录，文件名是 `{构建号}_other_shader.log`，本地运行时用时间戳代替构建号。目录里只保留最近 25 份，Unity 失败时控制台会打印日志尾部 40 行。

打包结束会在控制台打印每个 bundle 的编译尺寸（Compressed Size、未压缩大小）和分类占用（Shaders、File headers 等），这些是 Unity 编译变体后的真实结果。

Jenkins 上每次 Shader 打包会先清空 Library/ShaderCache，强制重新编译 Shader 变体；设置 BUILD_SHADER_KEEP_CACHE=true 可以保留缓存加速。

## Android 热更闭环实测记录

2026-12-20 在当前本地 Jenkins 完成以下实测：

1. 部署 `spacetime_template_Android_Res_Upload` 与 `spacetime_template_iOS_Res_Upload`，两个任务均为单并发，JDK/控制器不绑定 `macos` 节点。
2. 手动执行 Android Upload `#1`：
   - `RESOURCE_COMMIT=547d2f054b01f27534f073f0f4b318a709c40b98`，`SOURCE_JOB`、`SOURCE_BUILD_NO` 留空。
   - 发布 `version_1`，32 个新增对象，CDN 提交 `d06730a`，状态提交 `edf85d5`。
   - 回读确认 `entry.json` 指向 `FileListNo=1`，清单 32 行，全部对象大小与 MD5 正确，状态仓库 blob 与完整清单字节一致。
3. Android UI 构建 `#15` 完成 Unity 和 UI 打包并推送 BuildRes 提交 `0ab31f4`，但首次自动触发失败。
   - 原因：`UrllibHttpTransport` 未在获取 CSRF crumb 和 POST 触发之间保留 Jenkins `JSESSIONID` Cookie。
   - 修复：每个 transport 使用独立 CookieJar opener，提交 `fbab7fa`，增加本地 HTTP 会话绑定回归测试。
   - `#15` 在 Jenkins 中保持失败记录，已推送的资源提交由后续自动 Upload 发布。
4. Android 音效构建 `#6` 成功并自动触发 Android Upload：
   - 自动解析当前 BuildRes `0ab31f4`，排队并执行 Upload `#2`。
   - 首次发布 `version_2`，9 个变化、23 个未变化、0 个删除，CDN 提交 `88d88d6`，状态提交 `9a6d268`。
   - 对照 SVN 比较目录确认版本目录只保存本版变化对象后，CDN 提交 `45a253e` 将 `android/version_2` 修正为 9 个变化对象、完整 `file_list.txt.zip` 和 `release.json`；状态提交 `2bd48d8` 同步同一份 32 行完整清单。旧完整 `version_2` 只留在 Git 历史，当前 `main` 不再使用。
   - `version_1` 保持保留，入口切换为 `FileListNo=2`；完整清单 9 行指向 `version_2`、23 行指向 `version_1`，状态仓库 blob 与新完整清单一致。`file_list.txt.zip` 是每版必需的完整清单入口，但不计入变化资源数量。

本地核对目录为 `D:\xieliujian\spacetime_game_template_res_cdn` 和 `D:\xieliujian\spacetime_game_template_res_publish_state`，均已快进到上述远端提交。iOS Upload 和跨平台同时发布尚未执行真实验收。Upload 任务当前仍会输出 `ArtifactArchiver` 的 `log/**` 空匹配告警，此告警不属于发布失败。

## 注意

- 构建描述依赖 Jenkins 插件 description-setter。
- 本机 Jenkins 由 D:\jenkins\start-jenkins.bat 直接拉起，页面的 restart 接口不可用；重启用 POST /exit，再以 -UseNewEnvironment 启动，避免继承调用方终端的 GIT_CONFIG_* 变量。
- macOS 本机安装使用 `/Users/xieliujian/jenkins/start-jenkins.sh` 和 `com.spacetime.jenkins` LaunchAgent，监听 `0.0.0.0:8080` 且关闭登录校验；机器自动登录用户后会开机拉起。
- 任务重建时如果更新接口返回 500，脚本会自动删除旧任务再建。

## 构建包下载站

下载站在 macOS 上使用系统自带的 Ruby 运行，不依赖额外服务或数据库。默认监听 `0.0.0.0:8081`，
与 Jenkins 的 `8080` 分开；局域网设备可直接打开 `http://<本机局域网 IP>:8081/`，不需要登录。

安装为用户级自启服务：

    bash jenkins/download/install_download_server_macos.sh

服务以 `com.spacetime.package-download-server` LaunchAgent 注册，`RunAtLoad` 和 `KeepAlive`
均为开启状态。macOS 已开启用户自动登录时，机器重启后会随登录自动拉起下载站。

目录结构按平台和本地时间生成，例如：

    package-downloads/
      android/
        2026_12_17_231530/
          game_2026_12_17_231530.apk
          manifest.json
      ios/
        2026_12_17_231530/
          game_2026_12_17_231530.ipa
          manifest.json

每个平台只保留最新的 10 个时间目录，发布新包或服务启动、定时巡检时会清理旧版本。
文件名和目录名均带秒级时间，清单记录构建号、大小、SHA256 和原始文件名。

手动发布构建包：

    ruby jenkins/download/publish.rb \
      --platform android \
      --source out/android/game_2026_12_17_231530.apk \
      --root /Users/xieliujian/package-downloads \
      --max-versions 10

下载站提供 `/healthz` 健康检查、`/api/versions.json` 版本接口、平台列表页和单版本详情页。
大文件下载支持单段 HTTP `Range` 断点续传；服务只读暴露生成的包与清单，不提供上传入口。

