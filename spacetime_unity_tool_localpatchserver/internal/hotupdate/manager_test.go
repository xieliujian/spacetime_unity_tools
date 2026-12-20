package hotupdate

import (
	"context"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"
)

type gitFixture struct {
	t       *testing.T
	workDir string
	remote  string
}

func newGitFixture(t *testing.T) *gitFixture {
	t.Helper()
	root := t.TempDir()
	remote := filepath.Join(root, "remote.git")
	work := filepath.Join(root, "work")
	runGit(t, "", "init", "--bare", remote)
	runGit(t, "", "init", "-b", "main", work)
	runGit(t, work, "config", "user.name", "Test User")
	runGit(t, work, "config", "user.email", "test@example.com")
	runGit(t, work, "remote", "add", "origin", remote)
	return &gitFixture{t: t, workDir: work, remote: remote}
}

func (f *gitFixture) repositoryURL() string {
	parsed := &url.URL{Scheme: "file", Path: "/" + filepath.ToSlash(f.remote)}
	return parsed.String()
}

func (f *gitFixture) commitAll(message string) string {
	f.t.Helper()
	runGit(f.t, f.workDir, "add", "--all")
	runGit(f.t, f.workDir, "commit", "-m", message)
	runGit(f.t, f.workDir, "push", "-u", "origin", "main")
	return strings.TrimSpace(runGit(f.t, f.workDir, "rev-parse", "HEAD"))
}

func runGit(t *testing.T, dir string, args ...string) string {
	t.Helper()
	cmd := exec.Command("git", args...)
	if dir != "" {
		cmd.Dir = dir
	}
	output, err := cmd.CombinedOutput()
	if err != nil {
		t.Fatalf("git %s failed: %v\n%s", strings.Join(args, " "), err, output)
	}
	return string(output)
}

func managerSettings(fixture *gitFixture, cacheDir string) Settings {
	return Settings{
		RepositoryURL: fixture.repositoryURL(),
		Branch:        "main",
		PlatformPaths: []string{"android", "ios"},
		VersionsPath:  "versions",
		CacheDir:      cacheDir,
		KeepLastGood:  true,
		PollInterval:  time.Minute,
	}
}

func TestManagerSyncsFirstSnapshotAndRestoresCache(t *testing.T) {
	fixture := newGitFixture(t)
	buildSnapshotFixture(t, fixture.workDir, "android", 1, []fixtureResource{
		{logicalPath: "ui/login.assetbundle", version: 1, content: []byte("login")},
	})
	commit := fixture.commitAll("version 1")
	cacheDir := filepath.Join(t.TempDir(), "cache")
	settings := managerSettings(fixture, cacheDir)
	manager, err := NewManager(settings)
	if err != nil {
		t.Fatalf("NewManager() error = %v", err)
	}
	if status := manager.Status(); status.Ready {
		t.Fatalf("initial Status() = %+v, want not ready", status)
	}
	if err := manager.SyncNow(context.Background()); err != nil {
		t.Fatalf("SyncNow() error = %v", err)
	}
	status := manager.Status()
	if !status.Ready || status.Commit != commit || status.Platforms["android"].FileListNo != 1 {
		t.Fatalf("Status() after sync = %+v", status)
	}
	if status.Platforms["ios"].Available {
		t.Fatalf("iOS status = %+v, want unavailable", status.Platforms["ios"])
	}

	restored, err := NewManager(settings)
	if err != nil {
		t.Fatalf("NewManager(restore) error = %v", err)
	}
	restoredStatus := restored.Status()
	if !restoredStatus.Ready || restoredStatus.Commit != commit {
		t.Fatalf("restored Status() = %+v", restoredStatus)
	}
	active := restored.ActiveSnapshot()
	if active == nil || active.Platforms["android"].Entry.FileListNo != 1 {
		t.Fatalf("restored ActiveSnapshot() = %+v", active)
	}
}

