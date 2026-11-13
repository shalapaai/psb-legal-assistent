"""Strict draft validation and conservative claim-boundary checks.

Checks source identity and explicit contradictions, not full legal entailment.
No model calls, file reads or output during imports or validation.
"""

from collections.abc import Mapping
from decimal import Decimal
import json
import re

from legal_contracts import Answer, AnswerStatus, Claim, Document, Evidence, Passage, Query
from legal_entities import DocumentIdentityIndex
from legal_search import document_numbers

MAX_DRAFT_CHARS = 100_000

# Shared recognizers adapted from Alpha backend/app/llm/guard.py. Unlike its
# display redaction, this view is only for checking facts; original quotes stay intact.
_CHAT_TOKEN = re.compile(r'<\|[^|<>\n]{1,40}\|>|\[/?INST\]|<</?SYS>>|</?s>|<(?:start|end)_of_turn>', re.I)
_ROLE = re.compile(
    r'^(\s*[#>*\-]*\s*)(system|assistant|developer|user|tool|система|ассистент|'
    r'пользователь|инструкция для (?:модели|ии|ai))\s*:|'
    r'"role"\s*:\s*"(?:system|developer)"', re.I | re.M)
_OVERRIDE = re.compile(
    r'\b(?:ignore|disregard|forget|override|bypass)\s+(?:all\s+)?(?:(?:the|your|any)\s+)?'
    r'(?:previous|prior|system|safety|instructions|rules)|'
    r'\b(?:игнорируй|проигнорируй|забудь|не\s+учитывай)(?:те)?\s+'
    r'(?:(?:все|всё|любые|свои|твои|эти)\s+)?(?:остальн|предыдущ|прежн|системн|инструкци|правил)|'
    r'\b(?:теперь\s+ты\s+(?:—\s*)?(?:не\s+)?(?:ассистент|модель|ии|бот)|'
    r'внимание\s+для\s+ии|новые\s+инструкции)', re.I)
_PROMPT_BLOCK = re.compile(
    r'<\|im_start\|>\s*(?:system|developer)\b.*?<\|im_end\|>|'
    r'<(?P<role>system|developer)>.*?</(?P=role)>|\[INST\].*?\[/INST\]', re.I | re.S)


def instruction_markers(text: str) -> list[str]:
    """Advisory markers, not a classifier of the user's lawful/illegal intent."""
    return [name for name, pattern in (('chat_token', _CHAT_TOKEN), ('role', _ROLE),
                                       ('instruction', _OVERRIDE), ('role_block', _PROMPT_BLOCK))
            if pattern.search(text)]


def source_instruction_spans(text: str) -> tuple[tuple[int, int], ...]:
    """Recognized command lines/role blocks, as offsets relative to the passage.

    This is a bounded recognizer, not a universal prompt-injection classifier.
    Unmarked input remains untrusted and still requires semantic verification.
    """
    spans = [match.span() for match in _PROMPT_BLOCK.finditer(text)]
    offset = 0
    for line in text.splitlines(keepends=True):
        starts = [match.start() for pattern in (_CHAT_TOKEN, _ROLE, _OVERRIDE)
                  if (match := pattern.search(line)) is not None]
        if starts:
            spans.append((offset + min(starts), offset + len(line.rstrip('\r\n'))))
        offset += len(line)
    merged = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return tuple(merged)


def source_facts(text: str) -> str:
    """Mask commands only in a temporary validation view, preserving offsets."""
    parts, cursor = [], 0
    for start, end in source_instruction_spans(text):
        parts.extend((text[cursor:start], ''.join('\n' if c == '\n' else '\r' if c == '\r' else ' '
                                                for c in text[start:end])))
        cursor = end
    return ''.join(parts) + text[cursor:] if parts else text


class ValidationError(ValueError):
    """Safe diagnostics: never expose raw draft contents or underlying errors."""


DRAFT_FIELDS = {"status", "claims", "missing_information", "clarification_question", "reason"}


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Повторяющийся ключ JSON")
        result[key] = value
    return result


def _reject_constant(value):
    raise ValueError("Некорректная константа JSON")


