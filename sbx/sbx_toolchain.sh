#!/usr/bin/env bash
# ============================================================
# 真寻 AI · mahiroaibot  |  官方仓库: https://github.com/lszyk26/mahiroaibot
# 本源码永久免费开源，禁止倒卖；如你是付费购买，请立即退款并举报卖家。
# ============================================================
# 沙箱工具箱补齐脚本（幂等）。全部装到 /share，容器重建不丢。
#   bash /opt/wbbot/sbx_toolchain.sh [组件...]
#   不带参数 = 全装
set -uo pipefail

SBX=${SBX:-wbsbx}
BIN=/share/bin
LIB=/share/pylibs
TMP=/workspace/_tc

say() { printf "\n\033[1m== %s ==\033[0m\n" "$*"; }
ok()  { printf "  OK   %s\n" "$*"; }
miss(){ printf "  SKIP %s\n" "$*"; }

dex() { docker exec "$SBX" bash -lc "$*"; }

dex "mkdir -p $BIN $LIB $TMP"

need() {
  local list="$1" n=0
  for c in $list; do
    if [ -n "$2" ] && [ "$c" = "$2" ]; then continue; fi
    n=$((n+1))
  done
  return 0
}

# ---------------------------------------------------------------- java / node
install_java() {
  say "java"
  if dex "command -v /share/jre17/bin/java >/dev/null 2>&1"; then ok "jre17 已在"; return; fi
  dex "cd $TMP && curl -sL -o jre.tgz 'https://github.com/adoptium/temurin17-binaries/releases/download/jdk-17.0.13%2B11/OpenJDK17U-jre_x64_linux_hotspot_17.0.13_11.tar.gz' && mkdir -p /share/jre17x && tar xzf jre.tgz -C /share/jre17x --strip-components=1 && mv /share/jre17x /share/jre17" \
    && ok "jre17" || miss "jre17"
}

install_node() {
  say "node"
  if dex "test -x /share/node/bin/node"; then ok "node 已在"; return; fi
  dex "cd $TMP && curl -sL -o node.tar.xz https://nodejs.org/dist/v20.18.1/node-v20.18.1-linux-x64.tar.xz && mkdir -p /share/node && tar xJf node.tar.xz -C /share/node --strip-components=1" \
    && ok "node 20" || miss "node"
}

# ---------------------------------------------------------------- android RE
install_jadx() {
  say "jadx"
  if dex "test -x $BIN/jadx"; then ok "jadx 已在"; return; fi
  dex "cd $TMP && curl -sL -o jadx.zip 'https://github.com/skylot/jadx/releases/download/v1.5.1/jadx-1.5.1.zip' && mkdir -p /share/jadx && unzip -oq jadx.zip -d /share/jadx && chmod +x /share/jadx/bin/jadx && ln -sf /share/jadx/bin/jadx $BIN/jadx" \
    && ok "jadx 1.5.1" || miss "jadx"
}

install_apktool() {
  say "apktool"
  if dex "test -f /share/apktool/apktool.jar"; then ok "apktool 已在"; return; fi
  dex "mkdir -p /share/apktool && cd /share/apktool && curl -sL -o apktool.jar 'https://github.com/iBotPeaches/Apktool/releases/download/v2.10.0/apktool_2.10.0.jar' && printf '%s\n' '#!/bin/sh' 'exec /share/jre17/bin/java -jar /share/apktool/apktool.jar \"\$@\"' > $BIN/apktool && chmod +x $BIN/apktool" \
    && ok "apktool 2.10.0" || miss "apktool"
}

