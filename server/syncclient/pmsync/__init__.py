"""PaperMeister Sync — sends a user's sources (folders, Zotero) to a PaperMeister Server.

Each sync: read the source into a full snapshot, PUT it, then upload only the
files the server says it lacks (devlog 20261207_P01, "동기화"). Knows nothing of
Django; talks to the server's API v1.
"""
__version__ = '0.2.0'

#: The snapshot protocol this client speaks (X-PMSync-Version).
PROTOCOL = 1
