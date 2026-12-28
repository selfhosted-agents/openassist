# plugins/

First-party plugin source (`plugins/<name>/<package>`), which the rooms broker builds a `bundled` image from
(`core/rooms/adapters/sources.py`). The product ships none today, so a `bundled` request is refused; a plugin installs
from the registry instead. The directory stays so that `COPY plugins/` in `deploy/openassist.Dockerfile` has a source.
