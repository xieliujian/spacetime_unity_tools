package hotupdate

import (
	"context"
	"crypto/tls"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/gin-gonic/gin"
)

func syncedTestManager(t *testing.T, publicBaseURL string) (*Manager, *gin.Engine) {
	t.Helper()
	gin.SetMode(gin.TestMode)
	fixture := newGitFixture(t)
	buildSnapshotFixture(t, fixture.workDir, "android", 1, []fixtureResource{
		{logicalPath: "audio/list.txt", version: 1, content: []byte("one\ntwo\n")},
		{logicalPath: "config/item.txt", version: 1, content: []byte("android-config"), compressed: true},
		{logicalPath: "ui/login.assetbundle", version: 1, content: []byte("android-login")},
	})
	buildSnapshotFixture(t, fixture.workDir, "ios", 1, []fixtureResource{
		{logicalPath: "ui/ios-only.assetbundle", version: 1, content: []byte("ios-content")},
	})
	fixture.commitAll("both platforms")
	manager, err := NewManager(managerSettings(fixture, filepath.Join(t.TempDir(), "cache")))
	if err != nil {
		t.Fatalf("NewManager() error = %v", err)
	}
	if err := manager.SyncNow(context.Background()); err != nil {
		t.Fatalf("SyncNow() error = %v", err)
	}
	router := gin.New()
	RegisterRoutes(router, manager, publicBaseURL)
	return manager, router
}

func TestHTTPHandlerRewritesEntryAndServesObjects(t *testing.T) {
	manager, router := syncedTestManager(t, "http://192.168.5.62:8090/")

	entryResponse := performRequest(router, httptest.NewRequest(http.MethodGet, "http://test/hotupdate/android/entry.json", nil))
	if entryResponse.Code != http.StatusOK {
		t.Fatalf("entry status = %d, body=%s", entryResponse.Code, entryResponse.Body.String())
	}
	if got := entryResponse.Header().Get("Content-Type"); !strings.HasPrefix(got, "application/json") {
		t.Fatalf("entry Content-Type = %q", got)
	}
	var entry map[string]any
	if err := json.Unmarshal(entryResponse.Body.Bytes(), &entry); err != nil {
		t.Fatalf("decode rewritten entry: %v", err)
	}
	if entry["file_list_base_url"] != "http://192.168.5.62:8090/hotupdate/android" {
		t.Fatalf("file_list_base_url = %v", entry["file_list_base_url"])
	}
	if entry["file_list_no"] != float64(1) || entry["schema_version"] != float64(1) {
		t.Fatalf("entry = %#v", entry)
	}

	manifestResponse := performRequest(router, httptest.NewRequest(http.MethodGet, "http://test/hotupdate/android/version_1/file_list.txt.zip", nil))
	if manifestResponse.Code != http.StatusOK || manifestResponse.Header().Get("Content-Type") != "application/zip" {
		t.Fatalf("manifest status=%d type=%q", manifestResponse.Code, manifestResponse.Header().Get("Content-Type"))
	}
	diskManifest, err := os.ReadFile(filepath.Join(manager.ActiveSnapshot().Root, "android", "version_1", "file_list.txt.zip"))
	if err != nil {
		t.Fatalf("read disk manifest: %v", err)
	}
	if manifestResponse.Body.String() != string(diskManifest) {
		t.Fatal("served manifest bytes differ from active snapshot")
	}

	objectResponse := performRequest(router, httptest.NewRequest(http.MethodGet, "http://test/hotupdate/android/version_1/ui/login.assetbundle", nil))
	if objectResponse.Code != http.StatusOK || objectResponse.Body.String() != "android-login" {
		t.Fatalf("object status=%d body=%q", objectResponse.Code, objectResponse.Body.String())
	}
	if got := objectResponse.Header().Get("Content-Type"); got != "application/octet-stream" {
		t.Fatalf("object Content-Type = %q", got)
	}
	textResponse := performRequest(router, httptest.NewRequest(http.MethodGet, "http://test/hotupdate/android/version_1/audio/list.txt", nil))
	if textResponse.Code != http.StatusOK || textResponse.Body.String() != "one\ntwo\n" {
		t.Fatalf("text object status=%d body=%q", textResponse.Code, textResponse.Body.String())
	}
	if got := textResponse.Header().Get("Content-Type"); got != "text/plain; charset=utf-8" {
		t.Fatalf("text Content-Type = %q", got)
	}

	iosEntry := performRequest(router, httptest.NewRequest(http.MethodGet, "http://test/hotupdate/ios/entry.json", nil))
	if iosEntry.Code != http.StatusOK || !strings.Contains(iosEntry.Body.String(), `/hotupdate/ios`) {
		t.Fatalf("iOS entry status=%d body=%s", iosEntry.Code, iosEntry.Body.String())
	}
	crossPlatform := performRequest(router, httptest.NewRequest(http.MethodGet, "http://test/hotupdate/ios/version_1/ui/login.assetbundle", nil))
	if crossPlatform.Code != http.StatusNotFound {
		t.Fatalf("cross-platform status = %d, want 404", crossPlatform.Code)
	}
}

