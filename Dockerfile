# Образ продукта для ghcr.io: ставится из PyPI, как у пользователя.
#
# Локальная воспроизводимая сборка без сети — `Dockerfile.wheels`
# (см. `make docker-context docker-build`).
FROM python:3.13-slim

# Версия продукта; CI передаёт её из тега (0.39.0).
ARG VERSION

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN test -n "$VERSION" || (echo "нужен --build-arg VERSION=x.y.z" >&2; exit 2)

# PyPI отдаёт новую версию не мгновенно: сборка сразу после публикации
# должна подождать индекс, а не падать.
RUN set -eux; \
    for attempt in 1 2 3 4 5 6; do \
        if pip install --no-cache-dir "agoralar==$VERSION"; then break; fi; \
        test "$attempt" -lt 6 || exit 1; \
        sleep 20; \
    done; \
    pip show agoralar

# Непривилегированный пользователь; данные — в его томе /data.
RUN useradd --create-home --uid 10001 agoralar \
    && mkdir -p /data \
    && chown agoralar:agoralar /data
USER agoralar

# Токен — из окружения (AGORALAR_TOKEN); без него контейнер не поднимется
# на 0.0.0.0 (CLI отказывает — fail closed).
VOLUME ["/data"]
EXPOSE 8000

# --store/--data — глобальные опции, поэтому идут до подкоманды.
CMD ["agoralar", "--store", "json", "--data", "/data/vault.json", \
     "serve", "--host", "0.0.0.0", "--port", "8000"]
