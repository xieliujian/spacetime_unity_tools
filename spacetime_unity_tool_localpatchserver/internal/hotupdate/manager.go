package hotupdate

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"time"
)

const persistedStateVersion = 1

// PlatformStatus describes the active version available for one mobile platform.
type PlatformStatus struct {
	Available  bool `json:"available"`
	FileListNo int  `json:"file_list_no,omitempty"`
	FileCount  int  `json:"file_count,omitempty"`
}

// Status is the lock-safe operational view used by health and management endpoints.
type Status struct {
	Ready           bool                      `json:"ready"`
	Syncing         bool                      `json:"syncing"`
	Commit          string                    `json:"commit,omitempty"`
	LastCheckTime   time.Time                 `json:"last_check_time"`
	LastSuccessTime time.Time                 `json:"last_success_time"`
	LastError       string                    `json:"last_error,omitempty"`
	CacheKey        string                    `json:"cache_key"`
	Platforms       map[string]PlatformStatus `json:"platforms"`
}

// persistedState identifies the last validated snapshot commit in a cache-key namespace.
type persistedState struct {
	SchemaVersion int       `json:"schema_version"`
	CacheKey      string    `json:"cache_key"`
	Commit        string    `json:"commit"`
	SyncedAt      time.Time `json:"synced_at"`
}

// Manager serializes Git synchronization and atomically publishes validated snapshots to handlers.
type Manager struct {
	settings  Settings
	cacheKey  string
	cacheBase string
	token     string
	git       *gitClient
	now       func() time.Time
	syncMu    sync.Mutex
	stateMu   sync.RWMutex
	active    *Snapshot
	status    Status
}

// NewManager validates settings and restores the last successful cache when it is still intact.
func NewManager(settings Settings) (*Manager, error) {
	normalized, err := normalizeSettings(settings)
	if err != nil {
		return nil, err
	}
	token := os.Getenv("GITHUB_SYNC_TOKEN")
	if containsManifestControl(token) {
		return nil, fmt.Errorf("GITHUB_SYNC_TOKEN contains control characters")
	}
	cacheBase := filepath.Join(normalized.CacheDir, normalized.cacheKey())
	manager := &Manager{
		settings:  normalized,
		cacheKey:  normalized.cacheKey(),
		cacheBase: cacheBase,
		token:     token,
		now:       time.Now,
		status: Status{
			CacheKey:  normalized.cacheKey(),
			Platforms: map[string]PlatformStatus{},
		},
	}
	manager.git = newGitClient(normalized.GitExecutable, token, normalized.RepositoryURL)
	if restoreErr := manager.restorePersistedSnapshot(); restoreErr != nil {
		manager.status.LastError = restoreErr.Error()
		log.Printf("[hotupdate-cache] cached snapshot unavailable: %v", restoreErr)
	}
	return manager, nil
}

// CacheKey returns the configuration-derived cache namespace.
func (m *Manager) CacheKey() string {
	return m.cacheKey
}

// Status returns a point-in-time copy of synchronization and readiness information.
func (m *Manager) Status() Status {
	m.stateMu.RLock()
	defer m.stateMu.RUnlock()
	copyStatus := m.status
	copyStatus.Platforms = make(map[string]PlatformStatus, len(m.status.Platforms))
	for name, platform := range m.status.Platforms {
		copyStatus.Platforms[name] = platform
	}
	return copyStatus
}

// ActiveSnapshot returns the immutable currently served snapshot, or nil before first success.
func (m *Manager) ActiveSnapshot() *Snapshot {
	m.stateMu.RLock()
	defer m.stateMu.RUnlock()
	if m.active == nil || (!m.settings.KeepLastGood && m.status.LastError != "") {
		return nil
	}
	return m.active
}

// Run polls the configured branch until the context is canceled.
func (m *Manager) Run(ctx context.Context) {
	if m.settings.SyncOnStart {
		_ = m.SyncNow(ctx)
	}
	ticker := time.NewTicker(m.settings.PollInterval)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
			_ = m.SyncNow(ctx)
		}
	}
}

