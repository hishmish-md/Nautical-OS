#!/usr/bin/env bash
# Package an existing, previously verified private export in its own profile.
set -euo pipefail
source "$(dirname "$0")/vars.sh"
source "$SRC/build/signing.sh"
sign_init
profile=${1:?Pass light or full}
[[ $profile == light || $profile == full ]]
source_dir="$(realpath -e "${2:?Pass verified Hugging Face directory}")"
gguf="$(realpath -e "${3:?Pass matching GGUF}")"
license="$(realpath -e "${4:?Pass upstream license file}")"
test -s "$license"
test -s "$source_dir/nautical-model.json"
test -s "$source_dir/config.json"
test -s "$source_dir/tokenizer.json"
[[ -f $gguf && $(head -c 4 "$gguf") == GGUF ]]
if [[ -f "$source_dir/SHA256SUMS" ]]; then
    (cd "$source_dir" && sha256sum --strict --check SHA256SUMS)
elif [[ "$(jq -r '.fine_tuned == false' "$source_dir/nautical-model.json")" != true ]]; then
    echo "Missing verified training export" >&2; exit 1
fi
job=$(mktemp -d "$WORK/$profile.XXXXXX")
install -dm755 "$job/$profile"
# Never bundle code, writable logs, optimizer state, or pickle checkpoints.
for data in "$source_dir"/*; do
    [[ -f $data && ! -L $data ]] || exit 1
    filename="${data##*/}"
    case "$filename" in
        config.json|generation_config.json|added_tokens.json|chat_template.jinja|merges.txt|nautical-model.json|special_tokens_map.json|tokenizer.json|tokenizer_config.json|vocab.json|model.safetensors.index.json|model.safetensors|model-?????-of-?????.safetensors)
            cp --reflink=auto "$data" "$job/$profile/"
            chmod 644 "$job/$profile/$filename"
            ;;
        SHA256SUMS|LICENSE) ;;
        *) echo "Unexpected model file $filename" >&2; exit 1 ;;
    esac
done
install -m644 "$license" "$job/$profile/LICENSE"
# The private export uses a nested training profile. Keep that record intact
# inside the installed metadata and expose a stable, typed runtime interface.
metadata="$job/$profile/nautical-model.json"
jq -e --arg role "$profile" --arg version "$V" '
  if (.profile.id | type) != "string" then error("Missing base model ID")
  elif .fine_tuned != false and ((.code | type) != "string" or (.data | type) != "string")
  then error("Training code and dataset hashes are required")
  else {
    profile:$role, version:$version, base_model:.profile.id, fine_tuned:(.fine_tuned != false),
    provider:.provider, precision:.precision, export_metadata:.
  } end
' "$metadata" > "$metadata.new"
mv "$metadata.new" "$metadata"
# Link only private regular assets on the same filesystem. Never modify the
# source export and never rely on either model referencing the other.
if [[ $(stat -c '%d:%u:%a' "$gguf") == "$(stat -c %d "$job"):0:644" ]]; then
    ln "$gguf" "$job/$profile.gguf"
else
    install -m644 "$gguf" "$job/$profile.gguf"
fi
(
    cd "$job"
    sha256sum "$profile.gguf" > "$profile/nautical-gguf.sha256"
    cd "$job/$profile"
    test "$(find . -type f -name '*.safetensors' | wc -l)" -gt 0
    sha256sum -- * > .sums
    mv .sums SHA256SUMS
    cd ..
    # The installation manifest covers all files, including inner hash lists.
    find "$profile" "$profile.gguf" -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > "$profile.sha256"
    sign_file "$profile.sha256"
)
mkdir -p "$PAYLOAD/models" "$PAYLOAD/notices"
install -m644 "$license" "$PAYLOAD/notices/$profile-LICENSE"
if [[ -d "$PAYLOAD/models/$profile" ]]; then
    mv -- "$PAYLOAD/models/$profile" "$job/previous"
fi
mv -- "$job/$profile" "$PAYLOAD/models/"
for f in "$job/$profile".*; do
    # A repeat build can share its GGUF inode with the existing export.
    [[ "$f" -ef "$PAYLOAD/models/${f##*/}" ]] || mv -f "$f" "$PAYLOAD/models/"
done
du -sh "$PAYLOAD/models/$profile" "$PAYLOAD/models/$profile.gguf"
