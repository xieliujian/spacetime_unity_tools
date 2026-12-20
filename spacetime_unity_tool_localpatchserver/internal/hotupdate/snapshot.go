package hotupdate

import (
	"archive/zip"
	"context"
	"crypto/md5"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"time"
)

const (
	maxEntryBytes    = 1 << 20
	maxManifestBytes = 64 << 20
)

var gitCommitPattern = regexp.MustCompile(`^(?:[0-9a-f]{40}|[0-9a-f]{64})$`)

// Settings contains the validated inputs used for sync and snapshot reads.
type Settings struct {
	RepositoryURL string
	Branch        string
	PlatformPaths []string
	VersionsPath  string
	CacheDir      string
	SyncOnStart   bool
	KeepLastGood  bool
	PollInterval  time.Duration
	GitExecutable string
}

// PlatformSnapshot is the validated active view for one mobile platform.
type PlatformSnapshot struct {
	Entry    Entry
	Manifest Manifest
}

// Snapshot is an immutable validated cache directory that may be served to clients.
type Snapshot struct {
	Root      string
	Commit    string
	Platforms map[string]PlatformSnapshot
}

// ValidateSnapshot verifies entry, manifest, release metadata, and every referenced historical object.
func ValidateSnapshot(root, commit string, settings Settings) (*Snapshot, error) {
	return validateSnapshot(context.Background(), root, commit, settings)
}

// validateSnapshot applies a caller context so large hashes stop when the sync deadline or process stops.
func validateSnapshot(ctx context.Context, root, commit string, settings Settings) (*Snapshot, error) {
	if err := ctx.Err(); err != nil {
		return nil, err
	}
	if !gitCommitPattern.MatchString(commit) {
		return nil, fmt.Errorf("invalid snapshot commit %q", commit)
	}
	absoluteRoot, err := filepath.Abs(root)
	if err != nil {
		return nil, fmt.Errorf("resolve snapshot root: %w", err)
	}
	if err := validateRootDirectory(absoluteRoot); err != nil {
		return nil, fmt.Errorf("validate snapshot root: %w", err)
	}
	platformPaths := settings.PlatformPaths
	if len(platformPaths) == 0 {
		platformPaths = []string{"android", "ios"}
	}
	versionsPath := settings.VersionsPath
	if versionsPath == "" {
		versionsPath = "versions"
	}
	platforms := map[string]PlatformSnapshot{}
	for _, platform := range platformPaths {
		if err := ctx.Err(); err != nil {
			return nil, err
		}
		if platform != "android" && platform != "ios" {
			return nil, fmt.Errorf("unsupported snapshot platform %q", platform)
		}
		entryRelative := volumesPath(versionsPath, platform, "entry.json")
		entryPath, err := secureExistingPath(absoluteRoot, entryRelative, false)
		if errors.Is(err, os.ErrNotExist) {
			continue
		}
		if err != nil {
			return nil, fmt.Errorf("resolve %s entry: %w", platform, err)
		}
		entryBytes, err := readLimitedRegularFile(entryPath, maxEntryBytes)
		if err != nil {
			return nil, fmt.Errorf("read %s entry: %w", platform, err)
		}
		entry, err := ParseEntry(entryBytes, platform)
		if err != nil {
			return nil, fmt.Errorf("validate %s entry: %w", platform, err)
		}
		platformSnapshot, err := validatePlatformSnapshot(ctx, absoluteRoot, platform, entry)
		if err != nil {
			return nil, fmt.Errorf("validate %s snapshot: %w", platform, err)
		}
		platforms[platform] = platformSnapshot
	}
	if len(platforms) == 0 {
		return nil, fmt.Errorf("snapshot has no platform entry")
	}
	return &Snapshot{Root: absoluteRoot, Commit: commit, Platforms: platforms}, nil
}

