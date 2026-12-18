# Cactus Roulette · команда №7

В интерфейсе проект называется «Помощник растений». Пользователь ведёт коллекцию кактусов, загружает фото, распознаёт вид, сравнивает снимки и собирает таймлапс. **Результат — MP4. Генерации GIF в этой версии нет.**

Мой вклад — [уточнить мой вклад].

## Сервисы и конфигурация

| Компонент | Файлы |
|---|---|
| Браузер, API Gateway, FastAPI | `index.html`, `gateway.yaml`, `api.py` |
| VPC, Managed PostgreSQL, Lockbox | `infra.py`, `schema.sql`, `common.py` |
| Object Storage (S3), CORS, Message Queue, IAM, Container Registry | `services.py` |
| ВМ, Docker Compose, публикация заданий, ML и FFmpeg | `machine.py`, `bootstrap.sh`, `Dockerfile`, `compose.yaml`, `worker.py`, `model/` |
| Monium | `telemetry_setup.py`, `dashboard.py`, `alerts.json` |

## Воспроизводимое демо без облака

Из корня распакованного проекта в Linux нужны `uv` и FFmpeg с libx264.

```bash
uv venv --python 3.12
uv pip install -r requirements-dev.txt
env -u TEST_URL TEST_IMAGE="$PWD/demo/cactus.jpg" .venv/bin/python test_flow.py
```

Тест использует [снимок iNaturalist, CC0](https://inaturalist-open-data.s3.amazonaws.com/photos/758075830/medium.jpg), временный PostgreSQL и эмуляцию S3 и очередей через Moto. Он создаёт две записи фото, запускает обработчик и удаляет тестовые данные. Признак успеха в терминале — `video, isolation and deletion ok`. Файл на диске не остаётся.

## Запуск с нуля в Yandex Cloud

**Создаёт платные ресурсы.** Стенд команды остановлен. Для нового стенда используйте чистую копию проекта и пустой каталог облака. Нужны зависимости выше, `ssh-keygen` и настроенный `yc` с правами создавать ресурсы и назначать роли. Замените значение `folder` в `infra.py` на ID нового каталога.

```bash
source .venv/bin/activate
python infra.py
python services.py
python telemetry_setup.py
python -c 'from infra import yc; print(yc("managed-postgresql cluster get", "cactus")["health"])'
```

Дождитесь `ALIVE`, повторяя последнюю команду. Если права очередей ещё не применились, повторите `python services.py`.

```bash
python machine.py
python release.py
python dashboard.py
export TEST_URL="$(python -c 'from infra import yc; print("https://" + yc("serverless api-gateway get", "cactus")["domain"])')"
echo "$TEST_URL"
```

Дождитесь страницы входа по выведенному адресу. На ВМ `bootstrap.sh` создаёт `/opt/cactus/{.env,api.env,ml.env,video.env}` из параметров выпуска и Lockbox. `.env.example` служит справкой. В консоли Monium вручную создайте пять правил по `alerts.json`, заменив проект на `folder__<ID каталога>`. Каналы уведомлений отключены.

## Проверка в браузере

1. Создайте аккаунт и профиль кактуса. Через «Добавить фото» загрузите пять JPEG по одному. В разделе «Сеть» браузера проверьте `POST /api/v1/photos/upload-url`, прямой POST в Object Storage и `POST /api/v1/photos/{id}/complete`.
2. Отметьте пять снимков и нажмите «Создать таймлапс». В `POST /api/v1/cacti/{id}/timelapses` должны быть пять разных `photo_ids`. API возвращает HTTP 202, `task_id` и `timelapse_id`. Из таблицы `task_outbox` издатель отправляет задание в `video-tasks`.
3. Обработчик читает выбранные фото из S3 по времени загрузки. После `completed` откройте «Таймлапсы» → «Смотреть» → «Открыть MP4». Ожидается около 5 секунд видео. `GET /api/v1/timelapses/{id}` выдаёт `video_url` на 15 минут. В бакете файл лежит в `timelapses/{user_id}/{timelapse_id}.mp4`.

## Отличия от согласованного сценария

| Обсуждали | Реализация, причина и проверка |
|---|---|
| Предподписанная ссылка | Подписанная POST-форма с URL и полями позволяет S3 ограничить размер файла (ТЗ, стр. 17). Загрузка остаётся прямой. На шаге 1 проверьте `upload.url` и `upload.fields`. |
| До пяти фото по ID | Допустимы 2–60 фото одного кактуса (ТЗ, стр. 42). Пять проходят, шестое тоже, одно отклоняется. Повторите шаг 2 с шестью фото. Почему изменён предел — [уточнить причину]. |
| GIF | FFmpeg создаёт MP4/H.264 (ТЗ, стр. 22). Требование получить GIF не выполнено. На шаге 3 проверьте расширение и тип `video/mp4`. Почему изменён формат — [уточнить причину]. |

## Что сдать

После заполнения пропусков выполните `.venv/bin/python pack.py`. Приложите `plant-helper.zip` с исходниками, конфигами, весами, этим README и воспроизводимым демо (`test_flow.py` и `demo/cactus.jpg`). Секреты, рабочие файлы окружения и `.deploy/` в архив не входят.