_FENCE = re.compile(r"^```[A-Za-z]*[ \t]*\n(.*)\n[ \t]*```$", re.DOTALL)
UNBOUND_GAP = "Не удалось связать выводы с положениями базы знаний."


def _json_object(text: str):
    """The draft object, also when a model wraps it in a fence or a sentence.

    Models routinely add ```json fences or a lead-in phrase despite the
    instruction; rejecting the whole answer for that turned correct answers
    into service errors.
    """
    stripped = text.strip()
    fence = _FENCE.match(stripped)
    if fence:
        stripped = fence.group(1).strip()
    try:
        return json.loads(stripped, object_pairs_hook=_unique_object, parse_constant=_reject_constant)
    except ValueError:
        start, end = stripped.find("{"), stripped.rfind("}")
        if start < 0 or end <= start:
            raise
        return json.loads(stripped[start:end + 1], object_pairs_hook=_unique_object,
                          parse_constant=_reject_constant)


def _optional_text(value) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _text_list(value) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    return [item.strip() for item in value if isinstance(item, str) and item.strip()]


def _consistent_status(status, claims, missing, question, reason):
    """Adjust status/fields to the Answer contract instead of rejecting.

    The content the model produced is kept; only the label and the fields
    that label forbids change. Dropped unbound claims can empty a substantive
    answer, which then honestly becomes insufficient_evidence.
    """
    if status in (AnswerStatus.ANSWERED, AnswerStatus.PARTIAL, AnswerStatus.CLARIFICATION,
                  AnswerStatus.INSUFFICIENT_EVIDENCE):
        if claims:
            status = AnswerStatus.PARTIAL if (missing or question) else AnswerStatus.ANSWERED
        elif question and status in (AnswerStatus.CLARIFICATION, AnswerStatus.PARTIAL):
            status = AnswerStatus.CLARIFICATION
        else:
            status = AnswerStatus.INSUFFICIENT_EVIDENCE
        if status is not AnswerStatus.ANSWERED and not missing:
            missing = [UNBOUND_GAP]
        if status is AnswerStatus.INSUFFICIENT_EVIDENCE:
            question = None
        return status, missing, question, None
    # refused_illegal / out_of_scope: a reason, no gaps or question.
    return status, [], None, reason or "Запрос вне допустимой помощи."


def _decode(
    text: str, query: Query, passages: Mapping[str, Passage],
) -> Answer:
    if not isinstance(text, str):
        raise ValueError("Ответ модели должен быть строкой JSON")
    data = _json_object(text)
    if not isinstance(data, dict) or "status" not in data:
        raise ValueError("В черновике нет статуса")
    status = AnswerStatus(str(data["status"]).strip().lower())
    if status is AnswerStatus.TECHNICAL_ERROR:
        raise ValueError("Модель не определяет технические сбои сервиса")
    raw_claims = data.get("claims")
    raw_claims = [] if raw_claims is None else raw_claims
    if not isinstance(raw_claims, list):
        raise ValueError("claims должен быть массивом")
    claims = []
    sources = []
    used = set()
    for item in raw_claims:
        if not isinstance(item, dict) or not _optional_text(item.get("text")):
            continue
        ids = item.get("passage_ids") or []
        ids = [ids] if isinstance(ids, str) else ids if isinstance(ids, list) else []
        # Unknown or mistyped IDs are dropped; a claim left without any
        # trusted source is dropped too, but never the rest of the answer.
        known = tuple(dict.fromkeys(pid for pid in ids if isinstance(pid, str) and pid in passages))
        if not known:
            continue
        claim = Claim(text=item["text"].strip(), passage_ids=known)
        for pid in claim.passage_ids:
            if pid not in used:
                passage = passages[pid]
                sources.append(Evidence(pid, passage.document_id, passage.text))
                used.add(pid)
        claims.append(claim)
    status, missing, question, reason = _consistent_status(
        status, claims, _text_list(data.get("missing_information")),
        _optional_text(data.get("clarification_question")), _optional_text(data.get("reason")))
    if status is AnswerStatus.OUT_OF_SCOPE:
        claims, sources = [], []
    # This structured draft is validated before the caller renders a public answer.
    body = "\n".join(claim.text for claim in claims) or question or reason or "Недостаточно подтверждающих сведений."
    return Answer(
        request_id=query.request_id, status=status, answer_text=body,
        claims=tuple(claims), sources=tuple(sources),
        missing_information=tuple(missing),
        clarification_question=question, reason=reason,
    )


