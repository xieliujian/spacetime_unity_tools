[← 返回总览](../README.md)

# 部署指南

---

## 开发环境部署

### 前置要求
- Go 1.21+
- Git

### 步骤

1. **克隆代码**
```bash
git clone <repository>
cd spacetime_localpatchserver
```

2. **安装依赖**
```bash
go mod tidy
```

3. **配置**
```bash
cp config.yaml config.local.yaml
# 编辑 config.local.yaml 修改配置
```

4. **运行**
```bash
go run ./cmd/server -config config.local.yaml
```

5. **验证**
```bash
curl http://localhost:8090/api/config
```

---

## Windows 与 Mac mini 内网运行包

资源热更测试使用源码仓库外的独立运行目录，不注册 Windows 服务、macOS LaunchAgent 或开机自启。Windows 在源码目录执行 `build-runtime.ps1`，得到 `dist/windows-amd64` 和 `dist/macos-universal`。

Windows 运行目录为 `D:\xieliujian\spacetime_localpatchserver_runtime`，测试人员双击 `start_localpatchserver.bat`。Mac mini 运行目录为 `/Users/xieliujian/spacetime_localpatchserver_runtime`，测试人员双击 `start_localpatchserver.command`；脚本通过 `uname -m` 选择 `patchserver-darwin-arm64` 或 `patchserver-darwin-amd64`。

Windows `config.yaml` 使用 `http://192.168.5.62:8090`。Mac mini 使用 `public_base_url: "auto"`，客户端访问 `http://<mac-mini-ip>:8090/hotupdate/android/entry.json` 时，入口会返回同一个 Mac mini 内网基础地址。两个运行目录分别保存 `cache/hotupdate` 和 `logs`，不共享文件。

启动后可用以下地址确认同步状态与客户端入口：

```text
http://<本机内网 IP>:8090/api/hotupdate/health
http://<本机内网 IP>:8090/api/hotupdate/status
http://<本机内网 IP>:8090/hotupdate/android/entry.json
```

私有 GitHub CDN 仓库启动前设置 `GITHUB_SYNC_TOKEN`。运行机器需要安装 Git 并能访问配置的 GitHub 地址；局域网客户端只需要访问本机 `8090` 端口。

## 通用生产部署

### 方式一：二进制部署

1. **构建**
```bash
# Linux
GOOS=linux GOARCH=amd64 go build -o patchserver ./cmd/server

# Windows
GOOS=windows GOARCH=amd64 go build -o patchserver.exe ./cmd/server
```

2. **部署**
```bash
# 上传到服务器
scp patchserver user@server:/opt/patchserver/
scp config.yaml user@server:/opt/patchserver/

# 启动
ssh user@server
cd /opt/patchserver
./patchserver -config config.yaml
```

3. **配置 systemd 服务（Linux）**

创建 `/etc/systemd/system/patchserver.service`：

```ini
[Unit]
Description=Patch Server
After=network.target

[Service]
Type=simple
User=patchserver
WorkingDirectory=/opt/patchserver
ExecStart=/opt/patchserver/patchserver -config /opt/patchserver/config.yaml
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

启动服务：
```bash
sudo systemctl daemon-reload
sudo systemctl enable patchserver
sudo systemctl start patchserver
sudo systemctl status patchserver
```

---

### 方式二：Docker 部署

1. **创建 Dockerfile**

```dockerfile
FROM golang:1.21-alpine AS builder
WORKDIR /app
COPY go.mod go.sum ./
RUN go mod download
COPY . .
RUN go build -o patchserver ./cmd/server

FROM alpine:latest
RUN apk --no-cache add ca-certificates
WORKDIR /root/
COPY --from=builder /app/patchserver .
COPY config.yaml .
COPY web ./web
EXPOSE 8090
CMD ["./patchserver", "-config", "config.yaml"]
```

2. **构建镜像**
```bash
docker build -t patchserver:latest .
```

3. **运行容器**
```bash
docker run -d \
  --name patchserver \
  -p 8090:8090 \
  -v $(pwd)/data:/root/data \
  -v $(pwd)/config.yaml:/root/config.yaml \
  patchserver:latest
```

4. **使用 docker-compose**

创建 `docker-compose.yml`：

```yaml
version: '3.8'
services:
  patchserver:
    build: .
    ports:
      - "8090:8090"
    volumes:
      - ./data:/root/data
      - ./config.yaml:/root/config.yaml
    restart: unless-stopped
```

启动：
```bash
docker-compose up -d
```

---

## Nginx 反向代理

```nginx
server {
    listen 80;
    server_name patch.example.com;

    client_max_body_size 500M;

    location / {
        proxy_pass http://localhost:8090;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

---

## 生产环境检查清单

- [ ] 修改默认 API Key
- [ ] 配置 HTTPS（Let's Encrypt）
- [ ] 设置防火墙规则
- [ ] 配置日志轮转
- [ ] 设置磁盘空间监控
- [ ] 配置自动备份 metadata.json
- [ ] 限制上传文件大小
- [ ] 配置 CDN（可选）

---

## 监控和日志

### 日志查看
```bash
# systemd
sudo journalctl -u patchserver -f

# Docker
docker logs -f patchserver
```

### 健康检查
```bash
curl http://localhost:8090/api/config
```

### 磁盘空间监控
```bash
df -h /opt/patchserver/data
```

[← 返回总览](../README.md)
