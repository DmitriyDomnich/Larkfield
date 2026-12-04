import re
from collections.abc import Callable, Iterable, Mapping

from app.chat.conversation import (
    ChatAnswerBlock,
    ChatAnswerQuoteBlock,
    ChatAnswerQuoteStatus,
    ChatAnswerTextBlock,
)
from app.review.proposal import Reason, normalize_quote, quote_errors

QUOTE_LINE_MARK = ">"
CLAUSE_ID_PATTERN = r"\d+\.\d+"
# > 4.2 | Software bought personally is not reimbursed
QUOTE_LINE_PATTERN = re.compile(rf">\s*({CLAUSE_ID_PATTERN})\s*\|\s*(\S.*)")
# clause 4.2, clauses 2.1, 2.3 and 7.1
NAMED_CLAUSES_PATTERN = re.compile(
    rf"\bclauses?\s+({CLAUSE_ID_PATTERN}(?:(?:\s*,\s*|\s+)(?:(?:and|or)\s+)?{CLAUSE_ID_PATTERN})*)",
    re.IGNORECASE,
)
# (4.2)
BRACKETED_CLAUSE_PATTERN = re.compile(rf"\(({CLAUSE_ID_PATTERN})\)")

ChatQuoteCheck = Callable[[str, str], bool]


class ChatQuoteChecker:
    """Quotes may come from the known ones (the proposal's, earlier answers') and from the binding
    clauses retrieved so far, which are read at check time"""

    def __init__(
        self, known_quotes: Iterable[tuple[str, str]], retrieved_clauses: Mapping[str, str]
    ) -> None:
        self._known_quotes = list(known_quotes)
        self._retrieved_clauses = retrieved_clauses

    def is_verified(self, clause_id: str, quote: str) -> bool:
        texts = [text for known_id, text in self._known_quotes if known_id == clause_id]
        if clause_id in self._retrieved_clauses:
            texts.append(self._retrieved_clauses[clause_id])
        reason = Reason(clause_id=clause_id, quote=quote, explanation="a quote in the chat")
        return any(not quote_errors([reason], {clause_id: text}) for text in texts)


class ChatAnswerParser:
    """Passes prose on as it arrives and holds each quote line until it can be checked"""

    def __init__(self, is_verified: ChatQuoteCheck) -> None:
        self._is_verified = is_verified
        self._line = ""
        self._pending_whitespace = ""
        self._at_block_start = True
        self._prose = ""
        self._quoted_clause_ids: set[str] = set()
        self._has_failed_quote = False

    def parse_text(self, text: str) -> list[ChatAnswerBlock]:
        blocks: list[ChatAnswerBlock] = []
        prose = ""
        for character in text:
            if character == "\n" and self._line.startswith(QUOTE_LINE_MARK):
                if prose:
                    blocks.append(self._build_text_block(prose))
                    prose = ""
                blocks += self._finish_quote_line()
            elif self._line.startswith(QUOTE_LINE_MARK) or (
                character == QUOTE_LINE_MARK and not self._line
            ):
                self._line += character
            elif character.isspace():
                self._pending_whitespace += character
                if character == "\n":
                    self._line = ""
            else:
                prose += self._take_pending_whitespace() + character
                self._line += character
        if prose:
            blocks.append(self._build_text_block(prose))
        return blocks

    def end_model_turn(self) -> list[ChatAnswerBlock]:
        """Complete a held quote line and start a new paragraph"""
        blocks = self._finish_quote_line() if self._line.startswith(QUOTE_LINE_MARK) else []
        self._line = ""
        self._pending_whitespace = "\n\n"
        return blocks

    @property
    def answer_quote_status(self) -> ChatAnswerQuoteStatus:
        clause_ids = find_named_clause_ids(self._prose)
        if self._has_failed_quote or clause_ids - self._quoted_clause_ids:
            return ChatAnswerQuoteStatus.UNVERIFIED
        if self._quoted_clause_ids:
            return ChatAnswerQuoteStatus.QUOTED
        return ChatAnswerQuoteStatus.UNQUOTED

    def _take_pending_whitespace(self) -> str:
        whitespace = "" if self._at_block_start else self._pending_whitespace
        self._pending_whitespace = ""
        self._at_block_start = False
        return whitespace

    def _build_text_block(self, text: str) -> ChatAnswerTextBlock:
        self._prose += text
        return ChatAnswerTextBlock(text=text)

    def _finish_quote_line(self) -> list[ChatAnswerBlock]:
        match = QUOTE_LINE_PATTERN.fullmatch(self._line.strip())
        self._line = ""
        self._pending_whitespace = "\n"
        if match is None or not self._is_verified(match[1], match[2]):
            self._has_failed_quote = True
            return []
        self._quoted_clause_ids.add(match[1])
        self._at_block_start = True
        return [ChatAnswerQuoteBlock(clause_id=match[1], quote=normalize_quote(match[2]))]


def find_named_clause_ids(prose: str) -> set[str]:
    listed = " ".join(NAMED_CLAUSES_PATTERN.findall(prose))
    return {*re.findall(CLAUSE_ID_PATTERN, listed), *BRACKETED_CLAUSE_PATTERN.findall(prose)}
