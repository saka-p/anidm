"""Entrypoint for `python3 -m anidm.gui`."""

from .ui.continue_view import ContinueView
from .ui.episode_page import EpisodePage
from .ui.home_view import HomeView
from .ui.library_view import LibraryView
from .ui.picker_page import PickerPage
from .ui.widgets import ProgressRing, play_file
from .ui.window import AniDmApp, AniDmWindow, main

__all__ = [
    "AniDmApp",
    "AniDmWindow",
    "ContinueView",
    "EpisodePage",
    "HomeView",
    "LibraryView",
    "PickerPage",
    "ProgressRing",
    "play_file",
    "main",
]


if __name__ == "__main__":
    main()
