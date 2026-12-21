"""Arranque.

  python -m bot                      servidor local (site + API) em http://127.0.0.1:8000
  python -m bot --once --out DIR     uma ronda completa e exporta o site estático para DIR
"""
import argparse
import logging

from .config import Config


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m bot")
    ap.add_argument("--once", action="store_true", help="uma ronda e exporta JSON para o site estático")
    ap.add_argument("--out", default="_site/data", help="pasta de saída do modo --once")
    ap.add_argument("--interval", type=int, default=10, help="minutos entre rondas (só informativo no site)")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = Config.from_env()
    if args.once:
        from .site import run_once
        s = run_once(cfg, args.out, interval_minutes=args.interval)
        print(f"Site exportado para {args.out}: {len(s['signals'])} ativos, {len(s['buys'])} para comprar.")
        return
    import uvicorn

    from .server import create_app
    if cfg.host not in ("127.0.0.1", "localhost") and not cfg.dashboard_token:
        raise SystemExit("Site exposto fora de localhost sem DASHBOARD_TOKEN. Define um token no .env.")
    app = create_app(cfg)
    print(f"\n  Site: http://{cfg.host}:{cfg.port}\n")
    uvicorn.run(app, host=cfg.host, port=cfg.port, log_level="warning")


if __name__ == "__main__":
    main()
