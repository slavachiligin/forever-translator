# Microsoft Store: тексты и ответы для Partner Center

Готовые ответы для формы публикации. Картинки — в `store/listing/`, пакет — артефакт `ForeverTranslator-store`
сборки `store` на GitHub Actions (`ForeverTranslator.msix`, подписывать не нужно: это делает магазин).

## Название
Forever Translator

## Описание (русский)
Для работы нужна установленная игра World of Warcraft (в комплект не входит) и подключение к интернету.

Это ранняя версия. Всё описанное ниже работает, но переводит чат она пока только на русский язык, и возможны отдельные ошибки.

Forever Translator показывает перевод иностранных сообщений поверх чата игры и помогает ответить на языке собеседника.

• Язык сообщения определяется сам: английский, испанский, немецкий, французский, португальский, польский и десятки других.
• Ответ: пишешь по-русски, перевод попадает в буфер обмена — остаётся вставить его в чат.
• Игровые сокращения понятны без словаря: программа поясняет их рядом с переводом.
• Текст распознаётся на твоём компьютере, снимки экрана никуда не отправляются.
• Программа не читает память игры, не меняет её файлы и не нажимает клавиши за тебя.

Перевод выполняют онлайн-сервисы Яндекс, Google и MyMemory. По желанию можно подключить DeepL или нейросеть Google Gemini со своим ключом: тогда часть переводов создаёт генеративный ИИ. О неудачном или неуместном переводе можно сообщить прямо из программы: значок у часов → «Сообщить о проблеме».

Интерфейс программы — на русском языке. Посмотреть пример перевода можно при первом запуске, без игры.

Программа сделана игроком, не связана с Blizzard Entertainment и не одобрена ею. World of Warcraft — товарный знак Blizzard Entertainment, Inc.

## Короткое описание
Перевод чата World of Warcraft на русский поверх игры и ответы на языке собеседника. Ранняя версия, пока только для русскоязычных игроков. Нужна игра World of Warcraft.

## Поисковые слова (без названий чужих продуктов — правило 10.1.3)
переводчик чата; перевод чата; игровой чат; оверлей; translator; chat translator; overlay

## Подписи к картинкам
1. Пример: иностранный чат с переводом и ответ на английском
2. Выбор переводчика в меню у часов
3. Настройки: что переводить и как отвечать
4. Горячие клавиши
5. Первый запуск: что отправляется и согласие

## Свойства
- Категория: Utilities & tools (Служебные программы)
- Политика конфиденциальности: https://translator.chilldevs.com/privacy.html
- Сайт: https://translator.chilldevs.com/
- Поддержка: https://github.com/slavachiligin/forever-translator/issues
- Цена: бесплатно
- Живой генеративный ИИ: да (необязательный Gemini с ключом пользователя)

## Зачем нужна возможность runFullTrust (поле Restricted capabilities)
Forever Translator is a classic Win32 desktop application (Python/Tk) packaged as MSIX. It needs full trust to draw a
transparent always-on-top overlay, to capture the user-selected chat area of the screen for local text recognition, and
to register global hotkeys that are active while the game window is in the foreground. It does not require
administrator rights and does not modify other programs.

## Примечания для проверяющих (Notes for certification)
The app translates the chat of the PC game World of Warcraft. You do not need the game to check the main functions:

1. Start the app. The first window explains what is sent to translation services and asks for consent.
   Click the purple button ("Согласен, дальше" = "I agree, next").
2. The next window is a live example: three foreign chat lines are translated into Russian. Click "Перевести"
   ("Translate") to translate the Russian reply into English; the result is copied to the clipboard.
3. Click "Готово" ("Done"). The app keeps running in the notification area (the icon near the clock). Click the icon to
   open the menu: translator selection, window setup, hotkeys, settings, "Сообщить о проблеме" ("Report a problem").
   The overlay itself appears only while the World of Warcraft window is in the foreground.
4. To see the first-run windows again: menu → "Ещё настройки" ("More settings") → "Отозвать согласие на отправку
   текста…" ("Withdraw consent"), then start the app again.

This is an early release for Russian-speaking players: the user interface is in Russian and chat is translated into
Russian only. All described features are fully functional. No account is needed. An internet connection is required for translation.
Generative AI (Google Gemini) is optional, off by default and works only with the user's own API key. Updates are
delivered only by the Store; the app's own updater is disabled in this package.

## Продукт в магазине
Store ID `9PKJPM5PBDXX`, страница: https://apps.microsoft.com/detail/9PKJPM5PBDXX
Издатель Chilldevs; данные пакета — в `store/identity.json`.
