from abc import ABC, abstractmethod
from dataclasses import dataclass

from .. import library


@dataclass
class Anime:
    slug: str
    title: str
    episodes: int | None
    year: int | None
    anilist_id: int | None = None


@dataclass
class Episode:
    number: int | str
    session: str
    duration: str
    audio: str


class Backend(ABC):
    """A source of downloadable anime. Every source implements this same
    surface, so the GUI never needs to know which one it's talking to."""

    name: str = "backend"
    needs_flaresolverr: bool = False
    supports_catalog: bool = False
    supports_streaming: bool = False

    def __init__(self):
        self._entry_min = {}

    def warm_up(self):
        """Optional background warm-up hook."""

    def cleanup_temp(self):
        """Optional temp-file cleanup hook on startup."""

    def resolve_stream(self, anime: Anime, episode: Episode, audio: str = "jpn") -> dict:
        """Resolve a direct/HLS playable stream dict for external playback."""
        raise NotImplementedError(f"{self.name} does not support streaming.")

    def library_root(self, anime, dest_dir, layout="jellyfin"):
        return library.library_root(anime.title, dest_dir, layout=layout)

    def _season_episode_number(self, anime, episode, m):
        return library.season_episode_number(
            episode.number, m, entry_min=self._entry_min.get(anime.title)
        )

    def library_path(self, anime, episode, dest_dir, layout="jellyfin"):
        return library.library_path(
            anime.title,
            episode.number,
            dest_dir,
            entry_min=self._entry_min.get(anime.title),
            layout=layout,
        )

    @abstractmethod
    def search(self, query: str) -> list[Anime]:
        """Find anime matching a title query."""

    @abstractmethod
    def list_episodes(self, anime: Anime) -> list[Episode]:
        """List the episodes available for an anime."""

    @abstractmethod
    def download(
        self,
        anime: Anime,
        episode: Episode,
        dest_dir: str,
        on_progress=None,
        on_proc=None,
        layout="jellyfin",
        audio="jpn",
        quality="best",
    ) -> str:
        """Download one episode into dest_dir. Return the finished file path."""
