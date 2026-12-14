# Jenkins 资源打包

模板工程 Jenkins 的两个资源打包任务由本目录脚本维护，任务配置本身存在 Jenkins，脚本负责重建。

## 一键重建

双击 `setup_jenkins.bat`，或执行：

    python job_setup.py --preset all

只重建单个任务时用 `--preset config` 或 `--preset shader`。

只重建 Android/Windows 视图标签页时执行：

    python job_setup.py --views-only

## 平台视图标签页

顶部标签页由 `VIEWS` 维护，任务按平台归类，`all` 视图始终列出全部任务。

- `Windows`：包含 `spacetime_template_Windows_Res_Audio`、`spacetime_template_Windows_Res_Config`、`spacetime_template_Windows_Res_Shader`、`spacetime_template_Windows_Res_UI`、`spacetime_template_Windows_Pkg`，当前 5 个任务都是 Windows 的资源与包。
- `Android`：包含 `spacetime_template_Android_Res_Audio`、`spacetime_template_Android_Res_Config`、`spacetime_template_Android_Res_Shader`、`spacetime_template_Android_Res_UI`、`spacetime_template_Android_Pkg`。

## 脚本分工

| 文件 | 作用 |
| --- | --- |
| run_res.py | Jenkins 构建入口：更新子模块，按参数调 package_res.py，输出构建描述行 |
| run_audio.py | 把 FMOD 银行同步到资源仓库 |
| run_package_win.py | 构建 Windows 玩家包并提交发布仓库 |
| run_package_android.py | 导出 Android Gradle 工程，用 gradle assembleRelease 出 APK，只在 Jenkins 归档 |
| job_setup.py | 写入任务的源码管理、参数、构建命令、归档路径和构建描述规则 |
| setup_jenkins.bat | 双击入口，调用 job_setup.py --preset all |

## 平台配置

平台差异集中放在 `config/platforms.toml`，由 `platform_config.py` 读取，入口脚本里不再写死仓库地址。

字段含义：

| 字段 | 作用 |
| --- | --- |
| `label` | 平台显示名 |
| `resource_repo` | 该平台资源仓库地址 |
| `resource_dir` | 工作区里克隆资源仓库的目录名 |
| `audio_source` | FMOD 银行来源目录 |
| `build_target` | Unity 构建目标 |

当前内容：

| 平台 | 资源仓库 | 本地工作目录 |
| --- | --- | --- |
| `windows` | `spacetime_game_template_res_standalone` | 工作区 `BuildRes` |
| `android` | `spacetime_game_template_res_android` | 工作区 `BuildRes_android` |

构建命令用 `RES_PLATFORM` 选择平台，新增平台时在 TOML 里加一节同名配置即可。
Android 音效取 `client/art/fmod/default/Build/Mobile`，FMOD Studio 的移动平台银行导出到这里，缺失时任务直接报失败。

Android 打包的 gradle 按顺序解析：导出工程里的 `gradlew.bat`、环境变量 `GRADLE_EXE`、脚本里的 `DEFAULT_GRADLE_EXE`、PATH 上的 `gradle`。

## 任务内容

- 源码管理：模板仓库 main，检出到 src，检出阶段不递归子模块
- 参数：各任务的主打包开关默认勾选；Windows 包和 Android 包额外提供默认勾选的 BUILD_DEBUG
- 编译宏：Windows 和 Android 包在 Unity 启动前临时写入 `Assets/csc.rsp`，Debug 包附加 `-define:DEBUG_MODE`，构建后恢复原文件
- 构建命令：chcp 65001、设置 PYTHON_EXE、更新两个子模块、执行本目录的 run_res.py
- 归档：Config 为 BuildRes/config/**，Shader 为 BuildRes/depend/**、BuildRes/*.txt 与 log/**
- 构建描述：提取控制台的 [结果] 行；拉取超时用兜底文案

## Shader 日志

Unity 日志写到工作区 `log/` 目录，文件名是 `{构建号}_other_shader.log`，本地运行时用时间戳代替构建号。目录里只保留最近 25 份，Unity 失败时控制台会打印日志尾部 40 行。

打包结束会在控制台打印每个 bundle 的编译尺寸（Compressed Size、未压缩大小）和分类占用（Shaders、File headers 等），这些是 Unity 编译变体后的真实结果。

Jenkins 上每次 Shader 打包会先清空 Library/ShaderCache，强制重新编译 Shader 变体；设置 BUILD_SHADER_KEEP_CACHE=true 可以保留缓存加速。

## 注意

- 构建描述依赖 Jenkins 插件 description-setter。
- 本机 Jenkins 由 D:\jenkins\start-jenkins.bat 直接拉起，页面的 restart 接口不可用；重启用 POST /exit，再以 -UseNewEnvironment 启动，避免继承调用方终端的 GIT_CONFIG_* 变量。
- 任务重建时如果更新接口返回 500，脚本会自动删除旧任务再建。