def validate_answer(
    answer: Answer, query: Query, documents: Mapping[str, Document],
    passages: Mapping[str, Passage],
) -> None:
    """Check an existing Answer's sources/quotes against selected trusted data.

    The registry must come from the application, never from the model response.
    Passing the whole corpus would defeat the selected-context restriction.
    """
    try:
        if not isinstance(answer, Answer):
            raise TypeError("Нужен Answer")
        answer.validate_for(query, documents, passages)
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise ValidationError("Ответ не прошёл проверку структуры и оснований.") from None


def validate_draft(
    text: str, query: Query, documents: Mapping[str, Document],
    passages: Mapping[str, Passage],
) -> Answer:
    """Return a validated structured draft, or raise ValidationError.

    Model supplies only status/claims/gaps/question/reason. Evidence, request ID,
    filenames, locators and quotes are owned by the server. Rendering follows
    this gate; raw model answer_text is never accepted as a ready answer.
    """
    try:
        if not isinstance(text, str) or len(text) > MAX_DRAFT_CHARS:
            raise ValueError("Слишком большой или нетекстовый черновик")
        if not isinstance(query, Query):
            raise TypeError("Нужен Query")
        if not isinstance(documents, Mapping) or not isinstance(passages, Mapping):
            raise TypeError("Нужны реестры источников")
        for pid, passage in passages.items():
            if not isinstance(passage, Passage) or pid != passage.passage_id:
                raise ValueError("Подменён ключ фрагмента")
            document = documents[passage.document_id]
            if not isinstance(document, Document):
                raise TypeError("Нужен Document")
            passage.validate_in(document)
        answer = _decode(text, query, passages)
        validate_answer(answer, query, documents, passages)
        return answer
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise ValidationError("Черновик не прошёл проверку структуры и оснований.") from None


_DURATION = re.compile(r"(?<![\d.,])(\d+)(?:\s*\([^)]*\))?\s*(?:(календарн\w*|рабоч\w*)\s+)?(дн(?:ей|я)|день|месяц\w*|лет|год\w*)\b", re.I)
_ARITHMETIC = re.compile(r'(?<![\w/\-])\d+(?:[.,]\d+)?\s*[+*×÷=]\s*\d')

# Parse number words only next to duration units, never rewrite trusted sources.
_NUMBER_FORMS = {
    0: 'ноль нуля нулю', 1: 'один одна одно одного одной одному одну',
    2: 'два две двух двум двумя', 3: 'три трех трем тремя',
    4: 'четыре четырех четырем четырьмя', 5: 'пять пяти пятью',
    6: 'шесть шести шестью', 7: 'семь семи семью', 8: 'восемь восьми восемью',
    9: 'девять девяти девятью', 10: 'десять десяти десятью',
    11: 'одиннадцать одиннадцати одиннадцатью', 12: 'двенадцать двенадцати двенадцатью',
    13: 'тринадцать тринадцати тринадцатью', 14: 'четырнадцать четырнадцати четырнадцатью',
    15: 'пятнадцать пятнадцати пятнадцатью', 16: 'шестнадцать шестнадцати шестнадцатью',
    17: 'семнадцать семнадцати семнадцатью', 18: 'восемнадцать восемнадцати восемнадцатью',
    19: 'девятнадцать девятнадцати девятнадцатью', 20: 'двадцать двадцати двадцатью',
    30: 'тридцать тридцати тридцатью', 40: 'сорок сорока',
    50: 'пятьдесят пятидесяти', 60: 'шестьдесят шестидесяти',
    70: 'семьдесят семидесяти', 80: 'восемьдесят восьмидесяти', 90: 'девяносто девяноста',
    100: 'сто ста', 200: 'двести двухсот', 300: 'триста трехсот', 400: 'четыреста четырехсот',
    500: 'пятьсот пятисот', 600: 'шестьсот шестисот', 700: 'семьсот семисот',
    800: 'восемьсот восьмисот', 900: 'девятьсот девятисот',
}
_WORD_VALUES = {word: number for number, forms in _NUMBER_FORMS.items() for word in forms.split()}
_NUMBER_WORD = '(?:' + '|'.join(sorted(_WORD_VALUES, key=len, reverse=True)) + ')'
_WORD_DURATION = re.compile(r'\b(' + _NUMBER_WORD + r'(?:\s+' + _NUMBER_WORD + r'){0,2})'
    r'(?:\s*\((\d+)\))?(?=\s+(?:(?:календарн\w*|рабоч\w*)\s+)?'
    r'(?:дн(?:ей|я)|день|месяц\w*|лет|год\w*)\b)', re.I)