install_dex2jar() {
  say "dex2jar"
  if dex "test -x $BIN/d2j-dex2jar"; then ok "dex2jar 已在"; return; fi
  dex "cd $TMP && curl -sL -o d2j.zip 'https://github.com/pxb1988/dex2jar/releases/download/v2.4/dex-tools-v2.4.zip' && mkdir -p /share/dex2jar && unzip -oq d2j.zip -d /share/dex2jar && chmod +x /share/dex2jar/*.sh && for f in /share/dex2jar/d2j-*.sh; do ln -sf \"\$f\" $BIN/\$(basename \"\$f\" .sh); done" \
    && ok "dex2jar 2.4" || miss "dex2jar"
}

install_platform_tools() {
  say "adb / aapt"
  if dex "test -x $BIN/adb"; then ok "adb 已在"; return; fi
  dex "cd $TMP && curl -sL -o pt.zip 'https://dl.google.com/android/repository/platform-tools-latest-linux.zip' && unzip -oq pt.zip -d /share && for f in /share/platform-tools/*; do ln -sf \"\$f\" $BIN/; done" \
    && ok "platform-tools" || miss "platform-tools"
}

install_frida() {
  say "frida-tools"
  if dex "PATH=/share/node/bin:\$PATH $LIB/../bin/frida >/dev/null 2>&1 || python3 -c 'import frida' 2>/dev/null"; then ok "frida 已在"; return; fi
  dex "pip3 install --break-system-packages -q --target /share/pylibs frida-tools 2>&1 | tail -3" \
    && ok "frida-tools" || miss "frida-tools"
}

# ---------------------------------------------------------------- web / misc
install_sqlmap() {
  say "sqlmap"
  if dex "test -f $BIN/sqlmap"; then ok "sqlmap 已在"; return; fi
  dex "cd /share && rm -rf sqlmap && git clone -q --depth 1 https://github.com/sqlmapproject/sqlmap.git && ln -sf /share/sqlmap/sqlmap.py $BIN/sqlmap && chmod +x /share/sqlmap/sqlmap.py" \
    && ok "sqlmap" || miss "sqlmap"
}

install_masscan_hydra() {
  say "masscan / hydra / whatweb"
  dex "export DEBIAN_FRONTEND=noninteractive; apt-get update -qq >/dev/null 2>&1; apt-get install -y -qq masscan hydra >/dev/null 2>&1; for b in masscan hydra; do p=\$(command -v \$b); [ -n \"\$p\" ] && ln -sf \$p $BIN/\$b; done" \
    && ok "masscan/hydra" || miss "masscan/hydra"
}

install_misc_py() {
  say "wafw00f / dirsearch"
  dex "pip3 install --break-system-packages -q --target /share/pylibs wafw00f dirsearch 2>&1 | tail -2" \
    && ok "wafw00f/dirsearch" || miss "wafw00f/dirsearch"
}

which_all() {
  echo
  echo "---------------- toolchain ----------------"
  dex "export PATH=$BIN:/share/node/bin:/share/jre17/bin:/share/sqlmap:/share/pylibs/bin:\$PATH; for b in python3 node java jadx apktool adb aapt d2j-dex2jar frida frida-ps mitmdump nmap masscan ffuf nuclei sqlmap subfinder httpx hydra wafw00f whatweb gobuster dirsearch strings readelf objdump r2 gdb; do p=\$(command -v \$b 2>/dev/null); if [ -n \"\$p\" ]; then printf 'OK   %-14s %s\n' \$b \$p; else printf 'MISS %-14s\n' \$b; fi; done"
}

want="${*:-all}"
case " $want " in
  *" all "*) install_java; install_node; install_jadx; install_apktool; install_dex2jar; install_platform_tools; install_frida; install_sqlmap; install_masscan_hydra; install_misc_py ;;
  *) for w in $want; do case $w in
       java) install_java;; node) install_node;; jadx) install_jadx;; apktool) install_apktool;;
       dex2jar) install_dex2jar;; adb) install_platform_tools;; frida) install_frida;;
       sqlmap) install_sqlmap;; web) install_masscan_hydra; install_misc_py;; *) echo "unknown: $w";;
     esac; done ;;
esac
which_all
echo
echo "DONE"