func TestManagerSyncsIncrementalVersionAndSkipsUnchangedRemote(t *testing.T) {
	fixture := newGitFixture(t)
	buildSnapshotFixture(t, fixture.workDir, "android", 1, []fixtureResource{
		{logicalPath: "ui/login.assetbundle", version: 1, content: []byte("login")},
	})
	fixture.commitAll("version 1")
	manager, err := NewManager(managerSettings(fixture, filepath.Join(t.TempDir(), "cache")))
	if err != nil {
		t.Fatalf("NewManager() error = %v", err)
	}
	if err := manager.SyncNow(context.Background()); err != nil {
		t.Fatalf("first SyncNow() error = %v", err)
	}
	firstSuccess := manager.Status().LastSuccessTime

	buildSnapshotFixture(t, fixture.workDir, "android", 2, []fixtureResource{
		{logicalPath: "config/item.txt", version: 2, content: []byte("changed"), compressed: true},
		{logicalPath: "ui/login.assetbundle", version: 1, content: []byte("login")},
	})
	secondCommit := fixture.commitAll("version 2")
	time.Sleep(2 * time.Millisecond)
	if err := manager.SyncNow(context.Background()); err != nil {
		t.Fatalf("second SyncNow() error = %v", err)
	}
	status := manager.Status()
	if status.Commit != secondCommit || status.Platforms["android"].FileListNo != 2 {
		t.Fatalf("Status() after incremental sync = %+v", status)
	}
	if !status.LastSuccessTime.After(firstSuccess) {
		t.Fatalf("LastSuccessTime did not advance: first=%v second=%v", firstSuccess, status.LastSuccessTime)
	}
	secondSuccess := status.LastSuccessTime
	if err := manager.SyncNow(context.Background()); err != nil {
		t.Fatalf("unchanged SyncNow() error = %v", err)
	}
	unchanged := manager.Status()
	if unchanged.Commit != secondCommit || !unchanged.LastSuccessTime.Equal(secondSuccess) {
		t.Fatalf("unchanged Status() = %+v, previous success=%v", unchanged, secondSuccess)
	}
	if !unchanged.LastCheckTime.After(status.LastCheckTime) {
		t.Fatalf("LastCheckTime did not advance: before=%v after=%v", status.LastCheckTime, unchanged.LastCheckTime)
	}
}

func TestManagerKeepsLastGoodSnapshotWhenNewCommitIsInvalid(t *testing.T) {
	fixture := newGitFixture(t)
	buildSnapshotFixture(t, fixture.workDir, "android", 1, []fixtureResource{
		{logicalPath: "ui/login.assetbundle", version: 1, content: []byte("login")},
	})
	goodCommit := fixture.commitAll("version 1")
	manager, err := NewManager(managerSettings(fixture, filepath.Join(t.TempDir(), "cache")))
	if err != nil {
		t.Fatalf("NewManager() error = %v", err)
	}
	if err := manager.SyncNow(context.Background()); err != nil {
		t.Fatalf("initial SyncNow() error = %v", err)
	}

	buildSnapshotFixture(t, fixture.workDir, "android", 2, []fixtureResource{
		{logicalPath: "ui/broken.assetbundle", version: 2, content: []byte("broken")},
	})
	if err := os.Remove(filepath.Join(fixture.workDir, "android", "version_2", "ui", "broken.assetbundle")); err != nil {
		t.Fatalf("remove broken object: %v", err)
	}
	fixture.commitAll("invalid version 2")
	if err := manager.SyncNow(context.Background()); err == nil {
		t.Fatal("SyncNow() error = nil, want invalid commit error")
	}
	status := manager.Status()
	if !status.Ready || status.Commit != goodCommit || status.LastError == "" {
		t.Fatalf("Status() after invalid commit = %+v", status)
	}
	active := manager.ActiveSnapshot()
	if active == nil || active.Commit != goodCommit {
		t.Fatalf("ActiveSnapshot() = %+v, want good commit %s", active, goodCommit)
	}
}

func TestManagerRejectsSnapshotWithoutAnyEntry(t *testing.T) {
	fixture := newGitFixture(t)
	if err := os.MkdirAll(filepath.Join(fixture.workDir, "versions", "android"), 0o755); err != nil {
		t.Fatalf("mkdir versions: %v", err)
	}
	if err := os.WriteFile(filepath.Join(fixture.workDir, "versions", "android", ".gitkeep"), nil, 0o644); err != nil {
		t.Fatalf("write gitkeep: %v", err)
	}
	fixture.commitAll("empty snapshot")
	manager, err := NewManager(managerSettings(fixture, filepath.Join(t.TempDir(), "cache")))
	if err != nil {
		t.Fatalf("NewManager() error = %v", err)
	}
	if err := manager.SyncNow(context.Background()); err == nil {
		t.Fatal("SyncNow() error = nil, want no platform entry error")
	}
	if manager.Status().Ready {
		t.Fatalf("Status() = %+v, want not ready", manager.Status())
	}
}

