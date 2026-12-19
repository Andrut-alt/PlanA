# PlanA

Особистий Telegram-бот, зібраний з модулів. Зараз головний модуль — **словник**: зберігаєш слова, які зустрів (пісні, документація, фільми), і повторюєш їх флеш-картками з інтервальним повторенням. Модуль **планувальника** (звички, задачі, цілі, серія днів) лишився в коді і вмикається одним параметром.
AWS Lambda + DynamoDB + EventBridge Scheduler, Python 3.12, без бот-фреймворків. Специфікація планувальника — [SPEC.md](SPEC.md).

```
Telegram ──POST /webhook──► Lambda Function URL ──► webhook_handler ──► модулі ──► DynamoDB
EventBridge Scheduler (Europe/Kyiv) ──► scheduler_handler ──► модулі ──► Telegram
```

## Словник: як користуватися

| Що надіслати | Що станеться |
|---|---|
| `ephemeral — тимчасовий` | нове слово (роздільник `—`, `–`, `=` або ` - ` з пробілами) |
| другий рядок: `Lambda gives you ephemeral storage` | фраза, де ти його зустрів: показується на картці, а в зворотному напрямку слово в ній ховається (`____`) |
| `#song`, `#docs` будь-де | джерело слова |
| лише `wanderlust` | з Gemini: переклад 🤖, транскрипція, частина мови і 2 приклади одразу, кнопка «✏️ Свій переклад»; без Gemini — бот питає переклад (`/skip` — пізніше) |
| цілий рядок з пісні чи доків | з Gemini: кнопки «➕ слово — переклад» для 3–5 слів, які варто вчити; фраза зберігається як контекст |
| те саме слово ще раз | оновлює переклад, фразу чи тег, а не створює дубль |
| `/quiz` | картки на сьогодні в одному повідомленні: «Показати відповідь» → `Знову / Важко / Добре / Легко`; на кнопці видно, через скільки днів слово повернеться |
| `/words` | статистика і останні слова |
| `/del слово` або 🗑 під словом | видалити |

Як працюють картки ([src/vocab/core.py](src/vocab/core.py)):
- кожне слово має картку 🇬🇧→🇺🇦; картка 🇺🇦→🇬🇧 відкривається наступного дня після першої відповіді «Добре», щоб нове слово не питали в обидва боки одного дня;
- інтервали — спрощений SM-2 у цілих днях: 1 → 3 → 8 → 20 → … (до 365); «Знову» повертає картку в кінець сьогоднішньої черги;
- подвійне натискання кнопки не оцінює картку двічі.

Нагадування: щодня о 19:00 — лише якщо є що повторювати, з кнопкою «▶️ Почати».

### Gemini (необовʼязково)
Задайте `GEMINI_API_KEY` у `.env` (ключ з aistudio.google.com, вистачає безкоштовного рівня) і передеплойте — `deploy.py` передасть його як параметр SAM з `NoEcho`. Без ключа все працює, просто без автозаповнення.
- [src/vocab/ai.py](src/vocab/ai.py): REST на `urllib` (без SDK), structured output через `responseJsonSchema`, ключ у заголовку `x-goog-api-key` — у URL і логи він не потрапляє.
- Ваш власний переклад Gemini ніколи не перезаписує: тоді він лише додає транскрипцію і приклади.
- Будь-яка помилка Gemini (немає мережі, 429, 404) → бот питає переклад вручну, в логах — причина.
- Модель — `GEMINI_MODEL` (за замовчуванням `gemini-3.5-flash-lite`, як у PhotoScanBot). Якщо Google прибере модель для нових ключів, відповідь 404 у логах назве заміну.

## Модулі

Бот — це оболонка (`webhook_handler`, `scheduler_handler`) навколо модулів. Які модулі ввімкнено, задає параметр `Modules` (змінна `MODULES`): `vocab` (за замовчуванням), `vocab,planner`, `planner`.

