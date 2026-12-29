# The oldest macOS that is meant to work, as Info.plist says.
MACOS = 13.0
SWIFTFLAGS = -O -whole-module-optimization -swift-version 5 -target $(shell uname -m)-apple-macos$(strip $(MACOS))
PREFIX ?= $(HOME)/.local
APPDIR ?= $(HOME)/Applications

# macOS ties Accessibility to the signature. Without a certificate every build counts as a new app that has to be allowed
# again. With a code signing certificate of this name in the keychain (README, Install) the permission stays.
CERT ?= CuCore Local Signing
FIND_CERT = security find-identity -p codesigning | awk '/"$(CERT)"/{print $$2; exit}'

all: build/cu-core build/cu

SOURCES = $(wildcard mac/*.swift)

build/cu-core: $(SOURCES)
	@mkdir -p build
	swiftc $(SWIFTFLAGS) $(SOURCES) -o $@
	strip -x $@

build/cu: cu.c
	@mkdir -p build
	clang -O2 -Wall -mmacosx-version-min=$(strip $(MACOS)) cu.c -o $@
	strip -x $@

app: build/cu-core
	rm -rf build/CuCore.app
	mkdir -p build/CuCore.app/Contents/MacOS
	cp build/cu-core build/CuCore.app/Contents/MacOS/cu-core
	cp Info.plist build/CuCore.app/Contents/Info.plist
	codesign -s "$(or $(shell $(FIND_CERT)),-)" --force build/CuCore.app

install: app build/cu
	mkdir -p $(APPDIR) $(PREFIX)/bin
	rm -rf $(APPDIR)/CuCore.app
	cp -R build/CuCore.app $(APPDIR)/CuCore.app
	cp build/cu $(PREFIX)/bin/cu.new && mv -f $(PREFIX)/bin/cu.new $(PREFIX)/bin/cu   # agents may be running the old one
	-pkill -f '^$(APPDIR)/CuCore.app/Contents/MacOS/cu-core$$'   # the next call starts the new one
	@echo "Installed. Add to Claude Code:  claude mcp add cu -- $(PREFIX)/bin/cu mcp"

# Needs a Mac whose terminal has Accessibility and Screen Recording. Starts its own daemon next to an installed one,
# and works only in its own two apps, in its own folder, and in Calculator and Finder.
export CU_SOCK ?= $(HOME)/.cu/test.sock
test: all
	sh tests/fixture/build.sh && sh tests/strange/build.sh && sh tests/behind/build.sh && sh tests/textedit.sh
	build/cu-core & pid=$$!; sleep 1; for t in client fixture host background panels strange agents web clicks behind stops; do python3 tests/$$t.py || bad=1; done; kill $$pid; test -z "$$bad"

# Windows and pages made up from a seed. SEED=n makes others, PAGES=n more of them.
SEED ?= 1000
PAGES ?= 6
fuzz: all
	build/cu-core & pid=$$!; sleep 1; for look in chrome webkit swiftui appkit; do sh tests/fuzz/mac.sh $$look --seed $(SEED) --pages $(PAGES) || bad=1; done; kill $$pid; test -z "$$bad"

# Linux and Windows builds and the Linux tests, in a container.
cross:
	docker build -t cu-cross cross/docker
	docker run --rm --init -v "$(CURDIR)":/repo cu-cross sh -c 'export CU=/repo/cross/target/release/cu; cargo test --release && cargo build --release && cargo build --release --target x86_64-pc-windows-gnu \
		&& for t in "gtk.py" "gtk.py gtk4" tree.py agents.py "web.py chromium" "web.py firefox-esr"; do $$CU --space -- python3 tests/$$t || exit 1; done'

clean:
	rm -rf build

.PHONY: all app install test fuzz cross clean