func TestHTTPHandlerAutoBaseURLUsesRequestHost(t *testing.T) {
	_, router := syncedTestManager(t, "auto")
	request := httptest.NewRequest(http.MethodGet, "http://192.168.5.88:8090/hotupdate/android/entry.json", nil)
	request.Host = "192.168.5.88:8090"
	response := performRequest(router, request)
	if response.Code != http.StatusOK {
		t.Fatalf("status = %d, body=%s", response.Code, response.Body.String())
	}
	if !strings.Contains(response.Body.String(), `"file_list_base_url":"http://192.168.5.88:8090/hotupdate/android"`) {
		t.Fatalf("auto entry body = %s", response.Body.String())
	}

	tlsRequest := httptest.NewRequest(http.MethodGet, "https://patch.example.test/hotupdate/ios/entry.json", nil)
	tlsRequest.Host = "patch.example.test"
	tlsRequest.TLS = &tls.ConnectionState{}
	tlsResponse := performRequest(router, tlsRequest)
	if !strings.Contains(tlsResponse.Body.String(), `"file_list_base_url":"https://patch.example.test/hotupdate/ios"`) {
		t.Fatalf("TLS auto entry body = %s", tlsResponse.Body.String())
	}
}

func TestHTTPHandlerServesCurrentVersionAndReferencedHistoricalObject(t *testing.T) {
	gin.SetMode(gin.TestMode)
	fixture := newGitFixture(t)
	buildSnapshotFixture(t, fixture.workDir, "android", 1, []fixtureResource{
		{logicalPath: "ui/login.assetbundle", version: 1, content: []byte("login-v1")},
	})
	fixture.commitAll("version 1")
	manager, err := NewManager(managerSettings(fixture, filepath.Join(t.TempDir(), "cache")))
	if err != nil {
		t.Fatalf("NewManager() error = %v", err)
	}
	if err := manager.SyncNow(context.Background()); err != nil {
		t.Fatalf("first SyncNow() error = %v", err)
	}
	buildSnapshotFixture(t, fixture.workDir, "android", 2, []fixtureResource{
		{logicalPath: "config/item.txt", version: 2, content: []byte("config-v2"), compressed: true},
		{logicalPath: "ui/login.assetbundle", version: 1, content: []byte("login-v1")},
	})
	fixture.commitAll("version 2")
	if err := manager.SyncNow(context.Background()); err != nil {
		t.Fatalf("second SyncNow() error = %v", err)
	}
	router := gin.New()
	RegisterRoutes(router, manager, "auto")

	entry := performRequest(router, httptest.NewRequest(http.MethodGet, "http://192.168.5.62:8090/hotupdate/android/entry.json", nil))
	if entry.Code != http.StatusOK || !strings.Contains(entry.Body.String(), `"file_list_no":2`) {
		t.Fatalf("entry status=%d body=%s", entry.Code, entry.Body.String())
	}
	changed := performRequest(router, httptest.NewRequest(http.MethodGet, "http://test/hotupdate/android/version_2/config/item.txt.zip", nil))
	if changed.Code != http.StatusOK || changed.Header().Get("Content-Type") != "application/zip" {
		t.Fatalf("changed object status=%d type=%q", changed.Code, changed.Header().Get("Content-Type"))
	}
	historical := performRequest(router, httptest.NewRequest(http.MethodGet, "http://test/hotupdate/android/version_1/ui/login.assetbundle", nil))
	if historical.Code != http.StatusOK || historical.Body.String() != "login-v1" {
		t.Fatalf("historical object status=%d body=%q", historical.Code, historical.Body.String())
	}
	oldManifest := performRequest(router, httptest.NewRequest(http.MethodGet, "http://test/hotupdate/android/version_1/file_list.txt.zip", nil))
	if oldManifest.Code != http.StatusNotFound {
		t.Fatalf("old manifest status=%d, want 404", oldManifest.Code)
	}
}

