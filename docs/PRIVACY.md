# Privacy policy / Политика конфиденциальности

Effective December 15, 2026. Русская версия — ниже.

## English

**Short version:** Forever Translator does not collect player names or chat history for itself. Chat text is sent only to the translation service, to translate it. Anonymous usage statistics can be turned off.

### What stays on your computer
- The program captures only the chat area of the screen and recognizes the text locally (OCR runs on your computer). Screenshots are not uploaded.
- Settings and your own API keys (Gemini, DeepL) are stored in `config.json` in the program folder. On uninstall you may choose to keep a copy of the settings in `%APPDATA%\Forever Translator`.
- Logs (`activity.log`, `translator.log`) stay in the program folder and are never sent automatically.

### What is sent over the network
- **Translation.** Foreign-language chat messages, and replies you ask to translate, are sent to a translation service: Yandex Translate, Google Translate, MyMemory and — only if you add your own key — DeepL and Google Gemini. For better accuracy Gemini also receives a few previous chat messages. Messages may contain player names. These services process the text under their own policies: [Yandex](https://yandex.ru/legal/confidential/), [Google](https://policies.google.com/privacy), [Gemini API](https://ai.google.dev/gemini-api/terms), [MyMemory](https://mymemory.translated.net/doc/privacy.php), [DeepL](https://www.deepl.com/privacy).
- **Anonymous statistics (can be turned off).** Every few hours: a random installation ID, the program version and the number of messages translated since the previous ping. No player names, chat text or keys. Recipient: translator.chilldevs.com. IP addresses are not stored.
- **Updates.** The program checks the latest version number and, if auto-update is on, downloads new files from translator.chilldevs.com. No personal data is sent.
- **Problem reports** — only when you click “Report a problem” yourself: your message, optional contact, Windows version and program settings without keys; with the “attach logs” checkbox also the logs, the last recognized text and a screenshot of the chat area (may contain player names and messages). Files or screenshots you attach yourself (button or Ctrl+V) are sent with the report too — up to 5 files, 10 MB in total. The report does not store your IP address. Reports are used only to fix bugs and are deleted on request.
- **Downloads from the website** are counted; IP addresses are not stored (only an anonymous per-day marker to avoid counting repeated clicks).

### What the program never does
It does not sell or share data, show ads, read game memory or press keys for you.

### How to turn things off
- Anonymous statistics: checkbox in the installer, or tray menu → “Ещё настройки” → “Анонимная статистика”.
- Auto-update: tray menu → “Ещё настройки” → “Обновлять автоматически”.
- Gemini and DeepL are used only after you add your own key.

### Microsoft Store version
- Nothing is sent until you agree in the first-run window. You can withdraw consent at any time: tray menu → “Ещё настройки” → “Отозвать согласие на отправку текста…”.
- Anonymous statistics are off until you turn them on.
- Settings and logs are stored in the app's own data folder and are deleted by Windows when you uninstall the app. Updates are delivered by the Microsoft Store, not by translator.chilldevs.com.

### Contact
Questions and report deletion requests: “Report a problem” in the program or [GitHub issues](https://github.com/slavachiligin/forever-translator/issues).

## Русский

Коротко: программа не собирает ники и переписку для себя. Текст чата уходит только в сервис перевода — чтобы его перевести. Анонимную статистику можно выключить.

### 1. Что остаётся на компьютере
- Программа снимает только ту часть экрана, где чат, и распознаёт текст прямо на компьютере. Сами снимки никуда не отправляются.
- Настройки и ключи (Gemini, DeepL) хранятся в файле config.json в папке программы. При удалении, если захочешь, остаётся копия настроек в %APPDATA%\Forever Translator.
- Журналы работы (activity.log, translator.log) лежат в папке программы и сами никуда не отправляются.

### 2. Что уходит в интернет
- Перевод. Сообщения чата на других языках и твои ответы, которые ты просишь перевести, отправляются сервису перевода: Яндекс Переводчик, Google Переводчик, MyMemory, а если ты их подключил — DeepL и Google Gemini (со своим ключом). Gemini для точности получает ещё несколько предыдущих сообщений чата. В тексте могут быть ники игроков. Сервисы обрабатывают текст по своим правилам:
  - Яндекс: https://yandex.ru/legal/confidential/
  - Google и Gemini: https://policies.google.com/privacy и https://ai.google.dev/gemini-api/terms
  - MyMemory: https://mymemory.translated.net/doc/privacy.php
  - DeepL: https://www.deepl.com/privacy
- Анонимная статистика (можно выключить). Раз в несколько часов: случайный номер установки, версия программы и число переведённых сообщений с прошлой отметки. Без ников, текста чата и ключей. Получатель — translator.chilldevs.com. IP-адреса не сохраняются.
- Обновления. Программа узнаёт номер последней версии и, если включено автообновление, скачивает новые файлы с translator.chilldevs.com. Личные данные при этом не передаются.
- Отчёт о проблеме — только когда ты сам нажмёшь «Сообщить о проблеме». В отчёте: твой текст, контакт (если укажешь), версия Windows и настройки программы без ключей. С галочкой «Приложить журналы» — ещё журналы, последний распознанный текст и снимок области чата (там могут быть ники и сообщения). Если ты сам прикрепишь файлы или вставишь скриншот (Ctrl+V), они тоже уйдут с отчётом — до 5 файлов, вместе до 10 МБ. IP-адрес в отчёте не сохраняется. Отчёты нужны только для исправления ошибок и удаляются по просьбе.
- Скачивание с сайта. Сайт считает число скачиваний; IP-адрес не хранится — только обезличенная отметка на один день, чтобы не считать повторные нажатия.

### 3. Чего программа не делает
Не продаёт и не передаёт данные, не показывает рекламу, не читает память игры, не нажимает клавиши за тебя.

### 4. Как выключить
- Анонимная статистика — галочка при установке или меню у часов → «Ещё настройки» → «Анонимная статистика».
- Автообновление — меню у часов → «Ещё настройки» → «Обновлять автоматически».
- Gemini и DeepL работают, только если ты сам добавишь свой ключ.

### 5. Версия из Microsoft Store
- Пока ты не согласишься в окне первого запуска, программа ничего не отправляет. Согласие можно отозвать в любой момент: меню у часов → «Ещё настройки» → «Отозвать согласие на отправку текста…».
- Анонимная статистика выключена, пока ты сам её не включишь.
- Настройки и журналы лежат в собственной папке данных программы, Windows удаляет их вместе с ней. Обновления приходят из Microsoft Store, а не с translator.chilldevs.com.

### 6. Связь
Вопросы и просьбы удалить отчёт — через «Сообщить о проблеме» в программе или на GitHub:
https://github.com/slavachiligin/forever-translator/issues
