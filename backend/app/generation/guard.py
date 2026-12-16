"""Output guard between the LLM stream and the client.

* Lead holdback: an answer that STARTS with the abstention marker (after at most
  ``MAX_LEAD_IGNORABLE`` of: spaces, quotes, ``*``, backticks, ``[ ( - _ # >`` and backslash,
  which models add as Markdown) is an abstain, even if text follows. Text is held only while
  it could still be that start; none of it is ever sent.
* Secrets anywhere: every occurrence of a secret (the marker, the source nonce) is cut out,
  also when split across stream chunks. Only the longest suffix that could be the start of a
  secret is held back, so streaming is delayed by at most a few characters.

All matching ignores case. Work per call is bounded by the chunk size times the longest
secret's length.
"""

import re

_LEAD_IGNORABLE = " \t\r\n*`\"'[(-_#>\\"
MAX_LEAD_IGNORABLE = 8


class OutputGuard:
    def __init__(self, marker: str, secrets: tuple[str, ...] = ()) -> None:
        if not marker or not all(secrets):
            raise ValueError("marker and secrets must be non-empty")
        self._marker = marker.casefold()
        self._secrets = (marker, *secrets)
        # Per-character case-insensitive matching keeps lengths, so offsets stay valid.
        self._pattern = re.compile("|".join(re.escape(s) for s in self._secrets), re.IGNORECASE)
        self._leading = True
        self._lead = ""
        self._tail = ""
        self.abstained = False
        self.redactions = 0  # secrets cut out of the answer; a count for logs

    def feed(self, text: str) -> str:
        """The text that is safe to send now (may be empty)."""
        if self.abstained:
            return ""
        if self._leading:
            self._lead += text
            rest = self._lead.lstrip(_LEAD_IGNORABLE)
            if len(self._lead) - len(rest) <= MAX_LEAD_IGNORABLE:
                head = rest[: len(self._marker)].casefold()
                if head == self._marker:
                    self.abstained = True
                    self._lead = ""
                    return ""
                if self._marker.startswith(head):  # still possibly the marker
                    return ""
            self._leading = False
            text, self._lead = self._lead, ""
        return self._release(text)

    def finish(self) -> str:
        """Everything still held, once the stream has ended normally."""
        if self.abstained:
            return ""
        out = ""
        if self._leading:  # ended while it could still have become the marker: it is text
            self._leading = False
            out, self._lead = self._release(self._lead), ""
        out, self._tail = out + self._tail, ""
        return out

    def _release(self, text: str) -> str:
        pending = self._tail + text
        while True:  # a removal can join two halves into a new occurrence
            pending, n = self._pattern.subn("", pending)
            if not n:
                break
            self.redactions += n
        hold = max(_partial_start(pending, s) for s in self._secrets)
        self._tail = pending[len(pending) - hold :] if hold else ""
        return pending[: len(pending) - hold]


def _partial_start(text: str, secret: str) -> int:
    """Length of the longest suffix of ``text`` that is a proper prefix of ``secret``."""
    secret = secret.casefold()
    for k in range(min(len(secret) - 1, len(text)), 0, -1):
        if text[-k:].casefold() == secret[:k]:
            return k
    return 0
