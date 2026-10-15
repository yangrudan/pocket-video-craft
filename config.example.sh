# Copy to config.local.sh and fill in your deployed service URLs.
# This file contains no authentication credentials.
export STUDIO_PORT=4188
export STUDIO_DATA_DIR="$HOME/.local/share/oiioii-local/data-20261014-comic"
export STUDIO_VLLM_URL="http://127.0.0.1:8002"
export STUDIO_VLLM_MODEL="qwen27b"
export STUDIO_IMAGE_URL="http://127.0.0.1:8010"
export STUDIO_COMFY_URL="http://127.0.0.1:8188"
export STUDIO_EDIT_URL="http://127.0.0.1:8190"
# Optional authentication: export STUDIO_VLLM_KEY="..."
