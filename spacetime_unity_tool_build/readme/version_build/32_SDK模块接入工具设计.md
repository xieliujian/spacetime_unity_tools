# SDK 模块接入工具设计

> 状态：基础工具已落地。`spacetime_unity_tool_sdk` 保存 `android/`、`ios/` 原生模块；Python 编排在 `spacetime_unity_tool_build/src/sdk/native/`，入口为 `spacetime-sdk`。真实渠道仍需 fixture、签名和真机验收。

## 1. 结论

已在 `spacetime_unity_tools` 增加 SDK 工具，边界是构建与工程落地，不承担运行时屏幕适配。

参考工程的 `F:\proj_se\develop\client\sdk\android` 是一个 Gradle 多模块工程：`sdkbase` 是公共 library，支付、广告、推送、崩溃等渠道模块各自是 `com.android.library`，通过 `implementation project(':sdkbase')` 复用公共代码；Gradle 产出 AAR 后，再由脚本复制到 Unity 工程的 `SDK/<渠道>/AndroidProj/`。

后续接入支付、广告时，继续沿用这个边界：

- 公共能力放 `sdkbase`，例如 Activity、权限、日志、网络、隐私同意和平台反射。
- 支付渠道、广告平台各自独立成 library 模块，不互相依赖。
- 每个模块声明自己的 AAR、Manifest 片段、Proguard、资源配置和 ABI。
- Unity 只消费经过校验的 AAR 和 Manifest 变换结果，不直接放渠道源码。

## 2. 建议目录

```text
client/sdk/android/
  settings.gradle
  build.gradle
  sdkbase/                  # 公共 library
  pay/alipay/               # 支付渠道
  pay/wechat/
  ad/applovin/              # 广告平台
  ad/unityads/
```

`settings.gradle` 使用分组 include，避免渠道多时根目录膨胀：

```gradle
include ':sdkbase', ':pay:alipay', ':pay:wechat', ':ad:applovin', ':ad:unityads'
```

每个渠道模块保持相同契约：

```text
<module>/
  build.gradle
  src/main/AndroidManifest.xml
  src/main/java/
  libs/
  UnityManifestActivity.txt
  UnityManifestPermission.txt
  UnityManifestApplication.txt
  gradle.config
  proguard-rules.pro
```

## 3. 工具命令

提供 `spacetime-sdk` 入口，底层复用 `src/sdk/native` 的模型、catalog、planner 和 `src/package/platforms/android` 的 Manifest/Gradle 能力。

| 命令 | 作用 | 是否写工程 |
| --- | --- | --- |
| `sdk validate` | 校验模块图、重复 ID、循环依赖、Manifest 键冲突和 SecretRef | 否 |
| `sdk plan` | 输出确定性的构建/落地计划 JSON，供 Jenkins 和本地复用 | 否 |
| `sdk build` | 用固定参数调用 Gradle，构建指定模块并收集 AAR | 只写隔离工作区 |
| `sdk stage` | 把 AAR、Manifest 片段和配置复制到 Unity 工程 | 是 |
| `sdk inject` | 把渠道 AAR 注入 Unity 导出的 Gradle 工程 | 是 |
| `sdk verify` | 校验 AAR 摘要、ABI、Activity、权限和最终 Manifest | 否 |

`sdk inject` 在 Unity 导出 Gradle 工程后执行，把 AAR 放进 `unityLibrary/libs`，追加 `implementation(name: ..., ext: 'aar')`，并合并 Manifest 和 `gradle.config`。

默认渠道为 `SDKBase`，对应 `client/project/SDK/SDKBase/AndroidProj`。当前没有渠道时，该目录不存在会跳过注入，不阻塞基础包。

`sdk build` 只接受白名单参数，不执行 catalog 中的任意脚本：

```text
gradlew :pay:alipay:assembleRelease
```

## 4. 模块描述

建议新增独立的 `SdkModuleDescriptor`，不要复用当前面向文件操作的 `SdkDescriptor`：

```toml
[[modules]]
module_id = "pay.alipay"
gradle_path = ":pay:alipay"
kind = "payment"
depends_on = ["sdkbase"]
aar_name = "pay-alipay-release.aar"
unity_destination = "SDK/PayAlipay/AndroidProj"
manifest_fragments = [
  "UnityManifestActivity.txt",
  "UnityManifestPermission.txt",
]
secret_refs = ["alipay.app_id", "alipay.private_key"]
```

`kind` 只用于分类和验收规则，构建流程保持统一。支付和广告的差异放在 Manifest 片段、Gradle 配置和验证规则里。

## 5. 支付与广告的接入点

支付模块需要重点校验：

- 回调 Activity、IntentFilter 和包名是否写入最终 Manifest。
- 微信、支付宝等 SDK 的 Proguard keep 规则是否随 AAR 一起落地。
- 订单号、AppID、密钥只从 SecretRef 注入，不进入 catalog、日志或 Manifest 明文。
- 支付结果回调必须落到 `BaseGameActivity` 或独立回调 Activity，避免 Unity 重建后丢失。

广告模块需要重点校验：

- Google Play Services、AppLovin、Unity Ads 等依赖版本是否与主工程一致。
- 隐私同意、网络权限、明文流量配置和 Android 13 通知权限是否按平台要求合并。
- 广告 SDK 的初始化顺序和 `sdkbase` 生命周期一致，避免在同意前初始化。
- AAR 的 ABI 与主包 ABI 过滤一致，避免重复 `.so`。

## 6. 落地顺序

1. 增加 `SdkModuleDescriptor`、严格 TOML catalog 和模块图 planner，覆盖循环依赖、重复模块、Manifest 键冲突测试。
2. 增加固定 Gradle 参数构建器和隔离工作区收集器，验证失败回滚和重复构建幂等。
3. 增加 AAR/Manifest 落地器，复用 `AndroidManifestTransformer`，输出 before/after 摘要。
4. 增加 `sdk verify`，先做 AAR 结构、ABI、Activity、权限和 Secret 泄漏检查。
5. 用支付和广告各一个 fixture 做端到端验收，再逐个接入真实渠道。

## 7. 不采用的做法

- 不把渠道源码直接放进 `Assets/Plugins/Android`。
- 不在 catalog 中保存 Gradle 脚本、shell 命令或明文密钥。
- 不用正则扫描和覆盖 Manifest，继续使用 XML 结构变换。
- 不在运行时根据设备动态切换支付/广告 SDK，渠道选择属于打包 Profile。
