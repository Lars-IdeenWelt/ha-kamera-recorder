import logging
import os

from aiohttp import web

from .web import Server

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                    format="%(asctime)s %(levelname)s [%(name)s] %(message)s")
logging.getLogger("aiohttp.access").setLevel(logging.WARNING)
web.run_app(Server().app(), port=int(os.environ.get("PORT", 8099)), print=None, shutdown_timeout=1,
            access_log=None)
