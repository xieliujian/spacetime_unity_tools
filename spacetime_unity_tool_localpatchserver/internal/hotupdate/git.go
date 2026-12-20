package hotupdate

import (
	"bytes"
	"context"
	"encoding/base64"
	"fmt"
	"net/url"
	"os"
	"os/exec"
	"strings"
)

// gitClient invokes Git with an argument array and private HTTPS header from the child environment.
type gitClient struct {
	executable   string
	token        string
	repository   string
	authConfig   string
	headerSecret string
}

// newGitClient prepares sanitized child-process authentication without storing secrets in files or argv.
func newGitClient(executable, token, repository string) *gitClient {
	client := &gitClient{executable: executable, token: token, repository: repository}
	if token == "" {
		return client
	}
	parsed, err := url.Parse(repository)
	if err != nil || strings.ToLower(parsed.Scheme) != "https" {
		return client
	}
	credentials := base64.StdEncoding.EncodeToString([]byte("x-access-token:" + token))
	client.headerSecret = "AUTHORIZATION: basic " + credentials
	client.authConfig = strings.ToLower(parsed.Scheme) + "://" + parsed.Host + "/"
	return client
}

// lsRemote resolves exactly one branch to a full lowercase commit SHA.
func (g *gitClient) lsRemote(ctx context.Context, branch string) (string, error) {
	ref := "refs/heads/" + branch
	output, err := g.run(ctx, "ls-remote", "--heads", g.rawRepositoryURL(), ref)
	if err != nil {
		return "", fmt.Errorf("git ls-remote: %w", err)
	}
	commit := ""
	for _, line := range strings.Split(strings.TrimSpace(string(output)), "\n") {
		fields := strings.Fields(line)
		if len(fields) != 2 || fields[1] != ref {
			continue
		}
		if commit != "" {
			return "", fmt.Errorf("git ls-remote returned duplicate branch refs")
		}
		if !gitCommitPattern.MatchString(fields[0]) {
			return "", fmt.Errorf("git ls-remote returned invalid commit identity")
		}
		commit = fields[0]
	}
	if commit == "" {
		return "", fmt.Errorf("configured branch is not available upstream")
	}
	return commit, nil
}

// rawRepositoryURL returns the configured URL without credentials; auth is injected through environment config.
func (g *gitClient) rawRepositoryURL() string {
	return g.repository
}

// fetch downloads the target branch into the private bare cache and proves it matches the observed SHA.
func (g *gitClient) fetch(ctx context.Context, cacheBase, expectedCommit, branch string) error {
	repositoryPath := cacheBase + string(os.PathSeparator) + "repo.git"
	ref := "refs/heads/" + branch
	remoteRef := "refs/remotes/origin/" + branch
	// A leading plus updates only the private tracking ref when an upstream branch is intentionally rewritten.
	refspec := "+" + ref + ":" + remoteRef
	if _, err := g.run(ctx, "-C", repositoryPath, "fetch", "--no-tags", "--depth=1", g.rawRepositoryURL(), refspec); err != nil {
		return fmt.Errorf("git fetch: %w", err)
	}
	output, err := g.run(ctx, "-C", repositoryPath, "rev-parse", "--verify", remoteRef)
	if err != nil {
		return fmt.Errorf("verify fetched branch: %w", err)
	}
	fetched := strings.TrimSpace(string(output))
	if fetched != expectedCommit {
		return fmt.Errorf("remote branch changed during sync; retry next poll")
	}
	return nil
}

// run executes one Git command with bounded captured output and sanitized failures.
func (g *gitClient) run(ctx context.Context, args ...string) ([]byte, error) {
	commandArgs := append([]string{
		"-c", "core.autocrlf=false",
		"-c", "core.eol=lf",
		"-c", "core.safecrlf=false",
		"-c", "core.attributesfile=",
	}, args...)
	command := exec.CommandContext(ctx, g.executable, commandArgs...)
	command.Env = g.environment()
	var stdout bytes.Buffer
	var stderr bytes.Buffer
	command.Stdout = &stdout
	command.Stderr = &stderr
	if err := command.Run(); err != nil {
		return nil, fmt.Errorf("%s", formatGitFailure(stderr.Bytes(), err, g.token, g.headerSecret, g.repository))
	}
	return stdout.Bytes(), nil
}

