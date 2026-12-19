#!/bin/bash
set -euo pipefail
# Pinned official binary and SHA256 published in the GitHub release asset metadata.
root="$(mktemp -d)"
trap 'rm -rf "$root"' EXIT
archive="$root/mcp-publisher.tar.gz"
curl --fail --silent --show-error --location --retry 3 'https://github.com/modelcontextprotocol/registry/releases/download/v1.7.9/mcp-publisher_linux_amd64.tar.gz' --output "$archive"
printf '%s  %s\n' 'ab128162b0616090b47cf245afe0a23f3ef08936fdce19074f5ba0a4469281ac' "$archive" | sha256sum --check
tar -xzf "$archive" -C "$root" mcp-publisher
install -m 0755 "$root/mcp-publisher" "$RUNNER_TEMP/mcp-publisher"
