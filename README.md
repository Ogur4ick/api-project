# Сервис бронирования переговорных

HTTP API, через которое сотрудники находят свободные переговорные, бронируют их, подтверждают и отменяют брони. Главное свойство — гонку за один и тот же слот выигрывает ровно один человек, и это гарантируется не кодом приложения, а ограничением PostgreSQL: пересечение интервалов одной переговорной физически невозможно записать в таблицу.

Проект написан под **Python 3.10**. Контракт ядра API описан в [openapi.yaml](openapi.yaml), принятые решения и компромиссы — в [DECISIONS.md](DECISIONS.md). Дополнительно реализовано расширение **«Повторяющиеся брони»**: серия встреч по недельному расписанию — например, каждый вторник в 10:00 до конца квартала.

## Возможности

- Аутентификация по логину и паролю с JWT (HS256), пароли — PBKDF2-HMAC-SHA256.
- Переговорные: список с фильтром по активности, карточка, создание (только администратор).
- Свободные интервалы на дату: занятые брони вычитаются из рабочего дня, соседние окна склеиваются.
- Брони: создание с обязательным `Idempotency-Key`, список с фильтрами, сортировкой и пагинацией, карточка, подтверждение и отмена владельцем.
- Правила домена: полуоткрытые интервалы, кратность 15 минутам в часовом поясе приложения, длительность от 15 минут до 8 часов, лимит 5 активных броней, запрет бронировать неактивную переговорную и выходной день.
- Производственный календарь как внешний HTTP-сервис: таймауты, повторы с экспоненциальной задержкой, кэш успешных ответов и запасное правило по дню недели с признаком `calendar_data_stale`.
- Повторяющиеся брони: серия создаётся одним запросом по правилу «день недели + время + до какой даты», каждое вхождение — обычная бронь, видимая в `GET /bookings`.
- Фоновая задача отменяет неподтверждённые брони через 15 минут и не мешает останавливать приложение.
- Единый формат ошибок с машинным `code`, `details` по полям и `request_id` в каждом ответе.

## Стек

| Компонент | Версия |
|---|---|
| Python | 3.10 |
| FastAPI | 0.115.x |
| SQLAlchemy (async, 2.0 style) | 2.0.36+ |
| asyncpg | 0.30+ |
| Alembic | 1.14+ |
| Pydantic / pydantic-settings | 2.9+ / 2.6+ |
| httpx | 0.27+ |
| PyJWT | 2.9+ |
| PostgreSQL | 14+ (нужен `btree_gist` из `contrib`) |
| pytest, pytest-asyncio, ruff | 8.x, 0.24+, 0.9+ |

## Архитектура

```
HTTP ──► routers/ ──► services/ ──► repositories/ ──► PostgreSQL
             │            │
             │            ├── clients/calendar.py    производственный календарь
             │            └── domain/intervals.py     арифметика интервалов
             └── schemas/                             модели запроса и ответа
```

- `routers/` — только разбор запроса, вызов сценария и код ответа. SQL здесь нет.
- `services/` — бизнес-правила и порядок действий. Вместо `HTTPException` — доменные исключения из `errors.py`.
- `repositories/` — запросы к таблицам, блокировки, работа с ограничениями БД.
- `db/session.py` — движок, фабрика сессий, `UnitOfWork` и граница транзакции: одна транзакция на HTTP-запрос, коммит при успехе, откат при исключении.
- `main.py` — сборка приложения, `lifespan` (движок, один общий `httpx.AsyncClient`, клиент календаря, фоновая задача), middleware `request_id` и единственное место преобразования доменных ошибок в HTTP-ответы.

Конкурентность устроена так: перед проверками берётся `pg_advisory_xact_lock` на пользователя, затем проверяется пересечение и лимит, затем вставка. Даже если два запроса пройдут проверки одновременно, вставку отсечёт исключающее ограничение `bookings_no_overlap`, а сервис преобразует ошибку `23P01` в `409 SLOT_TAKEN`.

## Быстрый старт в Docker

Нужны Docker и Docker Compose v2.

