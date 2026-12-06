"""A tiny stored-repository corpus: two repositories with a README, one without."""
from ghkb.ingest import ingest_all

NEON = (
    "# Neon\n\nServerless Postgres with branching. Neon separates storage and compute.\n\n"
    "## Quick start\n\nCreate a project in the console, then connect with psql and your connection string. "
    "Autoscaling and scale to zero are on by default for every branch.\n\n"
    "## Pricing\n\nThe free plan includes one project. Paid plans bill compute by the hour and storage by the gigabyte.\n"
)
CLERK = (
    "# Clerk\n\nAuthentication and user management for React and Next.js.\n\n"
    "## Components\n\nDrop in the sign in components and a user button to manage sessions and users.\n"
)


def _row(repo_id, full_name, description, language, topics, readme, stars):
    owner, name = full_name.split("/")
    return {
        "repo_id": repo_id, "full_name": full_name, "owner": owner, "name": name, "url": f"https://github.com/{full_name}",
        "description": description, "language": language, "topics": topics, "stars": stars, "forks": 10,
        "pushed_at": "2026-10-12T10:00:00Z", "default_branch": "main", "readme": readme,
        "readme_sha": f"sha-{repo_id}" if readme else "", "readme_path": "README.md" if readme else None,
        "image": None, "image_source": None, "first_seen": "2026-10-06", "last_trended": "2026-W42",
    }


REPOS = [
    _row(1, "neondatabase/neon", "Serverless Postgres with branching", "Rust", ["postgres", "serverless"], NEON, 15000),
    _row(2, "clerk/javascript", "Authentication and user management", "TypeScript", ["authentication"], CLERK, 1200),
    _row(3, "acme/empty", "A repository with no README", None, [], "", 5),
]


def seed(store):
    """The repositories and two weeks of snapshots for the first two, without chunks."""
    for row in REPOS:
        store.upsert_repo(row)
    store.put_snapshot(1, "2026-10-06", "w", 4, 14500, 100, "2026-10-06")
    store.put_snapshot(1, "2026-10-13", "w", 2, 15000, 500, "2026-10-13")
    store.put_snapshot(2, "2026-10-13", "w", 5, 1200, 80, "2026-10-13")


def fill(store, emb):
    seed(store)
    return ingest_all(store, emb)
