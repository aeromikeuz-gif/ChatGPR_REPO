"""Windows desktop interface for OCR Markdown."""

import json
import os
import queue
import sys
import threading
import tkinter as tk
import traceback
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText
from typing import Callable

from batch import BatchReport, delete_batch, run_batch
from ocr import recognize, save_markdown, write_text_atomically

TITLE = "OCR Markdown"


def configure_model_directory() -> None:
    program = Path(sys.executable) if getattr(sys, "frozen", False) else Path(__file__)
    os.environ["LITEPARSE_MODEL_DIR"] = str(program.resolve().parent / "models")


class Application:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.source: Path | None = None
        self.folder: Path | None = None
        self.busy = False
        self.events: queue.Queue[tuple[str, str | BatchReport]] = queue.Queue()
        self.status = tk.StringVar(value="Модель скачивается при первом распознавании.")
        self.folder_name = tk.StringVar(value="Папка не выбрана")

        root.title(TITLE)
        root.geometry("890x600")
        root.minsize(640, 390)
        root.protocol("WM_DELETE_WINDOW", self.close)

        frame = ttk.Frame(root, padding=16)
        frame.pack(fill="both", expand=True)

        folder_tools = ttk.Frame(frame)
        folder_tools.pack(fill="x")
        self.folder_button = ttk.Button(folder_tools, text="Выбрать папку…", command=self.choose_folder)
        self.folder_button.pack(side="left")
        self.batch_button = ttk.Button(folder_tools, text="Обработать папку", command=self.process_folder)
        self.batch_button.pack(side="left", padx=(8, 0))
        self.delete_button = ttk.Button(folder_tools, text="Удалить созданные .md…", command=self.clean_folder)
        self.delete_button.pack(side="left", padx=(8, 0))
        self.progress = ttk.Progressbar(folder_tools, mode="indeterminate", length=100)
        ttk.Label(frame, textvariable=self.folder_name).pack(fill="x", pady=(5, 12))

        file_tools = ttk.Frame(frame)
        file_tools.pack(fill="x", pady=(0, 8))
        self.open_button = ttk.Button(file_tools, text="Открыть файл…", command=self.open_document)
        self.open_button.pack(side="left")
        self.save_button = ttk.Button(file_tools, text="Сохранить .md…", command=self.save)
        self.save_button.pack(side="left", padx=(8, 0))

        ttk.Label(frame, text="Редактор отдельного документа").pack(anchor="w", pady=(0, 4))
        self.editor = ScrolledText(frame, wrap="word", undo=True, padx=10, pady=10, font="TkFixedFont")
        self.editor.pack(fill="both", expand=True)
        ttk.Label(frame, textvariable=self.status).pack(fill="x", pady=(10, 0))
        self.update_controls()

    def update_controls(self) -> None:
        folder_ready = not self.busy and self.folder is not None
        file_ready = not self.busy and self.source is not None
        self.folder_button.configure(state="disabled" if self.busy else "normal")
        self.open_button.configure(state="disabled" if self.busy else "normal")
        self.batch_button.configure(state="normal" if folder_ready else "disabled")
        self.delete_button.configure(state="normal" if folder_ready else "disabled")
        self.save_button.configure(state="normal" if file_ready else "disabled")
        self.editor.configure(state="normal" if file_ready else "disabled")

    def choose_folder(self) -> None:
        name = filedialog.askdirectory(parent=self.root, title="Выберите папку с документами")
        if name:
            self.folder = Path(name)
            self.folder_name.set(name)
            self.update_controls()

    def process_folder(self) -> None:
        folder = self.folder
        if not self.busy and folder is not None:
            self.start(
                "batch", "Поиск PDF и фотографий…",
                lambda: run_batch(folder, self.report_progress, self.report_download),
            )

    def clean_folder(self) -> None:
        folder = self.folder
        if self.busy or folder is None:
            return
        if messagebox.askyesno(
            TITLE,
            f"Удалить неизменённые Markdown, созданные для этой папки, и список путей?\n\n{folder}",
            parent=self.root,
        ):
            self.start("delete", "Удаление созданных Markdown…", lambda: delete_batch(folder))

    def confirm_discard(self) -> bool:
        return not self.editor.edit_modified() or messagebox.askyesno(
            TITLE, "Продолжить без сохранения изменений?", parent=self.root
        )

    def open_document(self) -> None:
        if self.busy:
            return
        name = filedialog.askopenfilename(
            parent=self.root,
            title="Выберите документ",
            filetypes=[("PDF и фотографии", "*.pdf *.jpg *.jpeg *.png"), ("Все файлы", "*")],
        )
        if name and self.confirm_discard():
            source = Path(name)
            self.start(
                "file", f"Распознавание: {source.name}",
                lambda: recognize(source, self.report_download), source,
            )

    def report_progress(self, message: str) -> None:
        self.events.put(("progress", message))

    def report_download(self) -> None:
        self.report_progress("Загрузка OCRia-nano-1 и распознавание…")

    def start(
        self, mode: str, initial_status: str, task: Callable[[], str | BatchReport],
        source: Path | None = None,
    ) -> None:
        self.busy = True
        self.update_controls()
        self.progress.pack(side="right")
        self.progress.start()
        self.status.set(initial_status)
        threading.Thread(target=self.run_task, args=(task,), daemon=True).start()
        self.root.after(100, self.poll_task, mode, source)

    def run_task(self, task: Callable[[], str | BatchReport]) -> None:
        try:
            result = task()
        except Exception as error:
            message = str(error)
            if error.__cause__ is not None:
                message = f"{message}\n\n{error.__cause__}"
            self.events.put(("error", message))
        else:
            self.events.put(("done", result))

    def poll_task(self, mode: str, source: Path | None) -> None:
        for _ in range(100):
            try:
                kind, value = self.events.get_nowait()
            except queue.Empty:
                break
            if kind != "progress":
                self.finish_task(mode, source, kind, value)
                return
            self.status.set(str(value))
        self.root.after(100, self.poll_task, mode, source)

    def finish_task(self, mode: str, source: Path | None, kind: str, value: str | BatchReport) -> None:
        self.busy = False
        self.progress.stop()
        self.progress.pack_forget()
        self.update_controls()
        if kind == "error":
            self.status.set("Операция завершилась с ошибкой.")
            messagebox.showerror(TITLE, str(value), parent=self.root)
        elif isinstance(value, BatchReport):
            self.show_report(mode, value)
        elif source is not None:
            self.source = source
            self.update_controls()
            self.editor.delete("1.0", "end")
            self.editor.insert("1.0", value)
            self.editor.edit_reset()
            self.editor.edit_modified(True)
            self.editor.focus_set()
            self.status.set(f"Готово: {source.name}")

    def show_report(self, mode: str, report: BatchReport) -> None:
        verb = "Удалено" if mode == "delete" else "Обработано"
        summary = f"{verb} файлов: {report.completed}."
        if report.index is not None:
            summary += f" Список: {report.index.name}."
        self.status.set(summary)
        if not report.issues:
            messagebox.showinfo(TITLE, summary, parent=self.root)
            return

        details = tk.Toplevel(self.root)
        details.title("Результат обработки")
        details.geometry("700x340")
        details.transient(self.root)
        ttk.Label(details, text=summary, padding=10).pack(fill="x")
        text = ScrolledText(details, wrap="word", padx=10, pady=8)
        text.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        text.insert("1.0", "\n".join(report.issues))
        text.configure(state="disabled")
        ttk.Button(details, text="Закрыть", command=details.destroy).pack(pady=(0, 10))

    def save(self) -> None:
        if self.busy or self.source is None:
            return
        name = filedialog.asksaveasfilename(
            parent=self.root,
            title="Сохранить Markdown",
            initialdir=self.source.parent,
            initialfile=f"{self.source.stem}.md",
            defaultextension=".md",
            filetypes=[("Markdown", "*.md")],
        )
        if not name:
            return
        try:
            save_markdown(Path(name), self.editor.get("1.0", "end-1c"))
        except (OSError, ValueError) as error:
            messagebox.showerror(TITLE, str(error), parent=self.root)
            return
        self.editor.edit_modified(False)
        self.status.set(f"Сохранено: {Path(name).name}")

    def close(self) -> None:
        if self.busy:
            messagebox.showinfo(TITLE, "Дождитесь завершения операции.", parent=self.root)
        elif self.confirm_discard():
            self.root.destroy()


def smoke_test(mode: str, source: Path, output: Path) -> int:
    try:
        root = tk.Tk()
        root.withdraw()
        Application(root)
        root.update_idletasks()
        root.destroy()
        if mode == "--smoke-test":
            save_markdown(output, recognize(source))
        else:
            report = run_batch(source) if mode == "--smoke-batch" else delete_batch(source)
            write_text_atomically(output, json.dumps({"completed": report.completed, "issues": report.issues}))
    except Exception:
        output.with_suffix(".error.txt").write_text(traceback.format_exc(), encoding="utf-8")
        return 1
    return 0


def main() -> int:
    configure_model_directory()
    if len(sys.argv) == 4 and sys.argv[1] in {"--smoke-test", "--smoke-batch", "--smoke-delete"}:
        return smoke_test(sys.argv[1], *map(Path, sys.argv[2:]))
    root = tk.Tk()
    Application(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
