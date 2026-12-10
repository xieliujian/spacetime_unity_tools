# Android SDK 模块工程

这是 `spacetime_unity_tool_sdk` 的 Gradle 多模块骨架，结构参考现有 `client/sdk/android`。

- `sdkbase`：公共 library，放 Activity、权限、日志、网络和平台反射等共享能力。
- `pay/<channel>`：支付渠道 library，依赖 `:sdkbase`。
- `ad/<network>`：广告平台 library，依赖 `:sdkbase`。

新增渠道时：

1. 在 `settings.gradle` 增加 `include ':pay:alipay'` 或 `include ':ad:applovin'`。
2. 新建模块目录和 `build.gradle`，使用 `com.android.library`。
3. 在模块根目录放 `UnityManifestActivity.txt`、`UnityManifestPermission.txt` 等片段。
4. 在 catalog 中登记 `module_id`、`gradle_path`、`aar_name` 和 `unity_destination`。

不要把渠道密钥写进 Gradle 文件或 Manifest，密钥由 CI 通过 `secret_refs` 对应的环境注入。

## 启动类

`sdkbase` 现在包含 Android 启动入口：

- `BaseGameApplication`：进程级 Application，负责 `SdkStartup` 应用生命周期分发。
- `BaseGameActivity`：创建 `UnityPlayer`，转发暂停、恢复、输入、配置变化等标准生命周期。
- `SdkStartup`：支付、广告等渠道模块注册初始化回调的扩展点。
- `ScreenAdaptation`：刘海屏读取和全屏布局。

完整入口 Manifest 在 `sdkbase/UnityManifest.xml`，其中声明了 `BaseGameApplication`、`BaseGameActivity` 和 `unityplayer.UnityActivity`。

构建和落地流程：

1. `spacetime-sdk build` 发现模块根目录的 `UnityManifest.xml`，复制为产物 `AndroidManifest.xml`。
2. `spacetime-sdk stage` 将该完整 Manifest 落到 `SDK/<渠道>/AndroidProj/AndroidManifest.xml`，并写 `manifest.mode=replace`。
3. `spacetime-sdk inject` 读取 `manifest.mode`，替换 Unity 导出工程的 `unityLibrary/src/main/AndroidManifest.xml`，确保启动 Activity 生效。

`libs/unity/classes.jar` 只用于编译 `UnityPlayer` 相关类型，通过 `compileOnly` 引入，不会打进 AAR。