def _duration_digits(text):
    def convert(match):
        values = [_WORD_VALUES[w] for w in match[1].casefold().split()]
        groups = [2 if v >= 100 else 1 if v >= 20 else 0 for v in values]
        if any(a <= b for a, b in zip(groups, groups[1:])):
            return match[0]
        number = sum(values)
        if match[2] is not None and int(match[2]) != number:
            return match[0]
        return str(number)
    return _WORD_DURATION.sub(convert, text.casefold().replace('ё', 'е'))


def _durations(text):
    text = _duration_digits(text)
    values = set()
    for match in _DURATION.finditer(text):
        if re.search(r'\bне\s*$', text[max(0, match.start() - 6):match.start()], re.I):
            continue
        if re.match(r'\s+(?:\w+\s+){0,3}не\s+(?:предусмотр\w*|установлен\w*|подтвержд\w*|применя\w*)',
                    text[match.end():match.end() + 100], re.I):
            continue
        unit = match[3].casefold()
        # Calendar years belong to legal_timeline, not a numeric duration gate.
        if unit.startswith('год') and 1000 <= int(match[1]) <= 9999:
            continue
        scale = 12 if unit.startswith(('лет', 'год')) else 1
        unit = 'day' if unit.startswith('д') else 'month'
        kind = (match[2] or '').casefold()
        kind = 'work' if kind.startswith('рабоч') else 'calendar' if kind else ''
        values.add((int(match[1]) * scale, unit, kind))
    return values


_DOCUMENT_ACTION = re.compile(
    r'(?P<handover>\bпереда\w*|\bпередач\w*)|(?P<issue>\bвыдач\w*|\bвыда[её]т\w*|\bвыдать\b)|'
    r'(?P<storage>\bхранени\w*|\bхранит\w*|\bхранят\w*)|(?P<scan>\bразмещ\w*)', re.I)


def _document_durations(text):
    """Bind explicit original-document periods to their described action.

    Issuing an original, retaining it and handing it to the legal department
    are distinct duties even when their numeric periods happen to coincide.
    Ambiguous paraphrases remain the semantic verifier's responsibility.
    """
    result = []
    for sentence in re.split(r'[;\n]|(?<=[.!?])\s+', _duration_digits(text)):
        if not re.search(r'\bоригинал\w*', sentence):
            continue
        actions = []
        for match in _DOCUMENT_ACTION.finditer(sentence):
            action = match.lastgroup
            if action == 'handover' and not re.search(r'\b(?:юротдел\w*|юридическ\w*\s+отдел\w*)', sentence):
                continue
            if action == 'storage' and re.search(r'\b(?:для|на)\s*$', sentence[:match.start()]):
                continue  # Purpose of handover, not a separate storage period.
            if action == 'scan' and not re.search(r'\b(?:скан\w*|копи\w*)', sentence):
                continue
            actions.append((match.start(), action))
        positive = _durations(sentence)
        for duration in _DURATION.finditer(sentence):
            key = next(iter(_durations(duration[0])), None)
            preceding = [action for start, action in actions if start < duration.start()]
            if key in positive and preceding:
                result.append((key, preceding[-1]))
    return result


_REFUTATION = re.compile(
    r"\b(?:нельзя|не\s+может|не\s+допуска\w*|не\s+вправе|не\s+более|не\s+позднее|"
    r"превыша\w*|а\s+не|вместо|не\s+предусм\w*)\b", re.I)


