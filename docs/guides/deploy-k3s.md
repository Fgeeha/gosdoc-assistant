# Установка на одну ВМ с k3s

Пошаговая установка системы в Kubernetes на одной виртуальной машине: k3s,
зависимости (PostgreSQL, Redis, RabbitMQ, Elasticsearch, Chroma, S3) в том же
кластере, приложение — Helm-чартом. Подходит для стенда, пилота и приёмки.

В ЦИТ зависимости — сервисы платформы, и нужен только чарт: см.
[руководство администратора](admin.md), раздел 2. Здесь отличаются шаги 4–6,
остальное (образы, загрузка нормативной базы, переиндексация) то же самое.

Команды выполняются на ВМ от `root`, если не сказано иное.

## 1. Требования

| Что | Минимум | Комментарий |
|---|---|---|
| ОС | Ubuntu 24.04 | проверено на ней; подойдёт любая, где ставится k3s |
| CPU | 4 ядра | |
| Память | 8 ГБ, лучше 16 | на 6 ГБ обновление релиза не проходит: новому поду воркера не хватает памяти |
| Диск | 40 ГБ | образы с зависимостями — около 6 ГБ, полная нормативная база с индексами — 5–10 ГБ |
| Сеть | доступ к реестрам образов или их зеркалам | Docker Hub, `get.k3s.io`, GitHub (Helm) |
| LLM | OpenAI-совместимый API | вне ВМ: чат и, для векторного поиска, `/v1/embeddings` |

Модель на ВМ не ставится. Без векторного поиска эмбеддинги не нужны (шаг 6).

## 2. k3s и Helm

```bash
curl -sfL https://get.k3s.io | sh -
curl -fsSL https://raw.githubusercontent.com/helm/helm/main/scripts/get-helm-3 | bash
export KUBECONFIG=/etc/rancher/k3s/k3s.yaml     # добавьте в ~/.bashrc
kubectl get nodes                                # STATUS = Ready
kubectl get ingressclass                         # traefik
```

k3s ставится с настройками по умолчанию: ingress-контроллер Traefik на портах
80 и 443 и хранилище `local-path` (тома лежат в
`/var/lib/rancher/k3s/storage`).

## 3. Образы

Образы собираются на любой машине с Docker и `make` (на самой ВМ или на
рабочем месте) и переносятся архивом — реестр не нужен.

```bash
git clone git@github.com:Fgeeha/gosdoc-assistant.git && cd gosdoc-assistant
git checkout v0.4.14                              # нужная версия
make images IMAGE_TAG=0.4.14                      # три образа на Astra Linux
docker save gosdoc-api:0.4.14 gosdoc-worker:0.4.14 gosdoc-frontend:0.4.14 \
  | gzip > gosdoc-images-0.4.14.tar.gz            # около 400 МБ
```

Зеркала PyPI, npm и образа Node.js задаются переменными `PIP_INDEX_URL`,
`NPM_REGISTRY`, `NODE_IMAGE` (руководство администратора, раздел 2.1).

На ВМ — архив образов и копия репозитория (нужны каталоги `deploy/` и
`tools/`):

```bash
gunzip -c gosdoc-images-0.4.14.tar.gz | k3s ctr images import -
k3s ctr images ls -q | grep gosdoc               # три строки
```

Образы зависимостей k3s скачает сам с Docker Hub. Без доступа к нему
перенесите их так же: `postgres:16-alpine`, `redis:7-alpine`,
`rabbitmq:3.13-alpine`, `elasticsearch:8.19.6`, `chromadb/chroma:1.5.9`,
`chrislusf/seaweedfs:4.46`.

## 4. Пространство имён, пароли, сертификат

```bash
kubectl create namespace gosdoc
kubectl config set-context --current --namespace gosdoc

umask 077
PG=$(openssl rand -hex 16); MQ=$(openssl rand -hex 16); S3=$(openssl rand -hex 16)
ADMIN=$(openssl rand -base64 18); TOKEN=$(openssl rand -hex 24)
echo "$ADMIN" > /root/gosdoc-admin-password.txt  # первый пароль admin

kubectl create secret generic gosdoc-deps \
  --from-literal=POSTGRES_PASSWORD=$PG --from-literal=RABBITMQ_PASSWORD=$MQ
kubectl create secret generic gosdoc-secret \
  --from-literal=DATABASE_URL="postgresql+psycopg://gosdoc:$PG@postgres:5432/gosdoc" \
  --from-literal=RABBITMQ_URL="amqp://gosdoc:$MQ@rabbitmq:5672/" \
  --from-literal=S3_ACCESS_KEY=gosdoc-app --from-literal=S3_SECRET_KEY=$S3 \
  --from-literal=LLM_API_KEY=none --from-literal=SERVICE_TOKEN=$TOKEN \
  --from-literal=GOSDOC_ADMIN_PASSWORD="$ADMIN"
```