func TestHTTPHandlerRejectsUnsafeAndUnlistedPaths(t *testing.T) {
	manager, router := syncedTestManager(t, "http://192.168.5.62:8090")
	paths := []string{
		"/hotupdate/android/version_1/../version_1/ui/login.assetbundle",
		"/hotupdate/android/version_1/%2e%2e/entry.json",
		"/hotupdate/android/version_1/../../config.yaml",
		"/hotupdate/android/version_1/.git/config",
		"/hotupdate/android/version_1/release.json",
		"/hotupdate/android/version_1/C:%5cWindows%5cwin.ini",
		"/hotupdate/android/version_1/ui%5clogin.assetbundle",
		"/hotupdate/windows/entry.json",
		"/hotupdate/android/version_2/ui/login.assetbundle",
	}
	for _, path := range paths {
		t.Run(path, func(t *testing.T) {
			request := httptest.NewRequest(http.MethodGet, "http://test"+path, nil)
			response := performRequest(router, request)
			if response.Code == http.StatusOK {
				t.Fatalf("GET %s status = 200, body=%s", path, response.Body.String())
			}
			if strings.Contains(response.Body.String(), "android-login") || strings.Contains(response.Body.String(), "api_key") {
				t.Fatalf("unsafe response leaked content: %s", response.Body.String())
			}
		})
	}
	if manager.ActiveSnapshot() == nil {
		t.Fatal("unsafe request changed active snapshot")
	}
}

func TestHTTPHandlerReportsReadinessAndUnavailablePlatform(t *testing.T) {
	fixture := newGitFixture(t)
	buildSnapshotFixture(t, fixture.workDir, "android", 1, []fixtureResource{
		{logicalPath: "ui/login.assetbundle", version: 1, content: []byte("login")},
	})
	fixture.commitAll("android only")
	manager, err := NewManager(managerSettings(fixture, filepath.Join(t.TempDir(), "cache")))
	if err != nil {
		t.Fatalf("NewManager() error = %v", err)
	}
	gin.SetMode(gin.TestMode)
	router := gin.New()
	RegisterRoutes(router, manager, "auto")

	beforeEntry := performRequest(router, httptest.NewRequest(http.MethodGet, "http://test/hotupdate/android/entry.json", nil))
	if beforeEntry.Code != http.StatusServiceUnavailable {
		t.Fatalf("not-ready entry status = %d, body=%s", beforeEntry.Code, beforeEntry.Body.String())
	}
	beforeHealth := performRequest(router, httptest.NewRequest(http.MethodGet, "http://test/api/hotupdate/health", nil))
	if beforeHealth.Code != http.StatusServiceUnavailable {
		t.Fatalf("not-ready health status = %d", beforeHealth.Code)
	}
	if err := manager.SyncNow(context.Background()); err != nil {
		t.Fatalf("SyncNow() error = %v", err)
	}
	readyHealth := performRequest(router, httptest.NewRequest(http.MethodGet, "http://test/api/hotupdate/health", nil))
	if readyHealth.Code != http.StatusOK {
		t.Fatalf("ready health status = %d, body=%s", readyHealth.Code, readyHealth.Body.String())
	}
	unavailableIOS := performRequest(router, httptest.NewRequest(http.MethodGet, "http://test/hotupdate/ios/entry.json", nil))
	if unavailableIOS.Code != http.StatusNotFound {
		t.Fatalf("unavailable iOS status = %d, body=%s", unavailableIOS.Code, unavailableIOS.Body.String())
	}
	status := performRequest(router, httptest.NewRequest(http.MethodGet, "http://test/api/hotupdate/status", nil))
	if status.Code != http.StatusOK || !strings.Contains(status.Body.String(), `"available":true`) {
		t.Fatalf("status response code=%d body=%s", status.Code, status.Body.String())
	}
}

func performRequest(handler http.Handler, request *http.Request) *httptest.ResponseRecorder {
	response := httptest.NewRecorder()
	handler.ServeHTTP(response, request)
	return response
}