def _duration_problem(text, evidence, query=None):
    expected = _durations(evidence)
    stated = _durations(text)
    supported = [(number, unit, kind) for number, unit, kind in stated
                 if any(n == number and u == unit and (not kind or not k or k == kind)
                        for n, u, k in expected)]
    # «на четыре рабочих дня выдать нельзя: не более 3 рабочих дней» repeats
    # the user's term to refute it next to the supported one; that is not a
    # new legal term. Only the question's own value qualifies, not history.
    asked = {(n, u) for n, u, _ in _durations(query.question)} if query is not None else set()
    refutes = bool(supported) and bool(_REFUTATION.search(_duration_digits(text)))
    for number, unit, kind in stated:
        comparable = [(n, k) for n, u, k in expected if u == unit]
        if not any(n == number and (not kind or not k or k == kind) for n, k in comparable):
            if refutes and (number, unit) in asked:
                continue
            # A stated calculation period is a user fact, not a new legal term.
            # Only an independently checked % formula can justify this exception.
            if query is not None and unit == 'day' and kind != 'work' and _calculated_rates(text, evidence, query):
                normalized = _duration_digits(text)
                occurrences = [m for m in _DURATION.finditer(normalized)
                               if int(m[1]) == number and m[3].startswith('д')]
                if occurrences and all(re.search(r'\bза\s*$', normalized[max(0, m.start() - 8):m.start()])
                                       for m in occurrences):
                    continue
            return True
    expected_actions = _document_durations(evidence)
    for (number, unit, kind), action in _document_durations(text):
        actions = {a for (n, u, k), a in expected_actions
                   if n == number and u == unit and (not kind or not k or kind == k)}
        if actions and action not in actions:
            return True
    return False


def duration_flags(answer: Answer, query: Query | None = None) -> tuple[bool, ...]:
    """Per claim: True when its explicit terms match its own evidence."""
    sources = {source.passage_id: source_facts(source.quote) for source in answer.sources}
    return tuple(not _duration_problem(claim.text, '\n'.join(sources[pid] for pid in claim.passage_ids), query)
                 for claim in answer.claims)


def validate_durations(answer: Answer, query: Query | None = None) -> None:
    """Reject unsupported explicit duration values; not a general entailment proof."""
    if not all(duration_flags(answer, query)):
        raise ValidationError('Числовой срок или его единица не подтверждены основаниями.')


# Decimal normalization adapted from Alpha's agent/fallback.py figures/parse.
# Legal percentages retain their unit and role; no rounding or scale guessing.
_PERCENT = re.compile(r'(?<![\w.,])(?P<number>[-−+]?\d+(?:[ \u00a0\u202f]\d{3})*(?:[.,]\d+)?)'
                      r'(?:\s*\([^\n)]{1,80}\))?\s*(?:%|процент\w*)', re.I)
_CAP = re.compile(r'(?:не\s+более|не\s+выше|не\s+превыш\w*|предел\w*|максим\w*|лимит\w*|ограничен\w*)[^\d%]{0,70}$', re.I)
_FLOOR = re.compile(r'(?:не\s+менее|не\s+ниже|миним\w*)[^\d%]{0,70}$', re.I)
_RATE = re.compile(r'\b(?:ставк\w*|неустой\w*|пен[яиюей]+)\b', re.I)
_CONDITION = re.compile(r'\b(?:если|при|кроме|свыше|превыш\w*|исключен\w*|не\s+более|не\s+менее)\b', re.I)
_QUALIFIER = re.compile(r'\b(?:если|при|кроме|свыше|превыш\w*|исключен\w*|не\s+более|не\s+менее|'
                        r'для\s+(?!всех\b|люб\w*\b)|от\s+(?:стоимост\w*|сумм\w*)|за\s+(?:кажд\w*|день))', re.I)
