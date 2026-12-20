#!/bin/sh
set -eu

cd "$(dirname "$0")"

case "$(uname -m)" in
  arm64)
    SERVER_BINARY="patchserver-darwin-arm64"
    ;;
  x86_64)
    SERVER_BINARY="patchserver-darwin-amd64"
    ;;
  *)
    echo "Unsupported macOS architecture: $(uname -m)" >&2
    exit 1
    ;;
esac

if [ ! -x "./${SERVER_BINARY}" ]; then
  chmod +x "./${SERVER_BINARY}" 2>/dev/null || true
fi
if [ ! -x "./${SERVER_BINARY}" ]; then
  echo "Missing executable ${SERVER_BINARY}. Build or extract the runtime package again." >&2
  exit 1
fi

echo "Starting local patch server on port 8090."
echo "Clients use this Mac mini's LAN address; close this window or press Ctrl+C to stop."
exec "./${SERVER_BINARY}" -config "./config.yaml"
