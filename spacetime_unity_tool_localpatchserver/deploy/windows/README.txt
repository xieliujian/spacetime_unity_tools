Windows localpatchserver runtime

1. Keep this directory outside the Git source repository.
2. Double-click start_localpatchserver.bat, or run:
     patchserver-windows-amd64.exe -config config.yaml
3. Close the window or press Ctrl+C to stop the service.

The checked-in Windows config listens on 0.0.0.0:8090 and publishes
http://192.168.5.62:8090. Change config.yaml before deployment if this
machine's LAN address differs.

Client verification URLs:
  http://192.168.5.62:8090/api/hotupdate/status
  http://192.168.5.62:8090/hotupdate/android/entry.json

The service requires Git in PATH to fetch the configured CDN repository.
Allow TCP port 8090 through Windows Firewall for devices on the LAN.
The runtime build generated a random per-package auth.api_key for the legacy
management API. Treat config.yaml as a local secret and do not redistribute it.