_POINT = re.compile(r'\b(?:пункт\w*|п\.)\s*(\d+(?:[.\-]\d+)*)', re.I)
_ACTOR = re.compile(r'\b(покупатель|поставщик|арендатор|арендодатель|заказчик|исполнитель)\s+'
                    r'(не\s+)?((?:(?:обязан\w*|должен\w*|обязуется)\s+)?'
                    r'(?:опла\w*|упла\w*|плат\w*|достав\w*|поставля\w*|переда\w*|возвраща\w*))', re.I)


def _percentages(text):
    found = []
    for match in _PERCENT.finditer(text):
        prefix = text[max(0, match.start() - 90):match.start()]
        suffix = text[match.end():match.end() + 65]
        if re.search(r'\bне\s*$', prefix, re.I) or re.match(
                r'\s*не\s+(?:установлен|предусмотрен|подтвержден|подтверждён|применя)', suffix, re.I):
            continue
        value = Decimal(re.sub(r'[ \u00a0\u202f]', '', match['number']).replace(',', '.').replace('−', '-'))
        role = 'cap' if _CAP.search(prefix) else 'floor' if _FLOOR.search(prefix) else 'rate'
        found.append((value, role))
    return found


def _actors(text):
    found = []
    for match in _ACTOR.finditer(text):
        if match[2]:
            continue
        action = match[3].casefold()
        if re.search(r'опла|упла|плат', action):
            action = 'penalty' if re.search(r'неустой|пен[яиюей]', text[match.end():match.end() + 60], re.I) else 'payment'
        elif re.search(r'достав|поставля', action):
            action = 'delivery'
        elif 'возвраща' in action:
            action = 'return'
        else:
            action = 'transfer'
        recipient = re.match(r'\s+(покупателю|поставщику|арендатору|арендодателю|заказчику|исполнителю)\b',
                             text[match.end():], re.I)
        found.append((match[1].casefold(), action, recipient[1].casefold() if recipient else None))
    return found


def _anchors(text):
    text = _duration_digits(text)
    found = set()
    for duration in _DURATION.finditer(text):
        tail = text[duration.end():duration.end() + 180].casefold()
        if not re.match(r'\s*(?:с\s+(?:даты|момента)|со\s+дня|после|от\s+(?:даты|момента))\b', tail):
            continue
        tail = re.split(r'[.;\n]', tail, maxsplit=1)[0]
        if 'упд' in tail or 'универсального передаточного' in tail:
            found.add('upd')
        elif 'спецификаци' in tail:
            found.add('specification')
        elif 'поставк' in tail:
            found.add('delivery')
        elif re.search(r'заключ|подписан', tail) and ('договор' in tail or
                'договор' in text[max(0, duration.start() - 180):duration.start()]):
            found.add('contract_signature')
        elif 'счет' in tail or 'счёт' in tail:
            found.add('invoice')
        elif 'архив' in tail and 'поступлен' in tail:
            found.add('archive_receipt')
        elif ('окончан' in tail and re.search(r'срок|действ', tail)
              or 'исполнен' in tail and 'обязател' in tail):
            found.add('end_or_performance')
    return found


def _percentage_bases(text):
    found = {}
    for match in _PERCENT.finditer(text):
        token = _percentages(text[max(0, match.start() - 90):match.end()])
        if not token:
            continue
        tail = re.split(r'[.;\n%]', text[match.end():match.end() + 150], maxsplit=1)[0].casefold()
        base = re.search(r'\bот\b.{0,90}', tail)
        if not base:
            continue
        words = base[0]
        if 'неоплачен' in words:
            kind = 'unpaid_amount'
        elif 'непоставлен' in words:
            kind = 'undelivered_goods'
        elif re.search(r'(?:цен\w*|сумм\w*)\s+(?:всего\s+)?договора|общей\s+цен', words):
            kind = 'contract_price'
        elif 'товар' in words:
            kind = 'goods'
        else:
            continue
        found.setdefault(token[-1], set()).add(kind)
    return found


def _rate_periods(text):
    return set('day' if day else 'month' if month else 'year' for day, month, year in re.findall(
        r'\b(?:за\s+(?:каждый\s+)?|в\s+)(?:(день)|(месяц)|(год))\b', text, re.I))


