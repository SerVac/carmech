# База знаний: план реализации

> **Устарел.** Действует `docs/superpowers/plans/2026-11-26-carmech-mvp.md`, Task 5: лексический поиск по страницам без индекса, FTS5 и эмбеддингов. Из этого файла сохраняется только нормализация текста и проверка цитат. Решение — раздел 5 `specs/2026-11-26-architecture-decision.md`.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Собрать из шести PDF хранилище страниц, которое по двигателю и тексту возвращает не больше четырёх слотов либо честный промах и проверяет, что цитата и число есть на указанном листе.

**Architecture:** PDF остаются файлами на диске. PyMuPDF один раз снимает сырой текст и строки по координатам слов в SQLite. Поиск идёт по леммам в FTS5 и, только после точного совпадения, по векторам абзацев в файле `float32`. Агент PDF не открывает и модель внутри базы не вызывает. В ответ и в заявку попадают `manual`, `pdf_page` и текст без печатного номера листа. Цитата проверяется по сырому тексту, число — по строке, собранной по координатам.

**Tech Stack:** Python 3.10+, PyMuPDF, SQLite FTS5, pymorphy3, NumPy, внешний HTTP-эмбеддер, файл `float32`. Qdrant, FAISS, Chroma, S3, RRF и OCR всего корпуса не входят.

## Global Constraints

- Единица цитирования — страница PDF. `pdf_page` считается с 1 по позиции в файле. Печатный номер из колонтитула в `pdf_page` не переписывается.
- `manual` — строка из каталога, байт в байт. Её подставляет база. В ответ, в `references` и в подпись источника копируются только `manual` и `pdf_page`.
- `engine_model` на каждом вызове копирует сервер из поля карточки выбранного ТС. В схему инструмента модели этого аргумента нет. Строка не берётся из реплики механика, из поля `model` машины и из ответа `/diagnose`. Неизвестная строка — ошибка `UnknownEngine`, не пустая выдача и не поиск по всем книгам. На экране это ошибка загрузки, не фраза «в руководстве нет процедуры».
- Фильтр `manuals_for` стоит до BM25 и до косинуса. Он отсекает чужой том и не выбирает модификацию внутри листа. Лист с несколькими моделями уходит целиком: лист 6 эксплуатации ЯМЗ-236 содержит и 667, и 883 Н·м; лист 45 эксплуатации ЯМЗ-536 — и 229 кВт, и 176,5 кВт; лист 160 тома ЗМЗ-409 — момент 2,0…5,9 Н·м только в ветке ЗМЗ-40905.10. Отдельный индекс на модификацию не заводится. Выбор колонки делает агент по сырому тексту.
- Квота — четыре слота: до двух пометок, до двух новых листов полнотекста, до двух новых листов косинуса. Повтор листа вторую квоту не тратит. Косинус добавляет листы только после уже случившегося `AND`. Следующий лист того же файла входит в тот же слот и вторую квоту не тратит: если текущий обрывается на дефисе или следующая страница начинается со строчной, либо на листе есть «Продолжение таблицы», либо у `536.01.02 РК` у следующего листа тот же `module_code`. Тексты двух листов в один абзац не склеиваются. Весь модуль не подтягивается.
- Абзац не пересекает границу страницы. Оценка листа — лучший абзац, не сумма.
- Опора словесной цитаты — `raw_text`. Нормализация: нижний регистр, `ё`→`е`, удалённый `U+00AD`, прогон пробелов схлопнут в один пробел. Перевод строки становится пробелом и в пустоту не стирается: «23\n1131» не подтверждает «231131». Порога похожести нет. Косинус цитатой не является.
- Число в цитате подтверждается только как целый числовой токен строки `lines_text`, собранной по координатам, и только если название соединения из цитаты стоит на той же строке. Токен — максимальная цепочка цифр с запятой или точкой либо диапазон через дефис, тире или многоточие. Вхождение «140» внутрь «140-160» токеном не является. Пара `manual` и `pdf_page` без этого числа норматив не подтверждает. Пустая фраза после нормализации возвращает `false`.
- `operations` и `spare_parts` база не заполняет. Каждая работа и каждая непустая запчасть проходят `quote_supported` на той же паре, которая уйдёт в `references`. Шага на показанных листах нет — работа не дописывается, чтобы список стал непустым.
- В одном ответе одна дословная фраза, где название соединения и число стоят вместе. Лист 41 ремонта ЯМЗ-236 (421-461) и лист 286 (430-470) не склеиваются.
- Код `F` с цифрами, версия модели и оценки в текст поиска не входят. `fault_code` слоты не выбирает. `marks.json` остаётся пустым: это поздний допил, не путь сценария С1.
- При отклонении сервер вызывает `search` со строкой `anomaly_title` из `fault_types.json`. `description` в `AND` не входит: вместе с названием он делает точное совпадение пустым на листе, где книга говорит «ТНВД». Признаки агент читает из ответа ML.
- Лист содержания (`kind=toc`) в слоты не входит.
- Переход по печатному номеру один за запрос, внутри того же `manual`, и только если лучшее сырое попадание — `toc`, а `see_page` не `off`. Число берётся у строки содержания, чей заголовок совпал с запросом, не первое целое листа и не колонтитул самого содержания. У `536.3902150 РЭ` цель = печатный номер + 1. У `536.01.02 РК` переход выключен. У остальных четырёх цель = печатный номер. Книга без проверенного якоря входит с `see_page=off` и пустым списком содержания. Лист PDF 158 у ЗМЗ-5234.10 напечатан как 154 и `identity` из-за этого не меняется.
- Вопрос про норматив идёт с `diagnosis=False`. При `diagnosis=True` один ремонтный лист меняется местами с эксплуатационным листом прямо над ним, и только если у двигателя есть оба тома `operation` и `repair`. `combined` сам с собой не меняется. Обмен другой двигатель не открывает. Флаг выставляет сервер на пути отклонения.
- Непустой `pages` — кандидаты, не вердикт «процедура найдена». Заводской в ответе является только фраза с `quote_supported` истинным. `false` запрещает подпись `manual` / `pdf_page` у этой фразы и речь агента не выключает. Пустой список и `no_hit: true` — «по запросу листов нет». Общий осмотр своими словами, без номера страницы и без строки работы, пишет агент.
- Подпись «ремонт» агент ставит по полю `role`, не по слову в `manual`.
- Сплошного OCR нет. Порядок с рисунка в `raw_text` не пишется. Полностраничные сканы ремонта ЯМЗ-236 с пустым слоем — листы 271, 272, 273, 277, 278, 280 — попадают в индекс только после ручной расшифровки в `kb/data/empty-pages.json`. Лист 144 в список не входит: та же карта есть текстом на листе 159. Пока расшифровки нет, пустой лист в слоты не возвращается.
- Qdrant, FAISS, Chroma, S3, RRF, пересказы процедур и чат-модель в эту базу не входят.
- PDF, индекс и секреты в git не коммитятся. В git лежат код, каталог, синонимы, список шапок, пустые пометки и пустой файл расшифровок. `kb/index/` записан в `.gitignore`.

