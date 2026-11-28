#!/bin/sh
# 容器入口：首次运行生成 config.json，避免挂载目录为空时程序找不到配置。
set -e

cd /app

# 挂载了不存在的 ./config.json 时，Docker 会建出一个空目录，这里帮它让位
if [ -d /app/config.json ]; then
  rmdir /app/config.json 2>/dev/null || true
fi

if [ ! -f /app/config.json ]; then
  if [ -f /app/config.example.json ]; then
    cp /app/config.example.json /app/config.json
    echo "[entrypoint] 已生成默认 config.json（打印机默认 tcp 192.168.1.100:9100，请在网页「打印机」页改成你的实际地址）"
  fi
fi

mkdir -p /app/data /app/printouts

exec "$@"
