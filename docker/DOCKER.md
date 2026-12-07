# Бэкенд

Распакуй комплект в корень репозитория FastAPI, рядом с pyproject.toml и папкой app/. В pyproject.toml для асинхронного SQLAlchemy укажи `"sqlalchemy[asyncio]>=2.0.50"`.

Заполни .env этого репозитория по .env.docker.example. Если .env уже есть, дополни его. Для новой БД сгенерируй POSTGRES_PASSWORD командой `openssl rand -hex 32`. Для сохраняемой БД используй её текущий пароль. SELECTEL_API_KEY нужен только этому проекту.

Если PostgreSQL уже работал в прежнем общем Compose и нужно перенести диалоги, сначала в каталоге старого Compose выполни `docker volume ls` и найди фактическое имя тома pg_data. Выполни там `docker compose down` без флага -v перед подключением тома к новому Postgres. Укажи его точное имя в POSTGRES_VOLUME в .env бэкенда. По умолчанию будет создан том magnus_backend_pg_data. Эта настройка рассчитана на образ PostgreSQL 17, как в предыдущем комплекте.

Для тестирования по HTTP укажи в WS_ALLOWED_ORIGINS адрес страницы, например `http://localhost,http://192.168.1.50`, подставив локальный IP сервера. Для сайта друзей укажи `https://ТВОЙ_ПУБЛИЧНЫЙ_IP` без завершающего слеша и задай `AUTH_COOKIE_SECURE=true`. Приложение проверяет Origin браузера при подключении WebSocket.

Из корня этого репозитория:

```bash
docker compose up -d --build
docker compose ps
curl http://127.0.0.1:8000/health
```

FastAPI создаёт таблицы при старте. Ожидаемый ответ на запрос — `{"status":"ok"}`. При ошибке старта посмотри `docker compose logs --tail=80 backend db`. Uvicorn слушает 0.0.0.0:8000 в контейнере. Docker публикует API на 127.0.0.1:8000 сервера. Данные PostgreSQL хранятся в именованном томе. Для остановки выполни в этом же каталоге `docker compose down`.
