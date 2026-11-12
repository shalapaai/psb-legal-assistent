"""Per-case dialogue parsing and user-only retrieval context; no session state.

Only the documented alternating Russian dialogue format is interpreted. Other
encodings remain literal question data. Assistant messages stay visible to the
answer generator as untrusted history, but cannot supply retrieval keywords.
"""

import re

from legal_contracts import Message, MessageRole, Query


_ROLE = re.compile(r'^(Пользователь|Ассистент):[ \t]*', re.MULTILINE)


def parse_question(request_id: str, text: str) -> Query:
    marks = list(_ROLE.finditer(text))
    roles = [m.group(1) for m in marks]
    if (marks and not text[:marks[0].start()].strip()
            and roles == ['Пользователь' if i % 2 == 0 else 'Ассистент'
                          for i in range(len(marks))]
            and roles[-1] == 'Пользователь'):
        contents = [text[m.end():marks[i + 1].start() if i + 1 < len(marks) else len(text)].strip()
                    for i, m in enumerate(marks)]
        if all(contents):
            history = tuple(Message(MessageRole.USER if i % 2 == 0 else MessageRole.ASSISTANT, t)
                            for i, t in enumerate(contents[:-1]))
            return Query(request_id, contents[-1], history=history)
    return Query(request_id, text)


def refers_to_previous(text: str) -> bool:
    """Recognize explicit references, contract follow-ups and event clarifications.

    Self-contained questions do not inherit an earlier contract merely because
    they occur in the same conversation. This is a conservative lexical route;
    full history remains available to the generator for semantic interpretation.
    """
    if re.search(r'другой вопрос|сменим тему|новая тема', text, re.I):
        return False
    return bool(re.search(
        r'^(?:да|нет|а\s+если)\b|\b(?:это|этот|этого|этому|этой|этим|его|её|ее|их|нему|него|ней|ним|тогда)\b|'
        r'по\s+(?:самому\s+|этому\s+|тому\s+же\s+)?договор|'
        r'оплат|плат[её]ж|неустойк|постав|аренд|спецификац|партии|гаранти|'
        r'расторж|достав|при[её]мк|контрагент', text, re.I))


def retrieval_text(query: Query) -> str:
    """Use user turns from this request only, keeping the final question last."""
    history = query.history if refers_to_previous(query.question) else ()
    return '\n'.join([m.content for m in history if m.role is MessageRole.USER]
                     + [query.question])