// SyncNow checks one remote commit, validates an isolated extraction, and switches only after success.
func (m *Manager) SyncNow(ctx context.Context) error {
	m.syncMu.Lock()
	defer m.syncMu.Unlock()
	m.setSyncing(true)
	defer m.setSyncing(false)

	operationContext, cancel := context.WithTimeout(ctx, 2*time.Minute)
	defer cancel()
	remoteCommit, err := m.git.lsRemote(operationContext, m.settings.Branch)
	checkedAt := m.now().UTC()
	m.stateMu.Lock()
	m.status.LastCheckTime = checkedAt
	m.stateMu.Unlock()
	if err != nil {
		return m.recordSyncFailure(fmt.Errorf("resolve remote branch: %w", err))
	}
	if active := m.ActiveSnapshot(); active != nil && active.Commit == remoteCommit {
		m.recordUnchanged()
		return nil
	}
	if err := m.ensureBareRepository(operationContext); err != nil {
		return m.recordSyncFailure(err)
	}
	if err := m.git.fetch(operationContext, m.cacheBase, remoteCommit, m.settings.Branch); err != nil {
		return m.recordSyncFailure(err)
	}
	snapshot, err := m.prepareValidatedSnapshot(operationContext, remoteCommit)
	if err != nil {
		return m.recordSyncFailure(err)
	}
	state := persistedState{
		SchemaVersion: persistedStateVersion,
		CacheKey:      m.cacheKey,
		Commit:        remoteCommit,
		SyncedAt:      checkedAt,
	}
	if err := m.writePersistedState(state); err != nil {
		return m.recordSyncFailure(fmt.Errorf("persist active snapshot: %w", err))
	}
	m.publishSuccess(snapshot, checkedAt)
	log.Printf("[hotupdate-sync] activated commit=%s platforms=%s", shortCommit(remoteCommit), formatPlatforms(snapshot))
	return nil
}

// restorePersistedSnapshot loads only a commit, cache namespace, and fully revalidated mirror.
func (m *Manager) restorePersistedSnapshot() error {
	statePath := filepath.Join(m.cacheBase, "state.json")
	data, err := os.ReadFile(statePath)
	if errors.Is(err, os.ErrNotExist) {
		return nil
	}
	if err != nil {
		return fmt.Errorf("read persisted state: %w", err)
	}
	var state persistedState
	decoder := json.NewDecoder(strings.NewReader(string(data)))
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(&state); err != nil {
		return fmt.Errorf("decode persisted state: %w", err)
	}
	if _, err := decoder.Token(); err != io.EOF {
		return fmt.Errorf("persisted state contains trailing data")
	}
	if state.SchemaVersion != persistedStateVersion || state.CacheKey != m.cacheKey || !gitCommitPattern.MatchString(state.Commit) {
		return fmt.Errorf("persisted state identity is invalid")
	}
	snapshotRoot := filepath.Join(m.cacheBase, "snapshots", state.Commit)
	snapshot, err := ValidateSnapshot(snapshotRoot, state.Commit, m.settings)
	if err != nil {
		return fmt.Errorf("validate persisted snapshot: %w", err)
	}
	m.stateMu.Lock()
	m.active = snapshot
	m.status.Ready = true
	m.status.Commit = state.Commit
	m.status.LastSuccessTime = state.SyncedAt
	m.status.LastCheckTime = state.SyncedAt
	m.status.Platforms = platformStatuses(snapshot)
	m.status.LastError = ""
	m.stateMu.Unlock()
	return nil
}

// ensureBareRepository creates the private Git object cache without exposing it as a snapshot.
func (m *Manager) ensureBareRepository(ctx context.Context) error {
	repositoryPath := filepath.Join(m.cacheBase, "repo.git")
	if info, err := os.Stat(repositoryPath); err == nil && info.IsDir() {
		return nil
	}
	if err := os.MkdirAll(m.cacheBase, 0o755); err != nil {
		return fmt.Errorf("create cache namespace: %w", err)
	}
	if err := runGitInit(ctx, m.settings.GitExecutable, repositoryPath); err != nil {
		return err
	}
	return nil
}

// prepareValidatedSnapshot reuses an intact commit directory or extracts one into an isolated staging folder.
func (m *Manager) prepareValidatedSnapshot(ctx context.Context, commit string) (*Snapshot, error) {
	snapshotsDir := filepath.Join(m.cacheBase, "snapshots")
	if err := os.MkdirAll(snapshotsDir, 0o755); err != nil {
		return nil, fmt.Errorf("create snapshots directory: %w", err)
	}
	finalRoot := filepath.Join(snapshotsDir, commit)
	if snapshot, err := validateSnapshot(ctx, finalRoot, commit, m.settings); err == nil {
		return snapshot, nil
	}
	if err := os.RemoveAll(finalRoot); err != nil {
		return nil, fmt.Errorf("remove invalid cached snapshot: %w", err)
	}
	stagingRoot, err := os.MkdirTemp(snapshotsDir, ".staging-")
	if err != nil {
		return nil, fmt.Errorf("create snapshot staging directory: %w", err)
	}
	keepStaging := false
	defer func() {
		if !keepStaging {
			_ = os.RemoveAll(stagingRoot)
		}
	}()
	paths := append([]string{}, m.settings.PlatformPaths...)
	paths = append(paths, m.settings.VersionsPath)
	if err := m.git.extractArchive(ctx, filepath.Join(m.cacheBase, "repo.git"), commit, paths, stagingRoot); err != nil {
		return nil, err
	}
	snapshot, err := validateSnapshot(ctx, stagingRoot, commit, m.settings)
	if err != nil {
		return nil, fmt.Errorf("validate extracted snapshot: %w", err)
	}
	if err := os.Rename(stagingRoot, finalRoot); err != nil {
		return nil, fmt.Errorf("activate validated snapshot directory: %w", err)
	}
	keepStaging = true
	snapshot.Root = finalRoot
	return snapshot, nil
}

