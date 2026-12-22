# AGENTS.md

本目录实现本地补丁服务器，主要语言为 Go。资源热更新能力从配置的 HTTPS 或本机 `file://` CDN Git 仓库同步资源，并通过内网地址为 Android、iOS 客户端提供服务；GitHub 不再是运行时依赖。

## 架构边界

- 现有 `internal/storage`、上传接口、版本查询接口和 Web 管理页面继续保留。资源热更新镜像不得把旧的 `data/versions/{version}` 存储结构当成客户端协议。
- 新能力放入 `internal/hotupdate/`，按配置、同步、校验、服务和状态拆分文件，不把 Git 同步、协议解析和 Gin 路由堆进 `cmd/server/main.go`。
- 资源热更新设计以 `../spacetime_unity_tool_build/readme/resource_hotupdate/02_本地补丁服务器同步.md` 为准。改变路由、缓存或配置语义时同步更新文档。
- 当前只同步 `spacetime_game_template_res_cdn` 的 `android/`、`ios/` 和 `versions/`。不得拉取 `spacetime_game_template_res_publish_state`，也不得让客户端直接依赖 GitHub。

## 同步规则

- `repository_url`、`branch`、平台目录、版本目录、缓存目录和监听地址均来自配置。测试阶段可以使用公开仓库，私有仓库令牌只从环境变量读取，禁止写入 YAML、日志或错误响应。
- 同时支持 Windows amd64 和 macOS arm64/amd64。运行目录位于源码仓库外，启动脚本选择并运行对应平台二进制；macOS 测试机按部署要求启用 `RunAtLoad`、`KeepAlive` 的 LaunchAgent 开机自启，Windows 启动方式由运行机单独配置。
- `public_base_url` 支持 `auto` 按请求 Host 生成当前实例的内网地址；Windows 与 Mac mini 各自运行同步循环并维护独立缓存，不共享运行目录。
- 缓存键必须包含仓库地址、分支、平台路径和版本路径。修改任一输入后不得混用旧缓存。
- Git 命令必须以独立参数数组执行，禁止把配置值拼接到 shell。URL 和分支在调用前做格式校验。
- 每次同步先记录远端提交 SHA，在隔离暂存目录检出和校验，全部通过后原子切换活动快照。失败不得破坏最后成功快照。
- 配置了 Android、iOS 两个路径时，尚未发布平台的缺失 `entry.json` 表示该平台暂不可用；至少一个平台入口和快照完整校验成功才激活提交。入口存在但内容损坏时整次同步失败。
- 没有最后成功缓存时，同步完成前服务必须处于未就绪状态。已有缓存时可以先使用最后成功快照，再后台同步。
- 同步目录只包含客户端需要的平台版本和版本入口。比较状态、依赖图谱、Git 元数据和工作缓存不得对外暴露。

## 协议与安全规则

- 严格解析 `VersionEntry` 和六字段清单。当前 `schema_version` 为 `1`，`FileSubpackID` 必须为 `0`，非零值视为不支持并使快照校验失败。
- 返回入口时必须把 `file_list_base_url` 改写成客户端可达的内网基础地址，不能返回 GitHub 地址。
- 对外路由固定为 `/hotupdate/{platform}/entry.json`、`/hotupdate/{platform}/version_{FileListNo}/file_list.txt.zip` 和对应对象路径。
- `{platform}` 当前只允许 `android`、`ios`。不同平台的对象、入口和缓存必须隔离。
- 请求路径必须规范化并限制在活动快照根目录内，拒绝绝对路径、盘符、`..`、空路径段、控制字符、符号链接逃逸和读取 Git 元数据。
- 校验包括入口版本、清单路径、唯一文件名、文件大小、MD5、对象存在性和平台匹配。任何校验失败不得切换活动快照。
- 日志区分同步、缓存校验、路由和客户端下载错误。日志不得输出认证信息或完整敏感 URL。

## 测试规则

- 使用 Go 标准测试和 `httptest`，GitHub 上游通过本地 bare Git 仓库模拟，禁止单测访问真实 GitHub。
- 至少覆盖首次同步、增量同步、入口地址改写、两平台隔离、最后成功快照回退、损坏清单、缺失对象、错误 MD5、路径穿越、配置变更和并发同步。
- 修改资源热更新代码后运行 `go test ./...`。涉及路由和配置时同时验证旧上传、查询和下载接口未被破坏。

## 提交规则

- 遵循工具仓库根 `AGENTS.md` 的中文提交规范。
- 每个可独立验收的逻辑改动在当前独立仓库提交并推送，不混入无关工具修改。
