macOS localpatchserver runtime

1. Extract this directory to /Users/xieliujian/spacetime_localpatchserver_runtime
   or another writable directory outside the Git source repository.
2. Make the launcher executable once if needed:
     chmod +x start_localpatchserver.command patchserver-darwin-*
3. Run start_localpatchserver.command by double-clicking it in Finder or from
   Terminal inside this directory.
4. Close the window or press Ctrl+C to stop the service.

The launcher selects patchserver-darwin-arm64 on Apple Silicon and
patchserver-darwin-amd64 on Intel Macs.

config.yaml uses public_base_url: auto. A client requesting the entry through
the Mac mini's LAN address therefore receives that same Mac mini address,
independent of the Windows instance.

Client verification URLs:
  http://<mac-mini-lan-ip>:8090/api/hotupdate/status
  http://<mac-mini-lan-ip>:8090/hotupdate/android/entry.json

The service requires Git in PATH to fetch the configured CDN repository.
Allow TCP port 8090 in the macOS firewall for devices on the LAN.
The runtime build generated a random per-package auth.api_key for the legacy
management API. Treat config.yaml as a local secret and do not redistribute it.
