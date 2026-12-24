"""The one error a command shows to the person or the AI that called it."""


class NewflowError(Exception):
    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint
