package hotupdate

import (
	"archive/zip"
	"bytes"
	"context"
	"crypto/md5"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

type fixtureResource struct {
	logicalPath string
	version     int
	content     []byte
	compressed  bool
}

func buildSnapshotFixture(t *testing.T, root, platform string, version int, resources []fixtureResource) {
	t.Helper()
	rows := make([]string, 0, len(resources))
	for _, resource := range resources {
		versionDir := filepath.Join(root, platform, fmt.Sprintf("version_%d", resource.version))
		if err := os.MkdirAll(versionDir, 0o755); err != nil {
			t.Fatalf("mkdir version: %v", err)
		}
		transferName := resource.logicalPath
		if resource.compressed {
			transferName += ".zip"
		}
		transferPath := filepath.Join(versionDir, filepath.FromSlash(transferName))
		if err := os.MkdirAll(filepath.Dir(transferPath), 0o755); err != nil {
			t.Fatalf("mkdir object parent: %v", err)
		}
		if resource.compressed {
			writeZipFile(t, transferPath, resource.logicalPath, resource.content)
		} else if err := os.WriteFile(transferPath, resource.content, 0o644); err != nil {
			t.Fatalf("write raw object: %v", err)
		}
		transferBytes, err := os.ReadFile(transferPath)
		if err != nil {
			t.Fatalf("read transfer object: %v", err)
		}
		digest := md5.Sum(resource.content)
		directory := fmt.Sprintf("version_%d", resource.version)
		rows = append(rows, fmt.Sprintf(
			"%s\t%d\t%d\t%s\t%s/%s\t0",
			resource.logicalPath,
			resource.version,
			len(transferBytes),
			hex.EncodeToString(digest[:]),
			directory,
			transferName,
		))
	}
	manifestPath := filepath.Join(root, platform, fmt.Sprintf("version_%d", version), "file_list.txt.zip")
	writeZipFile(t, manifestPath, "file_list.txt", []byte(strings.Join(rows, "\n")+"\n"))
	writeReleaseFixture(t, filepath.Join(root, platform, fmt.Sprintf("version_%d", version), "release.json"), platform, version)
	writeEntryFixture(t, filepath.Join(root, "versions", platform, "entry.json"), platform, version)
}

func writeEntryFixture(t *testing.T, path, platform string, version int) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		t.Fatalf("mkdir entry: %v", err)
	}
	payload := map[string]any{
		"encoding":           "utf-8",
		"file_list_base_url": "/hotupdate/" + platform,
		"file_list_no":       version,
		"schema_version":     1,
	}
	encoded, err := json.Marshal(payload)
	if err != nil {
		t.Fatalf("encode entry: %v", err)
	}
	if err := os.WriteFile(path, encoded, 0o644); err != nil {
		t.Fatalf("write entry: %v", err)
	}
}

func writeReleaseFixture(t *testing.T, path, platform string, version int) {
	t.Helper()
	payload := map[string]any{
		"platform":        platform,
		"file_list_no":    version,
		"version_dir":     fmt.Sprintf("version_%d", version),
		"trigger_mode":    "automatic",
		"source_job":      "resource-job",
		"source_build_no": version,
		"buildres_commit": strings.Repeat("a", 40),
		"upload_job":      "upload-job",
		"upload_build_no": version,
	}
	encoded, err := json.Marshal(payload)
	if err != nil {
		t.Fatalf("encode release: %v", err)
	}
	if err := os.WriteFile(path, encoded, 0o644); err != nil {
		t.Fatalf("write release: %v", err)
	}
}

