# proxymypip

Компактный кеширующий PyPI-прокси для `pip` и `uv`.

Полезен, когда:
- PyPI недоступен или работает медленно с одного сервера, но доступен с другого;
- хочется ускорить пересборку Docker-образов за счёт локального кеша колёс;
- нужна простая альтернатива devpi/bandersnatch без БД и миграций.

## Возможности

- PEP 503 Simple API — прозрачно работает с `pip`, `uv`, `poetry`, `pdm`.
- Файлы кешируются на диск (wheel-ы и sdist иммутабельны).
- Индексы кешируются с TTL; при падении upstream отдаётся stale-копия.
- Конкурентные запросы на один файл коалесцируются — параллельные сборки не дублируют скачивание.
- SHA256 из URL-фрагментов сохраняются — `pip` верифицирует хеши как обычно.
- Простой LRU: при превышении `MAX_CACHE_MB` самые старые файлы удаляются.
- Прокси и админ-панель — раздельные модули (`proxy.py` / `admin.py`) в одном процессе на двух портах.
- Информативный read-only дашборд: размер, занятость диска, разбивка wheels/sdists, топ пакетов, распределение по Python-тегам и платформам, кандидаты на эвикцию.

## Быстрый старт

```bash
git clone https://github.com/AlexBSoft/proxymypip
cd proxymypip
docker compose up -d --build
```

После старта:

- `http://HOST:8080/simple/` — PyPI-совместимый индекс для pip/uv
- `http://HOST:8090/` — веб-панель со статистикой

## Использование

### pip (CLI)

```bash
pip install --index-url http://HOST:8080/simple/ \
            --trusted-host HOST \
            requests
```

### pip (постоянно, через `pip.conf`)

```ini
# ~/.pip/pip.conf  или  /etc/pip.conf
[global]
index-url = http://HOST:8080/simple/
trusted-host = HOST
```

### uv

```bash
UV_INDEX_URL=http://HOST:8080/simple/ uv pip install requests
```

или в `pyproject.toml`:

```toml
[[tool.uv.index]]
url = "http://HOST:8080/simple/"
default = true
```

### Dockerfile

```dockerfile
RUN pip install --index-url http://HOST:8080/simple/ \
                --trusted-host HOST \
                -r requirements.txt
```

### Poetry

```bash
poetry source add --priority=primary mirror http://HOST:8080/simple/
```

## Конфигурация

Всё через переменные окружения в `docker-compose.yml`:

| Переменная | По умолчанию | Описание |
|------------|--------------|----------|
| `UPSTREAM` | `https://pypi.org` | Источник индексов |
| `FILES_UPSTREAM` | `https://files.pythonhosted.org` | Источник файлов |
| `INDEX_TTL` | `600` | Сколько секунд считать индекс свежим; `0` — никогда не обновлять |
| `PROXY_PORT` | `8080` | Порт PyPI-прокси внутри контейнера |
| `ADMIN_PORT` | `8090` | Порт веб-панели внутри контейнера |
| `CACHE_DIR` | `/cache` | Куда складывать кеш |
| `PROXY` | — | Исходящий HTTP(S)-прокси до upstream, напр. `http://user:pass@proxy:3128` |
| `MAX_CACHE_MB` | `0` | Лимит на размер кеша файлов в мегабайтах; `0` — без лимита. При превышении удаляются самые старые файлы (по mtime) до 90% от лимита. Каждый cache hit обновляет mtime → получается LRU. |

## Бенчмарк

В репозитории есть [bench.sh](bench.sh), который через `pip download` тянет набор увесистых пакетов тремя способами и сравнивает время:

1. напрямую с PyPI;
2. через прокси с пустым кешем (cold);
3. через прокси с прогретым кешем (warm).

`pip download` (а не `install`) выбран намеренно: он не распаковывает колёса и не запускает сборку, поэтому замер изолирует именно сетевую часть, которую и ускоряет прокси.

```bash
./bench.sh
# или со своим набором пакетов:
PACKAGES="numpy pandas scipy scikit-learn" ./bench.sh
```

Пример вывода (быстрый канал до PyPI, ~78 MB пакетов):

```
Packages: numpy pandas scipy scikit-learn requests fastapi sqlalchemy pydantic httpx uvicorn
============================================
[1/3] direct PyPI
  install                   12.66s
[2/3] proxy cold (empty cache)
  install                   15.22s
[3/3] proxy warm (populated cache)
  install                    6.58s
============================================
Warm cache is 1.9x faster than direct (6.1s saved per install).

Cache footprint:
78M     /cache/files
19M     /cache/index
```

Cold-проход примерно равен прямому (плюс один прыжок), warm упирается только в локальный диск.

На медленном канале выигрыш масштабируется по факту скачивания: те же 78 MB на 1 Mbit/s — это ~10 минут напрямую и секунды по локальной сети из прогретого кеша. Чем хуже upstream-канал, тем нагляднее эффект.

## Как это работает

1. `pip` запрашивает `GET /simple/<pkg>/` — прокси отдаёт индекс из кеша или тянет с upstream.
2. В HTML индекса абсолютные ссылки на `files.pythonhosted.org` переписываются в относительные `/files/...`. Фрагменты `#sha256=...` сохраняются.
3. `pip` запрашивает `GET /files/...` — прокси отдаёт файл с диска или скачивает с upstream, пишет в `.tmp`, атомарно переименовывает.
4. Веб-панель просто читает `CACHE_DIR/files` и отдаёт HTML со статистикой.

Кеш — это обычные файлы на диске. Чтобы что-то удалить, остановите контейнер и удалите файлы из `./cache/files` или `./cache/index`.

## Бэкенд-стек

- Python 3.12
- [Starlette](https://www.starlette.io/) + [uvicorn](https://www.uvicorn.org/)
- [httpx](https://www.python-httpx.org/)

~200 строк кода в [server.py](server.py).

## Известные ограничения

- Нет аутентификации — рассчитан на работу в доверенной сети или за reverse proxy.
- Не поддерживает upload (это mirror, не репозиторий).
- Нет автоматической очистки старых файлов — управляется вручную.
- Один upstream-индекс; для нескольких источников запустите несколько экземпляров.

## Лицензия

MIT
