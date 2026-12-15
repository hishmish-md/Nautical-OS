PREFIX ?= /usr
CARGO ?= cargo
CARGO_FLAGS ?= --locked --release
CARGO_TARGET_DIR ?= target
BINARY ?= $(CARGO_TARGET_DIR)/release/nautical-host
export CARGO_TARGET_DIR

.PHONY: all build test install stage
all: build

build:
	$(CARGO) build $(CARGO_FLAGS)

test:
	$(CARGO) test $(CARGO_FLAGS)

install: build

install stage:
	install -Dm755 "$(BINARY)" "$(DESTDIR)$(PREFIX)/bin/nautical-host"
	install -Dm644 packaging/org.nautical.Host.desktop "$(DESTDIR)$(PREFIX)/share/applications/org.nautical.Host.desktop"
	install -Dm644 packaging/org.nautical.Host.svg "$(DESTDIR)$(PREFIX)/share/icons/hicolor/scalable/apps/org.nautical.Host.svg"
	install -Dm644 README.md "$(DESTDIR)$(PREFIX)/share/doc/nautical-host/README.md"