func writeZipFile(t *testing.T, path, member string, content []byte) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		t.Fatalf("mkdir zip parent: %v", err)
	}
	var buffer bytes.Buffer
	archive := zip.NewWriter(&buffer)
	writer, err := archive.Create(member)
	if err != nil {
		t.Fatalf("create zip member: %v", err)
	}
	if _, err := writer.Write(content); err != nil {
		t.Fatalf("write zip member: %v", err)
	}
	if err := archive.Close(); err != nil {
		t.Fatalf("close zip: %v", err)
	}
	if err := os.WriteFile(path, buffer.Bytes(), 0o644); err != nil {
		t.Fatalf("write zip file: %v", err)
	}
}

func TestValidateSnapshotAcceptsIncrementalHistory(t *testing.T) {
	root := t.TempDir()
	resources := []fixtureResource{
		{logicalPath: "config/item.txt", version: 2, content: []byte("changed"), compressed: true},
		{logicalPath: "ui/login.assetbundle", version: 1, content: []byte("unchanged"), compressed: false},
		{logicalPath: "audio/old.bank", version: 1, content: []byte("historical-only"), compressed: false},
	}
	// Historical-only objects are allowed in older version directories but absent from version_2.
	buildSnapshotFixture(t, root, "android", 2, resources)
	snapshot, err := ValidateSnapshot(root, strings.Repeat("b", 40), Settings{
		PlatformPaths: []string{"android", "ios"},
		VersionsPath:  "versions",
	})
	if err != nil {
		t.Fatalf("ValidateSnapshot() error = %v", err)
	}
	android, exists := snapshot.Platforms["android"]
	if !exists || android.Entry.FileListNo != 2 || len(android.Manifest.Rows) != 3 {
		t.Fatalf("android snapshot = %+v", android)
	}
	if _, exists := snapshot.Platforms["ios"]; exists {
		t.Fatal("missing iOS entry should remain unavailable")
	}
}

func TestValidateSnapshotRejectsMissingAndWrongMD5(t *testing.T) {
	cases := map[string]func(t *testing.T, root string){
		"missing object": func(t *testing.T, root string) {
			path := filepath.Join(root, "android", "version_1", "ui", "login.assetbundle")
			if err := os.Remove(path); err != nil {
				t.Fatalf("remove object: %v", err)
			}
		},
		"wrong md5": func(t *testing.T, root string) {
			path := filepath.Join(root, "android", "version_1", "ui", "login.assetbundle")
			if err := os.WriteFile(path, []byte("tampered"), 0o644); err != nil {
				t.Fatalf("tamper object: %v", err)
			}
		},
		"extra current object": func(t *testing.T, root string) {
			path := filepath.Join(root, "android", "version_1", "extra.bin")
			if err := os.WriteFile(path, []byte("extra"), 0o644); err != nil {
				t.Fatalf("write extra: %v", err)
			}
		},
		"bad release": func(t *testing.T, root string) {
			path := filepath.Join(root, "android", "version_1", "release.json")
			if err := os.WriteFile(path, []byte(`{"platform":"ios"}`), 0o644); err != nil {
				t.Fatalf("write bad release: %v", err)
			}
		},
		"bad manifest zip": func(t *testing.T, root string) {
			path := filepath.Join(root, "android", "version_1", "file_list.txt.zip")
			if err := os.WriteFile(path, []byte("not zip"), 0o644); err != nil {
				t.Fatalf("write bad manifest: %v", err)
			}
		},
	}
	for name, corrupt := range cases {
		t.Run(name, func(t *testing.T) {
			root := t.TempDir()
			buildSnapshotFixture(t, root, "android", 1, []fixtureResource{
				{logicalPath: "ui/login.assetbundle", version: 1, content: []byte("content"), compressed: false},
			})
			corrupt(t, root)
			if _, err := ValidateSnapshot(root, strings.Repeat("c", 40), Settings{PlatformPaths: []string{"android", "ios"}, VersionsPath: "versions"}); err == nil {
				t.Fatal("ValidateSnapshot() error = nil, want error")
			}
		})
	}
}

