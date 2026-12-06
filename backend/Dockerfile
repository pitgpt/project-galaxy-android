FROM python:3.11-slim AS sqlite-builder

RUN apt-get update \
    && apt-get install -y --no-install-recommends gcc libc6-dev \
    && rm -rf /var/lib/apt/lists/*

# Pin the released SQLite source and its published SHA3-256 checksum.
WORKDIR /tmp/sqlite
RUN python -c 'from hashlib import sha3_256; from pathlib import Path; from urllib.request import urlopen; data = urlopen("https://sqlite.org/2026/sqlite-autoconf-3540100.tar.gz", timeout=45).read(); assert sha3_256(data).hexdigest() == "b6ced585c750916b1052667239a12c25a7ff34e7f06e1e6e01ecb0427657d9c4"; Path("sqlite.tar.gz").write_bytes(data)' \
    && tar -xzf sqlite.tar.gz --strip-components=1 sqlite-autoconf-3540100/sqlite3.c \
    && cc -O2 -fPIC -shared -pthread -Wl,-soname,libsqlite3.so.0 \
        -DSQLITE_ENABLE_COLUMN_METADATA -DSQLITE_ENABLE_DBSTAT_VTAB \
        -DSQLITE_ENABLE_FTS4 -DSQLITE_ENABLE_FTS5 -DSQLITE_ENABLE_RTREE \
        -DSQLITE_ENABLE_MATH_FUNCTIONS -DSQLITE_ENABLE_UNLOCK_NOTIFY -DSQLITE_SECURE_DELETE \
        -o libsqlite3.so.0 sqlite3.c -ldl -lm

FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /srv/galaxy
COPY --from=sqlite-builder /tmp/sqlite/libsqlite3.so.0 /usr/local/lib/
RUN ldconfig \
    && python -c 'import sqlite3; assert sqlite3.sqlite_version == "3.54.1", sqlite3.sqlite_version; print("SQLite " + sqlite3.sqlite_version)'

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --system --uid 10001 --create-home galaxy \
    && install -d -o galaxy -g galaxy -m 0700 /var/lib/galaxy/lila
COPY galaxy_backend ./galaxy_backend
USER 10001:10001

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"
CMD ["uvicorn", "galaxy_backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
