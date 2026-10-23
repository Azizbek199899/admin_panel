# Бесплатное размещение 24/7

## Выбор площадки

Основной вариант — VM Oracle Cloud Always Free, если подходящий ресурс доступен вашему аккаунту и региону. Это обычный Linux-сервер, на котором бот работает постоянно через `systemd`; постоянный диск VM хранит SQLite. Условия бесплатности, квоты и доступность ресурсов провайдера могут меняться, а непрерывная доступность не является гарантией SLA. Не вводите платёжные данные на сторонних страницах, которые обещают бесплатный сервер.

## Развёртывание

1. Создайте бесплатную Linux VM в кабинете провайдера. Оставьте закрытыми все входящие порты, кроме SSH, ограничив SSH своим IP, если это возможно. Боту не нужен входящий HTTP-порт: он использует Telegram long polling.
2. Подключитесь по SSH, обновите ОС и установите Python 3.11+, `python3-venv`, `python3-pip` и SQLite CLI. Создайте отдельного системного пользователя `usupovbot`.
3. Поместите проект в `/opt/usupov-rp-bot`. Создайте виртуальное окружение и установите проект:

   ```bash
   cd /opt/usupov-rp-bot
   sudo -u usupovbot python3 -m venv .venv
   sudo -u usupovbot .venv/bin/python -m pip install -r requirements.txt
   sudo -u usupovbot mkdir -p data
   ```

4. Создайте `/opt/usupov-rp-bot/.env` с `BOT_TOKEN`, `OWNER_TELEGRAM_ID`, `INVITE_PEPPER` и `DATABASE_PATH=data/usupov.sqlite3`. Используйте только новый токен, который не публиковался. Установите владельца файла `usupovbot` и права `600`; каталог `data/` должен быть доступен этому пользователю для записи.
5. Создайте `/etc/systemd/system/usupov-rp-bot.service`:

   ```ini
   [Unit]
   Description=USUPOV RP Telegram administration bot
   Wants=network-online.target
   After=network-online.target

   [Service]
   Type=simple
   User=usupovbot
   WorkingDirectory=/opt/usupov-rp-bot
   EnvironmentFile=/opt/usupov-rp-bot/.env
   ExecStart=/opt/usupov-rp-bot/.venv/bin/python -m usupov_rp_bot
   Restart=on-failure
   RestartSec=5
   NoNewPrivileges=true
   PrivateTmp=true

   [Install]
   WantedBy=multi-user.target
   ```

6. Включите автозапуск и проверьте состояние:

   ```bash
   sudo systemctl daemon-reload
   sudo systemctl enable --now usupov-rp-bot
   sudo systemctl status usupov-rp-bot
   sudo journalctl -u usupov-rp-bot -f
   ```

7. Откройте бота в Telegram и проверьте `/start`, регистрацию тестовым приглашением, отправку отчёта и одобрение руководством.

## Резервные копии и восстановление

- Храните резервные копии вне каталога приложения и ограничьте доступ к ним: база содержит Telegram ID и служебные данные.
- Для корректной копии работающей SQLite-базы используйте команду SQLite `.backup`, а не обычное копирование файла во время записи:

  ```bash
  sqlite3 /opt/usupov-rp-bot/data/usupov.sqlite3 ".backup '/var/backups/usupov-rp-bot/latest.sqlite3'"
  ```

- Настройте ежедневный запуск резервного копирования и удаление старых копий, оставляя несколько последних дней. Проверяйте журнал cron/systemd timer и периодически выполняйте пробное восстановление.
- После обновления кода используйте `systemctl restart usupov-rp-bot`, затем проверяйте `systemctl status` и журнал.
- Для проверки доступности достаточно контролировать `systemctl is-active usupov-rp-bot`; при необходимости добавьте внешний мониторинг. Не используйте бесплатные веб-сервисы, которые «будят» бота HTTP-запросом: у polling-бота нет веб-эндпоинта.