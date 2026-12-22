# 本地多入口与 COS 双写

> 状态：私有 GitHub、COS 同构镜像、打包多入口写入和 Core 顺序回退已实现并通过 Python 定向测试；真实 APK、IPA 对家里、公司、COS 三类入口的真机切换验收待执行。

## 目标

Android、iOS 安装包同时携带多个有序入口。调试包通常按以下顺序尝试：

```text
家里 Mac 的 localpatchserver
  -> 公司机器的 localpatchserver
  -> 腾讯云 COS 公网入口
```

客户端只对入口下载和严格解析依次尝试；第一个成功后，本次清单、资源和失败重试都限定在该入口返回的 `file_list_base_url`，不会从本地入口取版本号再从 COS 下资源。全部失败才进入启动失败与手动重试。

## Upload

每次移动端 Upload 先在私有 GitHub CDN 仓库分配并发布版本，随后把同一个 `android/`、`ios/`、`versions/` 目录结构镜像到 COS。COS 不重新分配版本，也不创建 `internal/` 等 GitHub 中不存在的目录。

- 公开资源：`{platform}/version_N/...` 与 `{platform}/version_N/file_list.txt.zip`。
- 公开入口：`versions/{platform}/entry.json`，其中 `file_list_base_url` 为 `cos_file_list_base_url`。
- 来源记录：`{platform}/version_N/release.json`，与私有 GitHub 路径一致。
- COS 回读摘要不一致、版本回退或入口写入失败会使 Upload 失败，重试同一 Upload 复用相同对象。

COS 凭据只从 `COS_SECRET_ID`、`COS_SECRET_KEY` 和可选 `COS_SECURITY_TOKEN` 读取。`cos-python-sdk-v5` 是工具仓 `cos` 可选依赖。

## 打包

仓库打包器仍从私有 GitHub CDN 固定已发布提交和 `release.json`，同时读取 COS 同路径入口与来源记录，要求版本、基础地址和全部来源字段一致。生成的 `hotupdate.json`：

- `entryUrls` 按多个本地地址、COS 的顺序写入，`entryUrl` 保留首项以兼容旧消费者。
- Debug 构建保留 HTTP 本地候选；Release 只保留 HTTPS 候选，因此只使用 COS 或其他 HTTPS 入口。

## 旧仓库迁移

首次迁移时把私有 GitHub `spacetime_game_template_res_cdn` 的本地工作副本传给：

```text
python jenkins/migrate_git_cdn_to_cos.py --source <本地 res_cdn 工作副本>
```

脚本读取平台配置中的 COS 桶、地域与公开基础地址，按 `{platform}/version_N` 上传全部对象和 `release.json`，保留 `versions/{platform}/entry.json`，仅把入口的基础地址改写为 COS 绝对地址。重复运行只复用相同对象，不改变版本号。

## 凭据与运行位置

- 本机 `localpatchserver` LaunchAgent 允许开机启动，并同步私有 GitHub CDN；COS 由 Upload 同版镜像。
- 家里和公司机器的 IP 来自平台配置；更换网络后更新 `hotupdate_local_entry_urls` 并重新打包。
- COS 密钥只放在 Jenkins 凭据或进程环境，不写入仓库、配置模板、APK 或 IPA。
