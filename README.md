# OCR Markdown для Windows 11

OCR Markdown распознаёт PDF и фотографии на компьютере и сохраняет редактируемый Markdown для работы в ChatGPT или Claude. Используется OCRia-nano-1 через LiteParse. API-ключ не нужен, файлы для распознавания не отправляются в облако.

## Скачать и запустить

1. Откройте вкладку [Actions](../../actions/workflows/windows.yml) и выберите последнюю успешную сборку **Build Windows EXE**.
2. Скачайте архив **OCR-Markdown-Windows-x64**, распакуйте его и запустите `OCR-Markdown.exe` на Windows 11 x64. Устанавливать Python для этого не нужно.
3. Нажмите **Открыть и распознать…** и выберите PDF, JPG, JPEG или PNG. При первом распознавании LiteParse скачает OCRia-nano-1 и ONNX Runtime. Для этого потребуется интернет и около 60–75 МБ трафика. Следующие документы можно обрабатывать без сети.
4. Проверьте текст, исправьте ошибки в редакторе и нажмите **Сохранить .md…**. Затем прикрепите этот файл в ChatGPT или Claude.

Редактор показывает исходный Markdown. LiteParse пытается восстановить заголовки и таблицы, качество зависит от скана. Перед использованием сверяйте числа и таблицы с оригиналом. Модель хранится отдельно от приложения, по умолчанию в `%LOCALAPPDATA%\liteparse\models`. Сборка сейчас без цифровой подписи.

## Запуск из исходников

Откройте PowerShell в папке проекта. Для разработки нужен Python 3.10 или новее.

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

## Локальная сборка .exe

Для сборки на Windows x64 нужны Visual Studio Build Tools с компонентами C++ для x64 и распространяемыми библиотеками Visual C++. Запустите команды в папке проекта.

```powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller==6.16.0
.\build.ps1 -Python .\.venv\Scripts\python.exe
```

Исполняемый файл появится в `dist\OCR-Markdown.exe`. В GitHub Actions сборка также проверяет распознавание PNG и PDF с отсканированной страницей.

[LiteParse](https://github.com/run-llama/liteparse) · [OCRia-nano-1 и условия использования модели](https://huggingface.co/llamaindex/OCRia-nano-1)
