"""Thread-safe console with automatic preservation of the input buffer."""
import threading
from prompt_toolkit import PromptSession
from prompt_toolkit.patch_stdout import patch_stdout


class ConsoleUI:
    def __init__(self):
        self.session = PromptSession()
        self.output_lock = threading.Lock()

    def show(self, text: str) -> None:
        with self.output_lock:
            print(text, flush=True)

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
