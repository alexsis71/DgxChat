# Спайк: запуск Win32-сборки DgxChat.exe на ARM64 (DGX) через Hangover (Wine 11 + FEX/Box64) в виртуальном экране.
# Каталог deb/ — содержимое hangover_<версия>_ubuntu2404_noble_arm64.tar (см. README.md).
FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
        xvfb xdotool imagemagick x11-utils x11-apps ca-certificates fonts-dejavu-core fonts-liberation \
        libgnutls30t64 winbind procps psmisc x11vnc novnc websockify fonts-dejavu fontconfig \
    && rm -rf /var/lib/apt/lists/*
COPY deb/*.deb /tmp/deb/
RUN apt-get update && apt-get install -y --no-install-recommends /tmp/deb/hangover-*.deb \
    && rm -rf /var/lib/apt/lists/* /tmp/deb
ENV WINEPREFIX=/wine WINEDEBUG=-all WINEDLLOVERRIDES="mscoree,mshtml=" DISPLAY=:99
COPY local.conf /etc/fonts/local.conf
RUN fc-cache -f
COPY run.sh /run.sh
RUN chmod +x /run.sh
ENTRYPOINT ["/run.sh"]
