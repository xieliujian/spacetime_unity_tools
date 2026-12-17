# frozen_string_literal: true

# 构建制品存储：统一生成带时间的版本目录与文件，并按平台保留最近若干版本。
require "digest"
require "fileutils"
require "json"
require "time"

module ArtifactStore
  PLATFORMS = %w[android ios].freeze
  EXTENSIONS = { "android" => ".apk", "ios" => ".ipa" }.freeze
  TIMESTAMP_PATTERN = /\A\d{4}_\d{2}_\d{2}_\d{6}(?:_\d+)?\z/
  BASE_TIMESTAMP_PATTERN = /\A\d{4}_\d{2}_\d{2}_\d{6}\z/
  SAFE_COMPONENT_PATTERN = /\A[A-Za-z0-9][A-Za-z0-9._-]*\z/
  BASE_TIMESTAMP_LENGTH = 17

  module_function

  # 返回当前本地时间的版本时间戳，格式为 YYYY_MM_DD_HHMMSS。
  def timestamp_now
    Time.now.strftime("%Y_%m_%d_%H%M%S")
  end

  # 校验版本目录名是合法时间戳，可带同秒冲突后缀 _2、_3。
  def valid_version_name?(value)
    return false unless value.is_a?(String) && value.match?(TIMESTAMP_PATTERN)

    validate_base_timestamp!(value[0, BASE_TIMESTAMP_LENGTH])
    true
  rescue ArgumentError
    false
  end

  # 校验用于生成目录或文件的时间戳为 YYYY_MM_DD_HHMMSS，并检查日期真实有效。
  def validate_base_timestamp!(value)
    raise ArgumentError, "时间戳必须为 YYYY_MM_DD_HHMMSS" unless value.is_a?(String)
    raise ArgumentError, "时间戳必须为 YYYY_MM_DD_HHMMSS" unless value.match?(BASE_TIMESTAMP_PATTERN)

    Time.strptime(value, "%Y_%m_%d_%H%M%S")
    true
  rescue ArgumentError => error
    raise ArgumentError, "时间戳不合法: #{value} (#{error.message})" if error.message !~ /时间戳/

    raise
  end

  # 校验平台名只允许 android 或 ios。
  def normalize_platform(platform)
    value = platform.to_s.strip.downcase
    raise ArgumentError, "不支持的平台: #{platform}" unless PLATFORMS.include?(value)

    value
  end

  # 校验包名前缀和变体标签只包含安全字符，避免路径逃逸。
  def safe_component!(value, label)
    raise ArgumentError, "#{label} 不能为空" if value.nil? || value.to_s.empty?
    raise ArgumentError, "#{label} 含非法字符: #{value}" unless value.to_s.match?(SAFE_COMPONENT_PATTERN)

    value.to_s
  end

  # 创建 android/ios 两个平台根目录。
  def ensure_layout(root)
    root_path = File.expand_path(root)
    FileUtils.mkdir_p(root_path)
    PLATFORMS.each { |platform| FileUtils.mkdir_p(File.join(root_path, platform)) }
    root_path
  end

  # 返回指定平台下按时间排序的版本目录名，从旧到新。
  def version_names(root, platform)
    platform_name = normalize_platform(platform)
    directory = File.join(File.expand_path(root), platform_name)
    return [] unless Dir.exist?(directory)

    Dir.children(directory)
       .select { |name| valid_version_name?(name) && File.directory?(File.join(directory, name)) }
       .sort_by { |name| version_sort_key(name) }
  end

  # 生成版本排序键：先按时间，再按同秒冲突序号。
  def version_sort_key(name)
    suffix = name.length > BASE_TIMESTAMP_LENGTH ? name[(BASE_TIMESTAMP_LENGTH + 1)..].to_i : 1
    [name[0, BASE_TIMESTAMP_LENGTH], suffix]
  end

  # 为指定时间挑选首个未占用的版本目录名。
  def next_available_version(platform_directory, timestamp)
    validate_base_timestamp!(timestamp)
    candidate = timestamp
    index = 2
    while File.exist?(File.join(platform_directory, candidate))
      candidate = "#{timestamp}_#{index}"
      index += 1
    end
    candidate
  end

  # 发布构建产物到带时间的版本目录，写入清单并清理超出保留数量的旧版本。
  def publish(root:, platform:, source:, product: "game", timestamp: nil, variant: nil,
              build_number: nil, max_versions: 10)
    platform_name = normalize_platform(platform)
    root_path = ensure_layout(root)
    source_path = File.expand_path(source.to_s)
    raise ArgumentError, "源文件不存在: #{source_path}" unless File.file?(source_path)

    expected_extension = EXTENSIONS.fetch(platform_name)
    actual_extension = File.extname(source_path).downcase
    if actual_extension != expected_extension
      raise ArgumentError, "#{platform_name} 仅接受 #{expected_extension}，收到 #{actual_extension}"
    end

    product_name = safe_component!(product, "包名前缀")
    variant_name = variant.to_s.strip
    variant_name = safe_component!(variant_name, "变体标签") unless variant_name.empty?
    requested_timestamp = timestamp.to_s.strip
    requested_timestamp = timestamp_now if requested_timestamp.empty?
    validate_base_timestamp!(requested_timestamp)
    max_count = Integer(max_versions)
    raise ArgumentError, "max_versions 必须大于 0" if max_count <= 0

    platform_directory = File.join(root_path, platform_name)
    version_name = next_available_version(platform_directory, requested_timestamp)
    variant_suffix = variant_name.empty? ? "" : "_#{variant_name}"
    filename = "#{product_name}_#{version_name}#{variant_suffix}#{expected_extension}"
    staging_directory = File.join(
      platform_directory,
      ".#{version_name}.staging-#{Process.pid}-#{rand(1_000_000)}"
    )
    final_directory = File.join(platform_directory, version_name)
    target_path = File.join(final_directory, filename)

    FileUtils.mkdir_p(staging_directory)
    staged_package = File.join(staging_directory, filename)
    FileUtils.copy_file(source_path, staged_package)
    manifest = {
      "platform" => platform_name,
      "version" => version_name,
      "created_at" => Time.now.iso8601,
      "filename" => filename,
      "size" => File.size(staged_package),
      "sha256" => Digest::SHA256.file(staged_package).hexdigest,
      "build_number" => build_number.to_s.strip,
      "variant" => variant_name,
      "source_name" => File.basename(source_path)
    }
    File.write(File.join(staging_directory, "manifest.json"), JSON.pretty_generate(manifest) + "\n")
    File.rename(staging_directory, final_directory)
    removed = prune(root_path, platform_name, max_count)

    manifest.merge(
      "directory" => final_directory,
      "path" => target_path,
      "removed_versions" => removed
    )
  ensure
    if defined?(staging_directory) && staging_directory && Dir.exist?(staging_directory)
      FileUtils.rm_rf(staging_directory)
    end
  end

  # 删除指定平台超出最近 max_versions 个的旧时间目录，返回被删除的目录名。
  def prune(root, platform, max_versions)
    platform_name = normalize_platform(platform)
    max_count = Integer(max_versions)
    raise ArgumentError, "max_versions 必须大于 0" if max_count <= 0

    root_path = File.expand_path(root)
    platform_directory = File.join(root_path, platform_name)
    names = version_names(root_path, platform_name)
    old_names = names[0...-max_count] || []
    old_names.each do |name|
      target = File.join(platform_directory, name)
      FileUtils.rm_rf(target) if File.dirname(File.expand_path(target)) == platform_directory
    end
    old_names
  end

  # 清理所有平台超出保留数量的旧版本。
  def prune_all(root, max_versions)
    PLATFORMS.each_with_object({}) do |platform, result|
      result[platform] = prune(root, platform, max_versions)
    end
  end

  # 读取单个版本的 manifest.json；缺失或损坏时返回空哈希。
  def read_manifest(version_directory)
    manifest_path = File.join(version_directory, "manifest.json")
    return {} unless File.file?(manifest_path)

    JSON.parse(File.read(manifest_path, encoding: "UTF-8"))
  rescue JSON::ParserError, Errno::ENOENT
    {}
  end

  # 列出指定平台的最新在前版本详情，包含 manifest 与包文件列表。
  def versions(root, platform)
    platform_name = normalize_platform(platform)
    version_names(root, platform_name).reverse.map do |version|
      directory = File.join(File.expand_path(root), platform_name, version)
      files = Dir.children(directory)
                 .reject { |name| name.start_with?(".") || name == "manifest.json" }
                 .select { |name| File.file?(File.join(directory, name)) }
                 .sort
      {
        "version" => version,
        "directory" => directory,
        "manifest" => read_manifest(directory),
        "files" => files
      }
    end
  end
end
