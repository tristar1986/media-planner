from collections.abc import Iterable
from dataclasses import dataclass
from urllib.parse import urlparse

from app.models import MediaItem, MediaPerson

MEDIA_TYPES: tuple[str, ...] = ("movie", "tv")
MEDIA_TYPE_LABELS: dict[str, str] = {
    "movie": "Movie",
    "tv": "TV Show",
}

STATUSES: tuple[str, ...] = ("watching", "on_break", "to_watch", "watched", "abandoned")
STATUS_LABELS: dict[str, str] = {
    "watching": "Currently Watching",
    "on_break": "On Break",
    "to_watch": "To Watch",
    "watched": "Watched",
    "abandoned": "Abandoned",
}

RATING_LABELS: dict[int, str] = {
    3: "Must see asap",
    2: "Cool, don't watch without me",
    1: "Meh, don't mind if I miss it",
    0: "Do not want to watch",
}


def safe_url(value: str | None) -> str:
    """Allow only http:// or https:// URLs; return empty string otherwise."""
    raw = (value or "").strip()
    if not raw or any(ch in raw for ch in ("\r", "\n", "\x00")):
        return ""
    parsed = urlparse(raw)
    if parsed.scheme in ("http", "https") and parsed.netloc:
        return raw
    return ""


@dataclass
class ScoredItem:
    item: MediaItem
    ratings: dict[int, int]  # person_id -> score (0..3)
    overall_score: int
    group_score: int
    who_people: list[MediaPerson]
    who_code: str
    threes: int
    total_sum: int
    veto_people: list[MediaPerson]
    absent_waiting: list[MediaPerson]
    suitable: bool

    def sort_key(self) -> tuple[int, int, int, int, str]:
        return (
            -self.group_score,
            -self.threes,
            -self.total_sum,
            len(self.veto_people),
            self.item.title.lower(),
        )


def score_item(
    item: MediaItem,
    ratings_by_person: dict[int, int],
    people: list[MediaPerson],
    present_ids: set[int] | None = None,
) -> ScoredItem:
    """Compute standardized score (sum of ratings >= 2), Who badge, and group suitability."""
    overall_score = sum(s for s in ratings_by_person.values() if s >= 2)
    who_people = [p for p in people if ratings_by_person.get(p.id, -1) >= 2]
    who_code = "".join(p.short_code for p in who_people)

    if present_ids:
        group_score = sum(
            s for pid, s in ratings_by_person.items() if pid in present_ids and s >= 2
        )
        threes = sum(
            1 for pid, s in ratings_by_person.items() if pid in present_ids and s == 3
        )
        total_sum = sum(
            s for pid, s in ratings_by_person.items() if pid in present_ids
        )
        veto_people = [
            p
            for p in people
            if p.id in present_ids and ratings_by_person.get(p.id) == 0
        ]
        absent_waiting = [
            p
            for p in people
            if p.id not in present_ids and ratings_by_person.get(p.id, -1) >= 2
        ]
        suitable = len(absent_waiting) == 0
    else:
        group_score = overall_score
        threes = sum(1 for s in ratings_by_person.values() if s == 3)
        total_sum = sum(ratings_by_person.values())
        veto_people = [p for p in people if ratings_by_person.get(p.id) == 0]
        absent_waiting = []
        suitable = True

    return ScoredItem(
        item=item,
        ratings=ratings_by_person,
        overall_score=overall_score,
        group_score=group_score,
        who_people=who_people,
        who_code=who_code,
        threes=threes,
        total_sum=total_sum,
        veto_people=veto_people,
        absent_waiting=absent_waiting,
        suitable=suitable,
    )


def rank_items(
    items: Iterable[MediaItem],
    ratings_map: dict[int, dict[int, int]],
    people: list[MediaPerson],
    *,
    present_ids: set[int] | None = None,
    strict: bool = True,
) -> list[ScoredItem]:
    scored = [
        score_item(item, ratings_map.get(item.id, {}), people, present_ids=present_ids)
        for item in items
    ]
    if present_ids and strict:
        scored = [s for s in scored if s.suitable]
    scored.sort(key=lambda s: s.sort_key())
    return scored
