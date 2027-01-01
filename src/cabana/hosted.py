"""For a server that runs cabana for someone else. It has its own login and its own pages for accounts,
keys and projects, in front of this page. Every task then runs in the cloud."""

from dataclasses import dataclass
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Site:
    """Where people reach the page, and the pages beside it that are not cabana's own."""

    address: str  # without a path, like https://app.example.com
    login: str = "/login"
    account: str = "/account"
    add_project: str = "/account/projects"

    @property
    def host(self) -> str:
        return urlsplit(self.address).netloc
