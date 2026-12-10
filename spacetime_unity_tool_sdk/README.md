# spacetime_unity_tool_sdk

原生 SDK 模块目录，结构参考参考工程的 `client/sdk`：平台目录只放 Android/iOS 原生模块，Python 构建编排放在 `spacetime_unity_tool_build`。

## 目录

| 目录 | 说明 |
| --- | --- |
| `android/` | Android Gradle 多模块工程，`sdkbase` 为公共 library，支付/广告按渠道新增模块 |
| `ios/` | iOS 原生 SDK 接入预留目录 |

## Python 编排

编排代码位于 `../spacetime_unity_tool_build`：

- `src/sdk/native/`：catalog、模块依赖规划、Gradle AAR 收集、Unity Manifest 落地和校验。
- `tests/sdk_native/`：纯 Python 回归测试。
- `examples/sdk_modules.toml`：模块 catalog 示例。

## 快速使用

```powershell
cd ../spacetime_unity_tool_build
python -m pip install -e .
spacetime-sdk validate --catalog examples/sdk_modules.toml
spacetime-sdk plan --catalog examples/sdk_modules.toml --modules pay.alipay

spacetime-sdk build --catalog examples/sdk_modules.toml --modules pay.alipay --android-root ../spacetime_unity_tool_sdk/android --gradle <gradle 可执行文件> --output build/sdk

spacetime-sdk stage --catalog examples/sdk_modules.toml --modules pay.alipay --artifacts build/sdk --unity-project <Unity 工程根目录>
spacetime-sdk verify --catalog examples/sdk_modules.toml --modules pay.alipay --artifacts build/sdk --unity-project <Unity 工程根目录>
```

## 边界

- 屏幕安全区、刘海适配和 UI 缩放属于运行时包，放在 `com.spacetime.core`，不在本目录实现。
- 本目录只放原生 SDK 模块，不保存渠道密钥。
- 支付和广告共用同一套模块流程，差异由 Manifest 片段、Gradle 配置和校验规则表达。

## Manifest 片段

每个 Gradle 模块目录提供文本片段，由 `spacetime-sdk stage` 结构化合并到 Unity 的 `AndroidManifest.xml`：

- `UnityManifestPermission.txt`：`uses-permission` 或 `permission` 节点。
- `UnityManifestActivity.txt`：`activity`、`service`、`receiver` 或 `provider` 节点。
- `UnityManifestApplication.txt`：`meta-data`、`uses-library` 等 application 子节点。

同一节点按 `tag + android:name` 幂等合并，同名但内容不同会直接失败。
## Jenkins 打包

Jenkins 的 Android 入口在 `spacetime_unity_tool_build/jenkins/run_package_android.py`。

流程：

1. Unity 导出 Android Gradle 工程到 `out/android/project`。
2. 读取 `SDK_CHANNEL` 环境变量或 `client/project/BuildConfig.json` 的 `sdkChannel`。
3. 从 `client/project/SDK/<渠道>/AndroidProj` 读取 AAR 和 Manifest。
4. 复制 AAR 到 `unityLibrary/libs`，在 `unityLibrary/build.gradle` 增加 AAR 依赖。
5. 合并 Manifest 和 `gradle.config`。
6. 执行 `gradle assembleRelease`。

也可以单独执行注入：

```powershell
spacetime-sdk inject --gradle-project out/android/project --androidproj client/project/SDK/PayAlipay/AndroidProj
```

默认渠道是 `SDKBase`，目录为 `client/project/SDK/SDKBase/AndroidProj`。`SDKBase` 未准备时，Jenkins 会跳过 SDK 注入，只打 Unity 基础包。