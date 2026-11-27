# Запуск базы знаний «Цифровой механик»

Эта инструкция рассчитана на новый Windows-ПК и PowerShell. Можно запустить базу в режиме BM25 или сразу включить гибридный поиск с BGE-M3 и реранкером.

## Инфраструктура

- **На ПК** — Docker Desktop с WSL 2 и Linux-контейнерами, рабочий интернет для первой загрузки образов и зависимостей, место для Docker-образов, двух томов с данными и шести исходных PDF. [Установка Docker Desktop](https://docs.docker.com/desktop/setup/install/windows-install/)
- **В Docker Compose** — приложение Python 3.12/FastAPI, PostgreSQL 16 и Qdrant 1.12.4. Compose создаёт сеть и именованные тома `postgres_data` и `qdrant_data`. Отдельная установка Python и СУБД на Windows не нужна.
- **Порты на хосте** — `8000` для API, `5432` для PostgreSQL и `6333` для Qdrant. Если порт занят, задайте в `.env` соответственно `APP_PORT`, `POSTGRES_PORT` или `QDRANT_HTTP_PORT`. Внутренние адреса контейнеров при этом остаются `postgres:5432` и `qdrant:6333`.
- **Корпус** — шесть PDF в `doc/база-знаний`. Имена и контрольные суммы сверяются при импорте. Папка подключается в контейнер как `/corpus` только для чтения.

В комплекте API и Qdrant работают без прикладной авторизации, а Compose публикует порты на сетевых интерфейсах хоста. Для локальной работы на ПК в общей сети привяжите публикации портов в `docker-compose.yml` к `127.0.0.1`, добавив этот адрес перед каждым отображением. Для доступа с других машин понадобятся закрытая сеть или прокси с TLS и авторизацией для API. Порты PostgreSQL и Qdrant оставьте доступны только внутри Compose или локально для администрирования.

## Конфигурация и пароли

Выполните в корне проекта, где лежит `docker-compose.yml`.

```powershell
docker version
docker compose version
if (-not (Test-Path -LiteralPath .env)) { Copy-Item .env.example .env }
notepad .env
```

- `POSTGRES_USER` и `POSTGRES_DB` можно оставить как `kb` и `knowledge_base`.
- `POSTGRES_PASSWORD` — собственный пароль, который PostgreSQL применит при первом создании тома. Впишите его открытым значением в локальный `.env`.
- `DATABASE_URL` — строка подключения приложения. В ней должны совпасть имя пользователя, пароль и имя базы. Используйте адрес `postgres:5432` для запуска в Compose. Пароль с символами вроде `@`, `:` и `#` кодируйте для URL. В PowerShell значение для URL можно получить через `[Uri]::EscapeDataString($password)`, где `$password` содержит исходный пароль.
- `QDRANT_URL=http://qdrant:6333` — адрес Qdrant внутри Compose. В этой конфигурации ключ Qdrant не задаётся.
- `PDF_HOST_DIR=./doc/база-знаний` — путь к PDF на ПК. `PDF_ROOT=/corpus` — путь к той же папке внутри контейнера.
- `EMBEDDING_URL`, `EMBEDDING_API_KEY`, `RERANKER_URL` и `RERANKER_API_KEY` оставьте пустыми для BM25. Для гибридного режима заполните их по разделу «Гибридный поиск с BGE-M3 и реранкером» до первого индексирования.

Пример строк для PostgreSQL с заполнителем:

```dotenv
POSTGRES_DB=knowledge_base
POSTGRES_USER=kb
POSTGRES_PASSWORD=YOUR_PASSWORD
DATABASE_URL=postgresql+psycopg://kb:YOUR_URL_ENCODED_PASSWORD@postgres:5432/knowledge_base
```

Храните рабочий `.env` локально. Если том PostgreSQL уже создан, изменение `POSTGRES_PASSWORD` в файле само по себе не меняет пароль в БД.

## Первый запуск

Выполняйте шаги по порядку из корня проекта после заполнения `.env`. Для гибридного запуска настройте сервисы моделей до индексации.

### 1. Проверить конфигурацию и запустить контейнеры

```powershell
docker compose config --quiet
docker compose up -d --build app
docker compose ps
```

Первая команда проверяет, что Compose читает конфигурацию и находит обязательные переменные. Вторая собирает образ приложения, поднимает PostgreSQL и Qdrant и ждёт их готовности перед запуском `app`. В `docker compose ps` ожидаются три сервиса: `postgres`, `qdrant` и `app`. Статус контейнера `app` показывает, что процесс запущен. Готовность базы знаний проверяется через `/health` после активации.

### 2. Создать схему PostgreSQL

```powershell
docker compose run --rm app alembic upgrade head
```

Alembic создаёт таблицы для ревизий, руководств, страниц, фрагментов и их применимости к двигателям. На уже подготовленной базе команда применяет только оставшиеся миграции.

### 3. Импортировать PDF

```powershell
docker compose run --rm app python -m kb import
```

Импорт проверяет наличие и контрольные суммы исходных PDF, извлекает текст и записывает страницы и фрагменты в PostgreSQL. Запишите имя ревизии `corpus-…` из вывода. Оно понадобится для поиска контрольного фрагмента и индексации. В этот момент тексты уже в PostgreSQL, а поисковую коллекцию в Qdrant ещё нужно построить.

**Ревизия** — отдельная версия корпуса со своим поисковым индексом. Активная ревизия определяет, по каким данным API ищет и проверяет цитаты. На пустой базе до первой активации `/health` может возвращать HTTP 503. При обновлении API продолжает работать со старой ревизией до переключения.

### Контрольный запрос и активация

#### 4. Найти контрольный фрагмент и записать `control-checks.json`

`control-checks.json` связывает модель двигателя и поисковый запрос с UUID фрагмента, который должен попасть в выдачу. Он нужен, чтобы перед переключением проверить поиск на заранее известном результате. Это локальный файл для команды активации. Для первого запуска достаточно одного запроса.

Подставьте имя ревизии вместо `<имя ревизии>` в SQL ниже. Запрос читает из PostgreSQL фрагменты страницы PDF 169 руководства ЗМЗ-409.

```powershell
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
@'
SELECT f.id, f.text
FROM fragments f
JOIN pages p ON p.id = f.page_id
JOIN documents d ON d.id = p.document_id
JOIN corpus_versions v ON v.id = d.corpus_version_id
WHERE v.name = '<имя ревизии>'
  AND d.relative_path LIKE '%zmz-40904-40905_rk_2025.pdf'
  AND p.pdf_page = 169
ORDER BY f.ordinal;
'@ | docker compose exec -T postgres sh -c 'psql -X -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
```

В выводе найдите фрагмент со словами «номинального диаметра 95,5 мм» и скопируйте значение из столбца `id` той же строки. Это UUID фрагмента в импортированной ревизии. При смене ревизии получите UUID заново.

Подставьте UUID и имя ревизии в блок ниже. Он записывает JSON в UTF-8 в папку с PDF на компьютере. Если меняли `PDF_HOST_DIR`, замените путь в `$path` на свой. В контейнере тот же файл виден по пути `/corpus/control-checks.json`.

```powershell
$version = '<имя ревизии>'
$checks = @'
[
  {
    "engine_model": "ЗМЗ-40904.10",
    "text": "поршни номинального диаметра 95,5 мм",
    "expected_fragment_id": "<UUID фрагмента>"
  }
]
'@
$path = Join-Path (Get-Location) 'doc/база-знаний/control-checks.json'
[IO.File]::WriteAllText($path, $checks, [Text.UTF8Encoding]::new($false))
```

#### 5. Построить индекс и активировать ревизию

```powershell
docker compose run --rm app python -m kb index --version $version --activate --control-checks /corpus/control-checks.json
```

Команда строит коллекцию Qdrant для указанной ревизии. В режиме BM25 она сохраняет индекс по словам. При настроенном эмбеддере она также добавляет dense-векторы. Флаг `--activate` проверяет, что в коллекции достаточно проиндексированных фрагментов и что каждый контрольный запрос находит ожидаемый UUID среди первых 40 результатов BM25. Только после этих проверок команда переключает активную ревизию.

Если команда завершилась сообщением `control_search_failed`, проверьте модель, текст и UUID в JSON. При `corpus_version_not_fully_indexed` проверьте индексацию и Qdrant. Пока проверка не пройдена, прежняя активная ревизия сохраняется. Если индекс уже построен и нужно повторить только проверку и активацию, выполните:

```powershell
docker compose run --rm app python -m kb activate --version $version --control-checks /corpus/control-checks.json
```

#### 6. Проверить готовность API

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
```

Значение `ok: true` означает, что API видит активную ревизию и её индекс. Если меняли `APP_PORT`, используйте новый порт в URL. Ручной поиск можно проверить в [Swagger UI](http://127.0.0.1:8000/docs) через `POST /search` с моделью `ЗМЗ-40904.10` и текстом контрольного запроса. В результатах ожидается страница PDF 169.

Для повторного запуска с сохранёнными томами достаточно `docker compose up -d app`. Для остановки используйте `docker compose stop`. Команда `docker compose down -v` удаляет данные PostgreSQL и индекс Qdrant.

## Гибридный поиск с BGE-M3 и реранкером

Гибридный режим объединяет BM25 и поиск по dense-векторам. BGE-M3 строит векторы фрагментов при индексации и вектор запроса при поиске. Реранкер BGE Reranker v2 M3 переупорядочивает кандидатов при запросе. Для добавления реранкера к уже готовому гибридному индексу пересборка индекса не требуется.

### Инфраструктура и ключи

Оба сервиса запускаются отдельно от Compose. Можно использовать совместимые HTTP-сервисы на этом ПК или в сети. Из Docker Desktop обращайтесь к сервису на Windows через `host.docker.internal`. Для удалённого хоста укажите его DNS-имя и порт. Сервисы должны принимать подключения из контейнера приложения.

Для локального эмбеддера запустите Ollama и загрузите модель командой `ollama pull bge-m3`. Проверьте, что доступен `POST /v1/embeddings`. Для реранкера нужен HTTP-сервис, который загружает `BAAI/bge-reranker-v2-m3` и обслуживает контракт ниже. Модель сама по себе HTTP-сервис не запускает. Рантаймы и веса моделей в `car2` не входят. [Модель Ollama](https://ollama.com/library/bge-m3) · [API эмбеддингов Ollama](https://docs.ollama.com/api/openai-compatibility) · [Модель реранкера](https://huggingface.co/BAAI/bge-reranker-v2-m3)

Пример `.env` для сервисов на Windows:

```dotenv
EMBEDDING_URL=http://host.docker.internal:11434/v1/embeddings
EMBEDDING_MODEL=bge-m3
EMBEDDING_DIMENSIONS=1024
EMBEDDING_TIMEOUT_SECONDS=30
EMBEDDING_API_KEY=

RERANKER_URL=http://host.docker.internal:11436
RERANKER_TIMEOUT_SECONDS=5
RERANKER_MAX_CANDIDATES=80
RERANKER_API_KEY=
```

Укажите полный адрес эмбеддингов в `EMBEDDING_URL` и базовый адрес без суффикса `/rerank` в `RERANKER_URL`. Код сам добавляет этот путь. Если сервис требует токен, впишите его в соответствующее поле `*_API_KEY` без префикса `Bearer`. Для локального Ollama ключ можно оставить пустым. Для индексатора и API используйте одну и ту же модель и размерность. Индексатор отправляет до 48 фрагментов за запрос. Если сервер отвечает медленнее, настройте `EMBEDDING_TIMEOUT_SECONDS` по времени обработки пакета.

Реранкер принимает `POST /rerank` с телом `{"query":"вопрос","candidates":[{"id":"p1","text":"фрагмент"}]}`. Ответ имеет вид `{"scores":[{"id":"p1","score":0.7}]}`. Нужна одна конечная числовая оценка для каждого входного ID. Если используете сервис с другим форматом, понадобится совместимый HTTP-адаптер. [Клиент реранкера](kb/rerank.py)

Перед индексацией проверьте оба сервиса из Compose. Команда создаёт одноразовый контейнер и берёт настройки из текущего `.env`:

```powershell
@'
import asyncio
from types import SimpleNamespace
from kb.config import settings
from kb.hybrid import Embedder
from kb.rerank import rerank_candidates

assert settings.embedding_url and settings.reranker_url, "Set both service URLs"
vectors = asyncio.run(Embedder().embed_many(["test fragment", "second fragment"]))
assert len(vectors) == 2 and all(len(v) == settings.embedding_dimensions for v in vectors)
point = SimpleNamespace(id="probe", payload={"text": "test fragment"})
assert asyncio.run(rerank_candidates("test", [(point, 0.0)]))
print("Embedding and reranker OK")
'@ | docker compose run --rm -T app python -
```

### Сразу на пустой базе

1. Настройте PostgreSQL и PDF по предыдущим разделам. Запустите эмбеддер и реранкер, заполните блок выше в `.env` **до первого `kb index`**.
2. Соберите и поднимите `app`, примените Alembic и выполните `kb import` по разделу «Первый запуск». Проверьте доступность сервисов командой выше.
3. Подготовьте `control-checks.json` с UUID из новой БД, затем выполните команду `kb index --version … --activate --control-checks …` из раздела «Контрольный запрос и активация». Индексатор запишет BM25 и dense-векторы. На время индексации эмбеддер должен оставаться доступным.
4. Выполните проверку поиска ниже.

### Когда в базе уже есть данные

1. Сохраните копию текущего `.env` вне репозитория и запишите имя активной ревизии. Сохраните её контрольный JSON для возможного отката.

   ```powershell
   @'
   SELECT name FROM corpus_versions WHERE is_active;
   '@ | docker compose exec -T postgres sh -c 'psql -X -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
   ```

2. Запустите сервисы, измените `.env` и выполните проверку в одноразовом контейнере. Работающий `app` продолжает использовать своё прежнее окружение, пока вы его не пересоздадите.
3. Если активная ревизия хранит только BM25 или вы меняете модель эмбеддингов, создайте новую ревизию с уникальным тегом. Повторный импорт без тега для тех же PDF может выбрать прежнюю ревизию. Активную ревизию индексатор переиндексировать не позволяет.

   ```powershell
   $tag = 'hybrid-' + (Get-Date -Format 'yyyyMMdd-HHmmss')
   docker compose run --rm app python -m kb import --revision-tag $tag
   $version = '<имя новой ревизии из вывода import>'
   docker compose run --rm app python -m kb index --version $version
   ```

4. По запросу из раздела «Контрольный запрос и активация» получите UUID для **новой** ревизии. Сохраните контрольный JSON под именем `control-checks-hybrid.json` в папке PDF. Активируйте уже построенный индекс, затем пересоздайте только приложение.

   ```powershell
   docker compose run --rm app python -m kb activate --version $version --control-checks /corpus/control-checks-hybrid.json
   docker compose up -d --no-deps --no-build --force-recreate app
   ```

5. Если активный индекс уже содержит dense-векторы той же модели и меняются только настройки реранкера, пропустите импорт, индексацию и активацию. После обновления `.env` достаточно пересоздать `app` последней командой.

Предыдущая ревизия и её коллекция сохраняются. Для отката восстановите прежний `.env`, выполните `docker compose run --rm app python -m kb activate --version '<старая ревизия>' --control-checks '/corpus/<старый контрольный JSON>'`, затем пересоздайте `app`. UUID в JSON должны относиться к старой ревизии.

### Проверка режима

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
$body = @{
    engine_model = 'ЗМЗ-40904.10'
    text = 'поршни номинального диаметра 95,5 мм'
} | ConvertTo-Json -Compress
$result = Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8000/search' `
    -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($body))
