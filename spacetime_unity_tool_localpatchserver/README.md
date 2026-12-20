# spacetime_localpatchserver

Unity 资源热更服务器，支持旧版资源上传与查询、GitHub CDN 只读镜像、内网入口改写和 Android、iOS 客户端下载。

## 技术文档

| 文档 | 说明 |
|------|------|
| [架构设计](readme/architecture.md) | 整体架构、模块划分、数据流 |
| [API 文档](readme/api.md) | 所有 HTTP 接口说明 |
| [配置说明](readme/config.md) | config.yaml 各字段说明 |
| [部署指南](readme/deployment.md) | 开发、生产、Docker 部署方式 |
| [开发指南](readme/development.md) | 本地开发、测试、构建命令 |

## 快速开始

```bash
# 安装 Go 1.21+
go run cmd/server/main.go -config config.yaml
```

默认监听 `0.0.0.0:8090`，启动后立即从配置的 GitHub CDN 仓库同步。状态检查地址为 `http://localhost:8090/api/hotupdate/status`，Android 入口为 `http://localhost:8090/hotupdate/android/entry.json`。

## 内网运行包

在 Windows 源码目录运行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\build-runtime.ps1
```

脚本交叉编译 `windows/amd64`、`darwin/arm64` 和 `darwin/amd64`，在 `dist/windows-amd64` 与 `dist/macos-universal` 生成只含二进制、启动脚本、独立配置、README、`cache/hotupdate` 和 `logs` 的运行目录。每个运行包的 `config.yaml` 会生成独立随机 `auth.api_key`，用于旧管理接口，必须作为本机配置保管。运行目录必须放在 Git 源码仓库之外。
