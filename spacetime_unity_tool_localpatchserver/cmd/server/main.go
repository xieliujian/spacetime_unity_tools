package main

import (
	"context"
	"errors"
	"flag"
	"log"
	"net"
	"net/http"
	"os"
	"os/signal"
	"path/filepath"
	"strconv"
	"syscall"
	"time"

	"github.com/gin-gonic/gin"
	"spacetime_localpatchserver/internal/api"
	"spacetime_localpatchserver/internal/auth"
	"spacetime_localpatchserver/internal/config"
	"spacetime_localpatchserver/internal/hotupdate"
	"spacetime_localpatchserver/internal/storage"
)

func main() {
	configPath := flag.String("config", "config.yaml", "path to config file")
	flag.Parse()

	cfg, err := config.Load(*configPath)
	if err != nil {
		log.Fatalf("Failed to load config: %v", err)
	}
	storageManager, err := storage.NewManager(cfg.Storage.DataDir)
	if err != nil {
		log.Fatalf("Failed to create storage manager: %v", err)
	}

	var hotManager *hotupdate.Manager
	if cfg.HotUpdate.Enabled {
		hotManager, err = hotupdate.NewManager(settingsFromConfig(cfg))
		if err != nil {
			log.Fatalf("Failed to initialize hot update manager: %v", err)
		}
	}
	router := newRouter(cfg, storageManager, hotManager, "./web")
	runContext, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	if hotManager != nil {
		go hotManager.Run(runContext)
	}

	address := net.JoinHostPort(cfg.Server.Listen, strconv.Itoa(cfg.Server.Port))
	server := &http.Server{
		Addr:              address,
		Handler:           router,
		ReadHeaderTimeout: 10 * time.Second,
	}
	go shutdownServer(runContext, server)
	log.Printf("Patch server listening on %s", address)
	if err := server.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
		log.Fatalf("Failed to start server: %v", err)
	}
}

// settingsFromConfig maps validated YAML values into locked runtime settings without embedding secrets.
func settingsFromConfig(cfg *config.Config) hotupdate.Settings {
	hot := cfg.HotUpdate
	return hotupdate.Settings{
		RepositoryURL: hot.RepositoryURL,
		Branch:        hot.Branch,
		PlatformPaths: append([]string{}, hot.PlatformPaths...),
		VersionsPath:  hot.VersionsPath,
		CacheDir:      hot.CacheDir,
		SyncOnStart:   hot.SyncOnStart,
		KeepLastGood:  hot.KeepLastGood,
		PollInterval:  time.Duration(hot.PollIntervalSeconds) * time.Second,
		GitExecutable: "git",
	}
}

// newRouter preserves all legacy endpoints while optionally adding the read-only hot update mirror.
func newRouter(cfg *config.Config, storageManager *storage.Manager, hotManager *hotupdate.Manager, webDir string) *gin.Engine {
	router := gin.Default()
	router.StaticFS("/web", http.Dir(webDir))
	router.GET("/", func(context *gin.Context) {
		context.File(filepath.Join(webDir, "index.html"))
	})
	router.GET("/version.html", func(context *gin.Context) {
		context.File(filepath.Join(webDir, "version.html"))
	})

	configHandler := api.NewConfigHandler(cfg.Server.PatchServerURL, storageManager)
	versionHandler := api.NewVersionHandler(storageManager)
	downloadHandler := api.NewDownloadHandler(storageManager)
	uploadHandler := api.NewUploadHandler(storageManager, cfg.Storage.MaxUploadSizeMB)

	router.GET("/api/config", configHandler.GetConfig)
	router.GET("/api/version/latest", versionHandler.GetLatest)
	router.GET("/api/versions", versionHandler.GetAll)
	router.GET("/api/versions/:id", versionHandler.GetDetail)
	router.GET("/api/download/:version/*filepath", downloadHandler.Download)

	authGroup := router.Group("/api")
	authGroup.Use(auth.APIKeyMiddleware(cfg.Auth.APIKey))
	{
		authGroup.POST("/upload", uploadHandler.Upload)
		authGroup.DELETE("/versions/:id", versionHandler.Delete)
	}
	if cfg.HotUpdate.Enabled && hotManager != nil {
		hotupdate.RegisterRoutes(router, hotManager, cfg.Server.PublicBaseURL)
	}
	return router
}

// shutdownServer keeps manual Ctrl+C and process stop responsive without registering an OS service.
func shutdownServer(ctx context.Context, server *http.Server) {
	<-ctx.Done()
	shutdownContext, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	if err := server.Shutdown(shutdownContext); err != nil {
		log.Printf("HTTP shutdown completed with error: %v", err)
	}
}
