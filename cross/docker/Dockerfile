# Everything needed to build cu for Linux and Windows, and to test the Linux one on a real (virtual) X11 desktop.
FROM debian:trixie-slim
ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8 PATH=/root/.cargo/bin:$PATH
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates curl gcc libc6-dev pkg-config make python3 python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-gtk-4.0 python3-pyatspi \
    xvfb openbox dbus dbus-x11 at-spi2-core x11-utils x11-apps xdotool wmctrl imagemagick tesseract-ocr procps \
    mousepad galculator thunar featherpad chromium firefox-esr xinput fonts-dejavu-core gcc-mingw-w64-x86-64 && rm -rf /var/lib/apt/lists/* && echo 'export CHROMIUM_FLAGS="$CHROMIUM_FLAGS --no-sandbox"' > /etc/chromium.d/container
RUN curl -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal --target x86_64-pc-windows-gnu
WORKDIR /repo/cross
