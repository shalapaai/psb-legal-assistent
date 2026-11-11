"""Prepare review-only UI data from canonical contract examples; never calls LLM."""

import argparse
from copy import deepcopy
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / 'frontend/src/mocks/scenarios.json'

# Presentation metadata lives outside Answer and is never returned by the engine.
PRESENTATION = {
    'answered': ('Ответ по документам', 'open_source', 'Проверить основание'),
    'partial': ('Подтверждена часть ответа', 'continue', 'Предоставить недостающий документ'),
    'clarification': ('Нужно уточнение', 'continue', 'Уточнить обстоятельства'),
    'insufficient_evidence': ('Недостаточно документов', 'continue', 'Предоставить источник'),
    'refused_illegal': ('Запрос требует правомерной постановки', 'continue', 'Задать правомерный вопрос'),
    'out_of_scope': ('Вопрос вне юридической роли', 'continue', 'Задать юридический вопрос'),
    'technical_error': ('Не удалось получить ответ', 'retry', 'Повторить тот же вопрос'),
}


def build_fixtures() -> dict:
    examples = json.loads((ROOT / 'tests/fixtures/answers.json').read_text())
    lease = json.loads((ROOT / 'tests/fixtures/contracts.json').read_text())
    if examples['schema_version'] != lease['schema_version']:
        raise ValueError('Версии контрактных фикстур расходятся')
    documents = deepcopy(examples['documents']) + [deepcopy(lease['document'])]
    passages = deepcopy(examples['passages']) + deepcopy(lease['passages'])
    document = lease['document']
    text = next(line for line in document['text'].splitlines() if line.startswith('3.2.'))
    start = document['text'].index(text)
    due = {'passage_id': 'lease-a08-2024-p3.2', 'document_id': document['document_id'],
           'text': text, 'start': start, 'end': start + len(text), 'locator': 'п. 3.2'}
    passages.append(due)
    answer = deepcopy(lease['answer'])
    answer['answer_text'] += ' Вносится ежемесячно, не позднее 5-го числа текущего месяца (п. 3.2).'
    answer['claims'].append({'text': 'Арендная плата вносится не позднее 5-го числа текущего месяца.',
                             'passage_ids': [due['passage_id']]})
    answer['sources'].append({k: due[k] for k in ('passage_id', 'document_id')} | {'quote': text})
    query = deepcopy(lease['query'])
    query['question'] = 'Какая арендная плата по А-08/2024 и когда её вносить?'
    cases = [{'name': 'lease_answered', 'query': query, 'answer': answer}] + deepcopy(examples['cases'])
    for case in cases:
        a = case['answer']
        label, action, action_label = PRESENTATION[a['status']]
        selected = a['sources'][-1]['passage_id'] if a['sources'] else None
        case['ui'] = {
            'status_label': label, 'next_action': {'type': action, 'label': action_label},
            'selected_passage_id': selected,
            'notice': 'Подготовленный пример. Ответ не получен от модели.',
            'preserve_question': True,
        }
    return {
        'schema_version': examples['schema_version'], 'mock': True,
        'description': 'UI-примеры: один по корпусу, семь синтетических. Не ответы модели.',
        'generated_from': ['tests/fixtures/contracts.json', 'tests/fixtures/answers.json'],
        'documents': documents, 'passages': passages, 'cases': cases,
        'client_states': [
            {'name': 'empty', 'answer': None, 'next_action': 'Введите юридический вопрос'},
            {'name': 'loading', 'answer': None, 'next_action': 'Дождитесь ответа или отмените ожидание',
             'submit_disabled': True, 'cancel_available': True},
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='Проверить, что сохранённые фикстуры актуальны')
    args = parser.parse_args()
    content = json.dumps(build_fixtures(), ensure_ascii=False, indent=2) + '\n'
    if args.check:
        if not OUTPUT.is_file() or OUTPUT.read_text() != content:
            parser.exit(1, 'UI-фикстуры устарели: запустите scripts/build_ui_fixtures.py\n')
    else:
        OUTPUT.parent.mkdir(parents=True, exist_ok=True)
        OUTPUT.write_text(content)
    print('OK: frontend/src/mocks/scenarios.json')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