---

## Как это работает

### Что лежит на диске после сборки

| Путь | Роль |
| --- | --- |
| `doc/база-знаний/*.pdf` | Исходные книги. Поиск их не открывает. По `pdf_page` открывается тот же лист |
| `kb/data/catalog.json` | Шесть документов: файл, страницы, `manual`, двигатели, роль, правило печатной страницы, листы содержания |
| `kb/index/pages.sqlite` | Документы, связь с двигателями, сырой текст, строки по координатам, поисковая копия, абзацы, FTS5 |
| `kb/index/vectors.f32` | Матрица `float32`, одна строка на абзац. Порядок строк равен порядку абзацев |
| `kb/index/vectors.json` | Имя модели, размерность, число строк, хеш правила нарезки. Запрос сверяет заголовок до косинуса |
| `kb/data/marks.json` | Пары «код × двигатель → листы». На хакатоне пустой объект, текста работ нет |
| `kb/data/synonyms.json` | Замены слов и одна фраза «дизельная топливоподача» → «тнвд» |
| `kb/data/headers.json` | Шапочки ремонта ЯМЗ-536, вырезанные только из поисковой копии |
| `kb/data/empty-pages.json` | Ручные расшифровки пустых сканов. Сначала ключи без текста |

В SQLite нет байтов PDF. Чертёж остаётся в файле. Сетка, которую `get_text("text")` разрезал, для поиска и для числа собирается заново по координатам слов.

### Сборка, один раз

1. Каталог читается из JSON. У каждой строки файл на месте и число страниц совпало. Константы «шесть» в проверке нет.
2. `raw_text` — `page.get_text("text")`. `lines_text` — слова `get_text("words")`, собранные в строки по правилам задачи 2. `sort=True` не используется.
3. Из `lines_text` делается `search_text`: мягкие переносы сняты, концевой перенос склеен, шапка вырезана, леммы pymorphy3, `ё`→`е`.
4. Абзацы нарезаются по `raw_text` внутри листа. Поисковая копия считается уже по абзацу. В таблице абзаца лежат `start` и `end` в `raw_text`.
5. FTS5 индексирует поисковый текст абзацев.
6. Если задан `EMBEDDING_URL` и заголовок векторов совпадает с моделью, абзацы один раз уходят во внешний эмбеддер. Пустой абзац не эмбеддится. Пока векторов нет или заголовок не сошёлся, слоты занимает полнотекст.
7. Пара `pages.sqlite` и `vectors.f32` пишется во временные имена и подменяется только в конце. На уже открытой базе во время запроса индекс не пересобирается. Смена модели — новая сборка всего корпуса, старый `vectors.f32` не читается.
8. Файл, в котором нет ни одного листа с кириллическим словом, сборку останавливает. Отдельный пустой чертёж сборку не останавливает и в отчёт попадает.

### Один запрос

Сервер вызывает `search(engine_model, text, fault_code=None, diagnosis=False)` и получает `SearchResult(pages, no_hit)`.

