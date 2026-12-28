#!/bin/zsh
set -eu
cd "${0:A:h}"
export PATH="$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
exec python3 amaro.py reader --pick --ko
