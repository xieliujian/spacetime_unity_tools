[← 返回总览](../README.md)

# 配置说明

配置文件：`config.yaml`

---

## 完整配置示例

```yaml
server:
  listen: "0.0.0.0"
  port: 8090
  patch_server_url: "http://192.168.5.62:8090"
  public_base_url: "http://192.168.5.62:8090"

auth:
  api_key: "dev-api-key-change-in-production"

storage:
  data_dir: "./data"
  max_upload_size_mb: 500

hot_update:
  enabled: true
  repository_url: "https://github.com/xieliujian/spacetime_game_template_res_cdn.git"
  branch: "main"
  platform_paths: ["android", "ios"]
  versions_path: "versions"
  cache_dir: "./cache/hotupdate"
  sync_on_start: true
  poll_interval_seconds: 30
  keep_last_good: true
```

---

## 配置项说明

### server

服务器相关配置。

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `listen` | string | 否 | 监听 IP；省略时使用 `0.0.0.0` |
| `port` | int | 是 | HTTP 服务端口（1-65535） |
| `patch_server_url` | string | 是 | 返回给客户端的服务器地址，支持配置不同环境 |
| `public_base_url` | string | 否 | 热更入口对外基础地址；`auto` 按请求 Host 生成，省略按 `auto` 处理 |

**示例场景：**
- 开发环境：`http://localhost:8090`
- 测试环境：`http://test-patch.example.com`
- 生产环境：`http://patch.example.com`

---

### auth

认证相关配置。

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `api_key` | string | 是 | API Key，用于上传和版本管理接口认证 |

**安全建议：**
- 生产环境必须修改默认值
- 使用强密码（建议 32 位随机字符串）
- 定期轮换 API Key
- 不要将 API Key 提交到版本控制

---

### storage

存储相关配置。

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `data_dir` | string | 是 | 资源存储根目录（相对或绝对路径） |
| `max_upload_size_mb` | int | 是 | 单次上传最大文件大小（MB） |

**存储目录结构：**
```
{data_dir}/
├── metadata.json
└── versions/
    ├── 1/
    ├── 2/
    └── 3/
```

**注意事项：**
- 确保目录有读写权限
- 定期清理旧版本释放空间
- 建议使用绝对路径避免路径问题

---

### hot_update

GitHub CDN 只读镜像相关配置。`enabled: false` 时保持旧版本地版本接口，不启动同步循环。

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `enabled` | bool | 是 | 是否启用资源热更镜像 |
| `repository_url` | string | 启用时必填 | GitHub CDN HTTPS 地址；不得包含账号、令牌、query 或 fragment |
| `branch` | string | 启用时必填 | 同步分支，默认示例为 `main` |
| `platform_paths` | []string | 启用时必填 | 当前固定为 `["android", "ios"]` |
| `versions_path` | string | 启用时必填 | 版本入口目录，当前为 `versions` |
| `cache_dir` | string | 启用时必填 | 源码仓库外的持久缓存根目录；相对路径按启动目录解析 |
| `sync_on_start` | bool | 是 | 启动后是否立即检查并同步 |
| `poll_interval_seconds` | int | 是 | 后台检查 GitHub 分支提交的间隔秒数 |
| `keep_last_good` | bool | 是 | 新提交校验失败或 GitHub 暂时不可用时是否继续提供最后成功快照 |

Windows 和 Mac mini 使用各自的运行目录与 `config.yaml`。Windows 实例显式配置 `http://192.168.5.62:8090`；Mac mini 使用 `public_base_url: "auto"`，按客户端实际访问的 Mac mini 内网地址生成入口。私有仓库同步令牌从环境变量 `GITHUB_SYNC_TOKEN` 读取，禁止写入 YAML。

---

## 环境变量覆盖（可选）

支持通过环境变量覆盖配置：

```bash
export PATCH_SERVER_PORT=9090
export PATCH_SERVER_API_KEY="production-key"
go run cmd/server/main.go
```

---

## 配置验证

启动时会自动验证配置：
- 端口范围检查
- 必填字段检查
- 目录权限检查

验证失败会输出错误并退出。

[← 返回总览](../README.md)
