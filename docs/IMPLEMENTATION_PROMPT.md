# IMPLEMENTATION_PROMPT — техническое задание на реализацию

Читать вместе с `PRODUCT_SPEC.md` и `ARCHITECTURE.md`. Правила `AGENTS.md` обязательны: не выдумывать доступность и контакты; неизвестное остаётся `unknown`; AI ≠ факт; демо-данные помечены; секреты только в env; рабочий код не удалять.

## A. kedergisiz-main

### A1. Конфигурация
- Центр `44.8427, 65.5036`; существующие демо-строки в старой точке (lat > 45.5) переносятся тем же смещением; не-демо строки не трогать.
- Новые env: `SEED_DEMO_DATA` (true; в production false), `OSM_DATA_DIR`, `OSM_REGION_NAME`, `OSM_REGION_BBOX` (`44.78,65.40,44.90,65.62`), `OSM_AUTO_IMPORT`, `OVERPASS_URL`, `EXTERNAL_ROUTING_ENABLED`, `OSM_TILE_URL`. `OSRM_BASE_URL/OSRM_ENABLED` заменяются резервом FOSSGIS.
- `postgres://`/`postgresql://` → `postgresql+psycopg://`.
- `ENVIRONMENT=production` + дефолтный/короткий `JWT_SECRET` → отказ запуска.

### A2. Модель
- `obstacles`: `expires_at`, `last_confirmed_at`, `confirm_count`, `gone_count`.
- `obstacle_confirmations(id, obstacle_id, user_id, still_there, created_at)`, уникально (obstacle_id, user_id).
- `routes`: `status`, `details` (JSON: coverage, reasons, steps, comparison, warnings источника).
- Alembic `0002`; для SQLite dev — безопасное добавление недостающих колонок.

### A3. Маршрутизация — по `ARCHITECTURE.md` §3
`POST /api/routes`: `profile ∈ {car, foot, wheelchair, reduced_mobility}`, `strict: bool`.
Ответ дополнен: `status`, `data_coverage` (0–1 или null), `reasons[]`, `steps[]` (`text`, `distance_m`, `lat`, `lng`), `comparison` (`foot_distance_m`, `extra_m`, `avoided[]`), `barriers[]`.
`GET /api/routing/status`: загруженные регионы, дата выгрузки, резерв.
Для `car` вход здания используется только как точка назначения, предупреждения о колясочном доступе не выдаются.

### A4. Препятствия
- `POST /api/obstacles` (auth): `latitude, longitude, type` из белого списка, `description`, `building_id?`. Всегда `verified=false`, `source="user"`. `blocks_wheelchair` и срок жизни определяются типом.
- `POST /api/obstacles/{id}/confirm` (auth): `still_there: bool`; повторный голос обновляет прежний.
- `GET /api/obstacles` не отдаёт истёкшие и закрытые.
- `POST /api/admin/obstacles/{id}/verify`; `POST /api/admin/reports/{id}/obstacle` — препятствие из обращения с координатами.

### A5. Дефекты
- `GET /api/reports/{number}`: `contact` только автору/админу.
- `GET /api/routes/{id}`: чужой маршрут пользователя — 404.
- Номер обращения устойчив к коллизии.
- Лимиты: login/register, ai, reports, routes, obstacles.
- Одобрение AI-отчёта со статусом `uncertain` не делает здание `verified`.
- `Inspection.ai_analysis_id` заполняется.
- CLI `python -m app.manage create-admin --email …` (пароль вводится интерактивно или из `ADMIN_PASSWORD`).

### A6. AI-прокси
`POST /api/ai/analyze`: `file` + необязательные `extra_files` (всего ≤5) → при >1 фото `/api/analyze-multiple-images`, сохраняется агрегированный результат.

### A7. Frontend
Профили; строгий режим; статус, покрытие, причины, сравнение; пошаговый нумерованный список; режим «Отметить препятствие»; голоса в карточке метки; несколько фото и предупреждение о передаче в Google; в админке — препятствия: проверить/закрыть/удалить.

## B. inclusive-hub-maps
- `app/quality.py`: размер, средняя яркость, резкость → `issues[]`.
- `app/guardrails.py`: правила из `ARCHITECTURE.md` §4; применённые правила дописываются в `limitations`.
- Эндпоинты анализа не блокируют event loop.
- Нормализация URL PostgreSQL.
- Существующий контракт ответа сохраняется (поля только добавляются в `limitations`).

## C. Тесты и поставка
Без сети и без реального Gemini. Старые тесты проходят (меняется только ожидаемый центр карты). Добавить тесты по критериям `IMPLEMENTATION_ROADMAP.md`. GitHub Actions в каждом репозитории. README и `.env.example` обновить. Коммиты и push — только по просьбе владельца.
