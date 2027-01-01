"""Internal helpers shared by the fetcher and the LLM client."""

from __future__ import annotations

from typing import Optional


def find_in_chain(error: BaseException, kind: type) -> Optional[BaseException]:
    """Find an exception of *kind* inside *error*.

    requests and urllib3 wrap the original error several layers deep, as a
    cause, as a ``reason`` attribute, or as a constructor argument.
    """
    seen: set[int] = set()
    stack: list[Optional[BaseException]] = [error]
    while stack:
        current = stack.pop()
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        if isinstance(current, kind):
            return current
        stack.extend([current.__cause__, current.__context__])
        stack.extend(arg for arg in current.args if isinstance(arg, BaseException))
        reason = getattr(current, "reason", None)
        if isinstance(reason, BaseException):
            stack.append(reason)
    return None
