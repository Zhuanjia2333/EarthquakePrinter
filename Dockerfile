# 80mm 热敏小票打印机 · 各国官方地震实时播报终端
#
# 纯标准库实现，镜像里没有任何第三方包，体积很小（约 60 MB）。
# 容器内不带 Windows 打印驱动：请把打印机切成「网络 TCP」模式（默认 9100 端口）。
#
#   docker build -t earthquake-printer .
#   docker run -d --name eqprinter -p 8848:8848 \
#     -v "$PWD/data:/app/data" -v "$PWD/config.json:/app/config.json" \
#     --restart unless-stopped earthquake-printer

FROM python:3.12-slim

LABEL org.opencontainers.image.title="EarthquakePrinter" \
      org.opencontainers.image.description="80mm thermal receipt printer for official earthquake feeds" \
      org.opencontainers.image.licenses="MIT"

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONIOENCODING=utf-8 \
    TZ=Asia/Shanghai \
    EP_HOST=0.0.0.0 \
    EP_PORT=8848

WORKDIR /app

# 只用标准库，不需要 pip install
COPY main.py selftest.py smoketest.py ./
COPY dzs/ ./dzs/
COPY web/ ./web/
COPY templates/ ./templates/
COPY config.example.json ./config.example.json
COPY docker/entrypoint.sh /entrypoint.sh

RUN sed -i 's/\r$//' /entrypoint.sh \
    && chmod +x /entrypoint.sh \
    && mkdir -p /app/data /app/printouts

EXPOSE 8848
VOLUME ["/app/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8848/api/state', timeout=4).status==200 else 1)"

ENTRYPOINT ["/entrypoint.sh"]
CMD ["python", "main.py", "--no-browser"]
