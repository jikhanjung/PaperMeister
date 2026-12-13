"""PaperMeister Sync — sends a user's sources (folders, Zotero) to a PaperMeister Server.

Each sync: read the source into a full snapshot, PUT it, then upload only the
files the server says it lacks (devlog 20261207_P01, "동기화"). Knows nothing of
Django; talks to the server's API v1.
"""
__version__ = '0.3.0'

#: The snapshot protocol (X-PMSync-Version) a full snapshot goes as: every server takes it.
PROTOCOL = 1
#: The one a partial snapshot goes as (server 0.23+). An older server answers 426,
#: and the client sends the whole snapshot in one request as before.
PARTIAL_PROTOCOL = 2
