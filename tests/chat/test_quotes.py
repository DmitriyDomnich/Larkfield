import pytest

from app.chat.conversation import (
    ChatAnswerBlock,
    ChatAnswerQuoteBlock,
    ChatAnswerQuoteStatus,
    ChatAnswerTextBlock,
    add_answer_block,
)
from app.chat.quotes import ChatAnswerParser, ChatQuoteChecker, find_named_clause_ids

CLAUSE_4_2 = (
    "**4.2 Software.** Software and subscriptions are bought by IT through the company account. "
    "Software bought personally is not reimbursed, even when it is used for work."
)
QUOTE_TEXT = "Software bought personally is not reimbursed"
QUOTE = ChatAnswerQuoteBlock(clause_id="4.2", quote=QUOTE_TEXT)
QUOTE_LINE = f"> 4.2 | {QUOTE_TEXT}"
Q = ChatAnswerQuoteStatus


def make_text_block(content: str) -> ChatAnswerTextBlock:
    return ChatAnswerTextBlock(text=content)


def make_answer_parser(retrieved: dict[str, str] | None = None) -> ChatAnswerParser:
    clauses = {"4.2": CLAUSE_4_2} if retrieved is None else retrieved
    return ChatAnswerParser(ChatQuoteChecker([], clauses).is_verified)


def parse_answer(answer: str, piece: int = 1000) -> tuple[list[ChatAnswerBlock], Q]:
    parser = make_answer_parser()
    blocks: list[ChatAnswerBlock] = []
    for start in range(0, len(answer), piece):
        for block in parser.parse_text(answer[start : start + piece]):
            add_answer_block(blocks, block)
    for block in parser.end_model_turn():
        add_answer_block(blocks, block)
    return blocks, parser.answer_quote_status


@pytest.mark.parametrize("piece", [1, 2, 3, 7, 1000])
def test_the_answer_is_the_same_however_it_is_split_into_chunks(piece: int) -> None:
    answer = f"Clause 4.2 rules it out.\n\n{QUOTE_LINE}\n\nSecond line,\nthird > line.\n"

    blocks, status = parse_answer(answer, piece)

    assert blocks == [
        make_text_block("Clause 4.2 rules it out."),
        QUOTE,
        make_text_block("Second line,\nthird > line."),
    ]
    assert status is Q.QUOTED


def test_prose_is_passed_on_at_once_and_a_quote_line_only_when_it_is_complete() -> None:
    parser = make_answer_parser()

    assert parser.parse_text("Because it is") == [make_text_block("Because it is")]
    assert parser.parse_text(" software.\n> 4.2 | Software bought") == [
        make_text_block(" software.")
    ]
    assert parser.parse_text(" personally is not reimbursed") == []
    assert parser.parse_text("\nSo") == [QUOTE, make_text_block("So")]


def test_a_quote_on_the_last_line_is_checked_when_the_turn_ends() -> None:
    parser = make_answer_parser()

    assert parser.parse_text(QUOTE_LINE) == []
    assert parser.end_model_turn() == [QUOTE]


def test_text_before_and_after_a_tool_call_is_two_paragraphs() -> None:
    parser = make_answer_parser()

    blocks = [
        *parser.parse_text("Let me look."),
        *parser.end_model_turn(),
        *parser.parse_text("It is software."),
    ]

    assert blocks == [make_text_block("Let me look."), make_text_block("\n\nIt is software.")]


@pytest.mark.parametrize(
    "line",
    [
        pytest.param("> 4.2 | Software bought personally is never reimbursed", id="altered"),
        pytest.param("> 4.2 | Software bought personally", id="three-words"),
        pytest.param(f"> 7.1 | {QUOTE_TEXT}", id="another-clause"),
        pytest.param(f"> 9.9 | {QUOTE_TEXT}", id="unknown-clause"),
        pytest.param(f"> {QUOTE_TEXT}", id="no-clause-id"),
        pytest.param("> 4.2 |", id="no-quote"),
        pytest.param(f"> 4.2 | {QUOTE_TEXT} ... used for work", id="ellipsis"),
    ],
)
def test_a_quote_that_fails_the_check_is_dropped(line: str) -> None:
    blocks, status = parse_answer(f"It is software.\n{line}\nThat is all.")

    assert blocks == [make_text_block("It is software.\nThat is all.")]
    assert status is Q.UNVERIFIED


def test_one_failed_quote_outweighs_a_verified_one() -> None:
    blocks, status = parse_answer(f"{QUOTE_LINE}\n> 4.2 | Software is always reimbursed here")

    assert (blocks, status) == ([QUOTE], Q.UNVERIFIED)


def test_markdown_and_spacing_in_a_quote_do_not_matter() -> None:
    blocks, status = parse_answer("> 4.2 |  **Software bought**  personally is not `reimbursed` \n")

    assert (blocks, status) == ([QUOTE], Q.QUOTED)


def test_a_quote_may_come_from_the_known_quotes_of_its_clause() -> None:
    checker = ChatQuoteChecker([("2.1", "lunch EUR 25, dinner EUR 45")], {})

    assert checker.is_verified("2.1", "lunch EUR 25, dinner")
    assert not checker.is_verified("2.2", "lunch EUR 25, dinner")
    assert not checker.is_verified("2.1", "lunch EUR 25, dinner EUR 45, breakfast EUR 15")


def test_a_clause_retrieved_after_the_answer_started_can_be_quoted() -> None:
    retrieved: dict[str, str] = {}
    parser = make_answer_parser(retrieved)

    retrieved["4.2"] = CLAUSE_4_2

    assert parser.parse_text(f"{QUOTE_LINE}\n") == [QUOTE]


@pytest.mark.parametrize(
    ("answer", "status"),
    [
        (f"Clause 4.2 applies.\n{QUOTE_LINE}", Q.QUOTED),
        (QUOTE_LINE, Q.QUOTED),
        (f"Clauses 4.2 and 7.1 apply.\n{QUOTE_LINE}", Q.UNVERIFIED),
        (f"{QUOTE_LINE}\nSee also (7.1).", Q.UNVERIFIED),
        ("Clause 4.2 applies.", Q.UNVERIFIED),
        ("The total is 24.37 EUR, 2.5 times the usual.", Q.UNQUOTED),
        ("", Q.UNQUOTED),
    ],
)
def test_the_quote_status(answer: str, status: Q) -> None:
    assert parse_answer(answer)[1] is status


@pytest.mark.parametrize(
    ("prose", "clause_ids"),
    [
        ("Clause 4.2 and the total", {"4.2"}),
        ("clauses 2.1, 2.3 and 7.1 apply", {"2.1", "2.3", "7.1"}),
        ("clauses 2.1 or 2.2; the total is EUR 18.50", {"2.1", "2.2"}),
        ("the limit (3.5) is met", {"3.5"}),
        ("EUR 18.50 on 2.5 pages", set()),
        ("EUR 4.20 under clause 4.2", {"4.2"}),
    ],
)
def test_the_clauses_an_answer_names(prose: str, clause_ids: set[str]) -> None:
    assert find_named_clause_ids(prose) == clause_ids
