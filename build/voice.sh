#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/vars.sh"
mkdir -p "$ASSETS"
cd "$ASSETS"
curl -fLsS --retry 4 -o ggml-base.en.bin.part https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.en.bin
echo 'a03779c86df3323075f5e796cb2ce5029f00ec8869eee3fdfb897afe36c6d002  ggml-base.en.bin.part' | sha256sum -c -
mv ggml-base.en.bin.part ggml-base.en.bin
curl -fLsS --retry 4 -o WHISPER-LICENSE.part https://raw.githubusercontent.com/openai/whisper/main/LICENSE
echo 'b5d65a59060e68c4ff940e1eddfa6f94b2d68fdf58ed7f4dd57721c997e35e9d  WHISPER-LICENSE.part' | sha256sum -c -
mv WHISPER-LICENSE.part WHISPER-LICENSE
