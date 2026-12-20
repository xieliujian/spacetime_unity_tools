package hotupdate

import (
	"fmt"
	"path/filepath"
	"strings"
	"time"

	"spacetime_localpatchserver/internal/config"
)

// normalizeSettings applies runtime defaults and reuses configuration validation for callers outside main.
func normalizeSettings(settings Settings) (Settings, error) {
	pollSeconds := int((settings.PollInterval + time.Second - 1) / time.Second)
	cfg := config.HotUpdateConfig{
		Enabled:             true,
		RepositoryURL:       settings.RepositoryURL,
		Branch:              settings.Branch,
		PlatformPaths:       append([]string{}, settings.PlatformPaths...),
		VersionsPath:        settings.VersionsPath,
		CacheDir:            settings.CacheDir,
		PollIntervalSeconds: pollSeconds,
		KeepLastGood:        settings.KeepLastGood,
	}
	if err := cfg.Validate(); err != nil {
		return Settings{}, fmt.Errorf("invalid hot update settings: %w", err)
	}
	absoluteCache, err := filepath.Abs(cfg.CacheDir)
	if err != nil {
		return Settings{}, fmt.Errorf("resolve hot update cache directory: %w", err)
	}
	gitExecutable := strings.TrimSpace(settings.GitExecutable)
	if gitExecutable == "" {
		gitExecutable = "git"
	}
	if containsManifestControl(gitExecutable) {
		return Settings{}, fmt.Errorf("git executable contains control characters")
	}
	settings.RepositoryURL = cfg.RepositoryURL
	settings.Branch = cfg.Branch
	settings.PlatformPaths = cfg.PlatformPaths
	settings.VersionsPath = cfg.VersionsPath
	settings.CacheDir = absoluteCache
	settings.GitExecutable = gitExecutable
	return settings, nil
}

// cacheKey returns the stable configuration identity used to isolate persistent mirror cache directories.
func (s Settings) cacheKey() string {
	cfg := config.HotUpdateConfig{
		RepositoryURL: s.RepositoryURL,
		Branch:        s.Branch,
		PlatformPaths: append([]string{}, s.PlatformPaths...),
		VersionsPath:  s.VersionsPath,
	}
	return cfg.CacheKey()
}
