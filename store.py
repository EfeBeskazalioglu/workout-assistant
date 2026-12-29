"""Where the coach reads and writes. The private app uses the database (DbStore in main.py)."""
from typing import Protocol

from progress import SetEntry
from program import Program


class Store(Protocol):
    def load_entries(self) -> list[SetEntry]: ...

    def save_entries(self, entries: list[SetEntry]) -> bool:
        """Returns whether they were stored for good."""

    def load_program(self) -> Program | None: ...

    def save_program(self, program: Program) -> bool: ...


class DemoStore:
    """Keeps a visitor's workouts and program in their own chat session. Nothing reaches the database."""

    def __init__(self, session: dict, load_samples):
        self.session = session
        self.load_samples = load_samples

    def load_entries(self) -> list[SetEntry]:
        return self.load_samples() + self.session.get("entries", [])

    def save_entries(self, entries: list[SetEntry]) -> bool:
        self.session["entries"] = self.session.get("entries", []) + entries
        return False

    def load_program(self) -> Program | None:
        return self.session.get("program")

    def save_program(self, program: Program) -> bool:
        self.session["program"] = program
        return False
