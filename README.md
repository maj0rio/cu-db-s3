# DocVault

Учебное хранилище PDF на MinIO. API сохраняет оригиналы и выдаёт подписанные ссылки. Воркер извлекает текст по событию создания объекта.

## Запуск

```bash
docker compose build helper
docker compose up -d minio cold worker api
docker compose run --rm helper setup
docker compose run --rm helper erasure
docker compose run --rm helper check all
```

Команда `setup` применяет настройки и добавляет демонстрационные файлы. Команда `reset` очищает данные основного MinIO в четырёх каталогах `drive1`–`drive4` и затем выполняет `setup`.

Swagger доступен по адресу <http://localhost:8000/docs>. Консоль MinIO находится по адресу <http://localhost:9001>. Локальный логин и пароль — `minioadmin`. Для запросов к API можно использовать заголовок `X-API-Key: user-12345`.

## Порядок демонстрации

1. Загрузить PDF в Swagger и найти исходный файл и TXT в бакете `docvault`. Показать правило событий командой `docker compose exec worker mc event list local/docvault`.
2. Вызвать `GET /api/v1/documents/{doc_id}/url` с ключом владельца и открыть ссылку. Повторить запрос с другим ключом.
3. Показать версии `contract.pdf`, ETag из десяти частей у `big.pdf`, правила Lifecycle и совпадение MD5 после замены диска.
4. Вызвать `POST /api/v1/analytics/rebuild` и открыть `analytics/<дата UTC>/audit_report.csv`.

Версия MinIO из задания возвращает `ParseSelectFailure` для `GROUP BY`. В адаптированной проверке S3 Select читает столбцы CSV, а Python группирует результаты и сверяет их с CSV. В таблице PDF описаны два правила Lifecycle. Оба применены. Исходные файлы архива сохранены в `original/hw5`.

В `evidence` лежат изображения вывода проверок по сценариям и полный лог итогового прогона.
