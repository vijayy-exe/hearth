"""A project is a folder with its own settings. They live in Hearth's database, never in the folder itself,
so a cloned repository cannot change how it is treated."""

from __future__ import annotations

import re
from pathlib import Path

from pydantic import BaseModel, Field

from .store.db import Store
from .types import Tier

EXPOSURE = {Tier.private: 0, Tier.internal: 1, Tier.public: 2}


class ProjectError(Exception):
    pass


class Project(BaseModel):
    name: str
    folder: str
    tier: Tier = Tier.private
    folders: list[str] = Field(default_factory=list)  # more folders that files may come from
    prefer: list[str] = Field(default_factory=list)
    notes: str = ""

    def roots(self) -> list[Path]:
        return [Path(self.folder), *map(Path, self.folders)]

    def notes_for(self, tier: Tier) -> str:
        """Notes never go to a more exposed tier than the project's own."""
        return self.notes if EXPOSURE[tier] <= EXPOSURE[self.tier] else ""


def save(store: Store, p: Project) -> None:
    if not re.fullmatch(r"[\w-]{1,40}", p.name):
        raise ProjectError("a project name is letters, digits, - and _")
    for f in p.roots():
        if not f.is_absolute() or not f.is_dir():
            raise ProjectError(f"{f} is not a folder")
    store.db.execute("INSERT OR REPLACE INTO projects VALUES(?,?)", (p.name, p.model_dump_json()))
    store.db.commit()


def load(store: Store, name: str) -> Project:
    row = store.db.execute("SELECT body FROM projects WHERE name=?", (name,)).fetchone()
    if not row:
        raise ProjectError(f"no project {name}, see: ask project list")
    return Project.model_validate_json(row[0])


def every(store: Store) -> list[Project]:
    return [Project.model_validate_json(r[0]) for r in store.db.execute("SELECT body FROM projects ORDER BY name")]


def remove(store: Store, name: str) -> None:
    load(store, name)
    store.db.execute("DELETE FROM projects WHERE name=?", (name,))
    store.db.commit()
