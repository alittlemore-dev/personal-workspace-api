#!/usr/bin/env bash
set -euo pipefail

sudo apt-get update
sudo apt-get install -y --no-install-recommends libjpeg-dev libwebp-dev zlib1g-dev
