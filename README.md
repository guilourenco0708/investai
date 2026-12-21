# InvestAI: sinais de compra e venda para ações e criptomoedas

Cópia do [HyperCopy](https://github.com/guilourenco0708/hypercopy), mas em vez de copiar traders da Hyperliquid, vigia o mercado de ações e cripto o tempo todo e diz-te:

- **o que comprar**: os melhores ativos agora, com zona de entrada, stop e alvo;
- **o que vender**: alertas quando uma posição tua bate no stop, no alvo, parte a tendência ou a análise muda;
- **quando vender**: para cada ativo, condições concretas ("vende tudo se fechar abaixo de 182 USD", "ao chegar a 240 vende metade").

Tudo numa **app para o telemóvel** (PWA: instala-se no ecrã inicial como uma app normal) e, se quiseres, com **alertas no Telegram**.

**É grátis**: não usa nenhuma API paga. Os dados vêm do Yahoo Finance e da Binance, sem conta nem chave.

> ⚠️ **Não é aconselhamento financeiro.** Os sinais são automáticos, por regras, e podem errar; o desempenho passado não garante resultados futuros. A app **não executa ordens reais**: tu decides e compras/vendes na tua corretora. Começa por ver como a carteira simulada se porta durante umas semanas.

## Como funciona

```
 Yahoo Finance (ações) ─┐                    ┌─ 📈 Técnica  ─┐
 Binance (cripto)  ─────┼─► Pontuação 0–100 ─┤  📰 Notícias  ├─► Decisão + plano
 Manchetes (RSS) ───────┘   ~60 ativos       └─ 🛡️ Risco     ┘   (comprar, manter, vender)
```

1. **Pontuação técnica** (a cada `POLL_SECONDS`, 5 min): lê velas diárias de ~45 ações e das 20 criptos com mais volume na Binance. Calcula médias de 20/50/200 dias, RSI, MACD, ATR, momento, volatilidade e distância ao máximo, e dá uma pontuação de 0 a 100.
2. **Análise completa** (a cada `ANALYSIS_MINUTES`, 30 min, de todos os ativos):
   - **Técnica**: tendência, momento, MACD e RSI;
   - **Notícias**: conta sinais positivos e negativos nas manchetes recentes ("beats", "upgrade", "lawsuit", "downgrade"…);
   - **Risco**: volatilidade, stop a 2,5×ATR, alvo com risco/retorno de 2:1 e peso máximo na carteira;
   - **Decisão**: **comprar / reforçar / manter / vender parte / vender / evitar**, com zona de entrada, stop, alvo e *quando vender*. Só dá "comprar" se o preço estiver acima da média de 50 dias.
3. **Pontuação final** = 50% técnica + 50% decisão (ponderada pela confiança).
4. **Regras de venda** (a cada 5 min, para as tuas posições e para a carteira simulada):
   - **stop** atingido → vender tudo;
   - **trailing stop**: estava em lucro e caiu 3×ATR desde o máximo → vender e guardar o lucro;
   - **alvo** atingido → vender metade e subir o stop para o preço de entrada;
   - **tendência partida** (abaixo da média de 50 dias, MACD negativo, pontuação baixa) → vender;
   - **a análise recomenda vender** com confiança ≥ `MIN_CONFIDENCE`.

   O stop só sobe, nunca desce.
5. **Carteira simulada** (`MODE=paper`): compra automaticamente os sinais de compra (no máximo 2 por ciclo) e vende pelas regras acima, para veres o desempenho da estratégia sem arriscar dinheiro.

Para não haver lixo nas recomendações de cripto, o bot ignora stablecoins, tokens alavancados, ações tokenizadas da Binance (`NVDAB`…) e moedas com menos de 120 dias de histórico.

## Começar

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # Windows: copy .env.example .env
python -m bot
```

Abre **http://127.0.0.1:8000**. O primeiro ciclo demora 1–2 minutos a recolher dados e a análise completa corre logo a seguir.

Para ver só o design com dados fictícios: abre `app/index.html` diretamente no browser, ou `http://127.0.0.1:8000/?demo`.

## Ver no telemóvel

O bot tem de estar sempre ligado: num PC que fique ligado, num servidor caseiro (Raspberry Pi) ou num VPS (~4–6 €/mês):

```bash
docker compose up -d --build
```

Depois, para abrires no telemóvel, a forma mais simples e segura é o **[Tailscale](https://tailscale.com)** (grátis): instala-o no servidor e no telemóvel e abre `http://<nome-do-servidor>:8000`. Para isso muda no `docker-compose.yml` a porta para `"8000:8000"` e define `DASHBOARD_TOKEN` no `.env` (a app pede-o na primeira vez).

Se preferires um endereço público (`https://invest.teudominio.pt`), põe a app atrás de HTTPS (Caddy, Cloudflare Tunnel) e define sempre um `DASHBOARD_TOKEN` longo.

**Instalar como app:**
- **iPhone (Safari)**: botão Partilhar → *Adicionar ao ecrã principal*.
- **Android (Chrome)**: menu ⋮ → *Instalar app*.

## Alertas no Telegram (grátis)

1. No Telegram fala com **@BotFather** → `/newbot` → copia o token para `TELEGRAM_TOKEN`.
2. Manda uma mensagem qualquer ao teu bot e abre `https://api.telegram.org/bot<TOKEN>/getUpdates`; o número em `"chat":{"id": ...}` vai para `TELEGRAM_CHAT_ID`.

Recebes, no máximo uma vez por dia por ativo e por regra:
- 🟢 **oportunidades de compra**, com entrada, stop, alvo e quando vender;
- 🔴/🟠 **alertas de venda** das tuas posições (stop, trailing, alvo, tendência, análise).

## As tuas posições

No separador **Carteira → As minhas posições → Adicionar** registas o que compraste (símbolo, quantidade, preço). A partir daí a app vigia essa posição e mostra:
- a barra stop → preço → alvo;
- a recomendação atual (manter, reforçar, vender parte, vender);
- *quando vender*, em linguagem simples;
- alertas de venda (também no Telegram).

Quando venderes na corretora, carrega em **Já vendi / remover**.

Ações europeias usam o ticker do Yahoo com sufixo (`EDP.LS`, `GALP.LS`, `ASML.AS`, `SAP.DE`). Os preços são convertidos para USD; na app podes ver tudo em EUR ou USD (⚙️ Definições).

## A app

- **Início**: valor da carteira simulada e gráfico, **"Vender agora"** (alertas das tuas posições), **"Melhores para comprar"**, estado da análise e mercado (S&P 500, Bitcoin, EUR/USD).
- **Sinais**: todos os ativos ordenados pela pontuação final, com filtros Ações/Cripto e Comprar/Vender e pesquisa.
- **Detalhe de um ativo** (toca em qualquer linha): gráfico de 1 ano com stop/alvo/entrada, decisão, plano, *quando vender*, a análise técnica, de notícias e de risco, indicadores e notícias. Botões **Analisar agora** e **Comprei este**.
- **Carteira**: as tuas posições e a carteira simulada com as ordens.
- **Atividade**: mudanças de recomendação, ordens simuladas e alertas.

## Estrutura

```
bot/
  config.py       configuração (.env)
  market.py       dados: Yahoo Finance (ações, câmbios, notícias) e Binance (cripto)
  indicators.py   médias, RSI, MACD, ATR, momento, volatilidade (Python puro)
  screener.py     pontuação 0–100, stop/alvo por ATR
  analysis.py     análise técnica, de notícias e de risco + decisão e "quando vender"
  portfolio.py    carteira simulada, as tuas posições e as regras de venda
  notifier.py     Telegram
  engine.py       ciclos de preços e de análise, alertas, histórico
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
- A leitura de notícias é simples (palavras-chave nas manchetes em inglês): não percebe contexto nem ironia, por isso pesa pouco na decisão.
- A carteira simulada só negoceia ações com a bolsa aberta (cripto a qualquer hora) e assume execução ao último preço com 0,1% de comissão.
- Sem execução de ordens reais. Se um dia quiseres isso, o passo seguinte seria ligar uma corretora com API (ex.: Alpaca para ações, ccxt para exchanges cripto), sempre começando em testnet.