1. `engine_model` нет в каталоге — `UnknownEngine`. Книги не открываются. Это не `no_hit`.
2. Остаются документы этого двигателя. У ЯМЗ-236М2 два тома, у ЯМЗ-536 два, у ЗМЗ-5234.10 один, у обоих ЗМЗ-409 один и тот же файл.
3. Из `text` выкидываются токен `F` с цифрами, знаки `? : . % , ()` и частицы. Запятая разрывает токен: «Турбокомпрессор, наддув» — два слова. Оставшиеся слова лемматизируются так же, как страницы. Синонимы одного слова входят в его группу через `OR`.
4. Список лемм пуст — FTS и косинус не вызываются. `pages` пуст, `no_hit` истинен. Запрос из одного `F08` именно такой.
5. Непустой запрос ищется через `AND` групп. Внутри группы разборы одного слова и его синонимы соединены через `OR`. Пустой `AND` не повторяется через `OR`. Один второй проход — `AND` фразы-синонима, если она задана. «Дизельная топливоподача» вторым проходом ищет «тнвд». И он пуст — `no_hit`, чужая глава не поднимается.
6. Однолеммный запрос оставляет лист, только если лемма есть в строке не длиннее шести слов. «Зажигание спичек» на листе 261 эксплуатации ЯМЗ-536 в такую строку не попадает. «Система зажигания» на листе 9 ремонта ЗМЗ-5234.10 попадает. Нет такой строки — лист отбрасывается; не осталось листов — `no_hit`.
7. Полнотекст возвращает листы по лучшему (наименьшему) `bm25` среди абзацев листа. В слот кладётся до двух таких листов. Лист `toc` пропускается.
8. Косинус считается NumPy-умножением по абзацам этого двигателя и только если шаг 5 дал лист. Оценка листа — максимальный косинус. В слот кладётся до двух новых листов. Расхождение `vectors.json` с моделью запроса выключает косинус, полнотекст остаётся.
9. К выигравшему листу, по правилу квоты выше, добавляется не больше одного следующего листа. У ремонта ЯМЗ-536 для этого заполнен `module_code`.
10. Если лучшее сырое попадание — содержание и переход включён, один раз вызывается `resolve_printed` по числу у совпавшего заголовка. В слот встаёт лист-назначение.
11. При `diagnosis=True` и двух ролях выполняется один обмен соседних листов. Состав книг тот же.
12. Наружу уходит `SearchResult`. У каждого `PageHit` есть `manual`, `pdf_page`, `raw_text`, `text`, `role`. `text` — текст для агента: без ведущей строки, которая равна `pdf_page` или `pdf_page - 1`, и без хвостовой строки «Страница N». Строка «236» на повёрнутом листе эксплуатации ЯМЗ-236 остаётся. `no_hit` истинен только при пустом `pages`.

`marks.json` в слоты не попадает, пока объект пуст. Пустая ячейка поиск не включает и не выключает. Чужой `manual` в ячейке отбрасывается, если ячейку заполнят позже.

Агент пишет процедуру по `text` и подписывает её только полями `manual` и `pdf_page`. Фразу проверяет `quote_supported(manual, pdf_page, quote)`. База модель не вызывает.

Повторный вопрос агента — новый вызов `search`. Листы прошлого ответа база не помнит. «Почему это опасно?» при пустом `AND` даёт `no_hit`, а не лист про «опасные сечения».

### Каталог

Подстрока «ремонт» в поле `manual` не используется. У кодов ЯМЗ её нет (`236.01.01 РК`, `536.01.02 РК`), хотя это тома ремонта. Роль задана полем `role`.

| Файл | Страниц | `manual` | Двигатели | `role` | `see_page` | Листы `toc` |
| --- | ---: | --- | --- | --- | --- | --- |
| `ЯМЗ_236_руководство по эксплуатации.pdf` | 172 | `236-3902150-Б РЭ` | ЯМЗ-236М2 | operation | identity | 170, 171, 172 |
| `ЯМЗ_236_руководство по РЕМОНТУ.pdf` | 287 | `236.01.01 РК` | ЯМЗ-236М2 | repair | identity | 2, 3, 4, 5, 6, 7 |
| `yamz-536_re_2016.pdf` | 285 | `536.3902150 РЭ` | ЯМЗ-536 | operation | plus_one | 282, 283, 284 |
| `yamz-536_rk_2013.pdf` | 603 | `536.01.02 РК` | ЯМЗ-536 | repair | off | — |
| `zmz-5234_rk_2025.pdf` | 158 | `Двигатели ЗМЗ-5234.10 со сцеплением. Руководство по ремонту` | ЗМЗ-5234.10 | repair | identity | 135, 136 |
| `zmz-40904-40905_rk_2025.pdf` | 238 | `Руководство по эксплуатации, техническому обслуживанию и ремонту` | ЗМЗ-40904.10, ЗМЗ-40905.10 | combined | identity | 3, 4 |

Лист 137 ЗМЗ-5234.10 — таблица моментов, в содержание он не входит. Лист 281 эксплуатации ЯМЗ-536 — перечень сокращений, не содержание. Лист 8 ремонта ЯМЗ-236 — «Введение».

Проверенный якорь: заголовок «ТЕХНИЧЕСКАЯ ХАРАКТЕРИСТИКА» эксплуатации ЯМЗ-536 лежит на `pdf_page` 27. В сыром тексте листа слова стоят на разных строках, первая строка — «26». В тексте для агента этой строки нет.

