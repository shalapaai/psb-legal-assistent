"""Bounded context expansion over explicit corpus relations, never source instructions."""

from collections.abc import Iterable

from legal_timeline import TemporalRelation


def related_documents(selected: Iterable[str], relations: Iterable[TemporalRelation],
                      allowed_ids: tuple[str, ...] = ()) -> set[str]:
    """Include amendment parents, supplements and editions without choosing validity.

    An explicit document selection remains a hard boundary. Edges are traversed
    both ways so a retrieved amendment also brings its original provision.
    """
    chosen = set(selected)
    allowed = set(allowed_ids)
    if allowed:
        chosen.intersection_update(allowed)
    relations = tuple(relations)
    while True:
        additions = set()
        for link in relations:
            endpoints = {link.source_document_id, link.target_document_id}
            if endpoints & chosen:
                additions.update(endpoints)
        if allowed:
            additions.intersection_update(allowed)
        additions.difference_update(chosen)
        if not additions:
            return chosen
        chosen.update(additions)


class LongArticleIndex:
    """One immutable source index for bounded expansion of long-law evidence."""

    def __init__(self, documents, passages):
        from legal_chunks import law_sections
        from legal_contracts import DocumentKind, Passage
        from legal_search import SearchIndex
        from dataclasses import replace

        self.documents = {d.document_id: d for d in documents
                          if d.kind is DocumentKind.LAW and len(d.text) > 12_000}
        self.sections = {did: law_sections(d) for did, d in self.documents.items()}
        self.passages = {did: tuple(sorted((p for p in passages if p.document_id == did),
                                          key=lambda p: p.start)) for did in self.documents}

        units = []
        self._unit_sections = {}
        for did, sections in self.sections.items():
            for i, section in enumerate(sections):
                if not section.level or section.level > 2:
                    continue
                end = section.header_end if section.level == 1 else section.intro_end
                pid = f'structural-{did}-{i}'
                units.append(Passage(pid, did, self.documents[did].text[section.start:end],
                                     section.start, end))
                self._unit_sections[pid] = (did, i)
        self._unit_index = SearchIndex(
            [replace(d, title='Норма', source_name='норма.txt') for d in self.documents.values()], units)

    def _ancestors(self, did, index):
        result = []
        while index is not None:
            result.append(index)
            index = self.sections[did][index].parent
        return result

    def _pieces(self, did, start, end):
        return tuple(p for p in self.passages[did] if p.start < end and p.end > start)

    def _roots(self, did, article):
        return {s.number: i for i, s in enumerate(self.sections[did])
                if s.level == 1 and article in self._ancestors(did, i)}

    @staticmethod
    def _references(text, word, ending):
        import re

        number = r'\d+(?:[.\-]\d+)*'
        values = number + r'(?:\s*(?:,|и|[-–—])\s*' + number + r')*'
        pattern = r'\b' + word + r'\w*\s+(' + values + r')\s+настоящ\w*\s+' + ending
        return tuple(m[1] for m in re.finditer(pattern, text, re.I))

    @staticmethod
    def _contains_reference(lists, number):
        import re

        def key(value):
            return tuple(map(int, re.findall(r'\d+', value)))
        for values in lists:
            for item in re.split(r'\s*(?:,|\bи\b)\s*', values):
                ends = re.split(r'\s+[-–—]\s+|[–—]', item.strip())
                if len(ends) == 2 and key(ends[0]) <= key(number) <= key(ends[1]):
                    return True
                if item.strip() == number:
                    return True
        return False

    def expand(self, selected, query_text, *, max_chars=32_000):
        """Add whole source passages atomically per unit; never clip a legal rule.

        Original hits survive a tight budget. Missing dependencies are reported
        as incomplete, rather than being silently presented as a complete rule.
        Reference expansion is one hop, not a transitive whole-article crawl.
        """
        import re
        from legal_chunks import is_editorial_text

        output = list(dict((p.passage_id, p) for p in selected).values())
        used = {p.passage_id for p in output}
        size = sum(len(p.text) for p in output)
        notes = {'expanded_units': [], 'incomplete_units': [], 'missing_clause_bodies': [],
                 'editorial_passage_ids': [], 'budget_characters': max_chars}
        targets = []
        allowed = {p.document_id for p in selected} & self.documents.keys()
        normalized_query = re.sub(r'\bИТ(?=\b|[-‑])', 'информационных технологий', query_text, flags=re.I)
        normalized_query = re.sub(r'\bэкспорт\w*', 'экспорта вывезенных', normalized_query, flags=re.I)
        candidates = self._unit_index.search(normalized_query, top_k=max(1, len(self._unit_sections)))
        for hit in [h for h in candidates if h.document_id in allowed][:4]:
            targets.append(self._unit_sections[hit.passage_id])
        for did in sorted(allowed):
            articles = set(re.findall(r'(?:стать\w*|ст\.)\s*(\d+(?:\.\d+)*)', query_text, re.I))
            requested = set(re.findall(r'(?:пункт\w*|п\.)\s*(\d+(?:[.\-]\d+)*)', query_text, re.I))
            for i, section in enumerate(self.sections[did]):
                if section.level == 1 and section.number in requested and any(
                        self.sections[did][a].number in articles for a in self._ancestors(did, i)
                        if self.sections[did][a].level == 0):
                    targets.insert(0, (did, i))
            for passage in self.passages[did]:
                if (articles & {s.number for s in self.sections[did] if s.level == 0}
                        and is_editorial_text(passage.text) and any(
                        re.search(r'дополнен\w*\s+пунктом\s+' + re.escape(number) + r'(?![\d.])',
                                  passage.text, re.I) for number in requested)):
                    if passage.passage_id not in used and size + len(passage.text) <= max_chars:
                        output.append(passage)
                        used.add(passage.passage_id)
                        size += len(passage.text)
        for passage in selected:
            did = passage.document_id
            if did not in self.sections:
                continue
            sections = self.sections[did]
            owners = [i for i, s in enumerate(sections)
                      if s.level and (s.start <= passage.start < s.end
                                      or passage.start <= s.start < passage.end)]
            if owners:
                deepest = max(owners, key=lambda i: sections[i].level)
                targets.append((did, deepest))
                targets.extend((did, i) for i in owners if passage.start <= sections[i].start < passage.end)
            for i, s in enumerate(sections):
                if any(a < passage.end and b > passage.start for a, b in s.notes):
                    targets.append((did, i))
        groups = []
        for did, index in dict.fromkeys(targets):
            sections = self.sections[did]
            unit = sections[index]
            ancestors = self._ancestors(did, index)
            article = next((i for i in ancestors if sections[i].level == 0), None)
            clause = next((i for i in ancestors if sections[i].level == 1), None)
            for i in reversed(ancestors):
                parent = sections[i]
                end = parent.header_end if parent.level == 0 or i == index else parent.intro_end
                groups.append((did, i, 'parent', parent.start, end))
                groups.extend((did, i, 'editorial', a, b) for a, b in parent.notes)
            groups.append((did, index, 'unit', unit.start, unit.end))
            for passage in self._pieces(did, unit.start, unit.end):
                if re.search(r'(?:применяется при условии|не менее \d+ процентов составляют доходы)',
                             passage.text, re.I) and not is_editorial_text(passage.text):
                    groups.append((did, index, 'shared_condition', passage.start, passage.end))
            if article is None or clause is None:
                notes['incomplete_units'].append({'document_id': did, 'number': unit.number,
                                                 'reason': 'parent_clause_not_present'})
                continue
            root = sections[clause]
            roots = self._roots(did, article)
            if unit.level >= 2 and root.end - root.start <= 12_000:
                for sibling_index, sibling in enumerate(sections):
                    if sibling.parent == clause and sibling.level == 2:
                        groups.append((did, sibling_index, 'shared_condition', sibling.start, sibling.header_end))
            text = self.documents[did].text
            local_text = text[unit.start:unit.end] + '\n' + text[root.start:root.intro_end]
            references = self._references(local_text, r'пункт', r'статьи')
            for number, target in roots.items():
                other = sections[target]
                reverse = self._references('\n'.join(p.text for p in self._pieces(did, other.start, other.end)
                                                       if not is_editorial_text(p.text)), r'пункт', r'статьи')
                if target != clause and (self._contains_reference(references, number)
                                         or self._contains_reference(reverse, root.number)):
                    groups.append((did, target, 'linked_clause', other.start, other.end))
                    for restriction in roots.values():
                        linked = sections[restriction]
                        body = text[linked.start:linked.end]
                        if re.search(r'не применяются|не распространяются', body, re.I) and self._contains_reference(
                                self._references(body, r'пункт', r'статьи'), number):
                            groups.append((did, restriction, 'shared_condition', linked.start, linked.end))
                    groups.extend((did, target, 'editorial', a, b) for a, b in other.notes)
            if unit.level >= 2:
                child = next(i for i in ancestors if sections[i].level == 2)
                for passage in self._pieces(did, root.intro_end, root.end):
                    refs = self._references(passage.text, r'подпункт', r'пункта')
                    common = bool(re.search(r'(?:перечисленных|предусмотренных|указанных) в настоящем пункте',
                                            passage.text, re.I))
                    if self._contains_reference(refs, sections[child].number) or common:
                        owner_end = min((s.end for s in sections if s.level >= 1
                                         and s.start <= passage.start < s.end), default=root.end)
                        groups.append((did, clause, 'shared_condition', passage.start, owner_end))
            for refs in references:
                for number in re.findall(r'\d+(?:[.\-]\d+)*', refs):
                    if number not in roots:
                        notes['missing_clause_bodies'].append({'document_id': did, 'number': number,
                                                              'reason': 'reference_without_body_in_excerpt'})
        groups = list(dict.fromkeys(groups))
        groups.sort(key=lambda g: {'parent': 0, 'editorial': 1, 'shared_condition': 2,
                                  'linked_clause': 4, 'unit': 3}[g[2]])
        for did, index, reason, start, end in groups:
            additions = [p for p in self._pieces(did, start, end) if p.passage_id not in used]
            cost = sum(len(p.text) for p in additions)
            info = {'document_id': did, 'number': self.sections[did][index].number, 'reason': reason}
            if size + cost > max_chars:
                notes['incomplete_units'].append(info | {'reason': 'context_budget',
                                                         'missing_passage_ids': [p.passage_id for p in additions]})
                continue
            output.extend(additions)
            used.update(p.passage_id for p in additions)
            size += cost
            notes['expanded_units'].append(info)
        for did in sorted({p.document_id for p in output} & self.documents.keys()):
            sections = self.sections[did]
            roots = {s.number for s in sections if s.level == 1}
            article_numbers = {s.number for s in sections if s.level == 0 and s.number}
            explicit_articles = set(re.findall(r'(?:стать\w*|ст\.)\s*(\d+(?:\.\d+)*)', query_text, re.I))
            requested = re.findall(r'(?:пункт\w*|п\.)\s*(\d+(?:[.\-]\d+)*)', query_text, re.I)
            declared = []
            for p in output:
                if p.document_id == did and is_editorial_text(p.text):
                    notes['editorial_passage_ids'].append(p.passage_id)
                    declared.extend(re.findall(r'дополнен\w*\s+пунктом\s+(\d+(?:[.\-]\d+)*)', p.text, re.I))
            relevant_requested = requested if explicit_articles & article_numbers else []
            for number in sorted(set(declared + relevant_requested) - roots):
                notes['missing_clause_bodies'].append({'document_id': did, 'number': number,
                                                      'reason': 'body_not_present_in_excerpt'})
        notes['missing_clause_bodies'] = list({(r['document_id'], r['number']): r
                                              for r in notes['missing_clause_bodies']}.values())
        notes['editorial_passage_ids'] = sorted(set(notes['editorial_passage_ids']))
        return tuple(output), notes
