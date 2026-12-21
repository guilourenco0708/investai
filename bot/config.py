"""Configuração lida de variáveis de ambiente (ficheiro .env)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # python-dotenv é opcional nos testes
    pass


def _env(name: str, default: str) -> str:
    return os.getenv(name, default).strip()


def _float(name: str, default: float) -> float:
    return float(_env(name, str(default)))


def _int(name: str, default: int) -> int:
    return int(_env(name, str(default)))


def _bool(name: str, default: bool) -> bool:
    return _env(name, "1" if default else "0").lower() in ("1", "true", "yes", "sim", "on")


def _list(name: str, default: str = "") -> list[str]:
    raw = _env(name, default)
    return [x.strip().upper() for x in raw.split(",") if x.strip()]


DEFAULT_STOCKS = (
    "AAPL,MSFT,NVDA,AMZN,GOOGL,META,TSLA,AVGO,AMD,NFLX,PLTR,CRM,ADBE,ORCL,INTC,QCOM,MU,"
    "JPM,V,MA,BAC,GS,COST,WMT,KO,PEP,MCD,NKE,DIS,LLY,UNH,JNJ,PFE,XOM,CVX,BA,CAT,UBER,"
    "SHOP,COIN,ASML,TSM,SAP,NVO"
)
DEFAULT_CRYPTO = "BTC,ETH,SOL,BNB,XRP,ADA,DOGE,AVAX,LINK,DOT,LTC,TRX,TON,SUI,NEAR,APT,ARB,OP,ATOM,UNI"


@dataclass
class Config:
    # --- Modo ---
    mode: str = "paper"                 # paper = carteira simulada | advisor = só sinais e alertas

    # --- Universo ---
    stocks: list[str] = field(default_factory=lambda: DEFAULT_STOCKS.split(","))
    crypto_top_n: int = 20              # as N criptos com mais volume na Binance (USDT)
    crypto_extra: list[str] = field(default_factory=list)
    crypto_min_days: int = 120          # ignora moedas listadas há pouco tempo (pump-and-dump)
    crypto_fallback: list[str] = field(default_factory=lambda: DEFAULT_CRYPTO.split(","))
    blocklist: list[str] = field(default_factory=list)
    binance_base: str = "https://data-api.binance.vision"

    # --- Ciclos ---
    poll_seconds: int = 300             # preços, indicadores e regras de venda
    ai_refresh_minutes: int = 240       # de quanto em quanto tempo os agentes reveem o mercado
    ai_max_assets: int = 6              # candidatos novos por ciclo de IA (as tuas posições entram sempre)
    ai_reuse_hours: float = 12          # não volta a analisar um ativo antes disto, salvo movimento forte
    ai_reuse_move_pct: float = 0.05     # ... ou se o preço mexer mais do que isto desde a última análise
    ai_daily_call_limit: int = 200      # teto de chamadas à API por dia (controlo de custos)

    # --- IA (Claude) ---
    anthropic_api_key: str = ""
    ai_model: str = "claude-opus-5-5"
    ai_effort_analysts: str = "low"     # técnico, notícias e risco
    ai_effort_manager: str = "medium"   # gestor que decide

    # --- Estratégia ---
    buy_score: float = 65               # pontuação final mínima para comprar
    min_ai_confidence: float = 0.6
    exit_score: float = 35              # abaixo disto com tendência partida = vender
    atr_stop_mult: float = 2.5
    atr_trail_mult: float = 3.0
    reward_risk: float = 2.0            # alvo = entrada + risco × isto (se a IA não der alvo)

    # --- Carteira simulada ---
    paper_start_equity: float = 10_000
    max_positions: int = 10
    max_buys_per_cycle: int = 2         # entra aos poucos em vez de gastar tudo no 1.º ciclo
    max_position_pct: float = 0.15
    risk_per_trade: float = 0.01        # perda máxima por posição se o stop for atingido
    max_crypto_pct: float = 0.40
    fee_stock: float = 0.001
    fee_crypto: float = 0.001
    min_trade_usd: float = 50

    # --- Alertas ---
    telegram_token: str = ""
    telegram_chat_id: str = ""

    # --- Servidor ---
    host: str = "127.0.0.1"
    port: int = 8000
    dashboard_token: str = ""
    data_dir: str = "data"

    @property
    def ai_enabled(self) -> bool:
        return bool(self.anthropic_api_key)

    @classmethod
    def from_env(cls) -> "Config":
        c = cls(
            mode=_env("MODE", "paper").lower(),
            stocks=_list("STOCKS", DEFAULT_STOCKS),
            crypto_top_n=_int("CRYPTO_TOP_N", 20),
            crypto_extra=_list("CRYPTO_EXTRA"),
            crypto_min_days=_int("CRYPTO_MIN_DAYS", 120),
            crypto_fallback=_list("CRYPTO_FALLBACK", DEFAULT_CRYPTO),
            blocklist=_list("BLOCKLIST"),
            binance_base=_env("BINANCE_BASE", "https://data-api.binance.vision"),
            poll_seconds=_int("POLL_SECONDS", 300),
            ai_refresh_minutes=_int("AI_REFRESH_MINUTES", 240),
            ai_max_assets=_int("AI_MAX_ASSETS", 6),
            ai_reuse_hours=_float("AI_REUSE_HOURS", 12),
            ai_reuse_move_pct=_float("AI_REUSE_MOVE_PCT", 0.05),
            ai_daily_call_limit=_int("AI_DAILY_CALL_LIMIT", 200),
            anthropic_api_key=_env("ANTHROPIC_API_KEY", ""),
            ai_model=_env("AI_MODEL", "claude-opus-5-5"),
            ai_effort_analysts=_env("AI_EFFORT_ANALYSTS", "low"),
            ai_effort_manager=_env("AI_EFFORT_MANAGER", "medium"),
            buy_score=_float("BUY_SCORE", 65),
            min_ai_confidence=_float("MIN_AI_CONFIDENCE", 0.6),
            exit_score=_float("EXIT_SCORE", 35),
            atr_stop_mult=_float("ATR_STOP_MULT", 2.5),
            atr_trail_mult=_float("ATR_TRAIL_MULT", 3.0),
            reward_risk=_float("REWARD_RISK", 2.0),
            paper_start_equity=_float("PAPER_START_EQUITY", 10_000),
            max_positions=_int("MAX_POSITIONS", 10),
            max_buys_per_cycle=_int("MAX_BUYS_PER_CYCLE", 2),
            max_position_pct=_float("MAX_POSITION_PCT", 0.15),
            risk_per_trade=_float("RISK_PER_TRADE", 0.01),
            max_crypto_pct=_float("MAX_CRYPTO_PCT", 0.40),
            fee_stock=_float("FEE_STOCK", 0.001),
            fee_crypto=_float("FEE_CRYPTO", 0.001),
            min_trade_usd=_float("MIN_TRADE_USD", 50),
            telegram_token=_env("TELEGRAM_TOKEN", ""),
            telegram_chat_id=_env("TELEGRAM_CHAT_ID", ""),
            host=_env("DASHBOARD_HOST", "127.0.0.1"),
            port=_int("DASHBOARD_PORT", 8000),
            dashboard_token=_env("DASHBOARD_TOKEN", ""),
            data_dir=_env("DATA_DIR", "data"),
        )
        c.validate()
        return c

    def validate(self) -> None:
        if self.mode not in ("paper", "advisor"):
            raise ValueError("MODE tem de ser 'paper' ou 'advisor'")
        if not 0 < self.max_position_pct <= 1:
            raise ValueError("MAX_POSITION_PCT tem de estar entre 0 e 1")
        if not 0 <= self.max_crypto_pct <= 1:
            raise ValueError("MAX_CRYPTO_PCT tem de estar entre 0 e 1")
        if self.poll_seconds < 30:
            raise ValueError("POLL_SECONDS mínimo é 30 (para não seres bloqueado pelas APIs)")
        for name in ("ai_effort_analysts", "ai_effort_manager"):
            if getattr(self, name) not in ("low", "medium", "high", "xhigh", "max"):
                raise ValueError(f"{name.upper()} tem de ser low, medium, high, xhigh ou max")
