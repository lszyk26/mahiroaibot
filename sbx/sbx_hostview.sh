#!/bin/bash
# ============================================================
# 真寻 AI · mahiroaibot  |  官方仓库: https://github.com/lszyk26/mahiroaibot
# 本源码永久免费开源，禁止倒卖；如你是付费购买，请立即退款并举报卖家。
# ============================================================
# 给沙箱容器看的「宿主只读快照」：只读文本，容器内挂 /share/host
set -u
OUT=/opt/wbbot/sandbox/share/host
mkdir -p "$OUT"
g() { mv -f "$OUT/.${1%.txt}.tmp" "$OUT/$1"; }

{
  echo "# host snapshot  $(date -Is)  ($(hostname))"
  echo "## uptime"; uptime
  echo; echo "## listen  (proto  local:port  process)"
  ss -tulnpH 2>/dev/null | awk '{print $1"\t"$5"\t"$7}' | sed 's/users:(("//; s/",.*//' | sort -u
  echo; echo "## listen-ports"
  ss -tulnpH 2>/dev/null | awk -F'[: ]+' '{print $6}' | sort -n -u | tr '\n' ' '; echo
} > "$OUT/.net.tmp" 2>/dev/null; g net.txt

{
  echo "# $(date -Is)"
  echo "## free"; free -h
  echo; echo "## df"; df -hT | grep -vE "tmpfs|overlay|loop"
  echo; echo "## load"; cat /proc/loadavg
} > "$OUT/.sys.tmp" 2>/dev/null; g sys.txt

{
  echo "# $(date -Is)"
  docker ps --format '{{.Names}}\t{{.Image}}\t{{.Status}}' 2>/dev/null
} > "$OUT/.docker.tmp" 2>/dev/null; g docker.txt

{
  echo "# $(date -Is)"
  echo "## failed units"; systemctl --failed --no-legend --no-pager 2>/dev/null | head -20
  echo; echo "## key units"
  for u in nginx docker sshd wbbot hexstrike wbbot-sbx-net fail2ban; do
    printf "%-16s %s\n" "$u" "$(systemctl is-active $u 2>/dev/null)"
  done
  echo; echo "## fail2ban banned"; fail2ban-client status rt-block 2>/dev/null | grep "Banned IP"
} > "$OUT/.svc.tmp" 2>/dev/null; g svc.txt

{
  echo "# $(date -Is)"
  ps -eo pid,etime,%cpu,%mem,cmd --sort=-%cpu 2>/dev/null | head -16
} > "$OUT/.proc.tmp" 2>/dev/null; g proc.txt

cat > "$OUT/README.txt" <<'TXT'
这是宿主机的只读快照，每 30 秒刷新一次。
- net.txt    宿主真实监听端口与进程（这里的 127.0.0.1 才是宿主的 127.0.0.1）
- sys.txt    内存/磁盘/负载
- docker.txt 运行中的容器
- svc.txt    关键服务状态 + fail2ban 封禁列表
- proc.txt   宿主编排进程 TOP15

你在的容器 wbsbx 是隔离环境：容器内 ss/nmap 看到的 127.0.0.1 只是容器自己，
不代表宿主。要回答「服务器开了哪些端口」这类问题，以本目录 net.txt 为准，
或用 nmap_scan 工具（该工具跑在宿主侧）。
TXT
echo OK