Пять строк `vehicles.json` входят в каталог байт в байт: `ЯМЗ-236М2`, `ЯМЗ-536`, `ЗМЗ-5234.10`, `ЗМЗ-40904.10`, `ЗМЗ-40905.10`. Дефис — `U+002D`, «М» в `ЯМЗ-236М2` — кириллическая `U+041C`.

## Файлы

| Файл | Ответственность |
| --- | --- |
| `kb/data/catalog.json` | Каталог шести документов |
| `kb/catalog.py` | Чтение каталога, `manuals_for`, `UnknownEngine` |
| `kb/db.py` | Схема SQLite и подмена файла индекса |
| `kb/extract.py` | `raw_text` и `lines_text` по номеру PDF |
| `kb/normalize.py` | Поисковая копия, группы лемм, текст для агента |
| `kb/chunk.py` | Абзацы внутри одного листа, смещения в `raw_text` |
| `kb/build.py` | Сборка `pages.sqlite` и `vectors.f32` |
| `kb/embed.py` | Адаптер эмбеддера без поля `role` в чужом JSON |
| `kb/search.py` | `search`, четыре слота, `no_hit` |
| `kb/quote.py` | `quote_supported` |
| `kb/see_page.py` | Печатный номер → `pdf_page` |
| `kb/__main__.py` | `python -m kb search`, `quote`, `build` |
| `kb/data/synonyms.json` | Синонимы запроса |
| `kb/data/headers.json` | Шапочки ремонта ЯМЗ-536 |
| `kb/data/marks.json` | Пустой объект |
| `kb/data/empty-pages.json` | Ключи пустых сканов без текста |
| `tests/test_catalog.py` | Каталог и пять двигателей парка |
| `tests/test_normalize.py` | Леммы, группы `OR`, запрос, текст для агента |
| `tests/test_search.py` | Слоты, промах, цитата, число, переход |
| `tests/test_extract_anchor.py` | Якорь листа 27 и строка моментов листа 68 |

---

### Task 1: Каталог

**Files:**
- Create: `kb/data/catalog.json`
- Create: `kb/catalog.py`
- Test: `tests/test_catalog.py`

**Interfaces:**
- Consumes: нет
- Produces: `Document`, `CATALOG`, `manuals_for(engine_model)`, `UnknownEngine`

- [ ] **Step 1: Write the failing test**

```python
from kb.catalog import UnknownEngine, manuals_for

UAZ = "Руководство по эксплуатации, техническому обслуживанию и ремонту"
ZMZ5234 = "Двигатели ЗМЗ-5234.10 со сцеплением. Руководство по ремонту"

def test_fleet_engines_match_the_catalog():
    assert manuals_for("ЗМЗ-40904.10") == (UAZ,)
    assert manuals_for("ЗМЗ-40905.10") == (UAZ,)
    assert manuals_for("ЗМЗ-5234.10") == (ZMZ5234,)
    assert manuals_for("ЯМЗ-236М2") == ("236-3902150-Б РЭ", "236.01.01 РК")
    assert manuals_for("ЯМЗ-536") == ("536.3902150 РЭ", "536.01.02 РК")

def test_unknown_engine():
    for raw in ("ЯМЗ-238", "ЯМЗ-236M2", "ЯМЗ–536", "ЯМЗ-536 ", "МАЗ-5337"):
        try:
            manuals_for(raw)
        except UnknownEngine:
            continue
        raise AssertionError(raw)
```

`ЯМЗ-236M2` во втором тесте — с латинской `M`. `ЯМЗ–536` — с длинным тире.

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_catalog.py -v`
Expected: FAIL, `kb.catalog` не найден

- [ ] **Step 3: Write minimal implementation**

`catalog.py` читает `kb/data/catalog.json`. Строки — шесть объектов таблицы выше: `filename`, `pages`, `manual`, `engines`, `role`, `see_page`, `toc_pages`. `manuals_for` возвращает кортеж `manual` либо бросает `UnknownEngine`. Новая книга добавляется строкой JSON. Без якоря у неё `see_page` равен `off` и `toc_pages` пуст.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_catalog.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add kb/catalog.py kb/data/catalog.json tests/test_catalog.py
git commit -m "Load the manual catalog from JSON and lock the fleet engines."
```

### Task 2: Снятие текста и схема SQLite

**Files:**
- Create: `kb/extract.py`
- Create: `kb/db.py`
- Create: `kb/data/empty-pages.json`
- Test: `tests/test_extract_anchor.py`

**Interfaces:**
- Consumes: `Document` из `kb.catalog`
- Produces: `extract_pages(path) -> list[tuple[int, str, str]]`, `connect(path) -> sqlite3.Connection`

Схема `pages`: `id`, `manual`, `pdf_page`, `raw_text`, `lines_text`, `search_text`, `kind` (`body`|`toc`), `module_code`. Уникальная пара `(manual, pdf_page)`. `pdf_page` — номер страницы PyMuPDF плюс 1. `module_code` в этой задаче пустой.

- [ ] **Step 1: Write the failing test**

