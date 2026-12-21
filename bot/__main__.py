"""Arranque: python -m bot"""
import logging

import uvicorn

from .config import Config
from .server import create_app


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    cfg = Config.from_env()
    if not cfg.ai_enabled:
        logging.warning("Sem ANTHROPIC_API_KEY: os agentes usam regras em vez de IA.")
    if cfg.host not in ("127.0.0.1", "localhost") and not cfg.dashboard_token:
        raise SystemExit("App exposta fora de localhost sem DASHBOARD_TOKEN. Define um token no .env.")
    app = create_app(cfg)
    print(f"\n  App: http://{cfg.host}:{cfg.port}\n")
    uvicorn.run(app, host=cfg.host, port=cfg.port, log_level="warning")


if __name__ == "__main__":
    main()
