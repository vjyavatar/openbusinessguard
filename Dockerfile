FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY obg ./obg
RUN pip install --no-cache-dir .
RUN useradd --create-home --uid 10001 obg && mkdir /data && chown obg:obg /data
USER 10001
WORKDIR /data
ENTRYPOINT ["openbusinessguard"]