func TestManagerPreservesExactBytesWhenRepositoryDefinesEOLAttributes(t *testing.T) {
	fixture := newGitFixture(t)
	buildSnapshotFixture(t, fixture.workDir, "android", 1, []fixtureResource{
		{logicalPath: "audio/list.txt", version: 1, content: []byte("first\nsecond\n")},
	})
	if err := os.WriteFile(filepath.Join(fixture.workDir, ".gitattributes"), []byte("*.txt eol=crlf\n"), 0o644); err != nil {
		t.Fatalf("write gitattributes: %v", err)
	}
	fixture.commitAll("version 1 with eol attributes")
	manager, err := NewManager(managerSettings(fixture, filepath.Join(t.TempDir(), "cache")))
	if err != nil {
		t.Fatalf("NewManager() error = %v", err)
	}
	if err := manager.SyncNow(context.Background()); err != nil {
		t.Fatalf("SyncNow() error = %v", err)
	}
	content, err := os.ReadFile(filepath.Join(manager.ActiveSnapshot().Root, "android", "version_1", "audio", "list.txt"))
	if err != nil {
		t.Fatalf("read extracted object: %v", err)
	}
	if string(content) != "first\nsecond\n" {
		t.Fatalf("extracted bytes = %q, want exact LF blob", content)
	}
}

func TestManagerConcurrentSyncsSerialiseSafely(t *testing.T) {
	fixture := newGitFixture(t)
	buildSnapshotFixture(t, fixture.workDir, "android", 1, []fixtureResource{
		{logicalPath: "ui/login.assetbundle", version: 1, content: []byte("login")},
	})
	fixture.commitAll("version 1")
	manager, err := NewManager(managerSettings(fixture, filepath.Join(t.TempDir(), "cache")))
	if err != nil {
		t.Fatalf("NewManager() error = %v", err)
	}
	var wait sync.WaitGroup
	errors := make(chan error, 6)
	for index := 0; index < 6; index++ {
		wait.Add(1)
		go func() {
			defer wait.Done()
			errors <- manager.SyncNow(context.Background())
		}()
	}
	wait.Wait()
	close(errors)
	for err := range errors {
		if err != nil {
			t.Fatalf("concurrent SyncNow() error = %v", err)
		}
	}
	if status := manager.Status(); !status.Ready || status.Commit == "" {
		t.Fatalf("Status() after concurrent sync = %+v", status)
	}
}

func TestManagerUsesSeparateCacheForChangedConfiguration(t *testing.T) {
	fixture := newGitFixture(t)
	buildSnapshotFixture(t, fixture.workDir, "android", 1, []fixtureResource{
		{logicalPath: "ui/login.assetbundle", version: 1, content: []byte("login")},
	})
	fixture.commitAll("version 1")
	cacheDir := filepath.Join(t.TempDir(), "cache")
	firstSettings := managerSettings(fixture, cacheDir)
	first, err := NewManager(firstSettings)
	if err != nil {
		t.Fatalf("NewManager(first) error = %v", err)
	}
	if err := first.SyncNow(context.Background()); err != nil {
		t.Fatalf("first SyncNow() error = %v", err)
	}
	secondSettings := firstSettings
	secondSettings.Branch = "release"
	second, err := NewManager(secondSettings)
	if err != nil {
		t.Fatalf("NewManager(second) error = %v", err)
	}
	if second.Status().Ready {
		t.Fatalf("second Status() = %+v, must not reuse another cache key", second.Status())
	}
	if first.CacheKey() == second.CacheKey() {
		t.Fatal("CacheKey() values must differ")
	}
	if _, err := os.Stat(filepath.Join(cacheDir, first.CacheKey())); err != nil {
		t.Fatalf("first cache directory missing: %v", err)
	}
	if _, err := os.Stat(filepath.Join(cacheDir, second.CacheKey())); !os.IsNotExist(err) {
		t.Fatalf("second cache directory should not exist before sync, err=%v", err)
	}
}

func TestManagerErrorsDoNotExposeRepositoryURL(t *testing.T) {
	fixture := newGitFixture(t)
	settings := managerSettings(fixture, filepath.Join(t.TempDir(), "cache"))
	settings.Branch = "missing"
	manager, err := NewManager(settings)
	if err != nil {
		t.Fatalf("NewManager() error = %v", err)
	}
	err = manager.SyncNow(context.Background())
	if err == nil {
		t.Fatal("SyncNow() error = nil, want missing branch error")
	}
	if strings.Contains(err.Error(), fixture.repositoryURL()) {
		t.Fatalf("error exposes repository URL: %v", err)
	}
	if _, statErr := os.Stat(filepath.Join(settings.CacheDir, manager.CacheKey(), "snapshots")); !os.IsNotExist(statErr) {
		t.Fatalf("failed initial sync created snapshots dir: %v", statErr)
	}
}
