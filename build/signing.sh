#!/usr/bin/env bash
# Source after vars.sh. The private key stays outside both system images.
SIGN_HOME="$WORK/private/signing"
KEYRING="$WORK/keyring"
sign_gpg() {
    gpg --homedir "$SIGN_HOME" --batch --yes --no-auto-key-retrieve "$@"
}
sign_init() {
    install -dm700 "$WORK/private" "$SIGN_HOME"
    install -dm755 "$KEYRING"
    if ! sign_gpg --list-secret-keys --with-colons 2>/dev/null | grep -q '^sec:'; then
        sign_gpg --pinentry-mode loopback --passphrase '' --quick-generate-key \
            'Nautical local builder <build@nautical.invalid>' ed25519 sign 2y
    fi
    KEY="$(sign_gpg --list-secret-keys --with-colons | awk -F: '$1=="fpr" && !seen++ { print $10 }')"
    [[ "$KEY" =~ ^[A-F0-9]{40}$ ]]
    sign_gpg --output "$KEYRING/nautical.gpg" --export "$KEY"
    sign_gpg --armor --output "$WORK/nautical-builder.asc" --export "$KEY"
    printf '%s:4:\n' "$KEY" > "$KEYRING/nautical-trusted"
    : > "$KEYRING/nautical-revoked"
    printf '%s\n' "$KEY" > "$WORK/signing-fingerprint.txt"
}
sign_file() {
    sign_gpg -u "$KEY" --output "$1.sig" --detach-sign "$1"
    sign_gpg --verify "$1.sig" "$1"
}
