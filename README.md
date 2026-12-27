# media-planner

Household web app for ranking movies and TV shows, tracking what you are currently watching, and deciding what to watch next based on who is watching tonight. Built with FastAPI, SQLModel (SQLite), Jinja2, and HTMX. Authentication is shared with `meal-planner` via `badashtan-auth` (`auth.badashtan.net`).

## Features

- **Watch Next Dashboard (`/`)**: interactive **"Who's watching tonight?"** selector, Currently Watching list, top-ranked Movies & TV Shows, and On Break list with quick status buttons.
- **Standardized Scoring**: `Score = sum of ratings >= 2` across both Movies and TV Shows (`3` = Must see asap, `2` = Cool, don't watch without me, `1` = Meh, `0` = Do not want to watch). `Who` lists everyone who rated `>= 2`.
- **Strict / Flexible Group Filter**: by default hides titles where an absent person rated `>= 2`; toggle off to show them with a `Waiting on ...` badge. Titles rated `0` by anyone present show a `Veto` highlight.
- **Movies (`/movies`) & TV Shows (`/tv`)**: status tabs (`To Watch`, `Currently Watching`, `On Break`, `Watched`, `Abandoned`, `All`), service/category/search/"Unrated by me" filters, and 1-click inline HTMX rating buttons.

## Security

- Strict Content-Security-Policy (no inline `<script>`, `style=`, or event handlers).
- App-scoped CSRF tokens derived via HMAC-SHA256 from `badashtan-auth`'s session CSRF token.
- Runs as unprivileged `pi-bot` (uid 1003), `read_only: true`, loopback-only `127.0.0.1:8100`.
- `media_planner.db` contains only media data; authentication and user lookups go over an internal bearer-authenticated HTTP API on `badashtan-auth` (no `auth.db` or `secret.key` is mounted into this container).

## Test

```bash
python -m pytest
```
