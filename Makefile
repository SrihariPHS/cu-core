SWIFTFLAGS = -O -whole-module-optimization -swift-version 5
PREFIX ?= $(HOME)/.local
APPDIR ?= $(HOME)/Applications

all: build/cu-core build/cu

build/cu-core: main.swift
	@mkdir -p build
	swiftc $(SWIFTFLAGS) main.swift -o $@
	strip -x $@

build/cu: cu.c
	@mkdir -p build
	clang -O2 -Wall cu.c -o $@
	strip -x $@

app: build/cu-core
	rm -rf build/CuCore.app
	mkdir -p build/CuCore.app/Contents/MacOS
	cp build/cu-core build/CuCore.app/Contents/MacOS/cu-core
	cp Info.plist build/CuCore.app/Contents/Info.plist
	codesign -s - --force build/CuCore.app

install: app build/cu
	mkdir -p $(APPDIR) $(PREFIX)/bin
	rm -rf $(APPDIR)/CuCore.app
	cp -R build/CuCore.app $(APPDIR)/CuCore.app
	cp build/cu $(PREFIX)/bin/cu
	@echo "Installed. Add to Claude Code:  claude mcp add cu -- $(PREFIX)/bin/cu mcp"

clean:
	rm -rf build

.PHONY: all app install clean