```python
from pathlib import Path
from kb.extract import extract_pages

def test_yamz536_characteristic_is_pdf_page_27():
    path = Path("doc/база-знаний/yamz-536_re_2016.pdf")
    pages = {number: raw for number, raw, _lines in extract_pages(path)}
    assert "ТЕХНИЧЕСКАЯ ХАРАКТЕРИСТИКА" in " ".join(pages[27].split())
    assert pages[27].lstrip().startswith("26")

def test_yamz236_operation_page_68_keeps_torque_on_one_line():
    path = Path("doc/база-знаний") / "ЯМЗ_236_руководство по эксплуатации.pdf"
    pages = {number: lines for number, _raw, lines in extract_pages(path)}
    line = next(
        item for item in pages[68].splitlines()
        if "вертикальные" in item.casefold() and "430-470" in item
    )
    assert "затяжк" in pages[68].casefold()
    assert " 4 " not in f" {line} "
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_extract_anchor.py -v`
Expected: FAIL, модуль не найден

- [ ] **Step 3: Write minimal implementation**

`extract_pages` на каждый лист возвращает `(index + 1, raw_text, lines_text)`.

`raw_text` — `page.get_text("text") or ""`.

`lines_text` собирается из `page.get_text("words")`:

- слова, у которых `y` различается не больше чем на 2, составляют одну строку;
- внутри строки порядок по `x`;
- соседние токены с зазором меньше 1,5 pt склеиваются без пробела, остальные разделяются пробелом;
- `get_text(..., sort=True)` не вызывается.

На листе 68 эксплуатации ЯМЗ-236 это ставит «вертикальные» и «430-470» на одну строку, склеивает «затяжк» с «и» и «(» «4» «3-47)» в «(43-47)». Одинокая «4» токеном момента не остаётся.

`init_db` создаёт таблицы. `kind` равен `toc`, если `pdf_page` есть в `toc_pages`, иначе `body`.

`empty-pages.json` — объект с ключами `"271"`, `"272"`, `"273"`, `"277"`, `"278"`, `"280"` и пустыми строками. Сборка подставляет непустую строку вместо пустого `raw_text` только для этих листов ремонта ЯМЗ-236. Пустая строка лист не наполняет.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_extract_anchor.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add kb/extract.py kb/db.py kb/data/empty-pages.json tests/test_extract_anchor.py
git commit -m "Extract PDF text and rebuild table lines by word coordinates."
```

### Task 3: Поисковая копия и разбор запроса

**Files:**
- Create: `kb/normalize.py`
- Create: `kb/data/synonyms.json`
- Create: `kb/data/headers.json`
- Test: `tests/test_normalize.py`

**Interfaces:**
- Consumes: нет
- Produces: `to_search_text(lines, headers=()) -> str`, `query_lemmas(text) -> list[list[str]]`, `match_expr(groups) -> str`, `synonym_query(groups) -> str | None`, `agent_text(raw, pdf_page) -> str`

- [ ] **Step 1: Write the failing test**

```python
from kb.normalize import agent_text, match_expr, query_lemmas, to_search_text

def test_genitive_plural_joins_nominative():
    assert "гайка" in to_search_text("Момент затяжки гаек головки")
    assert ["гайка"] == query_lemmas("гаек")[0][:1] or "гайка" in query_lemmas("гаек")[0]

def test_parses_of_one_word_are_or_and_words_are_and():
    expr = match_expr(query_lemmas("коренных"))
    assert "коренной" in expr and "корить" in expr
    assert " AND " not in expr
    assert " OR " in expr
    both = match_expr(query_lemmas("момент коренных"))
    assert " AND " in both

def test_header_is_removed_from_search_copy_only():
    raw = "Руководство по ремонту\nМомент затяжки гаек"
    search = to_search_text(raw, headers=("Руководство по ремонту",))
    assert "руководство" not in search
    assert "гайка" in search

def test_fault_code_comma_and_question_mark_do_not_reach_match():
    assert query_lemmas("F08") == []
    groups = query_lemmas("Какой момент затяжки? F01")
    expr = match_expr(groups)
    assert "f01" not in expr and "?" not in expr and " AND " in expr
    turbo = query_lemmas("Турбокомпрессор, наддув")
    assert len(turbo) == 2
    assert "," not in match_expr(turbo)

