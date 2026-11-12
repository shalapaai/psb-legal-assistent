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
