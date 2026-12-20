package hotupdate

import (
	"fmt"
	"log"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"strconv"
	"strings"

	"github.com/gin-gonic/gin"
)

// HTTPHandler serves rewritten entries and only objects declared by the active manifest.
type HTTPHandler struct {
	manager       *Manager
	publicBaseURL string
}

// rewrittenEntry is the public JSON shape; file_list_base_url always points to this local service.
type rewrittenEntry struct {
	Encoding        string `json:"encoding"`
	FileListBaseURL string `json:"file_list_base_url"`
	FileListNo      int    `json:"file_list_no"`
	SchemaVersion   int    `json:"schema_version"`
}

// RegisterRoutes installs read-only client routes plus synchronization status and readiness checks.
func RegisterRoutes(router *gin.Engine, manager *Manager, publicBaseURL string) {
	router.UseRawPath = true
	router.UnescapePathValues = true
	handler := &HTTPHandler{manager: manager, publicBaseURL: strings.TrimSpace(publicBaseURL)}
	router.GET("/hotupdate/:platform/*resource", handler.serveHotUpdate)
	router.GET("/api/hotupdate/status", handler.status)
	router.GET("/api/hotupdate/health", handler.health)
}

// serveHotUpdate dispatches to entry or exact manifest-declared resource paths.
func (h *HTTPHandler) serveHotUpdate(context *gin.Context) {
	platform := context.Param("platform")
	if platform != "android" && platform != "ios" {
		context.JSON(http.StatusNotFound, gin.H{"error": "platform hotupdate unavailable"})
		return
	}
	snapshot := h.manager.ActiveSnapshot()
	if snapshot == nil {
		context.JSON(http.StatusServiceUnavailable, gin.H{"error": "hotupdate not ready"})
		return
	}
	platformSnapshot, exists := snapshot.Platforms[platform]
	if !exists {
		context.JSON(http.StatusNotFound, gin.H{"error": "platform hotupdate unavailable"})
		return
	}
	resource := strings.TrimPrefix(context.Param("resource"), "/")
	if resource == "entry.json" {
		h.serveEntry(context, snapshot, platform, platformSnapshot)
		return
	}
	if err := validateLogicalPath(resource); err != nil {
		log.Printf("[hotupdate-route] rejected invalid path on platform=%s", platform)
		context.JSON(http.StatusBadRequest, gin.H{"error": "invalid hotupdate path"})
		return
	}
	h.serveObject(context, snapshot, platform, platformSnapshot, resource)
}

// serveEntry rewrites the CDN base URL to the configured reachable internal endpoint.
func (h *HTTPHandler) serveEntry(context *gin.Context, snapshot *Snapshot, platform string, value PlatformSnapshot) {
	baseURL, err := h.resolvePublicBaseURL(context.Request)
	if err != nil {
		log.Printf("[hotupdate-route] resolve public base URL failed: %v", err)
		context.JSON(http.StatusBadRequest, gin.H{"error": "invalid request host"})
		return
	}
	entry := rewrittenEntry{
		Encoding:        value.Entry.Encoding,
		FileListBaseURL: baseURL + "/hotupdate/" + platform,
		FileListNo:      value.Entry.FileListNo,
		SchemaVersion:   value.Entry.SchemaVersion,
	}
	context.Header("Cache-Control", "no-cache")
	context.JSON(http.StatusOK, entry)
}

// serveObject opens only the active manifest zip or one exact FileUrl transfer object.
func (h *HTTPHandler) serveObject(context *gin.Context, snapshot *Snapshot, platform string, value PlatformSnapshot, resource string) {
	manifestRelative := volumesPath("version_"+strconv.Itoa(value.Entry.FileListNo), "file_list.txt.zip")
	allowedResource := resource == manifestRelative
	if !allowedResource {
		for _, row := range value.Manifest.Rows {
			transferPath, _, err := ExpectedObjectPath(row)
			if err != nil {
				continue
			}
			objectRelative := volumesPath("version_"+strconv.Itoa(row.FileVersion), transferPath)
			if resource == objectRelative {
				allowedResource = true
				break
			}
		}
	}
	if !allowedResource {
		log.Printf("[hotupdate-route] unlisted path on platform=%s", platform)
		context.JSON(http.StatusNotFound, gin.H{"error": "hotupdate object not found"})
		return
	}
	snapshotRelative := volumesPath(platform, resource)
	objectPath, err := secureExistingPath(snapshot.Root, snapshotRelative, true)
	if err != nil {
		log.Printf("[hotupdate-download] active object unreadable on platform=%s: %v", platform, err)
		context.JSON(http.StatusNotFound, gin.H{"error": "hotupdate object not found"})
		return
	}
	file, err := os.Open(objectPath)
	if err != nil {
		log.Printf("[hotupdate-download] open object failed on platform=%s", platform)
		context.JSON(http.StatusNotFound, gin.H{"error": "hotupdate object not found"})
		return
	}
	defer file.Close()
	info, err := file.Stat()
	if err != nil || !info.Mode().IsRegular() {
		log.Printf("[hotupdate-download] stat object failed on platform=%s", platform)
		context.JSON(http.StatusNotFound, gin.H{"error": "hotupdate object not found"})
		return
	}
	context.Header("Content-Type", hotUpdateContentType(resource))
	http.ServeContent(context.Writer, context.Request, filepath.Base(resource), info.ModTime(), file)
}

// resolvePublicBaseURL supports per-instance auto mode and fixed reverse-proxy endpoints.
func (h *HTTPHandler) resolvePublicBaseURL(request *http.Request) (string, error) {
	if h.publicBaseURL != "" && !strings.EqualFold(h.publicBaseURL, "auto") {
		return strings.TrimRight(h.publicBaseURL, "/"), nil
	}
	host := request.Host
	if host == "" || containsManifestControl(host) || strings.ContainsAny(host, `/\`) {
		return "", fmt.Errorf("request host is invalid")
	}
	parsed, err := url.Parse("//" + host)
	if err != nil || parsed.Host != host || parsed.User != nil || parsed.Path != "" || parsed.RawQuery != "" {
		return "", fmt.Errorf("request host is invalid")
	}
	scheme := "http"
	if request.TLS != nil {
		scheme = "https"
	}
	return scheme + "://" + host, nil
}

// hotUpdateContentType assigns stable types without relying on Windows extension registry entries.
func hotUpdateContentType(resource string) string {
	switch strings.ToLower(filepath.Ext(resource)) {
	case ".zip":
		return "application/zip"
	case ".txt":
		return "text/plain; charset=utf-8"
	case ".json":
		return "application/json; charset=utf-8"
	default:
		return "application/octet-stream"
	}
}

// status returns the current mirror identity, versions, errors, and readiness without secrets.
func (h *HTTPHandler) status(context *gin.Context) {
	context.JSON(http.StatusOK, h.manager.Status())
}

// health returns HTTP 200 only while the service can serve at least the active snapshot.
func (h *HTTPHandler) health(context *gin.Context) {
	status := h.manager.Status()
	if !status.Ready {
		context.JSON(http.StatusServiceUnavailable, status)
		return
	}
	context.JSON(http.StatusOK, status)
}