| Модуль | Що робить | Дані в DynamoDB |
|---|---|---|
| `vocab` | словник і картки, нагадування | `WORD#<id>` |
| `planner` | звички, задачі, цілі, серія, нотатка дня | `HABIT#`, `TASK#`, `GOAL#`, `MIN#`, `DAY#` |

Обидва модулі живуть в одній таблиці, тому вимкнути модуль — не те саме, що видалити: дані лишаються і повертаються, коли модуль знову ввімкнено.

**Разом:** якщо ввімкнено обидва і задано `PlannerVocabHabit` (id звички з `plan.json`, напр. «15 хв англійської»), завершена сесія `/quiz` сама відмічає цю звичку на сьогодні.

**Як додати новий модуль** (детальніше — у docstring [src/modules.py](src/modules.py)):
1. Пакет `src/<name>/` з `module.py`, де `MODULE = <клас>(modules.Module)`: `commands`, `callback_prefix`, `jobs`, `help`, обробники тексту/файлів, `export`, `on_event`.
2. Рядок у `modules.AVAILABLE`.
3. Розклад у `template.yaml` з `{"kind": "<name>.<job>"}`, якщо потрібні нагадування.

Оболонку чіпати не треба: команди, меню команд, `/start`, `/export` і розклади збираються з модулів.

## Структура

| Файл | Що робить |
|---|---|
| `src/webhook_handler.py` | безпека, розбір оновлень, маршрутизація до модулів; `/start`, `/help`, `/export` |
| `src/scheduler_handler.py` | запускає job модуля за `{"kind": "<module>.<job>"}` |
| `src/modules.py` | базовий клас `Module`, реєстр, події між модулями |
| `src/db.py` | спільний доступ до DynamoDB і запис `STATE` |
| `src/dates.py`, `src/texts.py`, `src/telegram.py` | дати (Київ), загальні тексти, Telegram Bot API на `urllib` |
| `src/vocab/` | `core.py` (розбір вводу, SM-2, вибір карток), `ai.py` (Gemini), `repo.py`, `views.py`, `module.py` |
| `src/planner/` | `core.py`, `repo.py`, `views.py`, `module.py` — колишній бот v1 без змін логіки |
| `template.yaml` | SAM: таблиця, 2 функції, Function URL, розклади |
| `scripts/` | превʼю текстів, тест токена, деплой, налаштування webhook |

## Безпека (репозиторій публічний)

- Секрети (`BOT_TOKEN`, `WEBHOOK_SECRET`, `OWNER_CHAT_ID`, `GEMINI_API_KEY`) — лише параметри SAM з `NoEcho` і локальний `.env`.
- `samconfig.toml` після `sam deploy --guided` містить ці параметри відкритим текстом — він у `.gitignore`, не комітьте його.
- Особистий `plan.json` і бекапи `/export` теж у `.gitignore`. У репо лише `plan.example.json`.
- Webhook без правильного заголовка `X-Telegram-Bot-Api-Secret-Token` отримує 403. Оновлення не від власника ігноруються.
- Токен бота ніколи не потрапляє в логи: помилки Telegram логуються без URL.

## Розгортання

### 0. Підготовка
1. `@BotFather` → `/newbot` → токен.
2. Свій `chat_id` — наприклад, через `@userinfobot`.
3. AWS-акаунт, `aws configure` (регіон `eu-central-1`), AWS SAM CLI, Python 3.12.
4. `WEBHOOK_SECRET` — довгий випадковий рядок (лише `A-Z a-z 0-9 _ -`, ≥ 32 символи):
   ```bash
   python -c "import secrets; print(secrets.token_urlsafe(48))"
   ```
5. Скопіюйте `.env.example` → `.env` і заповніть. `MODULES`, `PLANNER_VOCAB_HABIT`, `GEMINI_API_KEY`, `GEMINI_MODEL` — необовʼязкові.

### 1. Локальна перевірка
```bash
pip install pytest tzdata
python -m pytest                       # логіка і хендлери з фейками, без AWS
python scripts/preview.py              # усі тексти бота: картки словника і екрани планувальника
python scripts/send_hello.py           # бот надсилає вам «hello»
```

