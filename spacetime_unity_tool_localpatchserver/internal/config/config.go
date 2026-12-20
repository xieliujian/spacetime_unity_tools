package config

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"net"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strings"

	"gopkg.in/yaml.v3"
)

type Config struct {
	Server    ServerConfig    `yaml:"server"`
	Auth      AuthConfig      `yaml:"auth"`
	Storage   StorageConfig   `yaml:"storage"`
	HotUpdate HotUpdateConfig `yaml:"hot_update"`
}

type ServerConfig struct {
	Listen         string `yaml:"listen"`
	Port           int    `yaml:"port"`
	PatchServerURL string `yaml:"patch_server_url"`
	PublicBaseURL  string `yaml:"public_base_url"`
}

type AuthConfig struct {
	APIKey string `yaml:"api_key"`
}

type StorageConfig struct {
	DataDir         string `yaml:"data_dir"`
	MaxUploadSizeMB int    `yaml:"max_upload_size_mb"`
}

// HotUpdateConfig controls the read-only GitHub CDN mirror used by mobile clients.
type HotUpdateConfig struct {
	Enabled             bool     `yaml:"enabled"`
	RepositoryURL       string   `yaml:"repository_url"`
	Branch              string   `yaml:"branch"`
	PlatformPaths       []string `yaml:"platform_paths"`
	VersionsPath        string   `yaml:"versions_path"`
	CacheDir            string   `yaml:"cache_dir"`
	SyncOnStart         bool     `yaml:"sync_on_start"`
	PollIntervalSeconds int      `yaml:"poll_interval_seconds"`
	KeepLastGood        bool     `yaml:"keep_last_good"`
}

