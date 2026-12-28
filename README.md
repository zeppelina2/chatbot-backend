# Локальная установка

Если вы собираетесь использовать Ollama и локально устанавливать модель,
то приложение получится запустить только на linux-подобных системах. Возможно, на MacOS тоже, но это не точно.
Если будете пользоваться внешним провайдером Selectel, то можно попробовать запустить на windows или MacOS.

## Создание базы postgreSQL в докер контейнере

Подробная инструкция установки docker на Ubuntu с официального сайта:
https://docs.docker.com/engine/install/ubuntu/

Далее надо добавить пользователя в группу docker, это нужно, чтобы докер запускался без sudo.
Инструкция: https://docs.docker.com/engine/install/linux-postinstall/
Затем нужно перезапустить комп (если не перезапускать, то может не сработать регистрация пользователя).

Вот так через docker создается база postgreSQL

>docker run -d \
>--name postgresbotdb \
>-e POSTGRES_USER=login \
>-e POSTGRES_PASSWORD=password \
>-e POSTGRES_DB=message_bot \
>-p 5432:5432 \
>postgres
здесь:
postgresbotdb - название контейнера,
message_bot - название базы,
postgres - название пакета, который должен скачать докер, если такой еще не установлен
в POSTGRES_USER пишем логин, под которым будем логиниться при подключении к бд
в POSTGRES_PASSWORD - пароль

### Создать пользователя с ролью admin
Команда создает нового пользователя с ролью admin
UPDATE users
SET role = 'admin'
WHERE username = 'твой_логин';


## Переменные окружения
Воспользуйтесь файлом .env.example. На его основе создайте .env следующим образом.

1) В переменную DATABASE_URL пропишите данные подключения к БД, созданной на предыдущем шаге:
DATABASE_URL=postgresql+asyncpg://login:password@localhost:5432/db_name

2) Добавьте SELECTEL_API_KEY, если планируете использовать Selectel.

3) Пропишите доступные для websocket пути в переменную WS_ALLOWED_ORIGINS.
Пример. WS_ALLOWED_ORIGINS=http://localhost:9000,http://localhost,http://192.168.1.61
Здесь http://192.168.1.61 - это ip во внутренней сети.

## Заполните файл config

Локально можно запустить оба провайдера, как Ollama, так и Selectel.

### Ollama
Ollama разворачивается локально, если есть достаточно vram.
Пропишите следующие переменные
OLLAMA_URL=http://localhost:11434 - можно оставить, как есть
OLLAMA_MODEL=qwen3.8:27b - выберите установленную у вас локально через ollama модель
OLLAMA_TIMEOUT=120 - можно оставить, как есть

### Selectel
Если нет возможности запустить модель локально, то воспользуйтесь провайдером Selectel.
Для Selectel нужно создать аккаунт и завести router.
Для router дадут ключ, который нужно будет прописать в .env в переменной SELECTEL_API_KEY.
Пропишите следующие переменные:
SELECTEL_URL=https://api.selectel.ru/aig/v1 - 
SELECTEL_MODEL=qwen/qwen3.8-27b - выберите доступную модель (мне нравится qwen)
SELECTEL_API_KEY=... - здесь ваш секретный ключ Selectel, который выдается при создании router

