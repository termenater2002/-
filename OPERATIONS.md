# Эксплуатация «Помощника растений»

[Открыть приложение](https://d5dascc90h57ecoegp4j.g3ab4gln.apigw.yandexcloud.net/)

Для начала работы создайте аккаунт с email и паролем длиной 8–256 символов. Подтверждение почты, восстановление пароля и внешняя рассылка в MVP не предусмотрены.

## Работа с коллекцией

1. Выберите «Добавить кактус». Можно сразу создать профиль с названием или выбрать JPEG, PNG или WebP до 10 МиБ. Камера и галерея доступны через системный диалог файла.
2. Прикрепление фото к новому профилю автоматически запускает распознавание. Нажмите на предложенное название или найдите вариант через поиск. Доступно сохранение без вида.
3. Откройте растение и добавьте ещё один снимок. Кнопка «Анализ» сравнит его с предыдущими. Визуальные признаки зависят от ракурса, фона и света. Описание кадра не является диагнозом.
4. Отметьте 1–5 фото для GIF и нажмите «Создать GIF». Для видео отметьте 2–60 фото и нажмите «Создать таймлапс». Можно вернуться в профиль и проверить готовность. Нажатие «Смотреть» обновляет ссылку. Оригиналы открываются нажатием на фото.
5. Совет в карточке зависит от вида и сезона. В «Советах» доступны информационные уведомления с отметкой о прочтении. Выход расположен в «Профиле».

## Фактическая инфраструктура

| Компонент | Параметры |
|---|---|
| Каталог | `b1g1d1akaj34fqsj286i`, регион ru-central1 |
| Compute Cloud | Одна ВМ cactus, ru-central1-d, standard-v3, 2 vCPU 100%, 4 ГБ, Ubuntu 24.04 LTS, network-hdd 20 ГБ, частный адрес 10.10.3.10, динамический публичный IP для исходящего трафика |
| VPC | cactus, подсети 10.10.1.0/24, 10.10.2.0/24, 10.10.3.0/24 в a, b, d. Группа cactus-app принимает TCP 8000 от 198.19.0.0/16 служебной сети шлюза и SSH только от двух административных /32. Исходящий трафик ВМ разрешён. |
| API Gateway | cactus, HTTPS для браузера, HTTP внутри VPC, [gateway.yaml](gateway.yaml). Файлы передаются напрямую по HTTPS в Object Storage. |
| Managed PostgreSQL | cactus, один хост PostgreSQL 16, s3-c2-m8, network-ssd 20 ГБ, ru-central1-d, публичный IP отключён. Группа cactus-db разрешает TCP 6432 от cactus-app. TLS verify-full с CA Яндекса. База и владелец cactus. Ежедневные копии 7 дней. |
| Object Storage | `cactus-b1g1d1akaj34fqsj286i`, STANDARD, лимит 10 ГиБ. Публичные чтение, листинг и конфигурация закрыты. CORS для домена приложения, GET, HEAD, POST. |
| Message Queue | Standard ml-tasks и video-tasks с видимостью 300 и 1800 секунд. maxReceiveCount=3, отдельные ml-tasks-dlq и video-tasks-dlq. |
| Container Registry | `cr.yandex/crpv3v1gv56ajitlcdg7`, репозитории api, ml, video. Publisher использует образ api. Compose запускает четыре процесса в отдельных контейнерах. |
| IAM и Lockbox | cactus-api с ymq.writer, cactus-ml и cactus-video с ymq.reader. Права очередей на уровне каталога. ACL чтения и записи выданы трём аккаунтам в одном бакете. cactus-deploy читает секрет cactus, публикует образы в реестр проекта и передаёт телеметрию. |
| Monium | Проект `folder__b1g1d1akaj34fqsj286i`, service=cactus, дашборд cactus-health, ID `fbeofmsunvmsra3sonke`. |

## Код и API

[Интерфейс](index.html) работает без сборщика. [FastAPI](api.py) обслуживает / и /api/v1. [Общий модуль](common.py) инициализирует [схему](schema.sql) и справочник [видов](species.json). [Обработчики](worker.py) реализуют Outbox, очистку, генерацию WebP, ML, GIF через Pillow и MP4 через FFmpeg. [Контейнеры](compose.yaml) используют [Dockerfile](Dockerfile).

Все пути таблицы относятся к /api/v1. JSON в UTF-8. Защищённые методы требуют `Authorization: Bearer <access_token>`. При создании профиля, формы, анализа и видео нужен уникальный `Idempotency-Key`. Для повтора с тем же телом сохраняйте тот же ключ 24 часа. Списки возвращают items и next_cursor. limit по умолчанию 20, максимум 100. Ошибка содержит error.code, error.message, error.details и request_id.

| Методы | Данные |
|---|---|
| POST auth/register, auth/login | email, password. В ответе user и tokens. Argon2id, access 1800 секунд, refresh до 30 дней. |
| POST auth/refresh, auth/logout, GET users/me | refresh_token в теле обновления. Ротация хэша и отзыв сессии. Выход по Bearer. |
| GET species?query=, GET и POST cacti | name, необязательные species_id, photo_id. |
| GET, PATCH, DELETE cacti/{id} | В PATCH обязательное expected_version и изменения name, species_id, cover_photo_id. |
| POST photos/upload-url | purpose, content_type, file_size_bytes, опциональный cactus_id. Поля upload.fields и затем file отправляются multipart POST на upload.url. |
| POST photos/{id}/complete, GET photos/{id}/status, GET photos/{id}/access-url, DELETE photos/{id} | При species_recognition подтверждение создаёт задачу. Ссылки действуют 900 секунд. |
| POST photos/{id}/analysis, GET tasks/{id} | compare_with_photo_ids до трёх UUID, по умолчанию предыдущие снимки. 202 с Location. Опрос через 3–10 секунд. |
| GET cacti/{id}/history, GET и POST cacti/{id}/timelapses | В POST массив photo_ids и format (gif или mp4, по умолчанию mp4). Порядок задаётся uploaded_at и ID. |
| GET и DELETE timelapses/{id} | Когда файл готов, GET выдаёт временный gif_url либо video_url. Второе поле равно null. |
| GET cacti/{id}/recommendations, POST notifications/refresh, GET notifications, PATCH notifications/{id} | Сезонные материалы и отметка прочтения. |

### Контракт сборки

POST возвращает HTTP 202, Location, task_id, timelapse_id, format и статус pending_publish. Поддерживаются 1–5 уникальных ID для GIF, 2–60 для MP4. Ошибочный формат получает 400, неверное количество или дубли ID — 422. Клиент проверяет GET tasks/{task_id} и затем GET timelapses/{timelapse_id}. GIF хранится в timelapses/{user_id}/{timelapse_id}.gif. Его разрешение 720 × 540, длительность кадра одна секунда, повтор бесконечный. Идентичные соседние кадры могут объединяться кодировщиком. MP4 хранится по тому же шаблону с расширением .mp4. Для ранее поставленных задач без формата обработчик применяет mp4. Формат готового файла определяется по сохранённому ключу. Схема БД не менялась. Удаление результата отправляет его ключ в cleanup для удаления из S3.

### Обновление и воспроизведение

Python 3.12, yc CLI с действующим профилем, uv, для теста видео ffprobe. Веса включены в поставку. Создайте виртуальное окружение из корня проекта. Новый стенд требует отдельного свободного каталога проекта и замены значения folder в infra.py на ID этого каталога. Нужны ssh-keygen и права создавать ресурсы и назначать роли. Скрипты читают ID каталога из infra.py. В работающем проекте для обновления кода достаточно release.py. Сценарий первичного развёртывания предполагает, что указанные в файлах имена ресурсов свободны. Лицензии весов находятся в model/. Первичное развёртывание создаёт платные ресурсы. Не выполняйте этот блок повторно на действующем стенде.

```bash
uv venv --python 3.12
uv pip install -r requirements-dev.txt
.venv/bin/python infra.py
.venv/bin/python services.py
.venv/bin/python telemetry_setup.py
.venv/bin/python -c 'from infra import yc; print(yc("managed-postgresql cluster get", "cactus").get("health", "STARTING"))'
# Дождитесь ALIVE перед следующей командой.
.venv/bin/python machine.py
.venv/bin/python release.py
.venv/bin/python dashboard.py
.venv/bin/python verify_cloud.py
.venv/bin/python -c 'from infra import yc; print("https://" + yc("serverless api-gateway get", "cactus")["domain"])'
```

Дождитесь ALIVE для PostgreSQL перед выпуском и готовности IAM после создания аккаунтов. При задержке прав YMQ повторите services.py. Скрипты создают ресурсы с фиксированными именами. Скрипт release.py отправляет в закрытый бакет архив по явному перечню файлов, устанавливает его SHA-256 в метаданных. На ВМ сервис cactus сверяет хэш и получает секреты из Lockbox. Файлы api.env, ml.env, video.env, .env и ca.pem подготавливаются в /opt/cactus. В этом каталоге выполняются следующие команды. Внешний доступ к SSH с рабочего места во время развёртывания не прошёл, операции на ВМ выполнены через cloud-init и сервис обновления.

```bash
sudo docker compose build
sudo docker compose run --rm api python common.py
sudo docker compose up -d --no-build
sudo docker compose ps
```

Журнал выпуска доступен через journalctl -u cactus. Первые 12 минут observe.py отправляет фильтрованный снимок статуса в закрытый releases/status, его читает status.py. Для возврата к ранее проверенной версии задайте в метаданных release полный SHA-256 сохранённого архива из releases/. Проверяйте совместимость схемы. Не передавайте .deploy, локальные env-файлы, ключи или журналы yc вместе с исходниками.

## Мониторинг и восстановление

Откройте [Monium](https://monium.yandex.cloud/) → дашборды → «Помощник растений · контроль порогов». Пять графиков показывают значение и линию порога. Шестой показывает cactus.alert.* с состояниями 0 и 1. Агент раз в минуту отправляет OTLP и пишет THRESHOLD_EXCEEDED при превышении. Для расследования фильтруйте логи по request_id, task_id и code.

| Метрика | Предупреждение |
|---|---|
| cactus.ml_seconds | ожидание более 300 с |
| cactus.video_seconds | ожидание более 900 с |
| cactus.failures | доля неудачных среди завершённых за 15 минут более 5% |
| cactus.disk | занято более 80% диска |
| cactus.connections | более 80% max_connections PostgreSQL |

В разделе «Алерты и SLO» вручную созданы пять пороговых правил «Кактусы · …». [Снимок настроек](alerts.json) предназначен для сверки. Команда dashboard.py восстанавливает только дашборд. Для переноса правил используйте [форму Monium](https://yandex.cloud/ru/docs/monium/operations/alert/create-alert) и запрос вида `{project="folder__b1g1d1akaj34fqsj286i",service="cactus",name="cactus.ml_seconds"}` для каждой исходной метрики из таблицы.

Сравнивается последнее значение за 3 минуты с задержкой 30 секунд, строго больше указанного порога Warning. Дополнительно заданы пороги Alarm в порядке таблицы 330 с, 990 с, 10%, 90%, 90%. В строгой политике обе ситуации, отсутствие точек в окне и отсутствие метрик по селектору, дают Warning. Это позволяет обнаружить остановку экспорта. Предварительный расчёт в Monium подтвердил Warning для отсутствующего ряда и ряда без свежих точек. Боевой агент для этого не выключался. Внешние каналы не указаны. Для подключения создайте и подтвердите канал, затем выберите его в «Уведомлениях» каждого правила для Warning и Alarm и проверьте доставку с согласия получателя.

При отказе очереди записи остаются в task_outbox. Повторные доставки сериализует блокировка tasks. Временный сбой приводит к retrying, постоянный к failed. При разборе DLQ сопоставьте task_id с БД и исключите уже завершённые операции. После устранения причины можно создать новую задачу через интерфейс. Не удаляйте сообщение до сверки результата. Временные файлы FFmpeg живут в отдельном каталоге операции. Отложенная очистка БД повторяет удаление объектов. Срок для непривязанных и незавершённых фото 24 часа.

Для аварийного восстановления остановите запись, зафиксируйте момент сбоя UTC и выберите последнюю корректную копию в Managed PostgreSQL. Восстановите в отдельный закрытый кластер с той же сетью и группой cactus-db. Проверьте владельца, TLS, таблицы и количество записей, выборочно сопоставьте storage_key с бакетом. Переключите PGHOST для всех контейнеров и адрес в конфигурации развёртывания, затем запустите API и обработчики. Проверьте outbox и DLQ до возобновления записи. При ошибке верните старый адрес. Целевые RPO 24 часа и RTO 4 часа не измерялись. Копии PostgreSQL не содержат медиа. Версионирование бакета отключено.

Проверка [restore-check.sh](restore-check.sh) выполнена на той же ВМ. Дамп из Managed PostgreSQL восстановлен в одноразовый PostgreSQL 16 без сети в tmpfs, проверены 14 таблиц и 10 записей справочника. Ежедневная копия Managed PostgreSQL получила DONE. Восстановление именно из управляемой копии в дополнительный платный кластер не выполнялось.

## Проверки

Для регрессии локально требуются PostgreSQL из pgserver и системный FFmpeg. После установки зависимостей используйте Python 3.12. Для проверки готового приложения команды развёртывания не требуются.

Для повторения укажите TEST_IMAGE с путём к JPEG до 10 МиБ. Локальный прогон запускает временный PostgreSQL и эмулирует S3 и SQS через Moto. Облачные прогоны регистрируют аккаунты со случайными адресами example.com и паролями, удаляют тестовые растения. Удаление аккаунтов API не предусмотрено, записи тестовых пользователей остаются в БД.

```bash
unset TEST_URL
export TEST_IMAGE="$PWD/demo/cactus.jpg"
.venv/bin/python test_flow.py
export TEST_URL=https://d5dascc90h57ecoegp4j.g3ab4gln.apigw.yandexcloud.net
.venv/bin/python test_flow.py
.venv/bin/playwright install chromium --only-shell
.venv/bin/python test_browser.py
.venv/bin/python test_load.py
```

Для сборки исходников с демонстрационными файлами выполните `.venv/bin/python pack.py`. Скрипт проверяет содержимое архива `plant-helper.zip`.