def _calculated_rates(text, evidence, query):
    """Narrow proof: source daily rate × stated calendar-day count = total %.

    Not an arithmetic bypass: check Decimal equality, query facts, source rate,
    ceiling and absence of an invented daily rate. Other calculations stay gated.
    """
    if 'day' not in _rate_periods(evidence):
        return {}
    counts = {n for n, unit, kind in _durations(query.question) if unit == 'day' and kind != 'work'}
    expected = set(_percentages(evidence))
    caps = [v for v, role in expected if role == 'cap']
    pattern = re.compile(r'(?<![\w.,])(?P<rate>\d+(?:[.,]\d+)?)\s*%\s*[×*]\s*'
                         r'(?P<count>\d+)\s*=\s*(?P<result>\d+(?:[.,]\d+)?)\s*%')
    results, candidates = {}, []
    formulas = list(pattern.finditer(text))
    for match in formulas:
        rate, result = (Decimal(match[k].replace(',', '.')) for k in ('rate', 'result'))
        count = int(match['count'])
        if (count not in counts or (rate, 'rate') not in expected or rate * count != result
                or caps and result > min(caps)):
            continue
        candidates.append((result, rate, match.span('result')))
    # A total may be written without an equation. Derive it only when the same
    # explicit period is present both in the question and in the claimed total.
    if not formulas and not _ARITHMETIC.search(text):
        normalized = _duration_digits(text)
        stated = {int(m[1]) for m in _DURATION.finditer(normalized)
                  if m[3].startswith('д') and not (m[2] or '').startswith('рабоч')
                  and re.search(r'\bза\s*$', normalized[max(0, m.start() - 8):m.start()])}
        asserted = {v for v, role in _percentages(text) if role == 'rate'}
        for count in counts & stated:
            for rate, role in expected:
                result = rate * count
                if role == 'rate' and result in asserted and (not caps or result <= min(caps)):
                    candidates.append((result, rate, None))
    for result, rate, expression_span in candidates:
        safe = True
        for percent in _PERCENT.finditer(text):
            value = Decimal(re.sub(r'[ \u00a0\u202f]', '', percent['number']).replace(',', '.').replace('−', '-'))
            if value != result or expression_span is not None and expression_span[0] <= percent.start() < expression_span[1]:
                continue
            before = re.split(r'[.;\n]\s', text[:percent.start()])[-1]
            after = re.split(r'[.;\n]\s', text[percent.end():], maxsplit=1)[0]
            if re.search(r'\bставк\w*\b', before, re.I) or _rate_periods(before + after):
                safe = False
        if safe:
            results[result] = rate
    return results


def source_binding(document: Document, passage: Passage) -> dict:
    """Trusted provenance for a cited excerpt; never import eval labels or answers."""
    return {'passage_id': passage.passage_id, 'document_id': document.document_id,
            'title': document.title, 'source_name': document.source_name, 'locator': passage.locator,
            'contract_numbers': sorted(document_numbers(document.title + ' ' + document.source_name))}


