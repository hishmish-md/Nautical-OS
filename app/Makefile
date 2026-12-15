# Arch source builds and pre-built release staging use the same install layout.
PREFIX ?= /usr
SYSCONFDIR ?= /etc
CARGO ?= cargo
CARGO_TARGET_DIR ?= target
BIN := $(CARGO_TARGET_DIR)/release
export CARGO_TARGET_DIR

.PHONY: all build test install stage

all: build

build:
	$(CARGO) build --release --locked

test:
	$(CARGO) test --release --locked

install: build

install stage:
	install -Dm755 "$(BIN)/nautical-ui" "$(DESTDIR)$(PREFIX)/bin/nautical-ui"
	install -Dm755 "$(BIN)/nautical-voice" "$(DESTDIR)$(PREFIX)/bin/nautical-voice"
	install -Dm644 packaging/org.nautical.Assistant.desktop "$(DESTDIR)$(PREFIX)/share/applications/org.nautical.Assistant.desktop"
	install -Dm644 packaging/org.nautical.Assistant.svg "$(DESTDIR)$(PREFIX)/share/icons/hicolor/scalable/apps/org.nautical.Assistant.svg"
	install -Dm644 packaging/nautical-welcome.desktop "$(DESTDIR)$(SYSCONFDIR)/xdg/autostart/nautical-welcome.desktop"
	install -Dm644 README.md "$(DESTDIR)$(PREFIX)/share/doc/nautical-ui/README.md"
