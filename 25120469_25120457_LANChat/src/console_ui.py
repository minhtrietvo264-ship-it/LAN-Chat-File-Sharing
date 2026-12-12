"""
Thread-safe console that keeps the user's half-typed line intact.

prompt_toolkit's patch_stdout() redirects print() from every thread: the
text is written above the prompt, then the prompt "> " and the text already
typed are redrawn (the same three steps as the brief: erase the input line,
print the message, redraw the prompt and the buffer).

A bottom bar shows the live percentage of running file transfers, so the
progress indicator updates continuously without flooding the chat history.
"""
import threading

from prompt_toolkit import PromptSession
from prompt_toolkit.patch_stdout import patch_stdout


class ConsoleUI:
    def __init__(self):
        self.output_lock = threading.Lock()
        self.progress_lock = threading.Lock()
        self.transfers = {}          # label -> "Sending x ... 42%"
        self.session = PromptSession(
            bottom_toolbar=self._toolbar,
            refresh_interval=0.3,    # redraw the bar while a transfer runs
        )

    def show(self, text: str) -> None:
        with self.output_lock:
            print(text, flush=True)

    def set_progress(self, key, text):
        """Called from transfer threads; text=None removes the entry."""
        with self.progress_lock:
            if text is None:
                self.transfers.pop(key, None)
            else:
                self.transfers[key] = text

    def _toolbar(self):
        with self.progress_lock:
            items = list(self.transfers.values())
        return " | ".join(items) if items else " /help: commands   /quit: exit"

    def read_line(self, prompt: str = "> "):
        try:
            with patch_stdout():
                return self.session.prompt(prompt)
        except (KeyboardInterrupt, EOFError):
            return None


if __name__ == "__main__":
    ui = ConsoleUI()
    stop = threading.Event()

    def fake_messages():
        while not stop.wait(2):
            ui.show("[Viet] Fake incoming message")

    worker = threading.Thread(target=fake_messages, daemon=True)
    worker.start()
    try:
        while True:
            line = ui.read_line()
            if line is None or line == "/quit":
                break
            ui.show(f"[Triet] {line}")
    finally:
        stop.set()
        worker.join()