$result | Select-Object retrieval, reranked, reranker, no_hit
$result.pages | Select-Object manual, pdf_page
```

Ожидается `retrieval: hybrid`, `reranked: true`, `reranker: bge-reranker-v2-m3` и среди результатов страница PDF 169. Активация проверяет число точек и контрольный поиск по BM25, поэтому после переключения проверьте именно `/search`. Если вернулся `bm25`, проверьте эмбеддер, а если `hybrid` с `reranked: false` при наличии результатов — реранкер. В логах `app` ищите `embedding_fallback` и `reranker_fallback`. Если меняли порт API на хосте, подставьте его в проверку.

## Подключение OpenCode

Для работы нужны OpenCode v2, доступ к выбранной модели и запущенный Compose-проект с активной ревизией корпуса. Установите OpenCode по официальной инструкции. При установке через npm пакет v2 называется `@opencode/cli`. Доступ к модели настройте в OpenCode через `/connect`. Ключ провайдера модели не требуется записывать в `.env` базы. [Установка OpenCode](https://opencode.ai/docs/) · [Провайдеры](https://opencode.ai/docs/providers/)

Из корня проекта выполните:

```powershell
opencode --version
docker compose up -d app
Invoke-RestMethod http://127.0.0.1:8000/health
opencode mcp list
opencode
```

Используйте свой порт в команде проверки, если меняли `APP_PORT`. В списке MCP сервер `mechanic_kb` должен быть подключён. [opencode.jsonc](opencode.jsonc) запускает адаптер в контейнере `app` по stdio и объявляет инструменты `mechanic_kb_search` и `mechanic_kb_quote`. Для этого локального MCP-подключения отдельный ключ не нужен. [Серверы MCP в OpenCode](https://opencode.ai/docs/mcp-servers/)

OpenCode обнаруживает скилл [mechanic-kb](.opencode/skills/mechanic-kb/SKILL.md) в проекте автоматически. Скилл описывает выбор модели двигателя, поиск, проверку цитат и норматива, а также оформление источника. Для явной проверки отправьте в чате:

> @mechanic-kb Какой подтверждённый номинальный диаметр поршня для ЗМЗ-40904.10? Укажи руководство и страницу PDF.

Агент должен вызвать поиск и проверку цитаты. Контрольный ответ — **95,5 мм**, страница PDF **169**, при `normative_confirmed: true`. Если скилл не виден, проверьте, что OpenCode открыт из корня `car2` и настройками выбранного агента разрешена загрузка скиллов. При переносе проекта сохраните скрытый каталог `.opencode/` вместе с `opencode.jsonc`. [Скиллы в OpenCode](https://opencode.ai/docs/skills/)

### OpenCode в отдельном контейнере

Сначала завершите импорт и активацию ревизии базы. Затем из корня проекта соберите образ OpenCode и проверьте подключение:

```powershell
docker compose -f docker-compose.yml -f compose.opencode.yml build opencode
docker compose -f docker-compose.yml -f compose.opencode.yml run --rm opencode --version
docker compose -f docker-compose.yml -f compose.opencode.yml run --rm opencode mcp list
docker compose -f docker-compose.yml -f compose.opencode.yml run --rm opencode
```

Проверка `mcp list` должна показать подключённый сервер `mechanic_kb`. В чате настройте провайдера через `/connect` и отправьте пробный запрос с `@mechanic-kb`. Настройки и данные входа OpenCode сохраняются в отдельном томе `opencode_home` после выхода из одноразового контейнера. Для первого скачивания CLI и Python-пакетов нужен доступ к npm и PyPI.

Профиль с двумя Compose-файлами добавляет сервис `opencode` в ту же сеть, что и `app`. В адаптер передаётся `KB_API_URL=http://app:8000`. Этот адрес использует внутренний порт контейнера даже при изменении `APP_PORT` на хосте. В образ OpenCode входят Python, MCP-адаптер, скилл и отдельная конфигурация, которая запускает `python -m kb.mcp_server` по stdio. Контейнеру OpenCode не нужны Docker-сокет, рабочий `.env` базы и доступ к её томам. После изменения скилла или адаптера пересоберите образ OpenCode.

## Если запуск остановился

- Проверьте контейнеры через `docker compose ps` и логи через `docker compose logs --tail 100 app postgres qdrant`.
- При ошибке проверки PDF сверьте состав и имена файлов с `kb/catalog_data.json`.
- Если образ не собирается из-за таймаутов PyPI, проверьте доступ Docker к Docker Hub и PyPI и повторите сборку.
- При ошибке активации проверьте имя ревизии, UUID и текст контрольного запроса. До успешной активации экземпляр с пустыми томами не готов обслуживать поиск.