// writePersistedState atomically replaces the small active-state pointer after snapshot validation.
func (m *Manager) writePersistedState(state persistedState) error {
	if err := os.MkdirAll(m.cacheBase, 0o755); err != nil {
		return err
	}
	encoded, err := json.Marshal(state)
	if err != nil {
		return err
	}
	temporary, err := os.CreateTemp(m.cacheBase, ".state-*.tmp")
	if err != nil {
		return err
	}
	temporaryPath := temporary.Name()
	keepTemporary := false
	defer func() {
		_ = temporary.Close()
		if !keepTemporary {
			_ = os.Remove(temporaryPath)
		}
	}()
	if err := temporary.Chmod(0o600); err != nil {
		return err
	}
	if _, err := temporary.Write(encoded); err != nil {
		return err
	}
	if err := temporary.Sync(); err != nil {
		return err
	}
	if err := temporary.Close(); err != nil {
		return err
	}
	statePath := filepath.Join(m.cacheBase, "state.json")
	if err := atomicReplaceFile(temporaryPath, statePath); err != nil {
		return err
	}
	keepTemporary = true
	return nil
}

// recordUnchanged updates the check timestamp while retaining the last successful switch identity.
func (m *Manager) recordUnchanged() {
	m.stateMu.Lock()
	defer m.stateMu.Unlock()
	activeCommit := ""
	if m.active != nil {
		activeCommit = m.active.Commit
		m.status.Ready = true
		m.status.LastError = ""
	}
	log.Printf("[hotupdate-sync] unchanged commit=%s", shortCommit(activeCommit))
}

// recordSyncFailure preserves the active snapshot and exposes only a sanitized error string.
func (m *Manager) recordSyncFailure(err error) error {
	safeMessage := sanitizeError(err.Error(), m.token, m.settings.RepositoryURL)
	m.stateMu.Lock()
	m.status.LastError = safeMessage
	if !m.settings.KeepLastGood {
		m.status.Ready = false
	}
	m.stateMu.Unlock()
	log.Printf("[hotupdate-sync] failed: %s", safeMessage)
	return fmt.Errorf("%s", safeMessage)
}

// publishSuccess swaps the immutable active pointer only after durable state persistence.
func (m *Manager) publishSuccess(snapshot *Snapshot, syncedAt time.Time) {
	m.stateMu.Lock()
	m.active = snapshot
	m.status.Ready = true
	m.status.Commit = snapshot.Commit
	m.status.LastSuccessTime = syncedAt
	m.status.LastError = ""
	m.status.Platforms = platformStatuses(snapshot)
	m.stateMu.Unlock()
}

// setSyncing exposes a short-lived synchronization flag without blocking readers.
func (m *Manager) setSyncing(value bool) {
	m.stateMu.Lock()
	m.status.Syncing = value
	m.stateMu.Unlock()
}

// platformStatuses summarizes every configured platform, including currently unavailable ones.
func platformStatuses(snapshot *Snapshot) map[string]PlatformStatus {
	result := map[string]PlatformStatus{
		"android": {},
		"ios":     {},
	}
	for name, platform := range snapshot.Platforms {
		result[name] = PlatformStatus{
			Available:  true,
			FileListNo: platform.Entry.FileListNo,
			FileCount:  len(platform.Manifest.Rows),
		}
	}
	return result
}

// formatPlatforms lists active version numbers for normal startup logs.
func formatPlatforms(snapshot *Snapshot) string {
	names := []string{"android", "ios"}
	parts := make([]string, 0, 2)
	for _, name := range names {
		if platform, exists := snapshot.Platforms[name]; exists {
			parts = append(parts, fmt.Sprintf("%s=v%d", name, platform.Entry.FileListNo))
		}
	}
	return strings.Join(parts, ",")
}

// shortCommit keeps operational logs readable while preserving enough identity to distinguish releases.
func shortCommit(commit string) string {
	if len(commit) <= 12 {
		return commit
	}
	return commit[:12]
}
