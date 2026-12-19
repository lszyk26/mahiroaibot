# ============================================================
# 真寻 AI · mahiroaibot  |  官方仓库: https://github.com/lszyk26/mahiroaibot
# 本源码永久免费开源，禁止倒卖；如你是付费购买，请立即退款并举报卖家。
# ============================================================
FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends \
      bash ca-certificates curl wget git python3 python3-pip jq unzip zip xz-utils \
      nmap netcat-openbsd dnsutils whois iproute2 iputils-ping traceroute mtr-tiny \
      openssh-client file less vim-tiny procps tcpdump socat xxd binutils \
      gcc libc6-dev make pkg-config libssl-dev \
    && apt-get clean && rm -rf /var/lib/apt/lists/* /tmp/* /var/tmp/*
RUN printf 'set -o vi\nPS1="sbx:\\w\\$ "\n' > /etc/profile.d/sbx.sh
WORKDIR /workspace
CMD ["sleep", "infinity"]
