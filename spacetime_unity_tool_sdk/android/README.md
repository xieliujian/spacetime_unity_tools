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
