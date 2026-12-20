package hotupdate

import (
	"archive/tar"
	"bytes"
	"context"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestManagerIgnoresInheritedGitRepositorySelectionEnvironment(t *testing.T) {
	fixture := newGitFixture(t)
	buildSnapshotFixture(t, fixture.workDir, "android", 1, []fixtureResource{
		{logicalPath: "ui/login.assetbundle", version: 1, content: []byte("login")},
	})
	fixture.commitAll("version 1")
	t.Setenv("GIT_DIR", filepath.Join(t.TempDir(), "wrong-repository"))
	t.Setenv("GIT_WORK_TREE", filepath.Join(t.TempDir(), "wrong-worktree"))
	t.Setenv("GIT_OBJECT_DIRECTORY", filepath.Join(t.TempDir(), "wrong-objects"))
	manager, err := NewManager(managerSettings(fixture, filepath.Join(t.TempDir(), "cache")))
	if err != nil {
		t.Fatalf("NewManager() error = %v", err)
	}
	if err := manager.SyncNow(context.Background()); err != nil {
		t.Fatalf("SyncNow() inherited Git environment error = %v", err)
	}
}

func TestGitClientPrivateTokenUsesEnvironmentHeaderAndRedactsDiagnostics(t *testing.T) {
	repository := "https://github.com/xieliujian/private-cdn.git"
	token := "secret-token-value"
	client := newGitClient("git", token, repository)
	if client.repository != repository {
		t.Fatalf("repository = %q, want configured URL", client.repository)
	}
	if client.authConfig != "https://github.com/" {
		t.Fatalf("authConfig = %q", client.authConfig)
	}
	environment := strings.Join(client.environment(), "\n")
	if !strings.Contains(environment, "GIT_CONFIG_KEY_0=http.https://github.com/.extraheader") {
		t.Fatalf("environment missing extraheader key: %s", environment)
	}
	if strings.Contains(environment, token) {
		t.Fatal("environment contains raw token instead of encoded authorization header")
	}
	stderr := []byte("fatal: " + repository + " rejected token " + token + " " + client.headerSecret)
	message := formatGitFailure(stderr, errors.New("exit status 128"), token, client.headerSecret, repository)
	for _, forbidden := range []string{repository, token, client.headerSecret} {
		if strings.Contains(message, forbidden) {
			t.Fatalf("diagnostic leaked %q: %s", forbidden, message)
		}
	}
}

func TestExtractTarStreamRejectsTraversalAndLinks(t *testing.T) {
	cases := map[string]tar.Header{
		"parent traversal": {Name: "../escape.txt", Typeflag: tar.TypeReg, Mode: 0o644, Size: 1},
		"symlink":          {Name: "android/link", Typeflag: tar.TypeSymlink, Linkname: "config.yaml"},
		"hard link":        {Name: "android/hardlink", Typeflag: tar.TypeLink, Linkname: "config.yaml"},
		"outside root":     {Name: "state.json", Typeflag: tar.TypeReg, Mode: 0o644, Size: 1},
	}
	for name, header := range cases {
		t.Run(name, func(t *testing.T) {
			var archiveBytes bytes.Buffer
			writer := tar.NewWriter(&archiveBytes)
			if err := writer.WriteHeader(&header); err != nil {
				t.Fatalf("WriteHeader() error = %v", err)
			}
			if header.Typeflag == tar.TypeReg || header.Typeflag == tar.TypeRegA {
				if _, err := writer.Write([]byte("x")); err != nil {
					t.Fatalf("write tar body: %v", err)
				}
			}
			if err := writer.Close(); err != nil {
				t.Fatalf("close tar: %v", err)
			}
			root := t.TempDir()
			if err := extractTarStream(bytes.NewReader(archiveBytes.Bytes()), root, []string{"android", "versions"}); err == nil {
				t.Fatal("extractTarStream() error = nil, want rejected unsafe entry")
			}
			if _, err := os.Stat(filepath.Join(filepath.Dir(root), "escape.txt")); err == nil {
				t.Fatal("path traversal created a file outside target root")
			}
		})
	}
}
