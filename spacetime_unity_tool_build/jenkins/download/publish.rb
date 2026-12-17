#!/usr/bin/env ruby
# frozen_string_literal: true

# 把 Android APK 或 iOS IPA 发布到本机下载站存储目录，供 Jenkins 构建脚本调用。
require "optparse"
require_relative "artifact_store"

options = {
  root: ENV.fetch("DOWNLOAD_ROOT", File.expand_path("~/package-downloads")),
  product: "game",
  max_versions: Integer(ENV.fetch("DOWNLOAD_MAX_VERSIONS", "10"))
}

OptionParser.new do |parser|
  parser.banner = "用法: ruby publish.rb --platform android|ios --source 文件路径"
  parser.on("--platform PLATFORM", "android 或 ios") { |value| options[:platform] = value }
  parser.on("--source PATH", "待发布的 APK 或 IPA") { |value| options[:source] = value }
  parser.on("--root PATH", "下载站根目录") { |value| options[:root] = value }
  parser.on("--product NAME", "文件名前缀，默认 game") { |value| options[:product] = value }
  parser.on("--timestamp VALUE", "YYYY_MM_DD_HHMMSS，缺省使用当前时间") { |value| options[:timestamp] = value }
  parser.on("--variant VALUE", "可选变体标签，例如 unsigned") { |value| options[:variant] = value }
  parser.on("--build-number VALUE", "Jenkins 构建号") { |value| options[:build_number] = value }
  parser.on("--max-versions N", Integer, "每个平台保留版本数，默认 10") do |value|
    options[:max_versions] = value
  end
end.parse!

if options[:platform].to_s.empty? || options[:source].to_s.empty?
  warn "必须提供 --platform 与 --source"
  exit 2
end

begin
  result = ArtifactStore.publish(
    root: options[:root],
    platform: options[:platform],
    source: options[:source],
    product: options[:product],
    timestamp: options[:timestamp],
    variant: options[:variant],
    build_number: options[:build_number],
    max_versions: options[:max_versions]
  )
  puts "[publish] 已发布: #{result['path']}"
  puts "[publish] 版本: #{result['version']}，大小: #{result['size']}，SHA256: #{result['sha256']}"
  unless result["removed_versions"].empty?
    puts "[publish] 已清理旧版本: #{result['removed_versions'].join(', ')}"
  end
rescue StandardError => error
  warn "[publish] 失败: #{error.message}"
  exit 1
end