def test_agent_text_drops_printed_page_line_only():
    assert agent_text("26\nТЕХНИЧЕСКАЯ ХАРАКТЕРИСТИКА", 27).startswith("ТЕХНИЧЕСКАЯ")
    body = agent_text("Момент 135\nСтраница 4", 10)
    assert body.endswith("135")
    assert "Страница" not in body
    assert agent_text("236\n238", 7).startswith("236")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_normalize.py -v`
Expected: FAIL, модуль не найден

- [ ] **Step 3: Write minimal implementation**

`to_search_text` читает уже собранные строки:

- удалить `U+00AD`;
- дефис в конце строки и следующая строчная кириллица: склеить, если лучший разбор pymorphy3 имеет оценку не ниже 0,5 и часть речи существительного, прилагательного, глагола, инфинитива, причастия, деепричастия или наречия; иначе лемматизировать обломки по отдельности;
- пара «корен-ных» склеивается в лемму `коренной`, даже если порог 0,5 её отвергает;
- выкинуть строки, которые целиком есть в `headers`;
- токен из одних согласных или токен с цифрой писать в нижнем регистре без pymorphy3;
- иначе записать все `normal_form` разборов pymorphy3;
- после леммы заменить `ё` на `е`;
- `Н·м` и `кгс·м` заменить на токены `нм` и `кгсм`.

`query_lemmas` выкидывает токен `F` и цифры, знаки `? : . % , ()` и частицы `и в на по для при или от до не что как это какой какая какое какие`. На каждое оставшееся слово возвращает список: все `normal_form` плюс синонимы этого слова. `match_expr` соединяет разборы одного слова через `OR`, слова через `AND`, и кавычит фразы сам. Сырой ввод пользователя в `MATCH` не подставляется. Режим `OR` на весь запрос функция не строит.

`synonyms.json`:

```json
{
  "lemmas": {
    "затяжка": ["затянуть", "затягивать", "подтяжка"]
  },
  "phrases": [
    {"all": ["дизельный", "топливоподача"], "instead": "тнвд"}
  ]
}
```

`synonym_query` возвращает `"тнвд"`, когда в группах запроса есть и `дизельный`, и `топливоподача`. Иначе `None`.

`headers.json` для `536.01.02 РК` содержит пять строк: «Руководство по ремонту», «двигателей ЯМЗ-536, ЯМЗ-5361,», «ЯМЗ-5363, ЯМЗ-53602, ЯМЗ-53622, ЯМЗ-53642», «Действительно: Все», «2013-02-12».

`agent_text` снимает первую строку, если она состоит из одного целого и это целое равно `pdf_page` или `pdf_page - 1`. Снимает последнюю строку вида «Страница N». Остальные числа не трогает.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_normalize.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add kb/normalize.py kb/data/synonyms.json kb/data/headers.json tests/test_normalize.py
git commit -m "Lemmatize queries as OR-groups and strip the printed page line."
```

### Task 4: Полнотекст, промах и цитата

**Files:**
- Create: `kb/search.py`
- Create: `kb/quote.py`
- Test: `tests/test_search.py`

**Interfaces:**
- Consumes: `manuals_for`, `to_search_text`, `query_lemmas`, `match_expr`, `synonym_query`, `agent_text`, соединение SQLite
- Produces:
  - `PageHit(manual, pdf_page, raw_text, text, role)`
  - `SearchResult(pages, no_hit)`
  - `search(conn, engine_model, text, *, fault_code=None, diagnosis=False) -> SearchResult`
  - `quote_supported(conn, manual, pdf_page, quote) -> bool`

Пока абзацев и векторов нет, FTS висит на `pages.search_text`, `rowid` равен `pages.id`. Косинуса нет. Листы `toc` в выдачу не входят. `role` читается из каталога по `manual`.

- [ ] **Step 1: Write the failing test**

```python
from kb.quote import quote_supported
from kb.search import search

def test_zmz_search_does_not_return_yamz(conn):
    result = search(conn, "ЗМЗ-5234.10", "форсунка")
    assert result.no_hit is False
    assert [hit.manual for hit in result.pages] == [
        "Двигатели ЗМЗ-5234.10 со сцеплением. Руководство по ремонту"
    ]
    assert result.pages[0].role == "repair"

def test_empty_and_is_a_miss(conn):
    missed = search(conn, "ЯМЗ-536", "можно ли ехать своим ходом")
    assert missed.pages == [] and missed.no_hit is True
    code_only = search(conn, "ЯМЗ-536", "F08")
    assert code_only.pages == [] and code_only.no_hit is True

def test_quote_rejects_paraphrase_empty_and_glued_digits(conn):
    assert quote_supported(conn, "236.01.01 РК", 10, "Произвести проверку и при необходимости замену")
    assert not quote_supported(conn, "236.01.01 РК", 10, "проверить и заменить")
    assert not quote_supported(conn, "236.01.01 РК", 10, "   ")
    assert not quote_supported(conn, "236.01.01 РК", 11, "231131")

def test_number_must_sit_on_the_same_rebuilt_line(conn):
    assert quote_supported(conn, "236-3902150-Б РЭ", 68, "вертикальные 430-470")
    assert not quote_supported(conn, "236-3902150-Б РЭ", 68, "вертикальные 4")
```