### 2. Деплой
```bash
python scripts/deploy.py   # sam build + sam deploy, секрети і MODULES з .env, samconfig.toml не потрібен
```
Альтернатива — `sam build && sam deploy --guided` (stack name: `planabot`, region: `eu-central-1`).

IAM-користувачу, який деплоїть, потрібні права на EventBridge Scheduler (`scheduler:CreateSchedule/GetSchedule/UpdateSchedule/DeleteSchedule` і `iam:PassRole` для ролей `planabot-*` з `iam:PassedToService = scheduler.amazonaws.com`), окрім звичних для SAM CloudFormation/Lambda/IAM/DynamoDB/S3.
На питання *«WebhookFunction Function Url has no authentication. Is this okay?»* відповідайте `y` — захист робить секретний заголовок.
У виводі будуть `FunctionUrl` і `WebhookUrl` (= `FunctionUrl` + `webhook`).

### 3. Webhook
```bash
python scripts/setup_webhook.py https://<id>.lambda-url.eu-central-1.on.aws/
```
Можна передати як `FunctionUrl`, так і `WebhookUrl` — скрипт сам допише `/webhook`. Він викликає `setWebhook` з `secret_token`, реєструє меню команд (лише команди ввімкнених модулів — після зміни `MODULES` запустіть скрипт ще раз) і показує `getWebhookInfo`.

### 4. Перевірка
- `/start` у Telegram відповідає.
- Надіслати `ephemeral — тимчасовий`, потім `/quiz`.
- Нагадування: `sam remote invoke SchedulerFunction --stack-name planabot --event '{"kind":"vocab.reminder"}'`
  (надсилає повідомлення, лише якщо є картки на сьогодні).
- Планувальник (якщо ввімкнено): `/import`, потім надіслати свій `plan.json` документом; `/today`.
- Логи: `sam logs --stack-name planabot -n WebhookFunction --tail`.

### Оновлення з версії 1
Таблиця та сама, дані планувальника не чіпаються. Після деплою з типовими параметрами планувальник **вимкнено** — щоб лишити його, поставте `MODULES=vocab,planner`. Формат `/export` змінився: тепер `{"version": 2, "vocab": {...}, "planner": {...}}`; `/import` приймає той самий `plan.json`, що й раніше.

## Нагадування (Europe/Kyiv)

| Коли | Модуль | Що |
|---|---|---|
| 19:00 щодня | vocab | «🔁 N карток чекають», лише якщо є що повторювати |
| 09:00 щодня | planner | план дня з кнопками |
| 21:00 щодня | planner | якщо день порожній — мінімум; завжди — питання про нотатку дня |
| 23:00 щодня | planner | 🚨 якщо вчора пропуск і сьогодні порожньо |
| Нд 20:00 | planner | тижневий звіт + нотатки тижня |

Розклади вимкнених модулів спрацьовують, але нічого не надсилають. Час змінюється в `template.yaml` (`ScheduleExpression`).

## Формат `plan.json` (модуль planner)

Див. [plan.example.json](plan.example.json). `id` — до 40 символів `A-Z a-z 0-9 _ -`. `/import` замінює звички, задачі, цілі й мінімуми; історію днів не чіпає. Поле `rewards` у версії 1 ігнорується (знадобиться для магазину нагород у версії 2).
Сфери: `Інженер`, `Англійська`, `Тіло`, `Розум`, `Життя`. Горизонти: `Грудень`, `3 міс`, `6 міс`, `12 міс`.

Таблиця DynamoDB має `DeletionPolicy: Retain` і point-in-time recovery: дані переживуть `sam delete`.

## Далі: версія 2 (Mini App)

Після 1–2 тижнів роботи версії 1 — Telegram Mini App з дашбордом, XP, рівнями і нагородами. План, API і вимоги до безпеки (перевірка підпису `initData`) — у [SPEC.md, розділ 7](SPEC.md).
