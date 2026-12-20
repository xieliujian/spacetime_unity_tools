package main

import (
	"bytes"
	"encoding/json"
	"mime/multipart"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"testing"

	"github.com/gin-gonic/gin"
	"spacetime_localpatchserver/internal/config"
	"spacetime_localpatchserver/internal/hotupdate"
	"spacetime_localpatchserver/internal/storage"
)

func TestLegacyRoutesRemainAvailable(t *testing.T) {
	gin.SetMode(gin.TestMode)
	dataDir := filepath.Join(t.TempDir(), "data")
	storageManager, err := storage.NewManager(dataDir)
	if err != nil {
		t.Fatalf("NewManager() error = %v", err)
	}
	cfg := &config.Config{
		Server: config.ServerConfig{Port: 8080, PatchServerURL: "http://localhost:8080"},
		Auth:   config.AuthConfig{APIKey: "test-key"},
		Storage: config.StorageConfig{
			DataDir:         dataDir,
			MaxUploadSizeMB: 10,
		},
	}
	webDir := t.TempDir()
	if err := os.WriteFile(filepath.Join(webDir, "index.html"), []byte("<html>patchserver</html>"), 0o644); err != nil {
		t.Fatalf("write index: %v", err)
	}
	if err := os.WriteFile(filepath.Join(webDir, "version.html"), []byte("<html>version</html>"), 0o644); err != nil {
		t.Fatalf("write version page: %v", err)
	}
	router := newRouter(cfg, storageManager, nil, webDir)

	configResponse := serveRequest(router, httptest.NewRequest(http.MethodGet, "http://test/api/config", nil))
	if configResponse.Code != http.StatusOK {
		t.Fatalf("/api/config status = %d", configResponse.Code)
	}
	versionsBefore := serveRequest(router, httptest.NewRequest(http.MethodGet, "http://test/api/versions", nil))
	if versionsBefore.Code != http.StatusOK || !bytes.Contains(versionsBefore.Body.Bytes(), []byte(`"versions":[]`)) {
		t.Fatalf("/api/versions before upload status=%d body=%s", versionsBefore.Code, versionsBefore.Body.String())
	}

	var body bytes.Buffer
	writer := multipart.NewWriter(&body)
	part, err := writer.CreateFormFile("files", "asset.bin")
	if err != nil {
		t.Fatalf("CreateFormFile() error = %v", err)
	}
	if _, err := part.Write([]byte("legacy-content")); err != nil {
		t.Fatalf("write multipart file: %v", err)
	}
	if err := writer.Close(); err != nil {
		t.Fatalf("close multipart writer: %v", err)
	}
	uploadRequest := httptest.NewRequest(http.MethodPost, "http://test/api/upload", &body)
	uploadRequest.Header.Set("Content-Type", writer.FormDataContentType())
	uploadRequest.Header.Set("X-API-Key", "test-key")
	uploadResponse := serveRequest(router, uploadRequest)
	if uploadResponse.Code != http.StatusOK {
		t.Fatalf("/api/upload status=%d body=%s", uploadResponse.Code, uploadResponse.Body.String())
	}
	var uploadPayload struct {
		Version int `json:"version"`
	}
	if err := json.Unmarshal(uploadResponse.Body.Bytes(), &uploadPayload); err != nil || uploadPayload.Version != 1 {
		t.Fatalf("upload payload=%s err=%v", uploadResponse.Body.String(), err)
	}

	latestResponse := serveRequest(router, httptest.NewRequest(http.MethodGet, "http://test/api/version/latest", nil))
	if latestResponse.Code != http.StatusOK || !bytes.Contains(latestResponse.Body.Bytes(), []byte(`"version":1`)) {
		t.Fatalf("/api/version/latest status=%d body=%s", latestResponse.Code, latestResponse.Body.String())
	}
	downloadResponse := serveRequest(router, httptest.NewRequest(http.MethodGet, "http://test/api/download/1/asset.bin", nil))
	if downloadResponse.Code != http.StatusOK || downloadResponse.Body.String() != "legacy-content" {
		t.Fatalf("/api/download status=%d body=%q", downloadResponse.Code, downloadResponse.Body.String())
	}
	rootResponse := serveRequest(router, httptest.NewRequest(http.MethodGet, "http://test/", nil))
	if rootResponse.Code != http.StatusOK || rootResponse.Body.String() != "<html>patchserver</html>" {
		t.Fatalf("root status=%d body=%q", rootResponse.Code, rootResponse.Body.String())
	}
}

func TestRouterWiresHotUpdateRoutes(t *testing.T) {
	gin.SetMode(gin.TestMode)
	dataDir := filepath.Join(t.TempDir(), "data")
	storageManager, err := storage.NewManager(dataDir)
	if err != nil {
		t.Fatalf("NewManager() error = %v", err)
	}
	cfg := &config.Config{
		Server:  config.ServerConfig{Port: 8090, PatchServerURL: "http://localhost:8090", PublicBaseURL: "auto"},
		Auth:    config.AuthConfig{APIKey: "test-key"},
		Storage: config.StorageConfig{DataDir: dataDir, MaxUploadSizeMB: 10},
		HotUpdate: config.HotUpdateConfig{
			Enabled:             true,
			RepositoryURL:       "https://github.com/xieliujian/spacetime_game_template_res_cdn.git",
			Branch:              "main",
			PlatformPaths:       []string{"android", "ios"},
			VersionsPath:        "versions",
			CacheDir:            filepath.Join(t.TempDir(), "cache"),
			SyncOnStart:         false,
			PollIntervalSeconds: 30,
			KeepLastGood:        true,
		},
	}
	manager, err := hotupdate.NewManager(settingsFromConfig(cfg))
	if err != nil {
		t.Fatalf("hotupdate.NewManager() error = %v", err)
	}
	router := newRouter(cfg, storageManager, manager, t.TempDir())
	entryResponse := serveRequest(router, httptest.NewRequest(http.MethodGet, "http://test/hotupdate/android/entry.json", nil))
	if entryResponse.Code != http.StatusServiceUnavailable {
		t.Fatalf("hotupdate entry status=%d body=%s", entryResponse.Code, entryResponse.Body.String())
	}
	healthResponse := serveRequest(router, httptest.NewRequest(http.MethodGet, "http://test/api/hotupdate/health", nil))
	if healthResponse.Code != http.StatusServiceUnavailable {
		t.Fatalf("hotupdate health status=%d body=%s", healthResponse.Code, healthResponse.Body.String())
	}
}

func serveRequest(handler http.Handler, request *http.Request) *httptest.ResponseRecorder {
	response := httptest.NewRecorder()
	handler.ServeHTTP(response, request)
	return response
}