Фикстура `conn` создаёт базу в памяти. В ней лист ЗМЗ и лист ЯМЗ с леммой `форсунка`, лист ЯМЗ-536 со словами «холостой ход», лист `236.01.01 РК` / страница 10 с сырым текстом «Произвести проверку и при необходимости замену», страница 11 с сырым текстом «23\n1131». Лист 68 хранит сырой поток, где «вертикальные» и «4» на разных строках, а `lines_text` — «вертикальные 430-470 (43-47)».

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_search.py -v`
Expected: FAIL, функции не найдены

- [ ] **Step 3: Write minimal implementation**

`search` берёт `manuals_for(engine_model)` и ищет только их. Пустые леммы дают пустой `SearchResult` без вызова FTS. Иначе `MATCH` строится через `match_expr`. Пустой результат при непустом `synonym_query` повторяется одним `AND` этой фразы. Второго режима `OR` нет. Сортировка `ORDER BY bm25(pages_fts)`. После снятия `toc` в ответе не больше четырёх `PageHit`. Однолеммный запрос пропускает лист, в чьём `lines_text` лемма встречается только в строке длиннее шести слов.

`text` у `PageHit` равен `agent_text(raw_text, pdf_page)`.

`quote_supported` читает `raw_text` и `lines_text`. Пустая нормализованная фраза — `false`. Словесная проверка — подстрока `raw_text` после нормализации из ограничений. Если во фразе есть числовой токен, каждый такой токен должен целиком встречаться в той строке `lines_text`, где стоят остальные слова фразы. Подстрока более длинного токена не считается.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_search.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add kb/search.py kb/quote.py tests/test_search.py
git commit -m "Return a miss instead of a weak page and check numbers on the rebuilt line."
```

### Task 5: Абзацы, векторы и сборка индекса

**Files:**
- Create: `kb/chunk.py`
- Create: `kb/embed.py`
- Create: `kb/build.py`
- Modify: `kb/search.py`
- Modify: `kb/db.py`
- Test: `tests/test_search.py`

**Interfaces:**
- Consumes: `extract_pages`, `to_search_text`, `CATALOG`
- Produces: `split_page(raw_text, max_chars) -> list[tuple[int, int, str]]`, `EmbeddingClient.embed(texts, role)`, `build_index(pdf_dir, out_dir)`

`EmbeddingClient.embed` внутри различает `query` и `document`. В чужой JSON поле `role` не отправляется.

- `EMBEDDING_PROVIDER=openai` или пусто: `POST {"model", "input"}`, чтение `data[].embedding`.
- `EMBEDDING_PROVIDER=yandex`: `modelUri` документа или запроса и тело `{"modelUri", "text"}` на одну строку.
- Префикс `query:` / `passage:` дописывается только при `EMBEDDING_PREFIX=e5`.

Ключ берётся из `EMBEDDING_API_KEY`. Если `EMBEDDING_URL` пуст, векторы не пишутся. Если имя модели, размерность, хеш нарезки или число строк в `vectors.json` не совпали с запросом и с числом абзацев, косинус не считается и слоты остаются у полнотекста.

- [ ] **Step 1: Write the failing test**

```python
from kb.chunk import split_page

def test_chunk_does_not_cross_the_given_text():
    parts = split_page("абзац один.\n\nабзац два.", max_chars=12)
    text = "".join(part[2] for part in parts)
    assert "абзац один." in parts[0][2]
    assert "абзац два." not in parts[0][2]
    assert text.count("абзац два.") == 1
```

И тест слотов: лист, выигравший полнотекст, не занимает ещё и векторное место; косинус не вызывается, когда `AND` пуст; при непустом `AND` второй канал добавляет другой `pdf_page`.

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_search.py::test_chunk_does_not_cross_the_given_text -v`
Expected: FAIL

- [ ] **Step 3: Write minimal implementation**

`split_page` режет `raw_text` по пустой строке, не превышая `max_chars`, и возвращает `(start, end, raw_slice)`. Хвост с чужим абзацем не склеивается. Поисковая копия строится из строк `lines_text`, попавших в этот срез, а не из уже лемматизированного листа.

`build_index` проверяет каждую строку каталога, а не число «шесть». Пишет таблицу абзацев `(manual, pdf_page, ord, search_text, start, end)`. FTS висит на ней. Порядок строк `vectors.f32` равен порядку этих абзацев. Пустой абзац в матрицу не входит. Для `536.01.02 РК` `module_code` заполняется кодом модуля с листа; тест сборки на листе 584 ждёт `536-20-050020-050`. Новая пара файлов подменяет старую только в конце. Косинус — одно матричное умножение NumPy по строкам разрешённых `manual`, не цикл на чистом Python.

Порядок слотов: до двух листов FTS после `AND`, затем до двух новых листов косинуса. Косинус после пустого `AND` не запускается. `kind=toc` пропускается. Продолжение листа добавляется в тот же слот по правилу квоты.

Задача 4 остаётся временной схемой до этой таблицы: после задачи 5 поиск читает абзацы.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_search.py tests/test_normalize.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add kb/chunk.py kb/embed.py kb/build.py kb/search.py kb/db.py tests/test_search.py
git commit -m "Build paragraph vectors and add them only after a lexical hit."
```

### Task 6: Переход по печатному номеру и запрос неисправности

**Files:**
- Create: `kb/see_page.py`
- Create: `kb/data/marks.json`
- Modify: `kb/search.py`
- Test: `tests/test_search.py`

**Interfaces:**
- Consumes: `Document.see_page`, `Document.pages`
- Produces: `resolve_printed(document, printed: int) -> int | None`

- [ ] **Step 1: Write the failing test**

```python
from kb.catalog import CATALOG
from kb.see_page import resolve_printed

def test_printed_page_rules():
    by_manual = {item.manual: item for item in CATALOG}
    assert resolve_printed(by_manual["536.3902150 РЭ"], 26) == 27
    assert resolve_printed(by_manual["236-3902150-Б РЭ"], 5) == 5
    assert resolve_printed(by_manual["536.01.02 РК"], 4) is None
```

