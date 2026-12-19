"""Run the web server: ``python -m gamemanager``."""

import logging

import uvicorn

from .config import load_config


def main() -> None:
    # Errors and their tracebacks from GameManager's own code, with a time, in the container log.
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = load_config()
    uvicorn.run(
        "gamemanager.web:create_app",
        factory=True,
        host=cfg.listen_host,
        port=cfg.listen_port,
        proxy_headers=False,
    )


if __name__ == "__main__":
    main()