```bash
git clone <репозиторий> && cd meeting-room-booking
cp .env.example .env
docker compose up -d --build
docker compose ps          # db, calendar и api — healthy
curl -fsS http://localhost:8000/api/v1/health
```

`api` сам применяет миграции (`alembic upgrade head`) перед стартом, поэтому отдельных шагов нет. Заглушка календаря доступна как `http://calendar:9000` внутри сети Compose и как `http://localhost:9000` снаружи.

Остановить и удалить данные:

```bash
docker compose down          # контейнеры
docker compose down -v       # вместе с томом PostgreSQL
```

## Запуск без Docker

Нужен PostgreSQL и Python 3.10.

```bash
sudo -u postgres psql -c "CREATE ROLE booking LOGIN PASSWORD 'booking' SUPERUSER;"
sudo -u postgres createdb -O booking booking
sudo -u postgres createdb -O booking booking_test   # для интеграционных тестов

python3.10 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env
alembic upgrade head

uvicorn stub_calendar.main:app --host 127.0.0.1 --port 9000 &
uvicorn app.main:app --app-dir src --host 127.0.0.1 --port 8000
```

Если `uvicorn` запускается без `--app-dir`, добавьте `src` в `PYTHONPATH`. Миграция создаёт учебные учётные записи:

| Логин | Пароль | Роль |
|---|---|---|
| `alice` | `alice-secret` | сотрудник |
| `bob` | `bob-secret` | сотрудник |
| `admin` | `admin-secret` | администратор |

Эти пароли предназначены только для локальной проверки; в реальном окружении пользователи заводятся отдельно, а `JWT_SECRET` задаётся из секретницы.

## Пример работы с API

```bash
BASE=http://localhost:8000/api/v1

TOKEN=$(curl -fsS -X POST "$BASE/auth/token" \
  -H 'Content-Type: application/json' \
  -d '{"username":"alice","password":"alice-secret"}' | python -c 'import json,sys;print(json.load(sys.stdin)["access_token"])')

ADMIN=$(curl -fsS -X POST "$BASE/auth/token" \
  -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"admin-secret"}' | python -c 'import json,sys;print(json.load(sys.stdin)["access_token"])')

# переговорную заводит администратор
curl -fsS -X POST "$BASE/resources" -H "Authorization: Bearer $ADMIN" \
  -H 'Content-Type: application/json' \
  -d '{"name":"Переговорная А","capacity":6}'

# ближайший будний день
DAY=$(python -c 'import datetime;d=datetime.date.today()+datetime.timedelta(days=7)
while d.weekday()>4: d+=datetime.timedelta(days=1)
print(d)')

# бронь с ключом идемпотентности
curl -fsS -i -X POST "$BASE/bookings" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Idempotency-Key: $(python -c 'import uuid;print(uuid.uuid4())')" \
  -H 'Content-Type: application/json' \
  -d "{\"resource_id\":1,\"starts_at\":\"${DAY}T10:00:00+03:00\",\"ends_at\":\"${DAY}T11:00:00+03:00\",\"comment\":\"Ретро\"}"

curl -fsS "$BASE/resources/1/availability?date=$DAY" -H "Authorization: Bearer $TOKEN"
```

Создание возвращает `201`, заголовок `Location: /api/v1/bookings/{id}` и бронь в статусе `pending`. Повтор с тем же ключом и тем же телом возвращает тот же результат, повтор с тем же ключом и другим телом — `409 IDEMPOTENCY_MISMATCH`.

## Повторяющиеся брони

Расширение закрывает случай, когда одну и ту же переговорку нужно занимать регулярно: серия создаётся одним запросом, а не двенадцатью.

```bash
# каждый вторник в 10:00 до конца квартала
curl -fsS -X POST "$BASE/recurring-bookings" -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"resource_id":1,"starts_at":"2027-01-05T10:00:00+03:00","ends_at":"2027-01-05T11:00:00+03:00","until":"2027-03-30","frequency":"weekly","comment":"Стендап команды"}'

# карточка серии: правило, все вхождения и пропущенные нерабочие дни
curl -fsS "$BASE/recurring-bookings/1" -H "Authorization: Bearer $TOKEN"

# список серий сотрудника
curl -fsS "$BASE/recurring-bookings?status=active" -H "Authorization: Bearer $TOKEN"

# отмена серии: будущие вхождения становятся cancelled, прошедшие не трогаются
curl -fsS -X POST "$BASE/recurring-bookings/1/cancel" -H "Authorization: Bearer $TOKEN"
```

