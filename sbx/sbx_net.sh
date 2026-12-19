#!/bin/bash
# ============================================================
# 真寻 AI · mahiroaibot  |  官方仓库: https://github.com/lszyk26/mahiroaibot
# 本源码永久免费开源，禁止倒卖；如你是付费购买，请立即退款并举报卖家。
# ============================================================
# 沙箱网络隔离：容器只能出公网，碰不到宿主任何地址、也碰不到其它 docker 网段
set -u
iptables -C DOCKER-USER -s 172.17.0.0/16 -d 172.16.0.0/12 -j DROP 2>/dev/null \
  || iptables -I DOCKER-USER 1 -s 172.17.0.0/16 -d 172.16.0.0/12 -j DROP
iptables -C INPUT -i docker0 -j DROP 2>/dev/null \
  || iptables -I INPUT 1 -i docker0 -j DROP
echo "sbx net rules ok"
iptables -S DOCKER-USER | head -3
iptables -S INPUT | head -3