// environment removes inherited Git config overrides and adds an in-memory authorization header when needed.
func (g *gitClient) environment() []string {
	base := cleanedGitEnvironment()
	if g.headerSecret != "" {
		base = append(base,
			"GIT_CONFIG_COUNT=1",
			"GIT_CONFIG_KEY_0=http."+g.authConfig+".extraheader",
			"GIT_CONFIG_VALUE_0="+g.headerSecret,
		)
	}
	return base
}

// cleanedGitEnvironment removes caller Git overrides while preserving unrelated process variables.
func cleanedGitEnvironment() []string {
	base := make([]string, 0, len(os.Environ())+8)
	for _, entry := range os.Environ() {
		if shouldStripGitEnvironment(entry) {
			continue
		}
		base = append(base, entry)
	}
	return append(base, "GIT_TERMINAL_PROMPT=0", "GCM_INTERACTIVE=never", "GIT_ATTR_NOSYSTEM=1", "LC_ALL=C")
}

// shouldStripGitEnvironment removes caller overrides that can replace the repository or attributes.
func shouldStripGitEnvironment(entry string) bool {
	key, _, found := strings.Cut(entry, "=")
	if !found {
		return false
	}
	if strings.HasPrefix(key, "GIT_CONFIG_") {
		return true
	}
	switch key {
	case "GIT_TERMINAL_PROMPT", "GCM_INTERACTIVE", "GIT_ATTR_NOSYSTEM",
		"GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY",
		"GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_INDEX_FILE", "GIT_CEILING_DIRECTORIES",
		"GIT_DISCOVERY_ACROSS_FILESYSTEM", "GIT_NAMESPACE", "GIT_PREFIX",
		"GIT_SHALLOW_FILE", "GIT_GRAFT_FILE", "GIT_REPLACE_REF_BASE":
		return true
	default:
		return false
	}
}

// runGitInit creates a bare object cache without shell expansion or configured secrets.
func runGitInit(ctx context.Context, executable, repositoryPath string) error {
	command := exec.CommandContext(ctx, executable,
		"-c", "core.autocrlf=false",
		"-c", "core.eol=lf",
		"-c", "core.safecrlf=false",
		"-c", "core.attributesfile=",
		"init", "--bare", repositoryPath,
	)
	command.Env = cleanedGitEnvironment()
	var stderr bytes.Buffer
	command.Stderr = &stderr
	if err := command.Run(); err != nil {
		return fmt.Errorf("initialize Git cache: %s", formatGitFailure(stderr.Bytes(), err, "", "", ""))
	}
	return nil
}

// formatGitFailure removes configured identity and URL values before exposing stderr to status or logs.
func formatGitFailure(stderr []byte, commandErr error, token, headerSecret, repository string) string {
	message := strings.TrimSpace(string(stderr))
	if message == "" {
		message = commandErr.Error()
	}
	if token != "" {
		message = strings.ReplaceAll(message, token, "[redacted]")
	}
	if headerSecret != "" {
		message = strings.ReplaceAll(message, headerSecret, "[redacted]")
	}
	if repository != "" {
		message = strings.ReplaceAll(message, repository, "[repository]")
	}
	message = strings.ReplaceAll(message, "\r", "\n")
	lines := strings.Split(message, "\n")
	selected := ""
	for _, line := range lines {
		trimmed := strings.TrimSpace(line)
		if trimmed == "" {
			continue
		}
		selected = sanitizeURLTokens(trimmed)
	}
	if selected == "" {
		selected = "git command failed"
	}
	if len(selected) > 400 {
		selected = selected[:400] + "..."
	}
	return selected
}

// sanitizeURLTokens removes any remaining URL-shaped token from a single diagnostic line.
func sanitizeURLTokens(value string) string {
	fields := strings.Fields(value)
	for index, field := range fields {
		trimmed := strings.Trim(field, "'\"()[]{}.,;")
		if strings.Contains(trimmed, "://") {
			fields[index] = strings.Replace(field, trimmed, "[repository]", 1)
		}
	}
	return strings.Join(fields, " ")
}

// sanitizeError applies the same secret and URL scrubbing to manager-level errors.
func sanitizeError(message, token, repository string) string {
	result := message
	if token != "" {
		result = strings.ReplaceAll(result, token, "[redacted]")
	}
	if repository != "" {
		result = strings.ReplaceAll(result, repository, "[repository]")
	}
	result = sanitizeURLTokens(result)
	if len(result) > 500 {
		result = result[:500] + "..."
	}
	return result
}