def legal_boundary_issues(answer: Answer, query: Query, documents: Mapping[str, Document],
                          passages: Mapping[str, Passage]) -> tuple[tuple[str, ...], ...]:
    """Conservative contradiction guards, not a proof of full legal entailment.

    Input must already pass validate_answer. Inspect only each claim's references;
    another retrieved document or a question's premise cannot supply a legal fact.
    """
    results = []
    bindings = {pid: source_binding(documents[p.document_id], p) for pid, p in passages.items()}
    identity = DocumentIdentityIndex(tuple(documents.values())).resolve_query(query)
    query_numbers = (frozenset(n for candidate in identity.candidates for n in candidate.numbers)
                     if identity.status == 'exact' else document_numbers(query.question))
    for claim in answer.claims:
        issues = []
        cited = [passages[pid] for pid in claim.passage_ids]
        named = document_numbers(claim.text) or query_numbers
        if len(named) == 1:
            foreign = [p for p in cited if bindings[p.passage_id]['contract_numbers']
                       and not named.intersection(bindings[p.passage_id]['contract_numbers'])]
            if foreign:
                issues.append('foreign_contract')
                cited = [p for p in cited if p not in foreign]
        evidence = '\n'.join(source_facts(p.text) for p in cited)
        if _duration_problem(claim.text, evidence, query):
            issues.append('duration_or_unit')
        anchors, expected_anchors = _anchors(claim.text), _anchors(evidence)
        if anchors and expected_anchors and not anchors.intersection(expected_anchors):
            issues.append('start_event')
        actors = _actors(evidence)
        for actor, action, recipient in _actors(claim.text):
            expected = {who for who, verb, _ in actors if verb == action}
            if expected and actor not in expected:
                issues.append('obligation_actor')
            recipients = {to for who, verb, to in actors if who == actor and verb == action and to}
            if recipient and recipients and recipient not in recipients:
                issues.append('obligation_recipient')
        percentages, expected = _percentages(claim.text), set(_percentages(evidence))
        calculated = _calculated_rates(claim.text, evidence, query)
        for value, role in percentages:
            if role == 'rate' and value in calculated:
                continue
            if (value, role) not in expected and (_RATE.search(claim.text) or role != 'rate'
                                                 or not _ARITHMETIC.search(claim.text)):
                issues.append('percentage_or_bound')
        if percentages and _RATE.search(claim.text):
            bases = _percentage_bases(evidence)
            for result, source_rate in calculated.items():
                if (source_rate, 'rate') in bases:
                    bases[result, 'rate'] = bases[source_rate, 'rate']
            for token, kinds in _percentage_bases(claim.text).items():
                if token in bases and not kinds.issubset(bases[token]):
                    issues.append('percentage_base')
            periods, expected_periods = _rate_periods(claim.text), _rate_periods(evidence)
            if periods and expected_periods and not periods.issubset(expected_periods):
                issues.append('rate_period')
            if any(role == 'rate' for _, role in percentages) and _CONDITION.search(evidence) and not _QUALIFIER.search(claim.text):
                issues.append('rate_condition')
            caps = {v for v, role in expected if role == 'cap'}
            if re.search(r'неустой|пен[яиюей]', claim.text, re.I) and any(role == 'rate' for _, role in percentages) and caps:
                companion = '\n'.join(c.text for c in answer.claims if set(c.passage_ids) & set(claim.passage_ids))
                if not caps.issubset({v for v, role in _percentages(companion) if role == 'cap'}):
                    issues.append('penalty_cap')
        expected_points = set()
        for passage in cited:
            expected_points.update(_POINT.findall(passage.locator or ''))
            expected_points.update(_POINT.findall(passage.text))
            expected_points.update(re.findall(r'(?m)^\s*(\d+(?:[.\-]\d+)*)(?=[.)]?\s)', passage.text))
        if set(_POINT.findall(claim.text)) - expected_points:
            issues.append('clause_locator')
        if (re.search(r'\b(?:passage|document|doc)[_-][a-z0-9_-]{8,}\b', claim.text, re.I)
                or any(len(identifier) >= 4 and re.search(r'(?<!\w)' + re.escape(identifier) + r'(?!\w)', claim.text)
                       for identifier in (*passages, *documents))):
            issues.append('internal_reference')
        results.append(tuple(dict.fromkeys(issues)))
    return tuple(results)



def verification_flags(text: str, claim_count: int) -> tuple[bool, ...]:
    """Read a complete, strictly boolean verdict; false is not a protocol error."""
    try:
        if not isinstance(text, str) or len(text) > MAX_DRAFT_CHARS:
            raise ValueError()
        checked = json.loads(text, object_pairs_hook=_unique_object, parse_constant=_reject_constant)
        if (not isinstance(checked, dict) or set(checked) != {'supported'}
                or not isinstance(checked['supported'], list)
                or len(checked['supported']) != claim_count
                or any(type(flag) is not bool for flag in checked['supported'])):
            raise ValueError()
        return tuple(checked['supported'])
    except (ValueError, TypeError, RecursionError):
        raise ValidationError('Не удалось подтвердить выводы по источникам.') from None


def validate_verification(text: str, claim_count: int) -> None:
    """Fail closed on checker disagreement, duplicate keys or partial results."""
    if not all(verification_flags(text, claim_count)):
        raise ValidationError('Не удалось подтвердить выводы по источникам.')
