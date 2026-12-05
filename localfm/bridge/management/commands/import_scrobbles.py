"""Django management command entry point.

Django's command discovery only finds ``.py`` modules, not packages, so this
module re-imports the command for discoverability.
"""

from localfm.bridge.import_scrobbles import Command  # noqa: F401