Правила:

- `starts_at` — не «когда-нибудь», а первое вхождение: его день недели и местное время становятся расписанием. Ограничения те же, что у обычной брони: кратность 15 минутам, начало в будущем, длительность от 15 минут до 8 часов, без перехода через полночь;
- `until` — последняя возможная дата включительно, не раньше первого вхождения и не дальше горизонта 366 дней; всего вхождений не больше 52;
- серия создаётся атомарно: если хотя бы одно вхождение занято, не создаётся ничего, ответ — `409 SERIES_CONFLICT` со списком проблемных дат в `details`;
- повторная серия с тем же днём недели, временем и пересекающимся периодом даёт `409 SERIES_DUPLICATE`;
- нерабочие дни не переносятся, а пропускаются и попадают в `skipped_dates` — расписание остаётся на выбранном дне недели; если рабочих дней не осталось вовсе, ответ `422 SERIES_EMPTY`;
- вхождения создаются сразу `confirmed`: у серии нет смысла в пятнадцатиминутном подтверждении, иначе фоновая задача сняла бы её; лимит пяти активных броней на серию не распространяется, иначе серия была бы невозможна;
- отмена серии (`POST /recurring-bookings/{id}/cancel`) снимает только будущие вхождения, повторная отмена даёт `409 INVALID_STATE`.

Параллельную гонку страхует то же исключающее ограничение `bookings_no_overlap`: если слот займут между проверкой и вставкой, транзакция серии откатится целиком. Подробности и компромиссы — в [DECISIONS.md](DECISIONS.md), раздел 4.

## Эндпоинты

Базовый путь — `/api/v1`. Все ответы, кроме `GET /health` и `POST /auth/token`, требуют `Authorization: Bearer <token>`.

| Метод и путь | Назначение | Кто может |
|---|---|---|
| `GET /health` | живость сервиса | без авторизации |
| `POST /auth/token` | токен доступа по логину и паролю | без авторизации |
| `GET /resources` | список переговорных, фильтр `is_active`, пагинация | любой авторизованный |
| `POST /resources` | создать переговорную | администратор |
| `GET /resources/{id}` | карточка переговорной | любой авторизованный |
| `GET /resources/{id}/availability?date=YYYY-MM-DD` | свободные интервалы на дату | любой авторизованный |
| `GET /bookings` | список броней: `resource_id`, `status`, `from`, `to`, `sort`, `limit`, `offset` | сотрудник — свои, администратор — все |
| `POST /bookings` | создать бронь, обязателен `Idempotency-Key` (UUID) | любой авторизованный |
| `GET /bookings/{id}` | карточка брони | владелец или администратор |
| `POST /bookings/{id}/confirm` | перевести в `confirmed` | владелец |
| `POST /bookings/{id}/cancel` | перевести в `cancelled` | владелец |
| `POST /recurring-bookings` | создать серию по правилу | любой авторизованный |
| `GET /recurring-bookings` | серии: фильтры `resource_id`, `status`, пагинация | сотрудник — свои, администратор — все |
| `GET /recurring-bookings/{id}` | карточка серии с вхождениями | владелец или администратор |
| `POST /recurring-bookings/{id}/cancel` | отменить серию и её будущие вхождения | владелец |

Сортировка — `starts_at` или `created_at`, по убыванию — с префиксом `-` (например `sort=-created_at`). `limit` по умолчанию 20, больше 100 приводится к 100, а не отклоняется. Неизвестное поле в `sort` даёт `400`.

Время принимается и возвращается в UTC (ISO 8601 с `Z`); кратность 15 минутам и «рабочий день» считаются в часовом поясе `APP_TIMEZONE`.

## Коды ошибок