func TestValidateSnapshotRejectsInvalidReleaseValues(t *testing.T) {
	root := t.TempDir()
	buildSnapshotFixture(t, root, "android", 1, []fixtureResource{
		{logicalPath: "ui/login.assetbundle", version: 1, content: []byte("content"), compressed: false},
	})
	path := filepath.Join(root, "android", "version_1", "release.json")
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatalf("read release: %v", err)
	}
	data = bytes.Replace(data, []byte(`"platform":"android"`), []byte(`"platform":"ios"`), 1)
	if err := os.WriteFile(path, data, 0o644); err != nil {
		t.Fatalf("write release: %v", err)
	}
	if _, err := ValidateSnapshot(root, strings.Repeat("d", 40), Settings{PlatformPaths: []string{"android", "ios"}, VersionsPath: "versions"}); err == nil {
		t.Fatal("ValidateSnapshot() error = nil, want release platform error")
	}
}

func TestValidateSnapshotRejectsTwoRowsMappingToSameObject(t *testing.T) {
	root := t.TempDir()
	buildSnapshotFixture(t, root, "android", 1, []fixtureResource{
		{logicalPath: "assetbundledb_x.txt", version: 1, content: []byte("raw-content"), compressed: true},
	})
	objectPath := filepath.Join(root, "android", "version_1", "assetbundledb_x.txt.zip")
	objectBytes, err := os.ReadFile(objectPath)
	if err != nil {
		t.Fatalf("read object bytes: %v", err)
	}
	rawMD5 := md5.Sum(objectBytes)
	manifest := fmt.Sprintf(
		"assetbundledb_x.txt\t1\t%d\t%s\tversion_1/assetbundledb_x.txt.zip\t0\n"+
			"assetbundledb_x.txt.zip\t1\t%d\t%s\tversion_1/assetbundledb_x.txt.zip\t0\n",
		len(objectBytes),
		hex.EncodeToString(md5Sum([]byte("raw-content"))),
		len(objectBytes),
		hex.EncodeToString(rawMD5[:]),
	)
	writeZipFile(t, filepath.Join(root, "android", "version_1", "file_list.txt.zip"), "file_list.txt", []byte(manifest))
	if _, err := ValidateSnapshot(root, strings.Repeat("e", 40), Settings{PlatformPaths: []string{"android", "ios"}, VersionsPath: "versions"}); err == nil {
		t.Fatal("ValidateSnapshot() error = nil, want duplicate object location error")
	}
}

func TestValidateSnapshotRejectsSymlinkedRoot(t *testing.T) {
	target := t.TempDir()
	buildSnapshotFixture(t, target, "android", 1, []fixtureResource{
		{logicalPath: "ui/login.assetbundle", version: 1, content: []byte("content")},
	})
	link := filepath.Join(t.TempDir(), "snapshot-link")
	if err := os.Symlink(target, link); err != nil {
		t.Skipf("OS cannot create directory symlink for this regression test: %v", err)
	}
	if _, err := ValidateSnapshot(link, strings.Repeat("f", 40), Settings{PlatformPaths: []string{"android", "ios"}, VersionsPath: "versions"}); err == nil {
		t.Fatal("ValidateSnapshot() error = nil, want symlinked root error")
	}
}

func TestValidateSnapshotHonorsCanceledContext(t *testing.T) {
	root := t.TempDir()
	buildSnapshotFixture(t, root, "android", 1, []fixtureResource{
		{logicalPath: "ui/login.assetbundle", version: 1, content: []byte("content")},
	})
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if _, err := validateSnapshot(ctx, root, strings.Repeat("a", 40), Settings{PlatformPaths: []string{"android", "ios"}, VersionsPath: "versions"}); !errors.Is(err, context.Canceled) {
		t.Fatalf("validateSnapshot() error = %v, want context.Canceled", err)
	}
}

// md5Sum is a small fixture helper that avoids duplicating digest setup in manifest assertions.
func md5Sum(data []byte) []byte {
	sum := md5.Sum(data)
	return sum[:]
}
