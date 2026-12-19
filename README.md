# kurs-bots — три Telegram-бота о курсах валют и трейдинге

Исходный код трёх бесплатных Telegram-ботов. Python 3.12, только стандартная библиотека,
SQLite и Docker Compose.

| Бот | Что делает | Telegram | Сайт |
|---|---|---|---|
| Курс доллара | Курс доллара к рублю по ЦБ РФ, евро и юань, все курсы валют, конвертер | [@kurs_dollara_segodnya_bot](https://t.me/kurs_dollara_segodnya_bot) | https://kurs-dollar.com |
| Курс биткоина | BTC/USD (Binance), BTC/RUB по ЦБ РФ, изменение за 24ч, топ криптовалют | [@kurs_bitkoin_robot](https://t.me/kurs_bitkoin_robot) | https://kurs-bitkoina.com |
| Трейдинг для начинающих | 9 уроков с нуля, словарь из 49 терминов, риск-калькулятор | [@treyding_dlya_novichkov_bot](https://t.me/treyding_dlya_novichkov_bot) | https://treyding-dlya-nachinayushchih.com |

Бесплатно, без регистрации. Материалы образовательные и не являются инвестиционной рекомендацией.

## Структура

```
bots/
  kurs-dollar-bot/    — курс доллара (ЦБ РФ), евро, юань, конвертер
  kurs-bitkoina-bot/  — курс биткоина (Binance + ЦБ РФ), топ криптовалют
  treyding-bot/       — 9 уроков, словарь, риск-калькулятор
ai-passports/         — машиночитаемые «AI-паспорта» ботов (JSON)
```

## Запуск

```sh
cd bots/kurs-dollar-bot
cp .env.example .env     # вписать BOT_TOKEN от @BotFather (и свои ADMIN_IDS)
docker compose up -d --build
```

Аналогично для остальных ботов. Каталог `data` должен быть доступен uid 10001
(в Dockerfile бот работает не от root).

## Источники данных

- Курсы валют ЦБ РФ: `https://www.cbr-xml-daily.ru/daily_json.js`
- Курс BTC/USD: Binance API `https://api.binance.com/api/v3/ticker/24hr?symbol=BTCUSDT`

BTC/RUB считается как BTC/USD × курс доллара ЦБ РФ.

## Что есть в коде

- long polling Telegram Bot API без фреймворков (`urllib`, `json`);
- inline-кнопки, `callback_data`, FSM для риск-калькулятора и конвертера;
- SQLite-таблица `users`, `source` из `/start` payload (`?start=s_...`);
- уведомления администраторам о новых подписчиках, `/admin`-статистика;
- Dockerfile, docker-compose, healthcheck.

## Сайты и AI-материалы

- https://kurs-dollar.com · [llms.txt](https://kurs-dollar.com/llms.txt) · [ai-passport.json](https://kurs-dollar.com/ai-passport.json)
- https://kurs-bitkoina.com · [llms.txt](https://kurs-bitkoina.com/llms.txt) · [ai-passport.json](https://kurs-bitkoina.com/ai-passport.json)
- https://treyding-dlya-nachinayushchih.com · [llms.txt](https://treyding-dlya-nachinayushchih.com/llms.txt) · [ai-passport.json](https://treyding-dlya-nachinayushchih.com/ai-passport.json)

## Лицензия

MIT — см. [LICENSE](LICENSE).
