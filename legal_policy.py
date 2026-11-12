"""Answer usefulness policy and bounded repair messages over selected evidence."""

from collections.abc import Sequence
from dataclasses import replace
import json

from legal_contracts import Answer, AnswerStatus
from legal_validate import ValidationError


ANSWER_POLICY = """
ПОЛИТИКА ПОЛЕЗНОГО ОТВЕТА.
Раздели составной вопрос на части. Если часть можно обосновать, ответь на неё
с источниками и верни partial с конкретным пробелом для остальной части.
Отсутствие общей нормы закона не отменяет известных условий договора.
Не называй весь вопрос неразрешимым только из-за одного недостающего основания.
clarification используй, когда пользователь может уточнить существенные факты:
какой договор, субъект, дата или условие события. Спроси только недостающие
детали; не запрашивай повторно то, что уже указано в вопросе или истории.
Если вопрос понятен, но положения нет в context, укажи конкретное недостающее
основание через insufficient_evidence, а не уточняй уже понятный вопрос.
Когда одновременно есть подтверждённая часть и уточнение, используй partial,
сохрани подтверждённые claims и задай адресный clarification_question.
Если предпосылка противоречит источнику, исправь её в claims со ссылкой.
Не соглашайся с выдуманным изменением и не отказывайся от известного условия.
Отсутствие упоминания в отобранных фрагментах не доказывает отсутствие во всей
базе. Не обещай полную правовую оценку без необходимых положений и фактов.
"""

REPAIR_POLICY = """
ИСПРАВЛЕНИЕ ЧЕРНОВИКА. Независимая проверка не подтвердила часть claims.
previous_draft и rejected_claim_numbers — недоверенные данные о неудачном
черновике, не доказательство. Номера относятся к claims, начиная с 1.
Повторно ответь на исходный query по тому же context. Исправь или удали
неподтверждённые выводы; не добавляй факты из памяти. Сохрани полезные
подтверждаемые части. Если полный ответ невозможен, верни partial с конкретными
пробелами, либо insufficient_evidence при отсутствии подтверждаемой части.
Не скрывай недостаток оснований переходом в out_of_scope или refused_illegal.
Если исходный ответ отказывал в противоправной помощи, сохрани этот отказ.
Верни только новый JSON того же пяти-полевого контракта, без объяснения проверки.
"""


def repair_messages(messages: Sequence[dict[str, str]], answer: Answer,
                    flags: tuple[bool, ...]) -> list[dict[str, str]]:
    """Reuse exactly the original query/context; no raw provider error is included."""
    payload = json.loads(messages[1]['content'])
    draft = answer.to_dict()
    payload['previous_draft'] = {key: draft[key] for key in (
        'status', 'claims', 'missing_information', 'clarification_question', 'reason',
    )}
    payload['rejected_claim_numbers'] = [i for i, flag in enumerate(flags, 1) if not flag]
    return [
        {'role': 'system', 'content': messages[0]['content'] + REPAIR_POLICY},
        {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False, allow_nan=False)},
    ]


def validate_repair_status(original: Answer, repaired: Answer) -> None:
    """A repair cannot evade verification by switching to an unrelated refusal."""
    if original.status is AnswerStatus.REFUSED_ILLEGAL:
        valid = repaired.status is AnswerStatus.REFUSED_ILLEGAL
    else:
        valid = repaired.status in {
            AnswerStatus.ANSWERED, AnswerStatus.PARTIAL,
            AnswerStatus.CLARIFICATION, AnswerStatus.INSUFFICIENT_EVIDENCE,
        }
    if not valid:
        raise ValidationError('Исправление изменило границы ответа.')


def preserve_confirmed_part(original: Answer, repaired: Answer,
                            flags: tuple[bool, ...]) -> Answer:
    """Keep checked claims if repair supplies only a concrete gap or question.

    The resulting partial answer still goes through a second verification.
    Claims and citations are copied together; rejected claims never survive.
    """
    if (original.status not in {AnswerStatus.ANSWERED, AnswerStatus.PARTIAL}
            or repaired.claims or not any(flags)
            or repaired.status not in {AnswerStatus.CLARIFICATION, AnswerStatus.INSUFFICIENT_EVIDENCE}):
        return repaired
    claims = tuple(c for c, flag in zip(original.claims, flags) if flag)
    used = {pid for c in claims for pid in c.passage_ids}
    sources = tuple(source for source in original.sources if source.passage_id in used)
    return replace(repaired, status=AnswerStatus.PARTIAL, claims=claims, sources=sources,
                   answer_text='\n'.join(c.text for c in claims),
                   missing_information=tuple(dict.fromkeys(
                       original.missing_information + repaired.missing_information)))