// validatePlatformSnapshot verifies one complete entry and its referenced resource objects.
func validatePlatformSnapshot(ctx context.Context, root, platform string, entry Entry) (PlatformSnapshot, error) {
	directoryName := "version_" + strconv.Itoa(entry.FileListNo)
	manifestRelative := volumesPath(platform, directoryName, "file_list.txt.zip")
	manifestPath, err := secureExistingPath(root, manifestRelative, true)
	if err != nil {
		return PlatformSnapshot{}, fmt.Errorf("resolve manifest: %w", err)
	}
	manifestBytes, err := readManifestZip(manifestPath)
	if err != nil {
		return PlatformSnapshot{}, err
	}
	manifest, err := ParseManifest(manifestBytes, entry.FileListNo)
	if err != nil {
		return PlatformSnapshot{}, fmt.Errorf("parse manifest: %w", err)
	}
	currentFiles := map[string]bool{"file_list.txt.zip": true, "release.json": true}
	seenObjectLocations := map[string]bool{}
	for _, row := range manifest.Rows {
		transferPath, compressed, err := ExpectedObjectPath(row)
		if err != nil {
			return PlatformSnapshot{}, fmt.Errorf("row %q: %w", row.FileName, err)
		}
		directory := "version_" + strconv.Itoa(row.FileVersion)
		objectLocation := volumesPath(directory, transferPath)
		if seenObjectLocations[objectLocation] {
			return PlatformSnapshot{}, fmt.Errorf("multiple rows map to object %q", objectLocation)
		}
		seenObjectLocations[objectLocation] = true
		objectRelative := volumesPath(platform, directory, transferPath)
		objectPath, err := secureExistingPath(root, objectRelative, true)
		if err != nil {
			return PlatformSnapshot{}, fmt.Errorf("row %q object: %w", row.FileName, err)
		}
		if err := validateObject(ctx, objectPath, row, compressed); err != nil {
			return PlatformSnapshot{}, err
		}
		if row.FileVersion == entry.FileListNo {
			currentFiles[transferPath] = true
		}
	}
	currentRelative := volumesPath(platform, directoryName)
	currentPath, err := secureExistingPath(root, currentRelative, false)
	if err != nil {
		return PlatformSnapshot{}, fmt.Errorf("resolve current version directory: %w", err)
	}
	if err := validateCurrentDirectory(root, currentPath, currentFiles); err != nil {
		return PlatformSnapshot{}, err
	}
	releaseRelative := volumesPath(platform, directoryName, "release.json")
	releasePath, err := secureExistingPath(root, releaseRelative, true)
	if err != nil {
		return PlatformSnapshot{}, fmt.Errorf("resolve release metadata: %w", err)
	}
	releaseBytes, err := readLimitedRegularFile(releasePath, maxEntryBytes)
	if err != nil {
		return PlatformSnapshot{}, fmt.Errorf("read release metadata: %w", err)
	}
	if err := validateReleaseMetadata(releaseBytes, platform, entry.FileListNo); err != nil {
		return PlatformSnapshot{}, err
	}
	return PlatformSnapshot{Entry: entry, Manifest: manifest}, nil
}

// readManifestZip extracts the sole file_list.txt member with a bounded decompressed size.
func readManifestZip(path string) ([]byte, error) {
	archive, err := zip.OpenReader(path)
	if err != nil {
		return nil, fmt.Errorf("open manifest zip: %w", err)
	}
	defer archive.Close()
	if len(archive.File) != 1 || archive.File[0].Name != "file_list.txt" || archive.File[0].FileInfo().IsDir() {
		return nil, fmt.Errorf("manifest zip must contain only file_list.txt")
	}
	if archive.File[0].UncompressedSize64 > maxManifestBytes {
		return nil, fmt.Errorf("manifest zip member exceeds size limit")
	}
	stream, err := archive.File[0].Open()
	if err != nil {
		return nil, fmt.Errorf("open manifest member: %w", err)
	}
	defer stream.Close()
	data, err := io.ReadAll(io.LimitReader(stream, maxManifestBytes+1))
	if err != nil {
		return nil, fmt.Errorf("read manifest member: %w", err)
	}
	if len(data) > maxManifestBytes {
		return nil, fmt.Errorf("manifest zip member exceeds size limit")
	}
	return data, nil
}

// validateObject checks transfer size and the original-content MD5 declared by a manifest row.
func validateObject(ctx context.Context, path string, row FileRow, compressed bool) error {
	info, err := os.Lstat(path)
	if err != nil {
		return fmt.Errorf("row %q stat object: %w", row.FileName, err)
	}
	if !info.Mode().IsRegular() || info.Size() != row.FileSize {
		return fmt.Errorf("row %q object size or type mismatch", row.FileName)
	}
	digest := md5.New()
	if compressed {
		if err := hashCompressedObject(ctx, path, row.FileName, digest); err != nil {
			return err
		}
	} else {
		file, err := os.Open(path)
		if err != nil {
			return fmt.Errorf("row %q open object: %w", row.FileName, err)
		}
		_, copyErr := copyWithContext(ctx, digest, file)
		closeErr := file.Close()
		if copyErr != nil || closeErr != nil {
			return fmt.Errorf("row %q read object", row.FileName)
		}
	}
	actual := hex.EncodeToString(digest.Sum(nil))
	if actual != row.FileMD5 {
		return fmt.Errorf("row %q object MD5 mismatch", row.FileName)
	}
	return nil
}

