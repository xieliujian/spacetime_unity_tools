# iOS SDK 模块接入

当前版本先完成 Android Gradle 多模块流程，iOS 目录用于后续支付、广告 SDK 的接入预留。

建议结构：

```text
ios/
  sdkbase/                  # 公共 Objective-C/Swift 能力
  pay/<channel>/            # 支付渠道 .xcframework 或源码模块
  ad/<network>/             # 广告平台 .xcframework 或源码模块
```

后续接入时需要补齐：

- `.xcframework` 或静态库的落地目录和 Unity `Plugins/iOS` 映射。
- `Info.plist` 键、URL Scheme、SKAdNetworkItems 和隐私清单的合并规则。
- `UnityAppController` 生命周期桥接和支付回调转发。
- 广告 SDK 的 ATT 授权、隐私同意和初始化顺序。
- 包体签名、Bitcode、架构切片和重复符号校验。

iOS 的清单合并和签名流程独立于 Android，不能复用 Gradle/AAR 工具路径。
