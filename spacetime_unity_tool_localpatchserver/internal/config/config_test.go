package config

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func writeConfig(t *testing.T, content string) string {
	t.Helper()
	path := filepath.Join(t.TempDir(), "config.yaml")
	if err := os.WriteFile(path, []byte(content), 0o600); err != nil {
		t.Fatalf("write test config: %v", err)
	}
	return path
}

func TestLoadLegacyConfigKeepsOldDefaults(t *testing.T) {
	path := writeConfig(t, `server:
  port: 8080
  patch_server_url: "http://localhost:8080"
auth:
  api_key: "legacy-key"
storage:
  data_dir: "./data"
  max_upload_size_mb: 500
`)

	cfg, err := Load(path)
	if err != nil {
		t.Fatalf("Load() error = %v", err)
	}
	if cfg.Server.Listen != "0.0.0.0" {
		t.Fatalf("Server.Listen = %q, want 0.0.0.0", cfg.Server.Listen)
	}
	if cfg.HotUpdate.Enabled {
		t.Fatal("HotUpdate.Enabled = true, want false for legacy config")
	}
}

func TestLoadHotUpdateConfig(t *testing.T) {
	path := writeConfig(t, `server:
  listen: "0.0.0.0"
  port: 8090
  patch_server_url: "http://192.168.5.62:8090"
  public_base_url: "auto"
auth:
  api_key: "test-key"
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
`)

	cfg, err := Load(path)
	if err != nil {
		t.Fatalf("Load() error = %v", err)
	}
	hot := cfg.HotUpdate
	if !hot.Enabled || !hot.SyncOnStart || !hot.KeepLastGood {
		t.Fatalf("HotUpdate bool fields = %+v", hot)
	}
	if hot.PollIntervalSeconds != 30 || hot.Branch != "main" || hot.CacheDir != "./cache/hotupdate" {
		t.Fatalf("HotUpdate = %+v", hot)
	}
	if len(hot.PlatformPaths) != 2 || hot.PlatformPaths[0] != "android" || hot.PlatformPaths[1] != "ios" {
		t.Fatalf("HotUpdate.PlatformPaths = %#v", hot.PlatformPaths)
	}
	keyOne := hot.CacheKey()
	hot.Branch = "release"
	if keyTwo := hot.CacheKey(); keyTwo == keyOne {
		t.Fatalf("CacheKey() did not change after branch change: %q", keyOne)
	}
}

func TestLoadRejectsInvalidHotUpdateConfig(t *testing.T) {
	base := `server:
  listen: "0.0.0.0"
  port: 8090
  patch_server_url: "http://192.168.5.62:8090"
  public_base_url: "auto"
auth:
  api_key: "test-key"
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
`
	cases := map[string]string{
		"missing repository": strings.Replace(base, `repository_url: "https://github.com/xieliujian/spacetime_game_template_res_cdn.git"`, `repository_url: ""`, 1),
		"unsafe branch":      strings.Replace(base, `branch: "main"`, `branch: "main foo"`, 1),
		"missing ios":        strings.Replace(base, `platform_paths: ["android", "ios"]`, `platform_paths: ["android"]`, 1),
		"zero poll":          strings.Replace(base, `poll_interval_seconds: 30`, `poll_interval_seconds: 0`, 1),
		"unsafe cache path":  strings.Replace(base, `cache_dir: "./cache/hotupdate"`, `cache_dir: "../cache"`, 1),
	}
	for name, content := range cases {
		t.Run(name, func(t *testing.T) {
			if _, err := Load(writeConfig(t, content)); err == nil {
				t.Fatal("Load() error = nil, want validation error")
			}
		})
	}
}
