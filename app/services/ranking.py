from collections.abc import Iterable
from dataclasses import dataclass
from urllib.parse import urlparse

from app.auth_client import RemoteUser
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


def safe_local_path(value: str | None, default: str = "/") -> str:
    """Allow only single-slash relative local paths without backslashes or control chars."""
    if not value or not value.isprintable() or "\\" in value:
        return default
    if any(ch in value for ch in ("\r", "\n", "\x00")):
        return default
    if value.startswith("/") and not value.startswith("//"):
        return value
    return default


def person_label(person: MediaPerson, auth_users: dict[int, RemoteUser] | None = None) -> str:
    """Return the viewer's assigned name (or linked account display name), falling back to short_code."""
    name = (person.name or "").strip()
    code = (person.short_code or "").strip()
    if name and name.upper() != code.upper():
        return name
    if auth_users and person.auth_user_id and person.auth_user_id in auth_users:
        user = auth_users[person.auth_user_id]
        linked = (user.display_name or user.username or "").strip()
        if linked:
            return linked
    return code or name


def build_person_labels(
    people: Iterable[MediaPerson],
    auth_users: dict[int, RemoteUser] | None = None,
) -> dict[int, str]:
    return {p.id: person_label(p, auth_users) for p in people}


@dataclass
class ScoredItem:
    item: MediaItem
    ratings: dict[int, int]  # person_id -> score (0..3)
    overall_score: int
    group_score: int
    who_people: list[MediaPerson]
    who_code: str
    who_names: str
    threes: int
    total_sum: int
    veto_people: list[MediaPerson]
    veto_names: str
    absent_waiting: list[MediaPerson]
    waiting_names: str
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
    person_labels: dict[int, str] | None = None,
) -> ScoredItem:
    """Compute standardized score (sum of ratings >= 2), Who badge, and group suitability."""
    labels = person_labels if person_labels is not None else build_person_labels(people)
    overall_score = sum(s for s in ratings_by_person.values() if s >= 2)
    who_people = [p for p in people if ratings_by_person.get(p.id, -1) >= 2]
    who_code = "".join(p.short_code for p in who_people)
    who_names = ", ".join(labels.get(p.id, p.short_code) for p in who_people)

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

    veto_names = ", ".join(labels.get(p.id, p.short_code) for p in veto_people)
    waiting_names = ", ".join(labels.get(p.id, p.short_code) for p in absent_waiting)

    return ScoredItem(
        item=item,
        ratings=ratings_by_person,
        overall_score=overall_score,
        group_score=group_score,
        who_people=who_people,
        who_code=who_code,
        who_names=who_names,
        threes=threes,
        total_sum=total_sum,
        veto_people=veto_people,
        veto_names=veto_names,
        absent_waiting=absent_waiting,
        waiting_names=waiting_names,
        suitable=suitable,
    )


STATUS_ORDER: dict[str, int] = {st: idx for idx, st in enumerate(STATUSES)}


def default_sort_dir(sort_key: str) -> str:
    if sort_key == "score" or sort_key.startswith("person:"):
        return "desc"
    return "asc"


def sort_scored_items(scored: list[ScoredItem], sort_by: str, sort_dir: str) -> list[ScoredItem]:
    """Sort already-scored items while keeping blank text values and unrated cells at the bottom."""
    reverse = sort_dir == "desc"
    if sort_by == "score":
        if reverse:
            return sorted(scored, key=lambda s: s.sort_key())
        return sorted(
            scored,
            key=lambda s: (s.group_score, s.threes, s.total_sum, -len(s.veto_people), s.item.title.lower()),
        )

    if sort_by == "title":
        return sorted(
            scored,
            key=lambda s: (s.item.title.lower(), s.sort_key()),
            reverse=reverse,
        )

    if sort_by == "status":
        return sorted(
            scored,
            key=lambda s: (STATUS_ORDER.get(s.item.status, 99), s.item.title.lower()),
            reverse=reverse,
        )

    if sort_by in ("service", "category", "who"):
        def _text_val(s: ScoredItem) -> str:
            if sort_by == "service":
                return (s.item.service or "").strip().lower()
            if sort_by == "category":
                return (s.item.category or "").strip().lower()
            return (s.who_names or "").strip().lower()

        filled = [s for s in scored if _text_val(s)]
        blanks = [s for s in scored if not _text_val(s)]
        filled.sort(key=lambda s: s.sort_key())
        filled.sort(key=_text_val, reverse=reverse)
        blanks.sort(key=lambda s: s.sort_key())
        return filled + blanks

    if sort_by.startswith("person:"):
        try:
            pid = int(sort_by.split(":", 1)[1])
        except ValueError:
            return sorted(scored, key=lambda s: s.sort_key())
        rated = [s for s in scored if pid in s.ratings]
        unrated = [s for s in scored if pid not in s.ratings]
        rated.sort(key=lambda s: s.sort_key())
        rated.sort(key=lambda s: s.ratings[pid], reverse=reverse)
        unrated.sort(key=lambda s: s.sort_key())
        return rated + unrated

    return sorted(scored, key=lambda s: s.sort_key())


def rank_items(
    items: Iterable[MediaItem],
    ratings_map: dict[int, dict[int, int]],
    people: list[MediaPerson],
    *,
    present_ids: set[int] | None = None,
    strict: bool = True,
    person_labels: dict[int, str] | None = None,
) -> list[ScoredItem]:
    labels = person_labels if person_labels is not None else build_person_labels(people)
    scored = [
        score_item(
            item,
            ratings_map.get(item.id, {}),
            people,
            present_ids=present_ids,
            person_labels=labels,
        )
        for item in items
    ]
    if present_ids and strict:
        scored = [s for s in scored if s.suitable]
    scored.sort(key=lambda s: s.sort_key())
    return scored