// hashCompressedObject streams the single exact zip member into the protocol MD5 digest.
func hashCompressedObject(ctx context.Context, path, logicalName string, digest io.Writer) error {
	archive, err := zip.OpenReader(path)
	if err != nil {
		return fmt.Errorf("row %q open resource zip: %w", logicalName, err)
	}
	defer archive.Close()
	if len(archive.File) != 1 || archive.File[0].Name != logicalName || archive.File[0].FileInfo().IsDir() {
		return fmt.Errorf("row %q resource zip member mismatch", logicalName)
	}
	stream, err := archive.File[0].Open()
	if err != nil {
		return fmt.Errorf("row %q open resource member: %w", logicalName, err)
	}
	_, copyErr := copyWithContext(ctx, digest, stream)
	closeErr := stream.Close()
	if copyErr != nil || closeErr != nil {
		return fmt.Errorf("row %q read resource member", logicalName)
	}
	return nil
}

// copyWithContext streams large resource data in blocks and stops promptly after cancellation.
func copyWithContext(ctx context.Context, destination io.Writer, source io.Reader) (int64, error) {
	buffer := make([]byte, 1<<20)
	var written int64
	for {
		if err := ctx.Err(); err != nil {
			return written, err
		}
		readCount, readErr := source.Read(buffer)
		if readCount > 0 {
			writeCount, writeErr := destination.Write(buffer[:readCount])
			written += int64(writeCount)
			if writeErr != nil {
				return written, writeErr
			}
			if writeCount != readCount {
				return written, io.ErrShortWrite
			}
		}
		if readErr == io.EOF {
			return written, nil
		}
		if readErr != nil {
			return written, readErr
		}
	}
}

// validateCurrentDirectory rejects missing, extra, nested-directory, and symlinked current files.
func validateCurrentDirectory(root, currentPath string, expected map[string]bool) error {
	actual := map[string]bool{}
	err := filepath.Walk(currentPath, func(path string, info os.FileInfo, walkErr error) error {
		if walkErr != nil {
			return walkErr
		}
		if path == currentPath {
			return nil
		}
		if info.Mode()&os.ModeSymlink != 0 {
			return fmt.Errorf("current version directory contains a symlink")
		}
		if info.IsDir() {
			return nil
		}
		if !info.Mode().IsRegular() {
			return fmt.Errorf("current version directory contains a non-regular file")
		}
		relative, err := filepath.Rel(currentPath, path)
		if err != nil {
			return err
		}
		actual[filepath.ToSlash(relative)] = true
		return nil
	})
	if err != nil {
		return fmt.Errorf("scan current version directory: %w", err)
	}
	for name := range expected {
		if !actual[name] {
			return fmt.Errorf("current version directory is missing %q", name)
		}
	}
	for name := range actual {
		if !expected[name] {
			return fmt.Errorf("current version directory contains unexpected %q", name)
		}
	}
	return nil
}

// validateReleaseMetadata mirrors the strict nine-field source record emitted by the publisher.
func validateReleaseMetadata(data []byte, expectedPlatform string, expectedVersion int) error {
	raw, err := decodeUniqueJSONObject(data)
	if err != nil {
		return fmt.Errorf("parse release metadata: %w", err)
	}
	expectedKeys := []string{
		"platform",
		"file_list_no",
		"version_dir",
		"trigger_mode",
		"source_job",
		"source_build_no",
		"buildres_commit",
		"upload_job",
		"upload_build_no",
	}
	if !hasExactKeys(raw, expectedKeys) {
		return fmt.Errorf("release metadata fields do not match current protocol")
	}
	platform, platformOK := raw["platform"].(string)
	version, versionErr := jsonInteger(raw["file_list_no"])
	versionDir, versionDirOK := raw["version_dir"].(string)
	if !platformOK || platform != expectedPlatform || versionErr != nil || version != expectedVersion ||
		!versionDirOK || versionDir != "version_"+strconv.Itoa(expectedVersion) {
		return fmt.Errorf("release metadata platform or version mismatch")
	}
	triggerMode, triggerOK := raw["trigger_mode"].(string)
	if !triggerOK || (triggerMode != "automatic" && triggerMode != "manual") {
		return fmt.Errorf("release metadata trigger_mode is invalid")
	}
	sourceJob, sourceJobOK := optionalString(raw["source_job"])
	sourceBuildNo, sourceBuildOK := optionalPositiveJSONInt(raw["source_build_no"])
	if !sourceJobOK || !sourceBuildOK || (sourceJob == nil) != (sourceBuildNo == nil) {
		return fmt.Errorf("release metadata source fields are invalid")
	}
	if triggerMode == "automatic" && sourceJob == nil {
		return fmt.Errorf("automatic release metadata requires source identity")
	}
	buildresCommit, commitOK := raw["buildres_commit"].(string)
	if !commitOK || !gitCommitPattern.MatchString(buildresCommit) {
		return fmt.Errorf("release metadata buildres_commit is invalid")
	}
	uploadJob, uploadJobOK := raw["upload_job"].(string)
	uploadBuildNo, uploadBuildOK := optionalPositiveJSONInt(raw["upload_build_no"])
	if !uploadJobOK || uploadJob == "" || containsManifestControl(uploadJob) || !uploadBuildOK || uploadBuildNo == nil {
		return fmt.Errorf("release metadata upload fields are invalid")
	}
	return nil
}

