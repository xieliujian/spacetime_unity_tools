#!/usr/bin/env ruby
# frozen_string_literal: true

# 局域网构建包下载站：只读展示 android/ios 带时间的版本目录并支持断点续传下载。
require "cgi"
require "json"
require "optparse"
require "uri"
require "webrick"
require_relative "artifact_store"

# 下载站请求处理器：负责 HTML 列表、JSON 清单和带 Range 的文件响应。
class DownloadServlet < WEBrick::HTTPServlet::AbstractServlet
  CONTENT_TYPES = {
    ".apk" => "application/vnd.android.package-archive",
    ".ipa" => "application/octet-stream",
    ".json" => "application/json; charset=utf-8",
    ".txt" => "text/plain; charset=utf-8"
  }.freeze

  # 保存下载根目录、端口与保留数量。
  def initialize(server, root, port, max_versions)
    super(server)
    @root = File.expand_path(root)
    @port = port
    @max_versions = max_versions
  end

  # 同时响应 GET 与 HEAD，HEAD 由 WEBrick 自动省略响应体。
  def do_GET(request, response)
    path = decode_request_path(request.path)
    return respond_json(response, 200, health_payload) if path == "/healthz"
    return respond_json(response, 200, all_versions_payload) if path == "/api/versions.json"
    return respond_no_content(response) if path == "/favicon.ico"

    if path == "/" || path == "/index.html"
      respond_html(response, render_root)
    elsif path == "/android" || path == "/android/" || path == "/ios" || path == "/ios/"
      platform = path.sub(%r{\A/}, "").sub(%r{/\z}, "")
      respond_html(response, render_platform(platform))
    elsif path.match?(%r{\A/(android|ios)/[^/]+/?\z})
      render_version_request(path, response)
    elsif path.match?(%r{\A/(android|ios)/[^/]+/[^/]+\z})
      serve_package_request(path, request, response)
    else
      respond_text(response, 404, "未找到请求的资源")
    end
  rescue ArgumentError => error
    respond_text(response, 400, "请求不合法：#{error.message}")
  rescue StandardError => error
    warn "[download-server] 请求失败 #{request.path}: #{error.class}: #{error.message}"
    respond_text(response, 500, "服务器内部错误")
  end

  # 将 HEAD 请求复用 GET 逻辑；WEBrick 会按协议省略发送正文。
  alias do_HEAD do_GET

  private

  # 解码 URL 路径并拒绝 NUL、反斜杠、点段和非法 UTF-8。
  def decode_request_path(raw_path)
    decoded = URI::DEFAULT_PARSER.unescape(raw_path.to_s)
    decoded.force_encoding(Encoding::UTF_8)
    raise ArgumentError, "路径编码非法" unless decoded.valid_encoding?
    raise ArgumentError, "路径包含非法字符" if decoded.include?("\0") || decoded.include?("\\")

    segments = decoded.split("/", -1)
    raise ArgumentError, "路径禁止包含 . 或 .." if segments.any? { |part| part == "." || part == ".." }

    decoded
  end

  # 返回服务健康状态与当前保留配置。
  def health_payload
    {
      "status" => "ok",
      "port" => @port,
      "max_versions" => @max_versions,
      "platforms" => ArtifactStore::PLATFORMS
    }
  end

  # 将所有平台和版本汇总为供自动化读取的 JSON 数据。
  def all_versions_payload
    ArtifactStore::PLATFORMS.each_with_object({}) do |platform, result|
      result[platform] = ArtifactStore.versions(@root, platform)
    end
  end

  # 返回平台版本列表页，或单版本详情页。
  def render_version_request(path, response)
    segments = path.sub(%r{\A/}, "").split("/").reject(&:empty?)
    platform = ArtifactStore.normalize_platform(segments[0])
    if segments.length == 1
      respond_html(response, render_platform(platform))
      return
    end

    version = segments[1]
    raise ArgumentError, "版本目录不合法" unless ArtifactStore.valid_version_name?(version)

    directory = File.join(@root, platform, version)
    raise WEBrick::HTTPStatus::NotFound, "版本不存在" unless Dir.exist?(directory)

    respond_html(response, render_version(platform, version))
  end

  # 校验并流式返回指定版本的包文件，支持单段 HTTP Range。
  def serve_package_request(path, request, response)
    segments = path.sub(%r{\A/}, "").split("/")
    platform = ArtifactStore.normalize_platform(segments[0])
    version = segments[1]
    filename = segments[2]
    raise ArgumentError, "版本目录不合法" unless ArtifactStore.valid_version_name?(version)
    raise ArgumentError, "文件名不合法" unless filename == File.basename(filename) &&
                                               filename.match?(ArtifactStore::SAFE_COMPONENT_PATTERN)

    file_path = File.join(@root, platform, version, filename)
    raise WEBrick::HTTPStatus::NotFound, "文件不存在" unless File.file?(file_path)

    real_root = File.realpath(@root)
    real_file = File.realpath(file_path)
    unless real_file.start_with?(real_root + File::SEPARATOR)
      raise ArgumentError, "文件路径越界"
    end

    serve_file(file_path, filename, request, response)
  end

  # 发送文件完整内容或请求的单段字节范围。
  def serve_file(file_path, filename, request, response)
    size = File.size(file_path)
    extension = File.extname(filename).downcase
    response["Content-Type"] = CONTENT_TYPES.fetch(extension, "application/octet-stream")
    response["Content-Disposition"] = "attachment; filename=\"#{filename}\""
    response["Accept-Ranges"] = "bytes"
    response["Cache-Control"] = "private, max-age=0, must-revalidate"

    range_header = request["range"].to_s.strip
    if range_header.empty?
      response.status = 200
      response["Content-Length"] = size.to_s
      response.body = File.open(file_path, "rb")
      return
    end

    match = /\Abytes=(\d*)-(\d*)\z/.match(range_header)
    raise WEBrick::HTTPStatus::RangeNotSatisfiable, size.to_s if match.nil?
    raise WEBrick::HTTPStatus::RangeNotSatisfiable, size.to_s if match[1].empty? && match[2].empty?

    start_byte, end_byte = parse_byte_range(match[1], match[2], size)
    if start_byte.negative? || end_byte >= size || start_byte > end_byte
      response.status = 416
      response["Content-Range"] = "bytes */#{size}"
      response["Content-Length"] = "0"
      response.body = ""
      return
    end

    length = end_byte - start_byte + 1
    response.status = 206
    response["Content-Range"] = "bytes #{start_byte}-#{end_byte}/#{size}"
    response["Content-Length"] = length.to_s
    # WEBrick 会按 Content-Range 起点和长度从文件流复制对应字节，并在响应后关闭句柄。
    response.body = File.open(file_path, "rb")
  end

  # 解析 Range 起止值，支持 bytes=0-99 与 bytes=-100 两种形式。
  def parse_byte_range(start_text, end_text, size)
    if start_text.empty?
      suffix_length = Integer(end_text)
      suffix_length = 1 if suffix_length <= 0
      return [[size - suffix_length, 0].max, size - 1]
    end

    start_byte = Integer(start_text)
    end_byte = end_text.empty? ? size - 1 : Integer(end_text)
    [start_byte, end_byte]
  end

  # 输出 HTML 响应并禁止中间代理缓存动态目录页。
  def respond_html(response, html)
    response.status = 200
    response["Content-Type"] = "text/html; charset=utf-8"
    response["Cache-Control"] = "no-store"
    response.body = html
  end

  # 输出 UTF-8 JSON 响应。
  def respond_json(response, status, payload)
    response.status = status
    response["Content-Type"] = "application/json; charset=utf-8"
    response["Cache-Control"] = "no-store"
    response.body = JSON.pretty_generate(payload) + "\n"
  end

  # 输出纯文本错误页面。
  def respond_text(response, status, text)
    response.status = status
    response["Content-Type"] = "text/plain; charset=utf-8"
    response.body = text
  end

  # 响应 favicon 请求，避免日志出现无关 404。
  def respond_no_content(response)
    response.status = 204
    response.body = ""
  end

  # 生成站点首页，展示每个平台的最新构建与最近版本列表。
  def render_root
    platform_sections = ArtifactStore::PLATFORMS.map do |platform|
      versions = ArtifactStore.versions(@root, platform)
      latest_html = if versions.empty?
        "<div class=\"empty\">暂无 #{platform_label(platform)} 构建包</div>"
      else
        latest = versions.first
        files_html = latest["files"].map { |name| package_link(platform, latest["version"], name, name) }.join
        metadata = latest["manifest"]
        sha = metadata["sha256"].to_s[0, 12]
        info = sha.empty? ? "" : "<span class=\"muted\">SHA256 #{h(sha)}…</span>"
        "<div class=\"latest\"><div class=\"latest-title\">最新版本 #{h(latest['version'])}</div>" \
          "<div class=\"links\">#{files_html}</div><div class=\"meta\">#{info}</div></div>"
      end
      "<section class=\"platform-card\" id=\"#{platform}\"><div class=\"section-head\">" \
        "<div><h2>#{platform_label(platform)} 安装包</h2>" \
        "<p class=\"muted\">独立仓库与独立版本目录，自动保留最近 #{@max_versions} 个版本</p></div>" \
        "<a class=\"button secondary\" href=\"/#{platform}/\">查看全部版本</a></div>" \
        "#{latest_html}</section>"
    end.join

    page("Spacetime 构建下载站", <<~HTML)
      <div class="hero"><div><p class="eyebrow">SPACETIME BUILD ARTIFACTS</p><h1>Android / iOS 构建下载站</h1>
      <p class="lead">按时间目录归档，每个平台最多保留 #{@max_versions} 个版本。局域网内无需登录，直接浏览和下载。</p></div>
      <a class="button" href="/api/versions.json">版本 JSON</a></div>
      <div class="platforms">#{platform_sections}</div>
    HTML
  end

  # 生成单个平台的版本列表页。
  def render_platform(platform)
    versions = ArtifactStore.versions(@root, platform)
    rows = versions.map do |entry|
      version = entry["version"]
      manifest = entry["manifest"]
      files = entry["files"].map do |name|
        package_link(platform, version, name, name, "download-pill")
      end.join
      build_number = manifest["build_number"].to_s
      build_text = build_number.empty? ? "" : "构建号 #{h(build_number)} · "
      "<article class=\"version-card\"><div class=\"version-head\"><div><h2>#{h(version)}</h2>" \
        "<p class=\"muted\">#{build_text}共 #{entry['files'].length} 个文件 · " \
        "<a href=\"/#{platform}/#{h(version)}/\">版本详情</a></p></div><div class=\"links\">#{files}</div></div></article>"
    end.join
    rows = "<div class=\"empty\">该平台还没有构建包。Jenkins 打包完成后会自动出现在这里。</div>" if rows.empty?

    page("#{platform_label(platform)} 构建列表", <<~HTML)
      <div class="hero compact"><div><p class="eyebrow">#{platform.upcase} ARCHIVE</p><h1>#{platform_label(platform)} 构建列表</h1>
      <p class="lead">最新版本优先，最多保留 #{@max_versions} 个时间目录。</p></div>
      <a class="button secondary" href="/">返回首页</a></div>
      <div class="stack">#{rows}</div>
    HTML
  end

  # 生成单个时间版本的详情页，展示下载、大小、时间和 SHA256。
  def render_version(platform, version)
    directory = File.join(@root, platform, version)
    manifest = ArtifactStore.read_manifest(directory)
    names = Dir.children(directory).select { |name| File.file?(File.join(directory, name)) }.sort
    package_names = names.reject { |name| name == "manifest.json" }
    package_rows = package_names.map do |name|
      stat = File.stat(File.join(directory, name))
      "<tr><td>#{package_link(platform, version, name, name, 'download-pill')}</td>" \
        "<td>#{human_size(stat.size)}</td><td>#{h(stat.mtime.strftime('%Y-%m-%d %H:%M:%S'))}</td></tr>"
    end.join
    sha256 = manifest["sha256"].to_s
    detail_items = []
    detail_items << "<li><span>创建时间</span><code>#{h(manifest['created_at'])}</code></li>" unless manifest["created_at"].to_s.empty?
    detail_items << "<li><span>SHA256</span><code>#{h(sha256)}</code></li>" unless sha256.empty?
    detail_items << "<li><span>构建号</span><code>#{h(manifest['build_number'])}</code></li>" unless manifest["build_number"].to_s.empty?
    detail_items << "<li><span>变体</span><code>#{h(manifest['variant'])}</code></li>" unless manifest["variant"].to_s.empty?

    page("#{platform_label(platform)} #{version}", <<~HTML)
      <div class="hero compact"><div><p class="eyebrow">#{platform.upcase} VERSION</p><h1>#{h(version)}</h1>
      <p class="lead">#{platform_label(platform)} 构建包详情</p></div>
      <a class="button secondary" href="/#{platform}/">返回版本列表</a></div>
      <section class="panel"><h2>下载文件</h2><table class="files"><thead><tr><th>文件</th><th>大小</th><th>修改时间</th></tr></thead>
      <tbody>#{package_rows}</tbody></table></section>
      <section class="panel"><h2>构建信息</h2><ul class="details">#{detail_items.join}</ul>
      <p><a href="/#{platform}/#{h(version)}/manifest.json">查看 manifest.json</a></p></section>
    HTML
  end

  # 生成带统一样式的完整 HTML 页面。
  def page(title, body)
    <<~HTML
      <!doctype html>
      <html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="dark">
      <title>#{h(title)}</title>
      <style>
        :root{color-scheme:dark;--bg:#090d12;--panel:#111820;--panel-raised:#17212b;--text:#e6edf3;--muted:#8b98a5;--line:#263241;--accent:#58a6ff;--accent-2:#78b8ff;--ok:#2ea043;--shadow:0 14px 36px rgba(0,0,0,.42)}
        *{box-sizing:border-box}body{margin:0;background:radial-gradient(circle at 85% 0,rgba(56,139,253,.12),transparent 30rem),var(--bg);color:var(--text);font:15px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC",sans-serif}
        a{color:var(--accent);text-decoration:none}a:hover{text-decoration:underline}.wrap{width:min(1120px,calc(100% - 32px));margin:0 auto;padding:28px 0 56px}
        .hero{display:flex;justify-content:space-between;align-items:center;gap:20px;margin-bottom:24px;padding:28px;border:1px solid var(--line);border-radius:18px;background:linear-gradient(135deg,#17212b,#0f161e);box-shadow:var(--shadow)}
        .hero.compact{padding:22px 26px}.eyebrow{margin:0 0 4px;color:var(--accent);font-size:12px;font-weight:700;letter-spacing:.12em}.hero h1{margin:0 0 8px;font-size:clamp(26px,4vw,38px);line-height:1.2}.lead{margin:0;color:var(--muted)}
        .platforms{display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:18px}.platform-card,.panel,.version-card{padding:22px;border:1px solid var(--line);border-radius:16px;background:var(--panel);box-shadow:var(--shadow)}
        .section-head,.version-head{display:flex;justify-content:space-between;gap:16px;align-items:flex-start}.section-head h2,.version-head h2{margin:0 0 4px}.muted{margin:0;color:var(--muted);font-size:13px}
        .button,.download-pill{display:inline-flex;align-items:center;justify-content:center;padding:9px 14px;border-radius:10px;background:#1f6feb;color:#fff;font-weight:600;white-space:nowrap}.button:hover,.download-pill:hover{background:#388bfd;text-decoration:none}
        .button.secondary{background:#1b2a3a;color:#9ecbff;border:1px solid #2c4055}.button.secondary:hover{background:#24384d}.latest{margin-top:18px;padding:16px;border-radius:12px;background:#0d141c;border:1px solid var(--line)}.latest-title{margin-bottom:10px;font-weight:700}.links{display:flex;flex-wrap:wrap;gap:8px}.meta{margin-top:10px;font-size:12px}
        .stack{display:grid;gap:14px}.empty{padding:28px;border:1px dashed #3a4a5e;border-radius:12px;color:var(--muted);text-align:center;background:#0d141c}.panel{margin-bottom:16px}.panel h2,.version-card h2{margin:0 0 6px}.files{width:100%;border-collapse:collapse}.files th,.files td{padding:10px 12px;border-bottom:1px solid var(--line);text-align:left}.files th{color:var(--muted);font-size:13px}
        .details{display:grid;gap:8px;margin:12px 0;padding:0;list-style:none}.details li{display:grid;grid-template-columns:110px minmax(0,1fr);gap:12px}.details span{color:var(--muted)}code{overflow-wrap:anywhere}footer{margin-top:28px;color:var(--muted);font-size:12px;text-align:center}
        @media(max-width:700px){.hero{align-items:flex-start;flex-direction:column}.section-head,.version-head{align-items:flex-start;flex-direction:column}.details li{grid-template-columns:1fr;gap:2px}.wrap{padding-top:16px}}
      </style></head><body><main class="wrap">#{body}
      <footer>Spacetime Jenkins · 每个平台保留最近 #{@max_versions} 个版本 · 无需登录</footer></main></body></html>
    HTML
  end

  # 生成包文件下载链接，文件名严格来自受控目录。
  def package_link(platform, version, filename, label, css_class = "download-pill")
    href = "/#{platform}/#{URI::DEFAULT_PARSER.escape(version)}/#{URI::DEFAULT_PARSER.escape(filename)}"
    "<a class=\"#{css_class}\" href=\"#{href}\">#{h(label)}</a>"
  end

  # 返回平台中文显示名。
  def platform_label(platform)
    platform == "android" ? "Android" : "iOS"
  end

  # 将字节数格式化为易读体积。
  def human_size(bytes)
    units = %w[B KB MB GB]
    value = bytes.to_f
    unit_index = 0
    while value >= 1024 && unit_index < units.length - 1
      value /= 1024
      unit_index += 1
    end
    unit_index.zero? ? "#{bytes} B" : format("%.2f %s", value, units[unit_index])
  end

  # 转义 HTML 文本和属性值。
  def h(value)
    CGI.escapeHTML(value.to_s)
  end
end

options = {
  root: ENV.fetch("DOWNLOAD_ROOT", File.expand_path("~/package-downloads")),
  port: Integer(ENV.fetch("DOWNLOAD_PORT", "8081")),
  bind: ENV.fetch("DOWNLOAD_BIND", "0.0.0.0"),
  max_versions: Integer(ENV.fetch("DOWNLOAD_MAX_VERSIONS", "10"))
}

OptionParser.new do |parser|
  parser.banner = "用法: ruby server.rb [--root PATH] [--port 8081]"
  parser.on("--root PATH", "制品根目录") { |value| options[:root] = value }
  parser.on("--port PORT", Integer, "监听端口，默认 8081") { |value| options[:port] = value }
  parser.on("--bind ADDRESS", "监听地址，默认 0.0.0.0") { |value| options[:bind] = value }
  parser.on("--max-versions N", Integer, "每个平台保留版本数，默认 10") { |value| options[:max_versions] = value }
end.parse!

root = ArtifactStore.ensure_layout(options[:root])
removed = ArtifactStore.prune_all(root, options[:max_versions])
server = WEBrick::HTTPServer.new(
  BindAddress: options[:bind],
  Port: options[:port],
  DoNotReverseLookup: true,
  AccessLog: [],
  Logger: WEBrick::Log.new($stderr, WEBrick::Log::INFO)
)
server.mount("/", DownloadServlet, root, options[:port], options[:max_versions])

prune_stop = false
pruner = Thread.new do
  until prune_stop
    sleep 600
    break if prune_stop

    begin
      ArtifactStore.prune_all(root, options[:max_versions])
    rescue StandardError => error
      warn "[download-server] 定时清理失败: #{error.class}: #{error.message}"
    end
  end
end

%w[INT TERM].each do |signal|
  trap(signal) do
    prune_stop = true
    server.shutdown
  end
end

puts "[download-server] 根目录=#{root} 地址=http://#{options[:bind]}:#{options[:port]} 保留版本=#{options[:max_versions]}"
removed.each { |platform, names| puts "[download-server] #{platform} 启动清理: #{names.join(', ')}" unless names.empty? }
server.start
prune_stop = true
pruner.kill
pruner.join