Тело ошибки: `{"error": {"code": "...", "message": "...", "details": [{"field", "issue", "message"}], "request_id": "..."}}`.

| HTTP | `code` | Когда |
|---|---|---|
| 400 | `INVALID_REQUEST` | некорректный параметр запроса, например неизвестное поле `sort` |
| 422 | `VALIDATION_ERROR` | тело или параметры не прошли валидацию |
| 422 | `NON_WORKING_DAY` | дата брони не рабочий день по календарю |
| 422 | `SERIES_EMPTY` | в периоде серии не осталось рабочих дней |
| 422 | `SERIES_TOO_LONG` | вхождений в серии больше предела |
| 401 | `UNAUTHORIZED` | нет токена, токен истёк, неверный логин или пароль |
| 403 | `FORBIDDEN` | операция доступна только владельцу или администратору |
| 404 | `NOT_FOUND` | переговорная или бронь не найдены |
| 409 | `SLOT_TAKEN` | интервал пересекается с существующей бронью |
| 409 | `BOOKING_LIMIT_REACHED` | превышен лимит активных броней |
| 409 | `RESOURCE_INACTIVE` | переговорная деактивирована |
| 409 | `IDEMPOTENCY_MISMATCH` | ключ уже использован с другим телом |
| 409 | `SERIES_CONFLICT` | хотя бы одно вхождение серии пересекается с существующей бронью |
| 409 | `SERIES_DUPLICATE` | активная серия с таким же расписанием уже есть |
| 409 | `INVALID_STATE` | недопустимый переход статуса, например подтверждение отменённой брони или повторный отказ от заявки |
| 500 | `INTERNAL_ERROR` | непредвиденная ошибка, подробности только в логах |

Повторное подтверждение уже подтверждённой брони не ошибка — возвращается текущее состояние.

## Конфигурация

Значения читаются из переменных окружения и `.env`; всё, что нужно локально, уже имеет значения по умолчанию.

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `DATABASE_URL` | `postgresql+asyncpg://booking:booking@localhost:5432/booking` | подключение к PostgreSQL |
| `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` | `10` / `10` | пул соединений |
| `DB_ECHO` | `false` | логирование SQL |
| `JWT_SECRET` | локальное значение | подпись токенов; в проде только из окружения |
| `JWT_ALGORITHM` / `JWT_TTL_MINUTES` | `HS256` / `120` | алгоритм и срок жизни токена |
| `CALENDAR_BASE_URL` | `http://localhost:9000` | адрес производственного календаря |
| `CALENDAR_CONNECT_TIMEOUT` / `CALENDAR_READ_TIMEOUT` | `1.0` / `2.0` | таймауты внешнего вызова, секунды |
| `CALENDAR_MAX_ATTEMPTS` | `3` | попыток до перехода на запасное правило |
| `CALENDAR_BACKOFF_BASE` / `CALENDAR_BACKOFF_JITTER` | `0.2` / `0.15` | база и разброс экспоненциальной задержки |
| `APP_TIMEZONE` | `Europe/Moscow` | пояс для кратности 15 минутам и рабочего дня |
| `BOOKING_MIN_DURATION_MINUTES` / `BOOKING_MAX_DURATION_HOURS` | `15` / `8` | границы длительности |
| `BOOKING_ACTIVE_LIMIT` | `5` | лимит активных броней сотрудника |
| `BOOKING_SLOT_STEP_MINUTES` | `15` | шаг сетки начала |
| `PENDING_BOOKING_TTL_MINUTES` | `15` | срок жизни неподтверждённой брони |
| `EXPIRY_SWEEP_INTERVAL_SECONDS` | `30` | период фоновой проверки |
| `DEFAULT_PAGE_SIZE` / `MAX_PAGE_SIZE` | `20` / `100` | пагинация |
| `RECURRING_MAX_OCCURRENCES` | `52` | предел вхождений в одной серии |
| `RECURRING_HORIZON_DAYS` | `366` | горизонт планирования серии |
| `TEST_DATABASE_URL` | `…/booking_test` | база для интеграционных тестов |

## Тесты

