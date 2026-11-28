"""Windows desktop interface for OCR Markdown."""

import queue
import sys
import threading
import tkinter as tk
import traceback
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from ocr import recognize, save_markdown

TITLE = "OCR Markdown"


class Application:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.source: Path | None = None
        self.busy = False
        self.events: queue.Queue[tuple[str, str]] = queue.Queue()
        self.status = tk.StringVar(value="Выберите PDF, JPG или PNG. Модель скачивается при первом распознавании.")

        root.title(TITLE)
        root.geometry("850x570")
        root.minsize(520, 360)
        root.protocol("WM_DELETE_WINDOW", self.close)

        frame = ttk.Frame(root, padding=16)
        frame.pack(fill="both", expand=True)
        tools = ttk.Frame(frame)
        tools.pack(fill="x", pady=(0, 12))
        self.open_button = ttk.Button(tools, text="Открыть и распознать…", command=self.open_document)
        self.open_button.pack(side="left")
        self.save_button = ttk.Button(tools, text="Сохранить .md…", command=self.save, state="disabled")
        self.save_button.pack(side="left", padx=(8, 0))
        self.progress = ttk.Progressbar(tools, mode="indeterminate", length=110)

        ttk.Label(frame, text="Результат Markdown").pack(anchor="w", pady=(0, 5))
        editor_frame = ttk.Frame(frame)
        editor_frame.pack(fill="both", expand=True)
        scroll = ttk.Scrollbar(editor_frame)
        scroll.pack(side="right", fill="y")
        self.editor = tk.Text(
            editor_frame, wrap="word", undo=True, padx=10, pady=10,
            font="TkFixedFont", yscrollcommand=scroll.set, state="disabled",
        )
        self.editor.pack(fill="both", expand=True)
        scroll.configure(command=self.editor.yview)
        ttk.Label(frame, textvariable=self.status).pack(fill="x", pady=(10, 0))
        root.bind("<Control-o>", lambda _event: self.open_document())
        root.bind("<Control-s>", lambda _event: self.save())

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
        if not name or not self.confirm_discard():
            return

        source = Path(name)
        self.busy = True
        self.open_button.configure(state="disabled")
        self.save_button.configure(state="disabled")
        self.editor.configure(state="disabled")
        self.progress.pack(side="right")
        self.progress.start()
        self.status.set(f"Распознавание: {source.name}")
        threading.Thread(target=self.run_recognition, args=(source,), daemon=True).start()
        self.root.after(100, self.poll_recognition, source)

    def run_recognition(self, source: Path) -> None:
        def report_download() -> None:
            self.events.put(("progress", "Загрузка OCRia-nano-1…"))

        try:
            markdown = recognize(source, report_download)
        except Exception as error:
            message = str(error)
            if error.__cause__ is not None:
                message = f"{message}\n\n{error.__cause__}"
            self.events.put(("error", message))
        else:
            self.events.put(("done", markdown))

    def poll_recognition(self, source: Path) -> None:
        try:
            kind, value = self.events.get_nowait()
        except queue.Empty:
            self.root.after(100, self.poll_recognition, source)
            return

        if kind == "progress":
            self.status.set(value)
            self.root.after(100, self.poll_recognition, source)
            return

        self.busy = False
        self.progress.stop()
        self.progress.pack_forget()
        self.open_button.configure(state="normal")
        if kind == "done":
            self.source = source
            self.editor.configure(state="normal")
            self.editor.delete("1.0", "end")
            self.editor.insert("1.0", value)
            self.editor.edit_reset()
            self.editor.edit_modified(True)
            self.editor.focus_set()
            self.status.set(f"Готово: {source.name}")
        else:
            self.status.set(f"Ошибка распознавания: {source.name}")
            messagebox.showerror(TITLE, value, parent=self.root)
        if self.source is not None:
            self.editor.configure(state="normal")
            self.save_button.configure(state="normal")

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
            messagebox.showinfo(TITLE, "Дождитесь окончания распознавания.", parent=self.root)
        elif self.confirm_discard():
            self.root.destroy()


def main() -> int:
    if len(sys.argv) == 4 and sys.argv[1] == "--smoke-test":
        source, output = map(Path, sys.argv[2:])
        try:
            root = tk.Tk()
            root.withdraw()
            Application(root)
            root.update_idletasks()
            root.destroy()
            save_markdown(output, recognize(source))
        except Exception:
            output.with_suffix(".error.txt").write_text(traceback.format_exc(), encoding="utf-8")
            return 1
        return 0

    root = tk.Tk()
    Application(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
