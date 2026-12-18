"""Run the web server: ``python -m gamemanager``."""

import uvicorn

from .config import load_config


def main() -> None:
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