Если модель требует ключ, подставьте его вместо `none` в `LLM_API_KEY`.

Интерфейс работает только по HTTPS: в режиме `prod` сессионная cookie
выдаётся с признаком `Secure`. Имя узла ниже — `gosdoc.local`; замените его
на своё здесь, в `deploy/k3s/values.yaml` (`ingress.host`) и в командах
дальше. Сертификат — выпущенный вашим CA либо самоподписанный:

```bash
openssl req -x509 -nodes -newkey rsa:2048 -days 825 \
  -keyout gosdoc-tls.key -out gosdoc-tls.crt \
  -subj "/CN=gosdoc.local" -addext "subjectAltName=DNS:gosdoc.local"
kubectl create secret tls gosdoc-tls --cert=gosdoc-tls.crt --key=gosdoc-tls.key
```

Имя должно разрешаться в адрес ВМ: запись в DNS или строка в `/etc/hosts`
на рабочих местах (`<адрес ВМ> gosdoc.local`) и на самой ВМ
(`127.0.0.1 gosdoc.local`).

## 5. Зависимости

```bash
kubectl apply -f deploy/k3s/deps.yaml
kubectl get pods -w                              # ждать Running у всех шести
```

Занимает одну-две минуты, дольше всех стартует Elasticsearch.

## 6. Приложение

```bash
helm upgrade --install gosdoc deploy/helm/gosdoc -n gosdoc \
  -f deploy/k3s/values.yaml --set image.tag=0.4.14 \
  --set config.LLM_BASE_URL=http://<адрес LLM>/v1 \
  --set config.LLM_MODEL=<модель> \
  --set config.EMBEDDINGS_MODEL=<модель эмбеддингов> \
  --wait --timeout 10m
```

Без векторного поиска добавьте `--set config.VECTOR_STORE_URL=""` и не
задавайте `EMBEDDINGS_MODEL`: нормы ищутся полнотекстовым поиском, индексация
идёт на порядки быстрее (шаг 8).

Проверка:

```bash
kubectl get pods                                 # api, worker, frontend — Running; migrate — Completed
kubectl logs job/gosdoc-migrate-1 | tail -2      # «Создан пользователь admin»
kubectl exec deploy/gosdoc-api -c api -- python3 -c \
  "import urllib.request; print(urllib.request.urlopen('http://localhost:8000/health/ready').read().decode())"
```

В ответе `/health/ready` все зависимости должны быть `ok`, включая `llm`.

Откройте `https://gosdoc.local`, войдите как `admin` с паролем из
`/root/gosdoc-admin-password.txt` и смените его: до смены пароля API
отвечает «Необходимо сменить пароль».

## 7. Нормативная база: куда положить файлы и как загрузить

Собранные тексты актов передаются архивом `npa-seed-<дата>.tar.gz`. В нём два
каталога: `npa-seed` (федеральные акты) и `npa-seed-vlg` (законы
Волгоградской области), в каждом — HTML-файлы редакций и `manifest.json`.

Распакуйте архив в `var/` в корне репозитория и удалите отметки прошлой
загрузки, иначе акты будут пропущены как уже загруженные:

```bash
mkdir -p var && tar -xzf npa-seed-<дата>.tar.gz -C var
rm -f var/npa-seed/uploaded.txt var/npa-seed-vlg/uploaded.txt
```

Загрузка идёт через API системы, скрипту нужны Python 3.11+ и `httpx`:

```bash
apt-get install -y python3-httpx
export GOSDOC_PASSWORD='<новый пароль admin>'
export SSL_CERT_FILE=$PWD/gosdoc-tls.crt         # для самоподписанного сертификата
python3 tools/npa_seed.py --out var/npa-seed upload --url https://gosdoc.local
python3 tools/npa_seed.py --out var/npa-seed-vlg upload --url https://gosdoc.local
```

Скрипт можно прервать и запустить снова: загруженное отмечается в
`uploaded.txt` и повторно не отправляется. Отдельные документы добавляются
в интерфейсе, раздел «Нормативная база».