Рядом четыре теста поиска:

- пустой `marks.json` и текст «форсунка» при `fault_code="F01"` возвращает лист полнотекста;
- пометка на `manual` ЗМЗ при двигателе ЯМЗ в слоты не попадает;
- «Дизельная топливоподача» при двигателе ЗМЗ-5234.10, когда в фикстуре есть только лист со словом «карбюратор», даёт `no_hit` и этот лист не возвращает;
- лист, где «зажигание» встречается лишь во фразе «Курение, зажигание спичек и пользование открытым огнем», по запросу «Зажигание» не возвращается; лист со строкой «Система зажигания» возвращается.

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_search.py::test_printed_page_rules -v`
Expected: FAIL

- [ ] **Step 3: Write minimal implementation**

`identity` возвращает номер, если `1 <= printed <= document.pages`, иначе `None`. `plus_one` возвращает `printed + 1` в тех же пределах. `off` возвращает `None`.

`marks.json` — объект `{}`. Задача его не наполняет. Чужой `manual` в ячейке не попадает в слоты. Код неисправности в `MATCH` не пишется.

За запрос выполняется не больше одного `resolve_printed`. Условие: лучшее сырое попадание — `toc` этого же `manual` и `see_page` не `off`. Число читается из строки содержания, в которую вошли слова запроса. Если у этой строки числа нет, берётся число следующей строки. Первое число листа содержания целью не является. У `536.3902150 РЭ` к прочитанному числу прибавляется 1.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_search.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add kb/see_page.py kb/search.py kb/data/marks.json tests/test_search.py
git commit -m "Resolve a printed page from the matching contents line."
```

### Task 7: Команды для агента

**Files:**
- Create: `kb/__main__.py`
- Create: `.gitignore`
- Test: `tests/test_search.py`

**Interfaces:**
- Consumes: `search`, `quote_supported`
- Produces: JSON в stdout

Вызов из процесса — функции `search` и `quote_supported`. `python -m kb` — оболочка для README. Отдельный процесс на каждый вопрос не поднимается.

- [ ] **Step 1: Write the failing test**

```python
import json
import subprocess
import sys

def test_quote_cli_rejects_paraphrase(tmp_path, built_index):
    result = subprocess.run(
        [sys.executable, "-m", "kb", "quote",
         "--index", str(built_index),
         "--manual", "236.01.01 РК", "--page", "10",
         "--text", "проверить и заменить"],
        capture_output=True, text=True, check=True,
    )
    assert json.loads(result.stdout) == {"supported": False}

def test_search_cli_reports_a_miss(tmp_path, built_index):
    result = subprocess.run(
        [sys.executable, "-m", "kb", "search",
         "--index", str(built_index),
         "--engine", "ЯМЗ-536", "--text", "F08"],
        capture_output=True, text=True, check=True,
    )
    assert json.loads(result.stdout) == {"pages": [], "no_hit": True}
```

`built_index` — каталог с базой из фикстуры Task 4. В выдаче поиска поле `text` равно тексту для агента, не леммам и не `lines_text`.

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_search.py::test_quote_cli_rejects_paraphrase -v`
Expected: FAIL

- [ ] **Step 3: Write minimal implementation**

`python -m kb search --index DIR --engine ЯМЗ-536 --text "..."` печатает `{"pages": [{"manual", "pdf_page", "text", "role"}], "no_hit": false}`. Неизвестный двигатель завершается кодом 2 и JSON `{"error": "unknown_engine"}`. `python -m kb quote ...` печатает `{"supported": true|false}`. `python -m kb build --pdf-dir doc/база-знаний --out kb/index` собирает индекс.

`.gitignore` содержит `kb/index/` и `doc/база-знаний/*.pdf`.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_catalog.py tests/test_normalize.py tests/test_search.py tests/test_extract_anchor.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add kb/__main__.py tests/test_search.py .gitignore
git commit -m "Expose search misses and quote checks as a JSON command."
```

## Проверка плана

- Каталог в JSON, пять двигателей парка, сырой текст, строки по координатам, группы лемм, `AND` без отката в `OR`, `no_hit`, четыре слота, цитата, число на собранной строке, векторы после лексического попадания, пустые пометки и печатный номер разобраны по задачам 1–7.
- `description` в условие поиска не входит. Название неисправности ищется само, «дизельная топливоподача» вторым проходом ищет «тнвд».
- Текст для агента не начинается с печатного номера. В заявку копируются `manual` и `pdf_page` из `PageHit`.
- OCR всего корпуса, S3, Qdrant, FAISS, Chroma, RRF и чат-модель задачами не создаются. Пустые сканы 271, 272, 273, 277, 278 и 280 ждут ручную расшифровку и до неё в выдачу не попадают.
- Подстрока «ремонт» заменена полем `role`. Фильтр тома не режет колонки внутри листа.
- Имена `search`, `quote_supported`, `PageHit`, `SearchResult`, `resolve_printed`, `UnknownEngine` в задачах совпадают.
