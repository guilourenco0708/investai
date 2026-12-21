# InvestAI: agentes de IA para ações e criptomoedas

Cópia do [HyperCopy](https://github.com/guilourenco0708/hypercopy), mas em vez de copiar traders da Hyperliquid, tem uma **equipa de agentes de IA (Claude)** a vigiar o mercado de ações e cripto o tempo todo. Diz-te:

- **o que comprar**: os melhores ativos agora, com zona de entrada, stop e alvo;
- **o que vender**: alertas quando uma posição tua bate no stop, no alvo, parte a tendência ou os agentes mudam de opinião;
- **quando vender**: para cada ativo, condições concretas ("fecho diário abaixo de 182 USD", "ao chegar a 240 vende metade").

Tudo numa **app para o telemóvel** (PWA: instala-se no ecrã inicial como uma app normal) e, se quiseres, com **alertas no Telegram**.

> ⚠️ **Não é aconselhamento financeiro.** Os agentes de IA podem errar, as notícias que leem são só manchetes e o desempenho passado não garante resultados futuros. A app **não executa ordens reais**: tu decides e compras/vendes na tua corretora. Começa por ver como a carteira simulada se porta durante umas semanas.

## Como funciona

```
 Yahoo Finance (ações) ─┐                      ┌─ 📈 Analista técnico ─┐
 Binance (cripto)  ─────┼─► Screener (grátis) ─┤  📰 Notícias          ├─► 🧠 Gestor ─► sinal + plano
 Manchetes (RSS) ───────┘   pontua ~65 ativos  └─ 🛡️ Gestor de risco ──┘     (comprar, manter, vender)
                            a cada 5 min           (em paralelo)
```

1. **Screener quantitativo** (a cada `POLL_SECONDS`, sem custos): lê velas diárias de ~45 ações e das 20 criptos com mais volume na Binance, calcula médias de 20/50/200 dias, RSI, MACD, ATR, momento, volatilidade e distância ao máximo, e dá uma pontuação de 0 a 100.
2. **Comité de agentes** (a cada `AI_REFRESH_MINUTES`): as tuas posições e os melhores candidatos do screener vão para 4 agentes Claude:
   - **Analista técnico**: tendência, momento e se o gráfico favorece entrar, esperar ou sair;
   - **Analista de notícias**: lê as manchetes recentes e avalia catalisadores e sentimento;
   - **Gestor de risco**: onde pôr o stop, alvo realista, peso máximo na carteira;
   - **Gestor de carteira**: lê os três pareceres e decide **comprar / reforçar / manter / vender parte / vender / evitar**, com zona de entrada, stop, alvo, horizonte, tese e *quando vender*.
3. **Pontuação final** = 50% screener + 50% veredicto da IA (ponderado pela confiança).
4. **Regras de venda** (a cada 5 min, para as tuas posições e para a carteira simulada):
   - **stop** atingido → vender tudo;
   - **trailing stop**: estava em lucro e caiu 3×ATR desde o máximo → vender e guardar o lucro;
   - **alvo** atingido → vender metade e subir o stop para o preço de entrada;
   - **tendência partida** (abaixo da média de 50 dias, MACD negativo, pontuação baixa) → vender;
   - **os agentes recomendam vender** com confiança ≥ `MIN_AI_CONFIDENCE`.

   O stop só sobe, nunca desce.
5. **Carteira simulada** (`MODE=paper`): compra automaticamente o que os agentes aprovam e vende pelas regras acima, para veres o desempenho da estratégia sem arriscar dinheiro.

Sem `ANTHROPIC_API_KEY`, os "agentes" funcionam com regras (mesmo formato, sem IA), para a app nunca ficar parada.

## Começar

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # Windows: copy .env.example .env
# edita o .env e põe a tua ANTHROPIC_API_KEY (console.anthropic.com → API Keys)
python -m bot
```

Abre **http://127.0.0.1:8000**. O primeiro ciclo demora 1–2 minutos a recolher dados; a primeira ronda dos agentes começa logo a seguir.

Para ver só o design com dados fictícios: abre `app/index.html` diretamente no browser, ou `http://127.0.0.1:8000/?demo`.

## Custos da IA

Cada ativo analisado = 4 chamadas ao Claude. Com as predefinições (`claude-opus-5-5`, 6 candidatos novos a cada 4 h, reanálise só ao fim de 12 h ou se o preço mexer 5%), conta com **alguns dólares por dia**. A app mostra o número de chamadas e o custo estimado do dia no cartão "Agentes de IA", e `AI_DAILY_CALL_LIMIT=200` põe um teto: ao atingi-lo, passa a regras até ao dia seguinte.

Para gastar menos:
- `AI_MODEL=claude-sonnet-5-5` (cerca de metade do preço) ou `claude-haiku-5-5` (muito mais barato, análises mais simples);
- subir `AI_REFRESH_MINUTES` ou baixar `AI_MAX_ASSETS`;
- `AI_EFFORT_MANAGER=low`.

## Ver no telemóvel

O bot tem de estar sempre ligado, num PC que fique ligado, num servidor caseiro (Raspberry Pi) ou num VPS:

```bash
docker compose up -d --build
```

Depois, para abrires no telemóvel, a forma mais simples e segura é o **[Tailscale](https://tailscale.com)** (grátis): instala-o no servidor e no telemóvel e abre `http://<nome-do-servidor>:8000`. Para isso muda no `docker-compose.yml` a porta para `"8000:8000"` e define `DASHBOARD_TOKEN` no `.env` (a app pede-o na primeira vez).

Se preferires um endereço público (`https://invest.teudominio.pt`), põe a app atrás de HTTPS (Caddy, Cloudflare Tunnel) e define sempre um `DASHBOARD_TOKEN` longo.

**Instalar como app:**
- **iPhone (Safari)**: botão Partilhar → *Adicionar ao ecrã principal*.
- **Android (Chrome)**: menu ⋮ → *Instalar app*.

## Alertas no Telegram

1. No Telegram fala com **@BotFather** → `/newbot` → copia o token para `TELEGRAM_TOKEN`.
2. Manda uma mensagem qualquer ao teu bot e abre `https://api.telegram.org/bot<TOKEN>/getUpdates`; o número em `"chat":{"id": ...}` vai para `TELEGRAM_CHAT_ID`.

Recebes, no máximo uma vez por dia por ativo e por regra:
- 🟢 **oportunidades de compra** aprovadas pelos agentes, com entrada, stop, alvo e quando vender;
- 🔴/🟠 **alertas de venda** das tuas posições (stop, trailing, alvo, tendência, IA).

## As tuas posições

No separador **Carteira → As minhas posições → Adicionar** registas o que compraste (símbolo, quantidade, preço). A partir daí os agentes analisam essa posição em todas as rondas e a app mostra:
- a barra stop → preço → alvo;
- a recomendação atual (manter, reforçar, vender parte, vender);
- *quando vender*, em linguagem simples;
- alertas de venda (também no Telegram).

Quando venderes na corretora, carrega em **Já vendi / remover**.

Ações europeias usam o ticker do Yahoo com sufixo (`EDP.LS`, `GALP.LS`, `ASML.AS`, `SAP.DE`). Os preços são convertidos para USD; na app podes ver tudo em EUR ou USD (⚙️ Definições).

## A app

- **Início**: valor da carteira simulada e gráfico, **"Vender agora"** (alertas das tuas posições), **"Melhores para comprar"**, estado dos agentes (próxima ronda, chamadas, custo) e mercado (S&P 500, Bitcoin, EUR/USD).
- **Sinais**: todos os ativos ordenados pela pontuação final, com filtros Ações/Cripto e Comprar/Vender e pesquisa.
- **Detalhe de um ativo** (toca em qualquer linha): gráfico de 1 ano com stop/alvo/entrada, veredicto, plano, *quando vender*, os pareceres dos 4 agentes, indicadores e notícias. Botões **Analisar agora** e **Comprei este**.
- **Carteira**: as tuas posições e a carteira simulada com as ordens.
- **Atividade**: cada decisão dos agentes, ordem e alerta.

## Estrutura

```
bot/
  config.py       configuração (.env)
  market.py       dados: Yahoo Finance (ações, câmbios, notícias) e Binance (cripto)
  indicators.py   médias, RSI, MACD, ATR, momento, volatilidade (Python puro)
  screener.py     pontuação 0–100, stop/alvo por ATR, mistura com a IA
  agents.py       comité de agentes Claude (técnico, notícias, risco, gestor) + modo regras
  portfolio.py    carteira simulada, as tuas posições e as regras de venda
  notifier.py     Telegram
  engine.py       ciclos de preços e de IA, alertas, histórico
  server.py       API FastAPI + app
app/              PWA (HTML/CSS/JS sem dependências, manifest, service worker, ícones)
tests/            pytest
```

## Testes

```bash
pip install pytest httpx
python -m pytest -q
```

## Limitações conhecidas

- Os dados do Yahoo Finance são gratuitos mas não oficiais e podem mudar ou ter limites. A Binance não está disponível em todas as regiões; nesse caso o bot passa a usar o Yahoo para cripto.
- Velas diárias: o bot é para investir a dias/semanas, não para day trading.
- Os agentes só sabem o que está nos dados (preços, indicadores e manchetes). Não leem relatórios de contas nem notícias completas.
- A carteira simulada só negoceia ações com a bolsa aberta (cripto a qualquer hora) e assume execução ao último preço com 0,1% de comissão.
- Sem execução de ordens reais. Se um dia quiseres isso, o passo seguinte seria ligar uma corretora com API (ex.: Alpaca para ações, ccxt para exchanges cripto), sempre começando em testnet.