### Реестр ГОСТов

ГОСТы загружаются без текстов — номер, название и отметка об отмене. Этого
достаточно, чтобы ссылка в документе находила стандарт, а ссылка на
отменённый получала критичное замечание. Источник — открытые данные
Росстандарта (действующие и принятые стандарты); отменённые и их замены
ведутся вручную в `tools/gost_replaced.csv`.

```bash
python3 tools/gost_registry.py fetch                  # с машины с доступом к rst.gov.ru
python3 tools/gost_registry.py upload --dry-run       # сколько будет загружено
python3 tools/gost_registry.py upload --url https://gosdoc.local
```

По умолчанию берутся коды ОКС документации, ИТ и защиты информации
(`--oks`), весь реестр — `--all` (около 39 тыс. записей). Повторный запуск
обновляет названия и проставляет отмены из списка; отметку об отмене,
поставленную вручную, он не снимает.

## 8. Индексация и переиндексация

Загруженная редакция сразу ставится в очередь, воркер разбивает её на
фрагменты и записывает в PostgreSQL, Elasticsearch и векторную базу. Ход
работы:

```bash
kubectl exec deploy/postgres -- psql -U gosdoc -d gosdoc -c \
  "select status, count(*) from npa_editions group by status"
kubectl logs deploy/gosdoc-worker-default -c worker --tail=20
```

Готово, когда все редакции в состоянии `indexed`. Состояние `failed` —
причина в журнале воркера и в интерфейсе у редакции.

Полная переиндексация всей базы (после подключения Elasticsearch или
векторной базы, смены модели эмбеддингов, восстановления из копии):

```bash
kubectl exec deploy/gosdoc-api -c api -- gosdoc reindex-npa --wait --timeout 86400
```

Команда ставит все редакции в очередь и раз в 10 секунд печатает счётчики;
код возврата 1 — есть ошибки или не уложились в `--timeout`. Без `--wait`
она только ставит задачи в очередь.

Время определяется скоростью эмбеддингов. Полная база — около 776 тысяч
фрагментов. На тестовом сервере, где модель `bge-m3` считалась на
процессоре, выходило около 3 фрагментов в секунду, то есть несколько суток;
на GPU — на порядки быстрее. Без векторного поиска индексация упирается
только в диск.

## 9. Эксплуатация

| Задача | Как |
|---|---|
| Обновление | новые образы импортировать (шаг 3), затем `helm upgrade` с новым `image.tag`; миграции применит Job |
| Перезагрузка ВМ | k3s стартует сам, поды поднимаются без участия администратора |
| Состояние | `kubectl get pods`, `/health/ready` (шаг 6) |
| Копия базы | `kubectl exec deploy/postgres -- pg_dump -U gosdoc -Fc gosdoc > gosdoc.dump` |
| Копия файлов | каталог тома `seaweedfs-data` в `/var/lib/rancher/k3s/storage` при остановленном поде |
| Восстановление | вернуть дамп и том файлов, затем `gosdoc reindex-npa --wait` |
| Удаление | `helm uninstall gosdoc -n gosdoc && kubectl delete namespace gosdoc` — вместе с томами и данными |

Дампа PostgreSQL без файлов недостаточно: переиндексация читает исходные
тексты редакций из S3.

## 10. Что проверено

Инструкция пройдена на чистой ВМ Ubuntu 24.04 (k3s v1.37) с образами 0.3.1:
установка, вход по HTTPS, смена пароля, загрузка 12 актов (18 редакций),
индексация в Elasticsearch и Chroma, `gosdoc reindex-npa --wait` с векторным
поиском и без него, проверка документа со ссылками на загруженные законы,
`pg_dump`, `helm upgrade`, перезагрузка ВМ. Полная база (877 актов) в
Kubernetes не загружалась — только на локальном стенде в Docker Compose.

Известные особенности:

- Сервисы `rabbitmq` и `chroma` в `deps.yaml` идут с
  `enableServiceLinks: false`: иначе Kubernetes подставляет переменные
  `RABBITMQ_PORT` и `CHROMA_PORT`, и контейнеры не стартуют.
- SeaweedFS запущен без проверки ключей S3; доступ к нему есть только
  внутри кластера.
- NetworkPolicy чарта закрывает API от всего, кроме frontend. Зависимости
  политиками не закрыты — на общей ВМ добавьте свои.
