"""This fork's own extras for the bridge. server.py loads this file if it exists
(load_private_routes) and calls register() before its catch-all routes.

Upstream couch-tv keeps this path out of git for each home's own code; this fork uses it so
server.py and config.py stay exactly as upstream has them. To add extras of your own, register
them below."""
import themes


def register(app, bridge):
    themes.register(app, bridge)   # a theme for each person (bridge/themes.py, docs/THEMES.md)
