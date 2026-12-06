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
- `Android`：暂时为空，后续接入 Android 任务时把任务名加到 `VIEWS["Android"]`。

## 脚本分工

| 文件 | 作用 |
| --- | --- |
| run_res.py | Jenkins 构建入口：更新子模块，按参数调 package_res.py，输出构建描述行 |
| job_setup.py | 写入任务的源码管理、参数、构建命令、归档路径和构建描述规则 |
| setup_jenkins.bat | 双击入口，调用 job_setup.py --preset all |

## 任务内容

- 源码管理：模板仓库 main，检出到 src，检出阶段不递归子模块
- 参数：Config 任务挂 BUILD_CONFIG，Shader 任务挂 BUILD_SHADER，默认都不勾选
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