var branchPattern = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9._/-]*$`)

func Load(path string) (*Config, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, fmt.Errorf("failed to read config file: %w", err)
	}

	var cfg Config
	if err := yaml.Unmarshal(data, &cfg); err != nil {
		return nil, fmt.Errorf("failed to parse config: %w", err)
	}
	if strings.TrimSpace(cfg.Server.Listen) == "" {
		cfg.Server.Listen = "0.0.0.0"
	}

	if err := cfg.validate(); err != nil {
		return nil, fmt.Errorf("invalid config: %w", err)
	}

	return &cfg, nil
}

func (c *Config) validate() error {
	if net.ParseIP(c.Server.Listen) == nil {
		return fmt.Errorf("invalid listen address: %q", c.Server.Listen)
	}
	if c.Server.Port <= 0 || c.Server.Port > 65535 {
		return fmt.Errorf("invalid port: %d", c.Server.Port)
	}
	if c.Server.PatchServerURL == "" {
		return fmt.Errorf("patch_server_url is required")
	}
	if value := strings.TrimSpace(c.Server.PublicBaseURL); value != "" && !strings.EqualFold(value, "auto") {
		if err := validateHTTPBaseURL(value); err != nil {
			return fmt.Errorf("invalid public_base_url: %w", err)
		}
	}
	if c.Auth.APIKey == "" {
		return fmt.Errorf("api_key is required")
	}
	if c.Storage.DataDir == "" {
		return fmt.Errorf("data_dir is required")
	}
	if c.Storage.MaxUploadSizeMB <= 0 {
		return fmt.Errorf("max_upload_size_mb must be positive")
	}
	if c.HotUpdate.Enabled {
		if err := c.HotUpdate.Validate(); err != nil {
			return err
		}
	}
	return nil
}

// Validate checks the complete source and cache configuration before any Git command runs.
func (c *HotUpdateConfig) Validate() error {
	if strings.TrimSpace(c.RepositoryURL) == "" {
		return fmt.Errorf("hot_update.repository_url is required")
	}
	if err := validateRepositoryURL(c.RepositoryURL); err != nil {
		return fmt.Errorf("invalid hot_update.repository_url: %w", err)
	}
	if !isValidBranch(c.Branch) {
		return fmt.Errorf("invalid hot_update.branch: %q", c.Branch)
	}
	paths, err := normalizePlatformPaths(c.PlatformPaths)
	if err != nil {
		return fmt.Errorf("invalid hot_update.platform_paths: %w", err)
	}
	c.PlatformPaths = paths
	if err := validateRelativePath(c.VersionsPath, "hot_update.versions_path"); err != nil {
		return err
	}
	if strings.TrimSpace(c.CacheDir) == "" {
		return fmt.Errorf("hot_update.cache_dir is required")
	}
	if err := validateLocalDirectory(c.CacheDir, "hot_update.cache_dir"); err != nil {
		return err
	}
	if c.PollIntervalSeconds <= 0 {
		return fmt.Errorf("hot_update.poll_interval_seconds must be positive")
	}
	return nil
}

// CacheKey returns a stable identity containing every input that changes mirrored content.
func (c HotUpdateConfig) CacheKey() string {
	paths := append([]string{}, c.PlatformPaths...)
	sort.Strings(paths)
	payload := struct {
		RepositoryURL string   `json:"repository_url"`
		Branch        string   `json:"branch"`
		PlatformPaths []string `json:"platform_paths"`
		VersionsPath  string   `json:"versions_path"`
	}{
		RepositoryURL: c.RepositoryURL,
		Branch:        c.Branch,
		PlatformPaths: paths,
		VersionsPath:  c.VersionsPath,
	}
	encoded, _ := json.Marshal(payload)
	sum := sha256.Sum256(encoded)
	return hex.EncodeToString(sum[:])
}

// validateRepositoryURL rejects credentials and unsupported transports before Git executes.
func validateRepositoryURL(value string) error {
	parsed, err := url.Parse(value)
	if err != nil || parsed.Scheme == "" {
		return fmt.Errorf("absolute repository URL is required")
	}
	if parsed.User != nil {
		return fmt.Errorf("credentials must not be embedded in URL")
	}
	if parsed.RawQuery != "" || parsed.Fragment != "" {
		return fmt.Errorf("query and fragment are not allowed")
	}
	switch strings.ToLower(parsed.Scheme) {
	case "https":
		if parsed.Hostname() == "" {
			return fmt.Errorf("host is required")
		}
	case "file":
		if parsed.Path == "" {
			return fmt.Errorf("file path is required")
		}
	default:
		return fmt.Errorf("unsupported scheme %q", parsed.Scheme)
	}
	return nil
}

// validateHTTPBaseURL requires an absolute HTTP endpoint without request-specific components.
func validateHTTPBaseURL(value string) error {
	parsed, err := url.Parse(value)
	if err != nil || parsed.Hostname() == "" {
		return fmt.Errorf("absolute HTTP URL is required")
	}
	if parsed.Scheme != "http" && parsed.Scheme != "https" {
		return fmt.Errorf("unsupported scheme %q", parsed.Scheme)
	}
	if parsed.User != nil || parsed.RawQuery != "" || parsed.Fragment != "" {
		return fmt.Errorf("userinfo, query, and fragment are not allowed")
	}
	return nil
}

// isValidBranch applies conservative Git ref constraints without launching a shell command.
func isValidBranch(value string) bool {
	if len(value) > 200 || !branchPattern.MatchString(value) {
		return false
	}
	for _, forbidden := range []string{"..", "//", "@{", "\\"} {
		if strings.Contains(value, forbidden) {
			return false
		}
	}
	return !strings.HasSuffix(value, "/") && !strings.HasSuffix(value, ".") &&
		!strings.HasSuffix(value, ".lock")
}

// normalizePlatformPaths enforces the current Android and iOS route contract.
func normalizePlatformPaths(values []string) ([]string, error) {
	if len(values) != 2 {
		return nil, fmt.Errorf("must contain android and ios")
	}
	seen := map[string]bool{}
	for _, value := range values {
		if value != "android" && value != "ios" {
			return nil, fmt.Errorf("unsupported platform %q", value)
		}
		if seen[value] {
			return nil, fmt.Errorf("duplicate platform %q", value)
		}
		seen[value] = true
	}
	return []string{"android", "ios"}, nil
}

// validateRelativePath keeps repository archive paths portable and free of traversal segments.
func validateRelativePath(value, field string) error {
	if value == "" || strings.Contains(value, "\\") || strings.HasPrefix(value, "/") {
		return fmt.Errorf("%s must be a safe relative path", field)
	}
	if len(value) >= 2 && value[1] == ':' {
		return fmt.Errorf("%s must not contain a drive prefix", field)
	}
	for _, segment := range strings.Split(value, "/") {
		if segment == "" || segment == "." || segment == ".." || containsControl(segment) {
			return fmt.Errorf("%s contains an unsafe path segment", field)
		}
	}
	return nil
}

// validateLocalDirectory allows absolute runtime paths but rejects traversal in relative cache paths.
func validateLocalDirectory(value, field string) error {
	if containsControl(value) || strings.ContainsRune(value, 0) {
		return fmt.Errorf("%s contains control characters", field)
	}
	cleaned := filepath.Clean(value)
	if filepath.IsAbs(cleaned) {
		return nil
	}
	for _, segment := range strings.FieldsFunc(cleaned, func(r rune) bool { return r == '/' || r == '\\' }) {
		if segment == ".." {
			return fmt.Errorf("%s must not traverse parent directories", field)
		}
	}
	return nil
}

// containsControl reports whether a config string contains separators or control bytes.
func containsControl(value string) bool {
	for _, char := range value {
		if char < 0x20 || char == 0x7f {
			return true
		}
	}
	return false
}
