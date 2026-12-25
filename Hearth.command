#!/bin/zsh
# Double click to open Hearth in Terminal.
cd "${0:A:h}" || exit 1
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"
if ! command -v uv >/dev/null; then
  echo "Hearth needs uv. Install it with: brew install uv"
  read -r "?Press Return to close."
  exit 1
fi
if ! curl -s -m 2 http://127.0.0.1:11434/api/version >/dev/null; then
  echo "Starting Ollama..."
  open -ga Ollama 2>/dev/null
  for i in {1..20}; do curl -s -m 1 http://127.0.0.1:11434/api/version >/dev/null && break; sleep 0.5; done
fi
# The page keeps working after this window closes. Without it, chat here.
if uv run --quiet --frozen --no-dev ask dashboard; then
  echo "You can close this window."
  exit 0
fi
uv run --quiet --frozen --no-dev ask chat || read -r "?Hearth stopped with an error. Press Return to close."
