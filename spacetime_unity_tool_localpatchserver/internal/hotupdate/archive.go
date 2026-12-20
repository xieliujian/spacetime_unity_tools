package hotupdate

import (
	"archive/tar"
	"bytes"
	"context"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path"
	"path/filepath"
	"strings"
)

// extractArchive streams only configured repository paths from a commit and rejects unsafe tar entries.
func (g *gitClient) extractArchive(ctx context.Context, repositoryPath, commit string, paths []string, targetRoot string) error {
	existingPaths := make([]string, 0, len(paths))
	for _, configuredPath := range paths {
		if g.commitPathExists(ctx, repositoryPath, commit, configuredPath) {
			existingPaths = append(existingPaths, configuredPath)
		}
	}
	if len(existingPaths) == 0 {
		return fmt.Errorf("git archive: configured paths do not exist in target commit")
	}
	archiveContext, cancel := context.WithCancel(ctx)
	defer cancel()
	args := []string{
		"-c", "core.autocrlf=false",
		"-c", "core.eol=lf",
		"-c", "core.safecrlf=false",
		"-c", "core.attributesfile=",
		"-C", repositoryPath,
		// The private cache is bare, so worktree-attributes disables committed eol/filter rewrites.
		"archive", "--format=tar", "--worktree-attributes", commit, "--",
	}
	args = append(args, existingPaths...)
	command := exec.CommandContext(archiveContext, g.executable, args...)
	command.Env = g.environment()
	stdout, err := command.StdoutPipe()
	if err != nil {
		return fmt.Errorf("prepare git archive stream: %w", err)
	}
	var stderr bytes.Buffer
	command.Stderr = &stderr
	if err := command.Start(); err != nil {
		return fmt.Errorf("start git archive: %s", formatGitFailure(stderr.Bytes(), err, g.token, g.headerSecret, g.repository))
	}
	extractErr := extractTarStream(stdout, targetRoot, existingPaths)
	if extractErr != nil {
		cancel()
	}
	// Tar readers normally stop at the first zero block and can leave archive padding in the pipe.
	// Draining prevents Git from blocking on stdout while Cmd.Wait is closing stderr readers.
	if _, drainErr := io.Copy(io.Discard, stdout); extractErr == nil && drainErr != nil {
		extractErr = fmt.Errorf("drain git archive stream: %w", drainErr)
	}
	waitErr := command.Wait()
	if extractErr != nil {
		return extractErr
	}
	if waitErr != nil {
		return fmt.Errorf("git archive: %s", formatGitFailure(stderr.Bytes(), waitErr, g.token, g.headerSecret, g.repository))
	}
	return nil
}

// commitPathExists lets an unpublished platform directory remain absent until its first release.
func (g *gitClient) commitPathExists(ctx context.Context, repositoryPath, commit, relativePath string) bool {
	_, err := g.run(ctx, "-C", repositoryPath, "cat-file", "-e", commit+":"+relativePath)
	return err == nil
}

// extractTarStream writes regular files and directories only inside the requested repository roots.
func extractTarStream(stream io.Reader, targetRoot string, allowedRoots []string) error {
	archive := tar.NewReader(stream)
	seen := map[string]bool{}
	for {
		header, err := archive.Next()
		if err == io.EOF {
			return nil
		}
		if err != nil {
			return fmt.Errorf("read git archive entry: %w", err)
		}
		// Git emits a PAX global header carrying the commit id; it contains no repository content.
		if header.Typeflag == tar.TypeXGlobalHeader || header.Typeflag == tar.TypeXHeader {
			if _, err := io.Copy(io.Discard, archive); err != nil {
				return fmt.Errorf("read git archive metadata: %w", err)
			}
			continue
		}
		cleanName, err := validateTarPath(header.Name, allowedRoots)
		if err != nil {
			return err
		}
		if seen[cleanName] {
			return fmt.Errorf("git archive contains duplicate path %q", cleanName)
		}
		seen[cleanName] = true
		targetPath := filepath.Join(targetRoot, filepath.FromSlash(cleanName))
		switch header.Typeflag {
		case tar.TypeDir:
			if err := os.MkdirAll(targetPath, 0o755); err != nil {
				return fmt.Errorf("create archive directory: %w", err)
			}
		case tar.TypeReg, tar.TypeRegA:
			if header.Size < 0 {
				return fmt.Errorf("git archive file %q has invalid size", cleanName)
			}
			if err := os.MkdirAll(filepath.Dir(targetPath), 0o755); err != nil {
				return fmt.Errorf("create archive file parent: %w", err)
			}
			file, err := os.OpenFile(targetPath, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0o644)
			if err != nil {
				return fmt.Errorf("create archive file: %w", err)
			}
			written, copyErr := io.Copy(file, archive)
			closeErr := file.Close()
			if copyErr != nil || closeErr != nil || written != header.Size {
				return fmt.Errorf("extract archive file %q failed", cleanName)
			}
		default:
			return fmt.Errorf("git archive entry %q has unsupported type", cleanName)
		}
	}
}

// validateTarPath accepts only clean POSIX paths under configured platform or versions roots.
func validateTarPath(name string, allowedRoots []string) (string, error) {
	if name == "" || strings.HasPrefix(name, "/") || strings.Contains(name, "\\") || containsManifestControl(name) {
		return "", fmt.Errorf("git archive contains unsafe path")
	}
	if len(name) >= 2 && name[1] == ':' {
		return "", fmt.Errorf("git archive path contains a drive prefix")
	}
	trimmed := strings.TrimSuffix(name, "/")
	cleanName := path.Clean(trimmed)
	if cleanName == "." || cleanName != trimmed {
		return "", fmt.Errorf("git archive contains non-canonical path")
	}
	allowed := false
	for _, root := range allowedRoots {
		cleanRoot := path.Clean(root)
		if cleanName == cleanRoot || strings.HasPrefix(cleanName, cleanRoot+"/") {
			allowed = true
			break
		}
	}
	if !allowed {
		return "", fmt.Errorf("git archive path is outside configured roots")
	}
	return cleanName, nil
}
