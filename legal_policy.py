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

TEMPORAL_POLICY = """
ВРЕМЕННАЯ ПРИМЕНИМОСТЬ.
temporal_context содержит разбор пользовательских дат и явных метаданных, а не
дополнительные источники права. first_day/last_day — включительные границы
буквально указанного периода; relation=within означает событие внутри него,
after/before — после/раньше всего периода, on_or_after — не ранее его начала.
on_or_before — верхняя граница; для «до» включительность не утверждается.
Год или месяц нельзя заменять произвольным днём. Указание «после даты» не равно
событию в саму дату. Открытые интервалы могут пересекать смену редакций.
preferred_company_editions указывает доступную редакцию для данного периода,
но юридические выводы всё равно подтверждай context.text и условиями применения.
not_yet_effective/no_longer_effective — не применяй документ к этому событию.
before_available_edition — нужная более ранняя редакция не установлена.
period_crosses_change/period_crosses_available_edition — объясни варианты по
границам либо уточни дату, не выбирай редакцию молча. Отрицаемая дата
(role=negated_date) не является датой события. При нескольких датах
рассмотри события отдельно; дата ссылки на документ или выпуска бумаги не
заменяет дату согласования, выплаты, дохода или другого события вопроса.
specification_condition: gt означает строго «после», ge — «с указанной даты».
Новый адрес не применяется без выполнения условия о подписании спецификации.
Дата доставки и общий event_date не заменяют дату спецификации. При неизвестной
дате спецификации дай известное условие и задай конкретный вопрос (partial).
snapshot_does_not_establish_validity означает, что дата выгрузки закона не
показывает начало действия нормы и не доказывает отсутствие исторического правила.
Старая дата сама по себе не повод отказывать: используй явно сохранённые в тексте
периоды и переходные условия, включая условия о старых выпусках бумаг.
Если исторической нормы, необходимой для ответа, нет в выбранных текстах,
назови конкретный пробел, не восстанавливай цифру или редакцию из памяти.
Будущую редакционную пометку не объявляй уже действующим правилом; описывай
будущий режим условно по переданному снимку. Без даты не выдавай старую редакцию
за безусловно применимую сейчас. Не используй системную дату для заполнения пробела.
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
                    flags: tuple[bool, ...], *,
                    boundary_issues: tuple[tuple[str, ...], ...] = ()) -> list[dict[str, str]]:
    """Reuse exactly the original query/context; no raw provider error is included."""
    payload = json.loads(messages[1]['content'])
    draft = answer.to_dict()
    payload['previous_draft'] = {key: draft[key] for key in (
        'status', 'claims', 'missing_information', 'clarification_question', 'reason',
    )}
    payload['rejected_claim_numbers'] = [i for i, flag in enumerate(flags, 1) if not flag]
    if any(boundary_issues):
        payload['boundary_issues'] = [{'claim_number': i + 1, 'codes': list(codes)}
                                      for i, codes in enumerate(boundary_issues) if codes]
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


STRUCTURAL_POLICY = """
ПОЛНОТА НОРМЫ В КОНТЕКСТЕ.
structural_context — серверные пометки о покрытии выбранных фрагментов, не
дополнительный источник права. Читай родительский пункт, условия подпункта и
связанные ограничения вместе. Ставка из заголовка пункта не становится общей
для всех операций; исключение проверяется по субъекту, виду дохода и периоду.
Фрагменты context_type=editorial содержат редакционные указания: они помогают
понять даты, но ссылка на изменение/добавление пункта не раскрывает его условий.
missing_clause_bodies означает отсутствие тела указанного пункта в переданной
выдержке; не восстанавливай его по памяти. Если спрашивают только дату изменения,
сама пометка может быть достаточным основанием для такого узкого ответа.
При incomplete_units не называй норму полностью исследованной. Если для ответа
нужно недостающее условие, дай подтверждённую часть и назови конкретный пробел.
Наличие предупреждения само по себе не требует полного отказа: оцени, какие
части вопроса действительно зависят от пропущенного фрагмента.
Связанные пункты — кандидаты для проверки, а не автоматическое установление
применимости ко всем случаям. Не переноси условия между соседними подпунктами.
Цитируй только passage_id из context, сохраняй дословные источники.
"""