// volumesPath joins validated POSIX repository segments without changing their spelling.
func volumesPath(segments ...string) string {
	return strings.Join(segments, "/")
}

// secureExistingPath rejects traversal and symlink components beneath a trusted snapshot root.
func secureExistingPath(root, relative string, requireFile bool) (string, error) {
	if err := validateRootDirectory(root); err != nil {
		return "", err
	}
	if err := validateLogicalPath(relative); err != nil {
		return "", err
	}
	current := root
	segments := strings.Split(relative, "/")
	for index, segment := range segments {
		current = filepath.Join(current, segment)
		info, err := os.Lstat(current)
		if err != nil {
			return "", err
		}
		if info.Mode()&os.ModeSymlink != 0 {
			return "", fmt.Errorf("path contains a symlink")
		}
		isLast := index == len(segments)-1
		if isLast && requireFile && !info.Mode().IsRegular() {
			return "", fmt.Errorf("path is not a regular file")
		}
		if !isLast && !info.IsDir() {
			return "", fmt.Errorf("path parent is not a directory")
		}
	}
	return current, nil
}

// validateRootDirectory walks the trusted root path itself so parent or snapshot-directory symlinks are rejected.
func validateRootDirectory(root string) error {
	absoluteRoot, err := filepath.Abs(root)
	if err != nil {
		return err
	}
	volume := filepath.VolumeName(absoluteRoot)
	remainder := strings.TrimPrefix(absoluteRoot, volume)
	remainder = strings.TrimLeft(remainder, "/\\")
	current := volume + string(filepath.Separator)
	components := strings.FieldsFunc(remainder, func(r rune) bool { return r == '/' || r == '\\' })
	for index, component := range components {
		current = filepath.Join(current, component)
		info, err := os.Lstat(current)
		if err != nil {
			return err
		}
		if info.Mode()&os.ModeSymlink != 0 {
			return fmt.Errorf("snapshot root path contains a symlink")
		}
		if index < len(components)-1 && !info.IsDir() {
			return fmt.Errorf("snapshot root path parent is not a directory")
		}
		if index == len(components)-1 && !info.IsDir() {
			return fmt.Errorf("snapshot root is not a directory")
		}
	}
	return nil
}

// readLimitedRegularFile bounds metadata reads and verifies the target is a regular file.
func readLimitedRegularFile(path string, limit int64) ([]byte, error) {
	file, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer file.Close()
	data, err := io.ReadAll(io.LimitReader(file, limit+1))
	if err != nil {
		return nil, err
	}
	if int64(len(data)) > limit {
		return nil, fmt.Errorf("file exceeds size limit")
	}
	return data, nil
}

// optionalString distinguishes JSON null from a valid non-empty single-line string.
func optionalString(value any) (*string, bool) {
	if value == nil {
		return nil, true
	}
	text, ok := value.(string)
	if !ok || text == "" || strings.ContainsAny(text, "\r\n\t") {
		return nil, false
	}
	return &text, true
}

// optionalPositiveJSONInt distinguishes JSON null from a positive Int32.
func optionalPositiveJSONInt(value any) (*int, bool) {
	if value == nil {
		return nil, true
	}
	parsed, err := jsonInteger(value)
	if err != nil || parsed <= 0 {
		return nil, false
	}
	return &parsed, true
}