```bash
pip install -r requirements-dev.txt

# свои тесты: без внешней сети и без запущенного API
pytest

# приёмочные тесты: нужен запущенный API и заглушка календаря
export BASE_URL=http://localhost:8000/api/v1
export CALENDAR_STUB_URL=http://localhost:9000
pytest tests/acceptance -v
```

| Набор | Тестов | Что проверяет |
|---|---|---|
| `tests/acceptance` | 43 | контракт ядра, бизнес-правила и конкурентные сценарии по HTTP |
| `tests/unit` | 49 | арифметика интервалов, клиент календаря на `MockTransport`, пароли и JWT, валидация тела брони, генерация дат серии, схемы и OpenAPI расширения |
| `tests/integration` | 30 | живая схема, поднятая `alembic upgrade head`: ограничение БД, лимит, идемпотентность, переходы статусов, фоновая отмена, серии и их конфликты |

Приёмочный набор не изолирует состояние между прогонами: он рассчитан на чистую базу. Перед прогоном очистите рабочие таблицы, оставив пользователей из миграции:

```bash
psql "postgresql://booking:booking@localhost:5432/booking" \
  -c "TRUNCATE booking_series_occurrences, booking_series, bookings, idempotency_keys, resources RESTART IDENTITY CASCADE;"
```

Интеграционные тесты используют `TEST_DATABASE_URL`, чистят таблицы между тестами и помечаются `skip`, если база недоступна. В Compose приёмочный набор запускается отдельным профилем:

```bash
docker compose --profile tests run --rm acceptance-tests
```

Линтер и форматирование:

```bash
ruff check . && ruff format --check .
```

Приёмочные тесты и `stub_calendar/` приходят в комплекте и исключены из `ruff`, чтобы остаться неизменными.

## Заглушка календаря

`stub_calendar/main.py` повторяет контракт `isdayoff.ru`: `GET /YYYYMMDD` возвращает `0` для рабочего дня, `1` для выходного и `100` для некорректной даты. Рабочими считаются понедельник — пятница, поэтому тесты не зависят от календаря на конкретный год.

Управляющие ручки нужны только тестам и в рабочем контуре не используются: `GET /control/mode` показывает режим, `POST /control/mode` переключает его между `ok`, `fail` (ответ `500`) и `slow` (ответ через 30 секунд). Так проверяются повторы, таймауты и переход на запасное правило по дню недели.

## Структура проекта

```
src/app/
  main.py            сборка приложения, lifespan, middleware, обработчики ошибок
  config.py          настройки через pydantic-settings
  errors.py          доменные исключения и их коды
  security.py        хеширование паролей, JWT
  deps.py            зависимости FastAPI
  domain/            интервалы, свободные окна, генерация дат серии
  db/                движок, сессии, UnitOfWork, декларативная база
  models/            User, Resource, Booking, IdempotencyKey, BookingSeries
  schemas/           модели запросов и ответов
  repositories/      SQL, блокировки, работа с ограничениями
  services/          сценарии и бизнес-правила
  clients/           httpx-клиент и производственный календарь
  routers/           HTTP-слой и operation_id из контракта
migrations/          Alembic: 0001_initial (ядро), 0002_recurring (расширение)
stub_calendar/       заглушка производственного календаря
tests/               unit, integration, acceptance
```

## Ограничения

- Серия не умеет «догенерировать» вхождения: расписание фиксируется при создании, поэтому продлить серию можно только новой серией с другим периодом.
- Отмена отдельного вхождения не пересчитывает серию: `POST /bookings/{id}/cancel` снимает одну встречу, серия остаётся активной, а `occurrences_total` показывает число созданных вхождений, а не активных.
- Перенос выходных не поддерживается: нерабочие дни пропускаются, а не сдвигаются на соседний день.
- Учётные записи и пароли в миграции — учебные. Для реального запуска нужен отдельный механизм управления пользователями и секретами.
- Фоновая отмена просроченных броней работает внутри процесса приложения. При нескольких репликах это безопасно благодаря `FOR UPDATE SKIP LOCKED`, но отдельного планировщика нет.
