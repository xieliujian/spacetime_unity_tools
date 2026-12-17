# frozen_string_literal: true

# 验证下载站时间目录、版本保留、HTTP 列表与 Range 下载行为。
require "fileutils"
require "json"
require "minitest/autorun"
require "net/http"
require "socket"
require "tmpdir"
require_relative "../../jenkins/download/artifact_store"

# 覆盖制品发布的纯文件系统行为。
class ArtifactStoreTest < Minitest::Test
  # 每个用例使用独立临时目录，避免污染真实下载站。
  def setup
    @root = Dir.mktmpdir("artifact-store-test")
  end

  # 用例结束后清理临时目录。
  def teardown
    FileUtils.rm_rf(@root)
  end

  # 验证发布生成带时间目录、带时间文件名、清单和 SHA256。
  def test_publish_creates_timestamp_directory_and_filename
    source = File.join(@root, "input.apk")
    File.binwrite(source, "apk-content")

    result = ArtifactStore.publish(
      root: @root,
      platform: "android",
      source: source,
      timestamp: "2026_12_17_231530",
      build_number: "42",
      max_versions: 10
    )

    expected = File.join(@root, "android", "2026_12_17_231530", "game_2026_12_17_231530.apk")
    assert_equal expected, result["path"]
    assert_equal "apk-content", File.binread(expected)
    manifest = JSON.parse(File.read(File.join(File.dirname(expected), "manifest.json")))
    assert_equal "42", manifest["build_number"]
    assert_equal Digest::SHA256.hexdigest("apk-content"), manifest["sha256"]
  end

  # 验证每个平台只保留最近指定数量的时间版本，并忽略非时间目录。
  def test_prune_keeps_latest_versions_per_platform
    platform_dir = File.join(@root, "android")
    FileUtils.mkdir_p(File.join(platform_dir, "manual-folder"))
    (1..12).each do |day|
      version = format("2026_12_%02d_120000", day)
      FileUtils.mkdir_p(File.join(platform_dir, version))
    end

    removed = ArtifactStore.prune(@root, "android", 10)

    assert_equal ["2026_12_01_120000", "2026_12_02_120000"], removed
    assert Dir.exist?(File.join(platform_dir, "manual-folder"))
    assert_equal 10, ArtifactStore.version_names(@root, "android").length
  end

  # 验证同一秒重复发布会追加序号而不覆盖已有包。
  def test_publish_collision_appends_suffix
    source = File.join(@root, "input.ipa")
    File.binwrite(source, "ipa-content")
    first = ArtifactStore.publish(root: @root, platform: "ios", source: source, timestamp: "2026_12_17_231530")
    second = ArtifactStore.publish(root: @root, platform: "ios", source: source, timestamp: "2026_12_17_231530")

    assert_equal "2026_12_17_231530", first["version"]
    assert_equal "2026_12_17_231530_2", second["version"]
    assert_equal "game_2026_12_17_231530_2.ipa", File.basename(second["path"])
  end

  # 验证平台与扩展名不匹配时拒绝发布。
  def test_publish_rejects_wrong_extension
    source = File.join(@root, "input.apk")
    File.binwrite(source, "content")
    error = assert_raises(ArgumentError) do
      ArtifactStore.publish(root: @root, platform: "ios", source: source)
    end
    assert_includes error.message, "仅接受 .ipa"
  end

  # 验证 HTTP 服务能列出时间版本、提供完整下载并响应单段断点续传。
  def test_http_server_lists_versions_and_supports_range_download
    source = File.join(@root, "input.apk")
    File.binwrite(source, "0123456789")
    ArtifactStore.publish(
      root: @root,
      platform: "android",
      source: source,
      timestamp: "2026_12_17_231530"
    )
    port = TCPServer.open("127.0.0.1", 0) { |socket| socket.addr[1] }
    server_path = File.expand_path("../../jenkins/download/server.rb", __dir__)
    pid = Process.spawn(
      "/usr/bin/ruby", server_path, "--root", @root, "--bind", "127.0.0.1",
      "--port", port.to_s, "--max-versions", "10", out: File::NULL, err: File::NULL
    )
    begin
      wait_for_health(port)
      http = Net::HTTP.new("127.0.0.1", port)
      root_response = http.get("/")
      assert_equal "200", root_response.code
      root_html = root_response.body.force_encoding(Encoding::UTF_8)
      assert_includes root_html, "Android / iOS 构建下载站"
      assert_includes root_html, "game_2026_12_17_231530.apk"

      file_path = "/android/2026_12_17_231530/game_2026_12_17_231530.apk"
      full_response = http.get(file_path)
      assert_equal "200", full_response.code
      assert_equal "0123456789", full_response.body

      range_request = Net::HTTP::Get.new(file_path)
      range_request["Range"] = "bytes=3-6"
      range_response = http.request(range_request)
      assert_equal "206", range_response.code
      assert_equal "bytes 3-6/10", range_response["Content-Range"]
      assert_equal "3456", range_response.body
    ensure
      Process.kill("TERM", pid) rescue nil
      Process.wait(pid) rescue nil
    end
  end

  # 轮询健康检查接口，等待子进程服务就绪。
  def wait_for_health(port)
    50.times do
      begin
        response = Net::HTTP.get_response("127.0.0.1", "/healthz", port)
        return if response.code == "200"
      rescue SystemCallError
        # 服务尚未开始监听，继续短暂等待。
      end
      sleep 0.1
    end
    flunk "下载站服务未在预期时间内启动"
  end
end
