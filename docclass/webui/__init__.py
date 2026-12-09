"""Local web dashboard for the classification agent (``docclass ui``)."""

from .server import AppState, Job, make_server, serve

__all__ = ["AppState", "Job", "make_server", "serve"]
