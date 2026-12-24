"""Fake Rhino.Input / Rhino.Input.Custom with a scripted answer queue (tests push answers first).

    fakerhino.inputs.push(("option", "Reject"), ("string", "1,3"), ("nothing",))

Answer kinds: ("option", EnglishName) | ("number", n) | ("string", s) | ("nothing",) | ("cancel",).
Asking for input when the queue is empty raises AssertionError (a test bug, or a command that prompts
more often than expected). Answers a getter doesn't accept (e.g. a number when AcceptNumber wasn't enabled)
also raise AssertionError, so tests catch mis-configured getters.
"""
from __future__ import annotations

from collections import deque
from typing import Any, Deque, List, Optional, Tuple

from ._base import make_enum
from .doc import Result

GetResult = make_enum("GetResult", {
    "NoResult": 0, "Cancel": 1, "Nothing": 2, "Option": 3, "Number": 4, "Color": 5, "Undo": 6, "Miss": 7,
    "Point": 8, "Point2d": 9, "Line2d": 10, "Rectangle2d": 11, "Object": 12, "String": 13,
    "CustomMessage": 14, "Timeout": 15,
})

QUEUE: Deque[Tuple[Any, ...]] = deque()
PROMPTS: List[str] = []


def push(*answers: Tuple[Any, ...]) -> None:
    QUEUE.extend(answers)


def reset() -> None:
    QUEUE.clear()
    del PROMPTS[:]


def _pop(prompt: str) -> Tuple[Any, ...]:
    PROMPTS.append(prompt)
    if not QUEUE:
        raise AssertionError("fakerhino.inputs: no scripted answer for prompt {!r}".format(prompt))
    return QUEUE.popleft()


class RhinoGet:
    @staticmethod
    def GetString(prompt: str, acceptNothing: bool, outputString: str) -> Tuple[Any, str]:
        """pythonnet returns (Result, string) for the `ref string` parameter."""
        ans = _pop(prompt)
        if ans[0] == "string":
            return Result.Success, str(ans[1])
        if ans[0] == "nothing":
            if not acceptNothing:
                raise AssertionError("GetString: 'nothing' answered but acceptNothing is False")
            return Result.Nothing, outputString
        if ans[0] == "cancel":
            return Result.Cancel, outputString
        raise AssertionError("GetString cannot take answer {!r}".format(ans))

    @staticmethod
    def GetInteger(prompt: str, acceptNothing: bool, outputNumber: int, *limits: int) -> Tuple[Any, int]:
        ans = _pop(prompt)
        if ans[0] == "number":
            return Result.Success, int(ans[1])
        if ans[0] == "nothing" and acceptNothing:
            return Result.Nothing, outputNumber
        if ans[0] == "cancel":
            return Result.Cancel, outputNumber
        raise AssertionError("GetInteger cannot take answer {!r}".format(ans))

    @staticmethod
    def GetBool(prompt: str, acceptNothing: bool, offPrompt: str, onPrompt: str, boolValue: bool) -> Tuple[Any, bool]:
        ans = _pop(prompt)
        if ans[0] == "option":
            return Result.Success, ans[1] == onPrompt
        if ans[0] == "nothing" and acceptNothing:
            return Result.Nothing, boolValue
        return Result.Cancel, boolValue


class CommandLineOption:
    def __init__(self, english: str, index: int):
        self.EnglishName = english
        self.LocalName = english
        self.Index = index


class _GetBase:
    def __init__(self) -> None:
        self._prompt = ""
        self._options: List[str] = []
        self._accept_nothing = False
        self._accept_number = False
        self._accept_string = False
        self._number = 0.0
        self._string = ""
        self._option: Optional[CommandLineOption] = None
        self._result = GetResult.NoResult

    def SetCommandPrompt(self, prompt: str) -> None:
        self._prompt = prompt

    def SetCommandPromptDefault(self, default: str) -> None:
        pass

    def AddOption(self, englishOption: str, englishOptionValue: Optional[str] = None,
                  hiddenOption: bool = False) -> int:
        if not englishOption or not englishOption.replace("_", "").isalnum() or englishOption[0].isdigit():
            raise ValueError("invalid option name {!r} (letters/digits/underscore only)".format(englishOption))
        self._options.append(englishOption)
        return len(self._options)     # option indices are 1-based in Rhino

    def ClearCommandOptions(self) -> None:
        self._options = []

    def AcceptNothing(self, enable: bool) -> None:
        self._accept_nothing = bool(enable)

    def AcceptNumber(self, enable: bool, acceptZero: bool) -> None:
        self._accept_number = bool(enable)

    def AcceptString(self, enable: bool) -> None:
        self._accept_string = bool(enable)

    def EnableTransparentCommands(self, enable: bool) -> None:
        pass

    def Get(self) -> Any:
        ans = _pop(self._prompt)
        kind = ans[0]
        if kind == "option":
            if ans[1] not in self._options:
                raise AssertionError("option {!r} not offered (have {})".format(ans[1], self._options))
            self._option = CommandLineOption(ans[1], self._options.index(ans[1]) + 1)
            self._result = GetResult.Option
        elif kind == "number":
            if not self._accept_number:
                raise AssertionError("number answered but AcceptNumber is off")
            self._number = float(ans[1])
            self._result = GetResult.Number
        elif kind == "string":
            if not self._accept_string:
                raise AssertionError("string answered but AcceptString is off")
            self._string = str(ans[1])
            self._result = GetResult.String
        elif kind == "nothing":
            if not self._accept_nothing:
                raise AssertionError("nothing answered but AcceptNothing is off")
            self._result = GetResult.Nothing
        elif kind == "cancel":
            self._result = GetResult.Cancel
        else:
            raise AssertionError("unknown scripted answer {!r}".format(ans))
        return self._result

    def Option(self) -> Optional[CommandLineOption]:
        return self._option

    def OptionIndex(self) -> int:
        return self._option.Index if self._option is not None else -1

    def Number(self) -> float:
        return self._number

    def StringResult(self) -> str:
        return self._string

    def Result(self) -> Any:
        return self._result

    def CommandResult(self) -> Any:
        if self._result in (GetResult.Cancel,):
            return Result.Cancel
        if self._result == GetResult.Nothing:
            return Result.Nothing
        return Result.Success

    def Dispose(self) -> None:
        pass


class GetOption(_GetBase):
    pass


class GetString(_GetBase):
    def __init__(self) -> None:
        super().__init__()
        self._accept_string = True


class GetInteger(_GetBase):
    def __init__(self) -> None:
        super().__init__()
        self._accept_number = True

    def Number(self) -> int:  # type: ignore[override]
        return int(self._number)
