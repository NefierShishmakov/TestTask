FROM python:3.12-slim

# 1. Устанавливаем системные зависимости в самом начале (слой закэшируется)
# Добавлен curl для работы healthcheck
RUN apt-get update \
  && apt-get install -y --no-install-recommends tini curl \
  && rm -rf /var/lib/apt/lists/*

# 2. Создаем пользователя заранее
RUN addgroup --system appgroup \
  && adduser --system --ingroup appgroup appuser

# Копируем uv
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

WORKDIR /app

# Сразу добавляем .venv в PATH
ENV PYTHONUNBUFFERED=1 \
  UV_COMPILE_BYTECODE=1 \
  UV_LINK_MODE=copy \
  PATH="/app/.venv/bin:$PATH"

# 3. Копируем файлы для зависимостей
COPY pyproject.toml uv.lock ./

# Устанавливаем зависимости (от root). Папка .venv будет принадлежать root, 
# но это безопасно, так как приложению нужно только чтение из нее.
RUN --mount=type=cache,target=/root/.cache/uv \
  uv sync --frozen --no-install-project --no-dev

# 4. Копируем код приложения, сразу назначая нужного владельца! 
# Это заменяет тяжелую команду `chown -R`
COPY --chown=appuser:appgroup . .

# Доустанавливаем сам проект
RUN --mount=type=cache,target=/root/.cache/uv \
  uv sync --frozen --no-dev

# 5. Переключаемся на безопасного пользователя
USER appuser

# 6. Healthcheck через curl (ожидает эндпоинт /health в приложении)
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD curl -f http://localhost:5000/health || exit 1

ENTRYPOINT ["/usr/bin/tini", "--"]

CMD ["python", "app.py"]