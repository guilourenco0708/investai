# InvestAI: sinais de compra e venda para ações e criptomoedas

Cópia do [HyperCopy](https://github.com/guilourenco0708/hypercopy), mas em vez de copiar traders da Hyperliquid, vigia o mercado de ações e cripto o tempo todo e diz-te:

- **o que comprar**: os melhores ativos agora, com zona de entrada, stop e alvo;
- **o que vender**: alertas quando uma posição tua bate no stop, no alvo, parte a tendência ou a análise muda;
- **quando vender**: para cada ativo, condições concretas ("vende tudo se fechar abaixo de 182 USD", "ao chegar a 240 vende metade").

Tudo num **site** que abres no PC ou no telemóvel, publicado de graça no **GitHub Pages** e atualizado sozinho pelo **GitHub Actions** a cada 10 minutos, sem precisares de ter o computador ligado. E um **bot no Telegram**: dizes-lhe o que compraste (`/comprei AAPL 5 250`) e ele avisa-te quando vender.

**É grátis**: não usa nenhuma API paga. As ações são analisadas com dados da **TradingView** e as criptomoedas com a **Binance**, sem conta nem chave.

> ⚠️ **Não é aconselhamento financeiro.** Os sinais são automáticos, por regras, e podem errar; o desempenho passado não garante resultados futuros. O site **não executa ordens reais**: tu decides e compras/vendes na tua corretora. Começa por ver como a carteira simulada se porta durante umas semanas.

## Como funciona

```
 TradingView (ações) ───┐                    ┌─ 📈 Técnica  ─┐
 Binance (cripto)  ─────┼─► Pontuação 0–100 ─┤  📰 Notícias  ├─► Decisão + plano
 Notícias TradingView ──┘   ~90 ativos       └─ 🛡️ Risco     ┘   (comprar, manter, vender)
```

1. **Pontuação técnica** (a cada `POLL_SECONDS`, 5 min):
   - **Ações**: um só pedido ao screener da TradingView traz, para a tua lista (`STOCKS`) e para as 50 maiores empresas dos EUA (`STOCKS_TOP_N`), o preço, médias de 20/50/200 dias, RSI, MACD, ATR, desempenho (semana a 1 ano), volatilidade, máximo de 52 semanas e o **Resumo técnico da TradingView** (compra forte … venda forte).
   - **Cripto**: velas diárias das 20 criptos com mais volume na Binance, com os mesmos indicadores calculados pelo bot.
   - Junta tudo numa pontuação de 0 a 100 (o Resumo técnico da TradingView pesa 20%).
2. **Análise completa** (a cada `ANALYSIS_MINUTES`, 30 min no modo servidor e 10 min no site, de todos os ativos):
   - **Técnica**: tendência, momento, MACD e RSI;
   - **Notícias**: manchetes da TradingView de cada ativo; conta sinais positivos e negativos ("beats", "upgrade", "lawsuit", "downgrade"…);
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

## O site (GitHub Pages)

O repositório já traz tudo (`.github/workflows/site.yml`). Só tens de o ligar **uma vez**:

1. No GitHub, abre o repositório → **Settings → Pages** → em *Build and deployment*, *Source*, escolhe **GitHub Actions**.
2. Vai a **Actions → Site → Run workflow** (ou espera pela próxima meia hora).
3. Ao fim de ~3 minutos o site fica em **https://guilourenco0708.github.io/investai/**.

A partir daí o GitHub corre a análise sozinho a cada 10 minutos (às vezes atrasa uns minutos). A carteira simulada, as análises e o histórico ficam guardados no ramo `data` do repositório (sempre com um só commit, para não crescer).

**Configurar sem mexer no código** (*Settings → Secrets and variables → Actions*):
- *Secrets*: `TELEGRAM_TOKEN`, `TELEGRAM_CHAT_ID` e `HOLDINGS_KEY` para o bot do Telegram (ver abaixo).
- *Variables* (opcionais): `STOCKS`, `STOCKS_TOP_N`, `CRYPTO_TOP_N`, `CRYPTO_EXTRA`, `BLOCKLIST`, `MODE`, `BUY_SCORE`, `MIN_CONFIDENCE`, `PAPER_START_EQUITY`, `MAX_POSITIONS` (mesmo significado que no `.env.example`).

**Notas importantes**
- O repositório é público, por isso **o site também é**: qualquer pessoa com o endereço vê os sinais e a carteira simulada. **As tuas posições reais nunca ficam à vista**: as do Telegram ficam cifradas no repositório e as que adicionas no site ficam só no teu browser.
- No GitHub não há botão "Analisar agora" instantâneo: o botão abre a página do workflow, onde carregas em **Run workflow**.
- Se o repositório ficar 60 dias sem atividade, o GitHub desliga as execuções agendadas. Se isso acontecer, reativa-as em *Actions*.

## Modo servidor (opcional, no teu PC)

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # Windows: copy .env.example .env
python -m bot
```

Abre **http://127.0.0.1:8000**. É o mesmo site, mas com preços a cada 5 minutos, o botão **Analisar agora** e as tuas posições guardadas no servidor (com alertas no Telegram). O primeiro ciclo demora 1 a 2 minutos.

Para ver só o design com dados fictícios: abre `app/index.html` diretamente no browser, ou `http://127.0.0.1:8000/?demo`.

Para o ter sempre ligado num servidor caseiro ou VPS: `docker compose up -d --build`. Para o abrir fora de casa, a forma mais simples e segura é o **[Tailscale](https://tailscale.com)**; se o expuseres à internet, define sempre um `DASHBOARD_TOKEN` longo no `.env`.

Para gerar o site estático à mão (o que o GitHub faz): `python -m bot --once --out _site/data` e copia `app/` para `_site/`.

## Bot do Telegram (grátis)

O bot manda-te as oportunidades de compra e os alertas de venda, e é por ele que registas o que compraste.

**Criar o bot (5 minutos):**
1. No Telegram fala com **@BotFather** → `/newbot` → escolhe nome e utilizador. Copia o token que ele te dá.
2. Foto do bot: `/setuserpic` → escolhe o bot → envia `app/icons/telegram-logo.png`.
3. Comandos no menu: `/setcommands` → escolhe o bot → cola:
   ```
   comprei - Registar uma compra: /comprei AAPL 5 250
   vendi - Já vendi: /vendi AAPL (ou /vendi AAPL 2)
   posicoes - As minhas posições e quando vender
   sinais - Melhores compras agora
   ajuda - Como usar
   ```
4. Manda uma mensagem qualquer ao teu bot e abre `https://api.telegram.org/bot<TOKEN>/getUpdates`: o número em `"chat":{"id": ...}` é o teu chat id.
5. No GitHub, em *Settings → Secrets and variables → Actions → New repository secret*, cria:
   - `TELEGRAM_TOKEN`: o token do passo 1;
   - `TELEGRAM_CHAT_ID`: o número do passo 4;
   - `HOLDINGS_KEY`: uma palavra-passe longa à tua escolha. Serve para cifrar as tuas posições no repositório público. Guarda-a: é com ela que o site também as mostra (⚙️ → *Chave das posições do Telegram*).

**Comandos:**
- `/comprei AAPL 5 250`: comprei 5 AAPL a 250 € (preços em euros; junta `$` para dólares: `/comprei AAPL 5 270 $`);
- `/comprei BTC 0,01 95000 stop 88000 alvo 120000`: com stop e alvo teus (senão o bot calcula-os);
- `/vendi AAPL` (vendeste tudo) ou `/vendi AAPL 2` (vendeste 2);
- `/posicoes`: as tuas posições com stop, alvo, resultado e recomendação;
- `/sinais`: as melhores compras agora.

Só o teu chat (`TELEGRAM_CHAT_ID`) manda no bot. No modo site o GitHub lê as mensagens a cada ronda, por isso **a resposta chega em até ~10 minutos**, não na hora.

**O que recebes** (no máximo uma vez por dia por ativo e por regra):
- 🟢 **oportunidades de compra**, com entrada, stop, alvo e quando vender;
- 🔴/🟠 **alertas de venda** das tuas posições (stop, trailing, alvo, tendência, análise).

No modo servidor (`python -m bot` no teu PC) os alertas também funcionam com `TELEGRAM_TOKEN` e `TELEGRAM_CHAT_ID` no `.env`; aí registas as posições no site.

## As tuas posições

No separador **Carteira → As minhas posições → Adicionar** registas o que compraste (símbolo, quantidade, preço). A partir daí o site vigia essa posição e mostra:
- a barra stop → preço → alvo;
- a recomendação atual (manter, reforçar, vender parte, vender);
- *quando vender*, em linguagem simples;
- alertas de venda (as registadas pelo Telegram também te avisam no Telegram).

Quando venderes na corretora, carrega em **Já vendi / remover**.

Ações dos EUA usam só o ticker (`AAPL`, `BRK.B`). Outras bolsas usam `BOLSA:TICKER` como na TradingView (`EURONEXT:EDP`, `EURONEXT:GALP`, `XETR:SAP`, `LSE:SHEL`); os sufixos ao estilo Yahoo (`EDP.LS`, `SAP.DE`) também funcionam e são convertidos. Os preços são convertidos para USD com câmbios da TradingView; no site podes ver tudo em EUR ou USD (⚙️ Definições).

## O que tem o site

- **Início**: valor da carteira simulada e gráfico, **"Vender agora"** (alertas das tuas posições), **"Melhores para comprar"**, estado da análise e mercado (S&P 500, Bitcoin, EUR/USD).
- **Sinais**: todos os ativos ordenados pela pontuação final, com filtros Ações/Cripto e Comprar/Vender e pesquisa.
- **Detalhe de um ativo** (clica em qualquer linha; no PC abre num painel à direita): gráfico da TradingView (ações) ou gráfico de 1 ano com stop/alvo/entrada (cripto), Resumo técnico da TradingView, decisão, plano, *quando vender*, a análise técnica, de notícias e de risco, indicadores e notícias. Botões **Analisar agora** e **Comprei este**.

No PC o menu fica no topo; no telemóvel fica em baixo.
- **Carteira**: as tuas posições e a carteira simulada com as ordens.
- **Atividade**: mudanças de recomendação, ordens simuladas e alertas.

## Estrutura

```
bot/
  config.py       configuração (.env)
  market.py       dados: TradingView (ações, câmbios, notícias) e Binance (cripto)
  indicators.py   médias, RSI, MACD, ATR, momento, volatilidade (Python puro)
  screener.py     pontuação 0–100, stop/alvo por ATR
  analysis.py     análise técnica, de notícias e de risco + decisão e "quando vender"
  portfolio.py    carteira simulada, as tuas posições e as regras de venda
  notifier.py     Telegram
  engine.py       ciclos de preços e de análise, alertas, histórico
  server.py       API FastAPI + site (modo servidor)
  site.py         modo site: uma ronda e exporta JSON estático (GitHub Pages)
  telegram_bot.py comandos do Telegram (/comprei, /vendi, /posicoes, /sinais)
  vault.py        cifra das tuas posições (AES-256-GCM)
app/              o site (HTML/CSS/JS sem dependências)
.github/workflows/site.yml   análise a cada 10 min + publicação no GitHub Pages
tests/            pytest
```

## Testes

```bash
pip install pytest httpx
python -m pytest -q
```

## Limitações conhecidas

- A TradingView **não tem uma API pública oficial de dados**: o bot usa o mesmo serviço que o "Stock Screener" do site. É gratuito, mas pode mudar sem aviso, e os termos de utilização da TradingView restringem o acesso automático. O bot faz poucos pedidos (um por ciclo para todas as ações, notícias com cache de 2 h); usa-o para fins pessoais. Os dados são os do plano gratuito (com atraso de ~15 min nas bolsas dos EUA). O gráfico no site é o widget oficial e gratuito da TradingView.
- A Binance não está disponível em todas as regiões; nesse caso o bot passa a usar os indicadores da TradingView também para cripto.
- Velas diárias: o bot é para investir a dias/semanas, não para day trading.
- A leitura de notícias é simples (palavras-chave nas manchetes em inglês): não percebe contexto nem ironia, por isso pesa pouco na decisão.
- No GitHub Pages os dados são de há no máximo ~10 min (o GitHub às vezes atrasa as execuções agendadas).
- A carteira simulada só negoceia ações com a bolsa aberta (cripto a qualquer hora) e assume execução ao último preço com 0,1% de comissão.
- Sem execução de ordens reais. Se um dia quiseres isso, o passo seguinte seria ligar uma corretora com API (ex.: Alpaca para ações, ccxt para exchanges cripto), sempre começando em testnet.
