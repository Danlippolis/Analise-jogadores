# Análise de jogadores (Moneyball com dados reais)

Coleta estatísticas de jogadores da API-Football, grava num Postgres e calcula métricas por 90 minutos e percentis por posição. É a versão "mundo real" da seção Moneyball do FM23 Positioning Viewer.

A carga é feita pelo próprio código (upserts em Python com psycopg), sem passo manual.

## Configuração (uma vez)

1. **DB_BACKUP_KEY.** Uma senha longa (ex.: `openssl rand -base64 32`), guardada também num gerenciador de senhas: sem ela as cópias do banco não abrem.
2. **APIFOOTBALL_KEY.** Crie a conta grátis em dashboard.api-football.com/register e confirme o e-mail. A chave fica em **Account → My Access**.
3. **GitHub.** Em *Settings → Secrets and variables → Actions → New repository secret*, crie `DB_BACKUP_KEY` e `APIFOOTBALL_KEY` com os valores acima. Em *Settings → Pages → Build and deployment → Source*, escolha **GitHub Actions**.
4. Em *Actions → ingest → Run workflow*, rode a primeira carga.
5. **PITCHAPI_KEY** (opcional, métricas avançadas). Crie a chave grátis em pitchapi.dev/get-api-key e cadastre o secret `PITCHAPI_KEY`. Sem ele, o passo da PitchAPI só avisa e segue.

**Ligas e ritmo:** o padrão é `71,72` (Série A e B), com 0,5 s entre chamadas e teto de 1.500 requisições, pensado para o plano Pro. No plano grátis crie as variáveis `REQUEST_INTERVAL` = `6.5` e `MAX_REQUESTS` = `90`, e use uma liga por vez em `LEAGUE_ID`.

**Temporada:** o plano grátis da API-Football só libera temporadas passadas (hoje, 2022 a 2024). Para a carga agendada usar uma delas, crie a variável `SEASON` em *Settings → Secrets and variables → Actions → Variables*. Com plano pago, apague a variável, e a carga usa o ano atual.

Sem os secrets, o workflow só roda os testes e avisa que pulou a carga. Não falha.

## Rodar

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env              # preencha DATABASE_URL e APIFOOTBALL_KEY

python -m moneyball migrate       # cria/atualiza o schema
python -m moneyball ingest --league 71 --season 2026
python -m moneyball report --season 2026 --group MID --metric recoveries90
```

`ingest` também aplica as migrations pendentes antes de começar. A coleta vai **time por time**: 1 chamada da liga, 1 dos times e as páginas de `/players` de cada time. Assim cabe no plano grátis, que só aceita até a página 3 por consulta (a liga inteira tem ~60 páginas). Uma carga do Brasileirão usa ~62 requisições, dentro das 100 por dia. Time com mais de 60 jogadores cadastrados é cortado na 3ª página, com aviso no log. Se a cota acabar no meio, o que já entrou fica gravado; é só rodar de novo depois.

### Página

`site/` é uma página estática (HTML + JS, sem build) que lê `site/data.json`, gerado do banco por `python -m moneyball export`.

Fotos: `python -m moneyball photos` baixa as que faltam para `site/ph/` (96 × 96, WebP, ~3 KB) e o export com `--photos site/ph` faz a página usar só essas. O servidor de imagens da API-Sports limita acessos por IP e recomenda guardar as fotos do nosso lado; no Actions a pasta fica em cache entre as cargas (só fotos novas são baixadas, até 3.000 por rodada). Sem foto, aparecem as iniciais.

A página mostra:

- **Pesquisa** (`#pesquisa`): busca avançada de jogadores. À esquerda, os filtros: competição (uma ou todas), temporada, função (clique no campo), idade, características de jogo (o jogador precisa ter todas as marcadas, a partir do percentil escolhido), fraquezas a evitar, índices por 90 minutos em grupos (ataque, criação e passe, drible e condução, defesa, goleiro, aproveitamento), altura, valor, score geral e minutos, com barra de intervalo e histograma dos jogadores do recorte. Índice filtrado vira coluna. À direita, a tabela ordenável e paginada, os fixados (guardados no navegador) e a exportação em CSV; clicar na linha abre um resumo com dados pessoais, características, fraquezas, funções em que foi titular e radar. Com um limite ativo, quem não tem o dado sai da lista. A API não traz contrato, pé preferido, passaporte nem mapa de calor.
- **Times** (`#times`): mesmos filtros do ranking mais o time da competição. Lista quem entrou em campo pelo time, por função, com jogos, minutos, gols e assistências por aquele time (da carreira), o score do jogador na competição (liga, país, mundo) e as skills na escala do mundo. No topo, o score médio do elenco ponderado pelos minutos e a posição entre os elencos da competição. Um botão troca as skills pelas estatísticas por 90 minutos (gols, assistências, finalizações, passes decisivos, passes, dribles, desarmes, interceptações, duelos, faltas; no goleiro, defesas, gols sofridos e % de defesas), coloridas pelo percentil na liga.
- **Perfil · Comparar estatísticas**: as temporadas do jogador lado a lado, ou o jogador contra até 3 outros (busca por nome, temporada escolhida em cada coluna). Valor por 90 e percentil no mundo, a escala comparável entre ligas e anos.

- data da última carga, no topo;
- dispersão com eixos escolhidos. Com salário carregado, o eixo de custo ganha a linha do esperado e marca barganhas;
- radar de percentis comparando até 3 jogadores;
- busca de jogadores parecidos;
- ranking ordenável com as células coloridas pelo percentil.

Para ver no seu computador: `python -m moneyball serve` e abra http://localhost:8000. O comando exporta e fecha a conexão com o banco antes de servir.

### Perfil do jogador

Aba **Perfil do jogador** (link direto: `#perfil-<id>`): cabeçalho com time, idade, altura, peso, minutos, nota, gols e assistências; radar e barras de **skills**; tabela de métricas com o percentil na liga e o ajustado; e jogadores parecidos em todas as ligas.

- **Skills** (`mart.skill_def` + `mart.skill_metric`): Finalização, Criação, Passe, Drible, Defesa, Duelos e Disciplina para jogador de linha; Defesas e Gols evitados para goleiro. Cada skill é a média ponderada dos percentis das suas métricas.
- **Nível da competição** (`mart.competition_strength`): a produção de cada liga é levada à escala da referência (Brasileirão Série A) antes do percentil. Por 90: × nível (÷ quando menos é melhor); taxas: × √nível; nota: 6 + (nota − 6) × nível. O nível usado mistura dois números (veja *Tratamento das métricas*): o a priori da Opta (`strength_prior` = média da liga no Opta Power Rankings ÷ a do Brasileirão, jul/2026) e o medido com jogadores que trocaram de liga (`strength_movers`).
- **Jogador × médias da função.** Radar e barras ficam numa escala só (percentil no mundo, com o nível de cada liga) e trazem três referências: a média dos jogadores da mesma função e temporada, com 450+ minutos, na liga, no país e no mundo (`bench` no `data.json`, calculado no export a partir de `mart.player_skill`). A média do mundo fica perto de 50 por construção; a da liga mostra o patamar dela. Cada média liga e desliga num botão da legenda.

### Tratamento das métricas (antes de comparar)

Tudo em `012_method.sql`, `014_small_samples.sql`, `shrink.py` e `calibrate.py`, recalculado a cada carga (`db.refresh_mart`):

1. **Posse de bola.** Desarmes, interceptações, bloqueios e recuperações passam pelo fator de posse da StatsBomb: valor × 2 / (1 + e^(−0,1 × (posse − 50))). A posse é a média do time na competição e temporada (`mart.team_possession`), tirada das estatísticas de cada partida que já vêm na chamada das escalações (`core.fixture_team_stats`, sem requisição extra).
2. **Amostra pequena.** Cada métrica é puxada para a média da função na competição e temporada: (valor × n + média × K) / (n + K). Nas métricas por 90, n = minutos; nas taxas (%), n = tentativas (duelos, dribles, finalizações), porque 10 duelos são ruído mesmo com muitos minutos. A tabela mostra o valor real; percentis e scores usam o tratado (`value_model`), e `share` = n / (n + K) é quanto dele é do próprio jogador.
   **K medido por métrica e função** (`shrink.py` → `mart.metric_shrink`): dentro de cada competição e temporada, compara quanto os jogadores variam entre si com quanto variariam só por acaso (Poisson nas contagens por 90, binomial nas taxas). K = acaso de uma unidade ÷ variância que sobra entre jogadores. Métrica estável (finalizações, passes) ganha K baixo; métrica ruidosa (gols, conversão) ganha K alto. Função com menos de 40 jogadores-temporada usa o K de todas as funções juntas. Enquanto não há K medido valem `shrink_minutes` (450) e `shrink_attempts` (20).
   **Com jogo a jogo, o acaso é medido direto** (`split_half` em `shrink.py`, coluna `method`): os jogos de cada jogador viram duas metades alternadas (1º, 3º, 5º... × 2º, 4º, 6º...); o que se repete entre as metades é o jogador, a diferença entre elas é o acaso. Isso não supõe Poisson e já conta que uns jogos têm mais ação que outros. Onde não há jogadores suficientes com 180+ min em cada metade, fica o K de Poisson/binomial.
4. **Score para quem tem poucos minutos.** A régua dos percentis continua sendo quem tem `min_minutes` (450). Quem tem de `score_min_minutes` (180) até 450 ganha percentil e score posicionados contra essa régua, sem entrar nela (os percentis dos regulares não mudam), e `reliability` em `mart.player_score` (média dos `share` com os pesos do perfil). Na página aparecem com o selo "amostra pequena" e sem posição no ranking.
3. **Nível medido.** `calibrate.py` usa jogadores de linha com 900+ minutos em duas ligas em temporadas vizinhas e estima, por mínimos quadrados, quanto a produção ofensiva por 90 (gols, assistências, finalizações, passes decisivos, dribles, faltas sofridas) muda de uma liga para outra. Ações defensivas e passes ficam de fora: mudam com o patamar do time novo, não só com o nível da liga. O θ medido é corrigido pelo viés de quem troca de liga (produção de quem sai menos a de quem fica). O nível completo mistura com o prior: e^((n·θ_medido + n0·θ_Opta)/(n + n0)). O prior pesa pelo menos metade (`movers_prior_min_share`). O n0 base sai de uma grade (40 a 480) pela previsão da temporada seguinte; `movers_prior_fixed` ≥ 0 fixa à mão.
   **Quanto do nível entra no score** (`019_level_bench.sql`, `037_world_level_attack.sql`, `038_opta_anchor.sql`, `fit_level_scale` em `calibrate.py`): há um λ para o ataque e outro para passe e ações defensivas, cada um medido para o score mundo daquele grupo não saltar em quem troca de liga. O λ não pode achatar o prior: a força usada fica a ±5% do Opta (`league_prior_band`). Na Série B, prior 0,853, a força usada fica entre 0,810 e 0,896. `level_scale_fixed` de 0 a 1 fixa os dois λ à mão; a faixa do prior continua valendo. O Opta no repositório é só o de jul/2026, sem valor por temporada. Volume defensivo não leva o fator da liga. O nível soma γ·ln(prior Opta), com γ ≥ 0: a Série B não ganha bônus. O padrão provisório é γ = 2; o Danilo escolhe o valor final. O viés de quem troca de liga é só diagnóstico. `league_effect.py` estima o vão com grupo de controle e grava a proposta em `league_shift_gamma_hat`, sem alterar o γ em uso.
   **Gols no score.** Gols sem pênalti, G+A e conversão entram misturados com o npxG: (1 − α)·gols + α·npxG (`xgblend.py`). α é o que melhor prevê o G+A da temporada seguinte. A tabela da página continua com os gols reais.
5. **Minutos saindo do banco** (`bench.py` → `mart.metric_bench_factor`, `mart.player_bench`). O mesmo jogador, na mesma temporada, produz por 90 bem mais quando entra do banco do que como titular (medido no jogo a jogo: finalizações +40%, gols +51%, dribles +40%, faltas cometidas +36%, passes +9%), porque o fim de jogo é aberto e os acréscimos não entram nos minutos. Quem joga pouco quase sempre entra do banco e ganhava percentil alto sem motivo: no Brasileirão e nas ligas europeias, quem teve 180–449 min tinha score médio 53,6 e caía 7,3 pontos no ano seguinte jogando 900+ min, contra −0,1 de quem jogou 2.200+. Correção: o valor tratado de cada contagem por 90 é dividido por 1 + (fator − 1) × parte dos minutos saindo do banco. O valor real mostrado não muda. A checagem `poucos_minutos` acompanha essa queda por faixa de minutos.
6. **Testado e desfeito: média de quem tem minutagem parecida** (`020`, revertido em `021`). Puxar quem jogou pouco para a média dos reservas, em vez da dos titulares, corrigiu demais: quem teve 450–899 min passou a subir 7,9 pontos no ano seguinte (antes +0,1). Ficou a média da função na competição.
7. **Score só onde ele é confiável** (`predict.py`, `etl.setting score_show_minutes`). A cada carga, as faixas 180–299 e 300–449 min passam por um teste: com pelo menos 30 jogadores que jogaram 900+ min no ano seguinte, o score da faixa não pode cair, em média, mais de `score_bias_tolerance` (2) pontos além do que cai o de quem jogou 900+ min. O score (e skills e percentis) aparece a partir da menor faixa que passa, junto com as de cima; abaixo dela a página mostra só as estatísticas. O cálculo interno continua a partir de 180 min, para o teste poder ser refeito.

<a id="valor"></a>

### Produção × custo (`022_market_value.sql`, `market.py`, `value.py`)

- **Valor de mercado:** Transfermarkt, pela base aberta [dcaribou/transfermarkt-datasets](https://github.com/dcaribou/transfermarkt-datasets) (CC0). A cada carga, `market.py` confere a versão dos CSVs (ETag) e, se mudou, baixa `players.csv.gz` e `player_valuations.csv.gz`, casa os jogadores pela data de nascimento e pelo nome (pelo menos metade das palavras em comum; empate ou disputa fica sem vínculo) e guarda os valores em `core.market_value`. Cobertura: Brasileirão Série A e ligas europeias (~91–98% de quem tem 450+ min); a Série B só tem quem já passou pela A ou pela Europa. Em dez/2026 a base estava sem atualização desde 12/06/2026 (o projeto dela pausou a coleta); quando voltar, a carga pega sozinha. O endereço fica em `etl.setting tm_base_url`.
- **Câmbio:** PTAX de venda do euro (Banco Central, dados abertos) em `core.fx_rate`, guardado para uso futuro; a página mostra os valores em euro, como a Transfermarkt.
- **Valor pela produção:** por função, `ln(valor no fim da temporada) = a + b·score mundo + c·idade + d·idade² + desvio da liga`, com quem tem valor e 900+ min (`value_min_minutes`). É quanto o mercado daquela liga paga, em média, pela mesma produção na mesma idade. Sem o desvio da liga, sai o valor no mercado de todas as ligas. Fica em `mart.player_value` e `mart.value_model`.
- **Produção pelo preço (custo-benefício):** percentil do score mundo entre os 60 jogadores (`price_peer_k`) da mesma liga e função, de todas as temporadas carregadas, mais perto no ln(valor de mercado) e na idade (meio ln pesa como três anos). Uma regressão local ponderada (score contra ln(valor) e idade) dá o score esperado no preço dele; o percentil é o da diferença dele entre as diferenças dos vizinhos (o próprio jogador, em qualquer temporada, fica fora). Na temporada em andamento o preço é o valor estimado de hoje. Pelo valor pago na contratação, a mesma conta com o valor pago no lugar do valor de mercado (`buy_pct`), guardada em `mart.player_value`. Substitui a razão valor pela produção ÷ valor de mercado: dentro de uma liga o score explica pouco do preço (correlação de 0,26 a 0,49 por função na Série A), então a razão saía baixa para quase todo jogador caro e alta para quase todo barato. Checagem `custo_beneficio`: mediana do percentil por quinto de preço dentro de cada liga (tem de ficar entre 40 e 60) e correlação com o ln(valor) (até 0,1), ao lado das mesmas medidas da razão antiga.
- **Métricas de estilo (volante e meia central):** duelos ganhos (/90 e %), dribles certos /90 e faltas sofridas /90 podem medir estilo, não rendimento (quem organiza e solta a bola rápido quase não entra em duelo). A cada carga, `weights.style_test` tira cada uma do score da função, começando pela que menos faz falta, e a mantém fora se, sem ela, o score dos jogadores da função no time continua acompanhando o saldo de gols do time na temporada de teste (fora do ajuste) e continua estável de um ano para o outro, com folga de 0,005. A que sai fica com peso 0 em `mart.profile_weight` (o manual continua em `weight_prior`) e segue nas métricas e skills. Resultado em `etl.setting style_drop` e na checagem `estilo`.
- **Cobertura mínima:** liga em que menos de 60% de quem tem 900+ min tem valor de mercado (hoje, a Série B) fica fora da regressão e sem custo-benefício: a amostra dela é enviesada (só quem já passou pela A ou pela Europa). No perfil, o valor pela produção desses jogadores sai no mercado da liga do mesmo país que tem preços (Série A) e no de todas as ligas, com a margem da regressão (80% dos casos).
- **Página:** colunas Valor e Pelo preço (produção pelo preço) no ranking (ordenáveis; Valor também no eixo da dispersão) e o card "Produção × custo" no perfil, com o valor pela produção (também para quem não tem valor de mercado), a leitura da produção pelo preço e a dispersão score da temporada (mundo) × valor dos jogadores da mesma função na competição; a linha é o score esperado em cada preço, na idade dele (a mesma regressão local do percentil).
- **Valor estimado (temporada em andamento):** quando o último valor oficial tem de 60 a 400 dias, `value.py` estima o de hoje com três modelos de árvores (gradient boosting, mediana e percentis 10 e 90) que aprendem `ln(valor novo / valor antigo)` com pares de valores oficiais do histórico: tempo entre eles, distância entre o valor pela produção e o valor antigo, idade, valor antigo, score mundo, parte dos minutos do time jogada e a evolução de score e minutos sobre a temporada anterior. A faixa é alargada (conformal) até cobrir 80% do teste. Teste fora do tempo (ajuste até T−2, teste nas duas últimas temporadas completas, com o valor pela produção reajustado só com o treino) contra repetir o valor antigo; só publica se errar menos (`mart.predictive_check 'valor_estimado'`). Saltos grandes da Transfermarkt (5× em meses) não são previsíveis com estatística de jogo: ficam no topo da faixa ou acima. A página marca "est.", mostra a faixa e o oficial de partida; quando a base voltar, o oficial recente substitui a estimativa.
- **Checagem:** `mart.predictive_check 'valor_mercado'` mede se o valor de mercado em t prevê o score em t+1 além do score em t (se sim, o mercado enxerga algo que o score não mede).

### Custo da contratação (`025_transfers.sql`)

- **Fontes:** a base aberta da Transfermarkt (`transfers.csv.gz`, baixado junto com os valores; até 07/2026; valor pago em euro, 0 para livre/empréstimo/volta de empréstimo, vazio se não divulgado) e o `/transfers` da API-Football para as janelas seguintes (uma chamada por time da temporada atual, a cada 7 dias, dentro da carga diária; valor só quando divulgado em euro). Tudo em `core.transfer`.
- **Ligação:** para cada jogador-temporada, a chegada mais recente ao time da temporada até 30 dias depois do fim dela (pelo id do time na API-Football ou pelo nome do clube na Transfermarkt, sem palavras genéricas como FC/SC/EC). Duas chegadas próximas de fontes diferentes: fica a que tem valor. Vai para `mart.player_value` (`buy_*`).
- **Página:** não mostra a contratação nem as transferências; os dados seguem no banco e na exportação.

### Características de jogo (`035_player_traits.sql`, `traits.py`)

"Passador", "Criativo", "Ataca a profundidade"...: o que o jogador faz muito mais que os da mesma função na temporada, em todas as ligas carregadas. Descreve o estilo e **não entra no score**. Cada característica é uma média pesada de percentis (lista em `TRAITS`); aparece para quem fica entre os 20% de cima. A página mostra o nome e o percentil, até 6 por jogador, do maior para o menor; as medidas ficam em `mart.player_trait`.

- **Teste:** traço de estilo se repete. Só é publicada a característica com correlação de pelo menos 0,4 de um ano para o outro no mesmo jogador, competição e função (`etl.setting` → `trait_test`).
- **Fraquezas** (`WEAK`): a mesma conta ao contrário, só com o que se espera da função e é defeito, não estilo; até 4 por jogador, e 90 = pior que 90% dos da função. No teste de 27/12/2026 ficaram fora "Finaliza mal", "Erra muitos dribles" e as duas de goleiro. Passe errado fica de fora, porque a precisão de passe das fontes não é confiável.
- **Limite:** nenhuma das fontes dá a movimentação sem bola. "Ataca a profundidade" é um indício, por impedimentos e finalizações em contra-ataque.
- **Cobertura:** cruzamentos, conduções, finalizações por zona e campos detalhados só existem nas temporadas da PitchAPI (2025 em diante); impedimentos, toques na área e bolas longas não existem na Série B. Sem dado, a característica não é avaliada.

### Leitura da temporada (perfil)

Gerada pela página a partir dos números exportados, sem intervenção: o score mundo, a posição entre os da mesma função na competição, a contribuição de cada métrica do perfil (peso × (percentil no mundo − 50); somadas, mais 50, dão o score) e os pontos fortes e fracos (skills a partir de 65 / até 35 e métricas a partir do percentil 70 / até 30 no mundo, com as do perfil primeiro).

> O site mostra o **nível** (histórico, réguas liga/país/mundo) e o **desempenho na temporada** (só aquele ano, naquela competição); o ranking usa só o desempenho, com o nível mundo como selo ao lado do jogador. Resumo de como o score é calculado e dos testes que o validam: [`docs/score.md`](docs/score.md).

### Pesos do score: ajustados e validados contra resultado

Volante (`017_dm_build_up.sql`): o perfil manual é ~50% defesa (desarmes + interceptações, interceptações, duelos %), ~40% construção (passes, passes decisivos, assistências, dribles, faltas sofridas) e ~10% disciplina (faltas cometidas). A API não traz passe progressivo, lançamento nem xA, e a precisão de passe só é confiável a partir de 2025, então a construção usa o que existe nas estatísticas da temporada. "Vezes driblado" saiu de todos os perfis: a API não preenche esse número.

`weights.py`, a cada carga. A nota da API saiu do score (conta não divulgada e repete métricas que já estão lá). Para cada função, cada time-temporada vira uma linha: percentil médio, ponderado por minutos, dos jogadores da função em cada métrica do perfil → saldo de gols por jogo do time, padronizado dentro da liga e temporada. Uma regressão com pesos ≥ 0 diz quanto cada métrica acompanha o resultado; o peso final é metade manual, metade ajustado (`weights_prior_share`). `mart.profile_weight` guarda `weight_prior` (manual), `weight_fit` (ajustado) e `weight` (usado).

Validação em `mart.score_validation`: ajusta com as temporadas completas mais antigas e mede, na mais recente, a correlação entre o score médio do elenco e o saldo de gols, para pesos manuais com a nota, manuais sem a nota, ajustados e a nota sozinha. O resultado fica em `docs/score.md` (a página não mostra mais). Limitação: time forte infla números individuais, então acompanhar o resultado não prova causa; prova que o score separa elencos fortes de fracos.

### O score prevê o ano seguinte? (`predict.py` → `mart.predictive_check`)

Calculado a cada carga e mostrado no fim do ranking:

- **Ano a ano:** correlação entre o score mundo do jogador em t e em t+1 (450+ min nos dois, sem goleiros), contra a mesma correlação do score da liga e da nota da API. Habilidade se repete; sorte não.
- **Quem trocou de liga:** se o ajuste de nível funciona, o score mundo prevê o ano seguinte melhor que o score da liga, e quem sobe de liga cai bem mais no score da liga que no mundo. A tabela mostra a variação média por direção (liga mais forte, parecida, mais fraca, ficou).
- **Efeito de liga com controle** (`league_effect.py` → `efeito_liga_controle`): diferença em diferenças entre quem trocou e controles pareados que ficaram na liga de origem. Estima o γ da régua liga e o residual da régua mundo, com intervalo. Não altera `league_shift_gamma`.
- **Força do time por temporada** (`team_effect.py` → `forca_time_temporada`): saldo de gols por jogo, padronizado na liga-temporada. Mede se essa força explica o residual de quem troca de liga. Não altera o score nem γ.
- **Modelo conjunto** (`joint_model.py` → `modelo_conjunto`): habilidade, liga, time e idade. Mede se a previsão de t+1 supera as réguas atuais. Não altera o score nem γ.
- **Times:** o elenco de t+1 (peso = minutos em t+1) avaliado pelo score que cada jogador teve em t, contra o saldo de gols por jogo em t+1 padronizado na liga. Comparação: o saldo do próprio time em t, no mesmo grupo de times. Os pesos foram ajustados com saldos passados, então há um pouco de vazamento.

### Jogo a jogo (`018_matches.sql`, `matches.py`)

A mesma chamada `/fixtures?ids=` das escalações traz as estatísticas de cada jogador na partida e os eventos de gol: vão para `core.player_match_stats` e `core.fixture_goal` (o raw continua sem esses blocos, para não ocupar espaço). Partidas antigas sem esses dados são completadas pela carga diária, `MATCH_CALLS` (600) chamadas de 20 partidas por rodada, da temporada mais nova para a mais velha; ou com `python -m moneyball matches`.

O export grava `site/m/<id>.json` por jogador, e o perfil baixa só o do jogador aberto. O card "Jogo a jogo" mostra forma (últimos 5 × temporada), regularidade (desvio da nota e % de jogos com 7+), casa × fora, contra o terço de cima/meio/baixo da tabela, saldo de gols do time por 90 com ele em campo × sem ele, o xG do time nos jogos dele e a nota partida a partida. Limitações: a API dá os minutos jogados, não a hora da troca, então o intervalo em campo é estimado (titular de 0 até os minutos; reserva dos 90 − minutos até o fim); o lado de gol contra é conferido com o placar e, se não fechar, a partida fica sem números em campo; o xG só existe por partida inteira, então não há xG com ele em campo.

**Ações:** embaixo de cada barra e na média, o número de ações do jogador no jogo: passes, finalizações, dribles tentados, desarmes, interceptações, bloqueios e defesas do goleiro (API-Football, a mesma conta em todas as competições). Duelos ficam fora porque repetem dribles e desarmes.

### Copa do Brasil (`036_cup_evidence.sql`, `cup.py`)

`CUP_ID` (padrão `73`) diz quais copas nacionais carregar: só partidas, escalações e estatísticas jogo a jogo, de `HISTORY_FROM` até a temporada atual. A carga diária inclui a copa; `python -m moneyball cup` roda só ela. Só metade dos jogos tem estatística por jogador (faltam quase todos os das primeiras fases). O que ela muda no score, e o teste dos jogos grandes, está em [docs/score.md](docs/score.md).

### O score mede o nível do jogador (`032_player_level.sql`, `level.py`)

O score de uma temporada diz quão acima dos pares o jogador ficou naquele ano; um pico de uma temporada empata com quem faz isso todo ano. O **nível**, que é o score mostrado no ranking e no perfil, junta:

1. o score mundo das três últimas temporadas, em desvios-padrão, com peso minutos/900 × d por ano para trás;
2. a dificuldade dos jogos: força média dos adversários enfrentados (saldo de xG por jogo do adversário, padronizado na liga), com o efeito β medido nos dados (quanto o score de quem pegou adversários mais fortes que a média da liga fica abaixo);
3. a idade: a variação típica de uma temporada para a seguinte, por faixa de 2 anos, para trazer temporadas antigas para hoje;
4. a puxada para a média da função **na liga** do jogador, já na régua mundo, com peso k (maior quando há poucos minutos na função). O que ele fez em outra função entra com peso ρ ≤ 0,5.

d e k são os que melhor preveem a temporada seguinte (erro quadrático, pesado pelos minutos) só com o que se sabia até ali; a checagem "nível prevê a temporada seguinte" compara com a temporada isolada. O nível é **por função**: para cada função em que o jogador atuou, as três últimas temporadas naquela função (o que ele fez em outras funções entra com peso ρ, também escolhido pelos dados), comparado só com os da mesma função na régua do mundo, da liga e do país (0–100). O score do jogador é o nível na função principal; o perfil abre nela e o seletor troca tudo (número, liga, país, mundo e o gráfico por temporada) para outra função ou para o combinado (média das funções pelos minutos). O gráfico mostra só liga, país e mundo, temporada a temporada, cada ponto com o histórico do jogador até aquele ano. Na visão por função, o nível troca a parte da temporada atual pelo desempenho só naquela função. "Produção pelo preço" continua pelo score da temporada.

### Score por pontos, não por percentis (`031_score_points.sql`)

O score era a média pesada dos percentis. O percentil tem teto: quem está muito acima de todos (Haaland em gols, finalizações e assistências) ganha o mesmo 100 de quem está só um pouco acima do segundo, e uma métrica de estilo fraca puxa mais do que devia. Agora cada métrica vira **pontos**: 50 + 50/3 × (desvios-padrão acima da média da régua), limitados a ±3 desvios. A régua é a mesma do percentil (liga, mundo ou país, por função, entre quem tem o mínimo de minutos). O score é a média pesada dos pontos, levada à escala 0–100 pela distribuição normal dos scores da mesma régua (1/(1+e^(−1,7017x)) ≈ Φ(x)). Os pesos são ajustados nos pontos (`weights.py`), o score por função de cada jogo usa a mesma conta (`roles_split.py`) e o nível das ligas no score mundo é medido com ela (`calibrate.py`). Os percentis continuam na página. `etl.setting` `score_method` = `pct` volta ao método antigo sem migração. Como o score é a posição na régua, o topo se junta perto de 100; por isso a página mostra ao lado os **desvios-padrão acima da média** (σ), que é a mesma conta de volta (x = ln(s/(100−s))/1,7017) e separa os melhores.

O nível das ligas tira o efeito da idade: entre duas temporadas vizinhas, a variação esperada para a idade (média, por métrica e faixa de 2 anos, de quem ficou na mesma liga) sai da conta de quem trocou de liga, e a escala do nível no score mundo compara quem trocou com quem ficou na mesma faixa de idade (`calibrate.age_trend`).

### Métricas avançadas da PitchAPI (`029_pitchapi.sql`, `pitchapi.py`)

A API-Football não tem passe progressivo, condução, xA nem ameaça esperada. A PitchAPI (pitchapi.dev) tem, jogo a jogo, em `/matches/{id}/advanced/players`. O passo "Métricas avançadas (PitchAPI)" da carga diária (`python -m moneyball pitch`), antes da carga, que recalcula o mart:

1. casa cada competição nossa com uma liga da PitchAPI (país + nome, sem feminino, base ou copa). Se errar, o `etl.setting` `pitchapi_leagues` corrige: `{"71": "<id da liga na PitchAPI>"}`;
2. baixa a lista de partidas jogadas de cada temporada que temos (a encerrada uma vez, a atual a cada rodada) e casa cada uma com a nossa: mesma competição e temporada, data com até 1 dia de diferença, placar e nome dos times. Depois, com os times já casados, até 3 dias (jogo adiado);
3. baixa a análise de cada partida casada, da mais recente para a mais antiga, até `PITCHAPI_MAX_REQUESTS` (5.000) pedidos por rodada, e casa cada jogador pelo nome dentro do mesmo time e jogo. O vínculo fica em `core.external_id` (source `pitchapi`) e vale nos jogos seguintes. Se sobrar um só de cada lado com os mesmos minutos, também casa, só naquele jogo. Partida sem análise é pedida de novo até 7 dias depois do jogo.

Em `mart.player_metric` entram: passes progressivos, passes para a área, conduções progressivas, conduções até o último terço, ações que geram finalização (SCA), xA, xG na construção, ameaça esperada (xT), cortes, duelos aéreos ganhos e % de aéreos ganhos. Mesma puxada para a média e mesmos percentis das outras, mas por 90 só dos minutos dos jogos com análise; para ter percentil, o jogador precisa do mínimo de minutos nesses jogos. No perfil elas têm a etiqueta "PitchAPI" e a nota diz quantos jogos foram cobertos. **Entram no score só se passarem num teste** (`weights.adv_test`, a cada recálculo do mart), função por função, sem goleiro: a métrica entra com o peso médio das métricas da função (nada ajustado nos dados de teste) e fica se o score da função passa a acompanhar melhor o saldo de gols do time na temporada de teste (+0,01 ou mais), não acompanha pior na temporada seguinte (confirmação) e não fica menos estável de um ano para o outro nos mesmos pares. Para reduzir o efeito do time (time bom infla número individual), a métrica também precisa melhorar a temporada seguinte (+0,005) e não pode deixar o score menos estável entre quem trocou de time (se houver 20+ pares); o xG na construção, que soma o xG das jogadas do time, não concorre. Métrica quase igual (correlação ≥ 0,85) a uma que já pesa na função não entra. Escolha gulosa: a de maior ganho entra primeiro e as outras são testadas de novo em cima dela. O resultado fica em `etl.setting` `adv_test` e no card "O score prevê o ano seguinte?". Nas skills não entram. No score por função de cada jogo (`roles_split.py`) elas vão bloco a bloco, pelos jogos com análise.

**Segunda leva (`030_pitchapi_more.sql`).** Finalizações (`/matches/{id}/shots`, `core.match_shot`): xG sem pênalti por 90, xG por finalização, gols acima do xG e, para goleiro, gols evitados (xGOT dos chutes no alvo enfrentados − gols sofridos, sem gol contra). A análise por jogador é baixada de novo uma vez, guardando a resposta inteira, para os campos que faltavam: ações que geram finalização só com bola rolando, perdas de bola (domínio errado + desarmado), VAEP ofensivo e defensivo e o bloco de goleiro (saídas como líbero, bolas aéreas). Estatísticas de time (`/matches/{id}/advanced`, `core.team_match_advanced`): posse, field tilt, PPDA, recuperações altas, mostradas na aba Times junto do xG pró e contra por jogo (este da API-Football). Saldos (gols acima do xG, gols evitados, VAEP) são do tipo `diff`: podem ser negativos e não levam ajuste de nível de liga. Todas concorrem no mesmo teste das outras (as de goleiro só no goleiro), e o teste passou a usar como alvo o **saldo de xG por jogo** do time (API-Football) quando ele cobre 90%+ dos times, porque o placar tem mais sorte. Endpoint que o plano recusar logo de saída fica parado por 7 dias.

**Terceira leva (`034_match_detail.sql`).** A linha de estatísticas por jogador (`/matches/{id}/players`, `core.player_match_detail`; só os campos usados, sem guardar a resposta). *Falhas graves*, no perfil e fora do score: erros que levaram a gol, pênaltis cometidos e gols contra, ao lado da média da função na liga nos mesmos minutos. São raras demais para ranquear e a coleta pode variar entre ligas. *Vezes driblado /90*: a API-Football não preenche; agora vem daqui e concorre a peso no score no mesmo teste das outras métricas da PitchAPI. A Série B não tem esses campos: fica sem dado, não com zero.

Plano grátis: 15.000 pedidos por dia, temporada atual e a anterior de cada liga (as mais antigas respondem `PLAN_UPGRADE_REQUIRED` e ficam marcadas, sem novo pedido). Histórico desde 2021 pede o plano Pro (€ 4,99/mês). Os termos da PitchAPI permitem uso e redistribuição sem atribuição. Carries e xT/VAEP são modelados por ela, não medidos por rastreamento.

### Três escalas de score: liga, país e mundo

Sempre contra os jogadores da mesma função e temporada, com 450+ minutos (quem tem de 180 a 449 é posicionado contra eles):

| Escala | Contra quem | View |
|---|---|---|
| Liga | só a própria competição, números brutos | `mart.player_score` |
| País | todas as competições carregadas do país (Série A + B), produção levada ao nível de cada liga | `mart.player_score_country` |
| Mundo | todas as competições carregadas, de todos os países, com o mesmo ajuste | `mart.player_score_adj` |

"Mundo" é o universo carregado no banco: quanto mais ligas, mais perto do mundo de verdade.

### Score ajustado à liga e histórico

- **Score na função (liga)** — `mart.player_score`: média ponderada dos percentis das métricas da função (`mart.profile_weight`), entre os jogadores da mesma função na mesma competição e temporada.
- **Score ajustado** — `mart.player_score_adj`: a mesma conta com o percentil ajustado à dificuldade (`mart.player_metric_adj`), que junta todas as ligas da temporada. É o número para comparar Série A com Série B.
- **Histórico** — `mart.player_season_score`: um score por jogador e temporada (competições do mesmo ano ponderadas pelos minutos), com função e equipe principais. Com 180+ minutos (`score_min_minutes`); de 180 a 449, ponto vazado no gráfico (amostra pequena).

O perfil (`#perfil-<id>`) é do jogador, não de uma temporada: dados pessoais, totais de carreira, gráfico do score ano a ano e a tabela por temporada e equipe; clicar numa temporada mostra skills, métricas e parecidos dela.

Temporadas anteriores entram com `python -m moneyball ingest --season 2022-2025` (ou o workflow com `season` = `2022,2023`). A carga diária pega a temporada em andamento de cada liga, pela própria API (o Brasileirão usa o ano; a Premier League usa o ano de início: 2026 = 2026/27). As antigas não mudam.

### Função do jogador (volante, ponta, lateral...)

A API só dá o setor (goleiro, defensor, meio-campista, atacante). A função vem de três fontes, nesta ordem:

1. **À mão** — `INSERT INTO core.player_role (player_id, season, profile) VALUES (…, 2026, 'dm');` vale por cima de tudo.
2. **Escalação** — `ingest` baixa as partidas encerradas (`/fixtures?ids=`, 20 por chamada: ~20 chamadas por liga e temporada, depois só a rodada nova). A formação do time e a casa do titular no desenho dão a função naquele jogo (regra em `transform.slot_role`; ex.: no 4-2-3-1, a linha de 2 são volantes e as pontas da linha de 3 são pontas). Com pelo menos `role_min_starts` (5) jogos como titular, vale a função mais frequente, com a % de jogos nela.
3. **Estatística** — quem tem menos jogos como titular e pelo menos `role_stats_min_minutes` (90) minutos recebe a função do centroide mais próximo (números por 90 padronizados), calculado a partir dos jogadores do passo 2 e restrito às funções compatíveis com o setor da API.

Sem nada disso, fica o setor da API ("Meio-campistas (sem função)"). Percentis, score, skills e parecidos comparam dentro da função. Para recalcular depois de mudar algo: `python -m moneyball roles --season 2026`. Funções possíveis: `gk` goleiro, `cb` zagueiro, `fb` lateral/ala, `dm` volante, `b2b` meia central, `am` meia ofensivo, `w` ponta, `st` centroavante.

Limitações: reservas não têm casa no desenho; a formação oficial nem sempre é a do jogo (ponta que joga por dentro conta como ponta); o lado (direito/esquerdo) não é usado.

### Agendado (GitHub Actions)

`.github/workflows/ingest.yml` roda os testes e depois a carga todo dia às 06:37 (Brasília), e também pelo botão *Run workflow*. Cadastre em *Settings → Secrets and variables → Actions*:

| Secret | Valor |
|---|---|
| `DB_BACKUP_KEY` | senha das cópias do banco |
| `APIFOOTBALL_KEY` | chave da API-Football |

**Onde fica o banco.** Não há banco hospedado: cada rodada sobe um Postgres 16 dentro do próprio Actions, restaura a cópia mais recente da release `db-backup` do repositório, faz a carga, os cálculos e a exportação, e salva uma cópia nova (`scripts/dbbackup.sh`). As cópias são `pg_dump` criptografados com AES-256 pela senha do secret `DB_BACKUP_KEY`, porque o repositório é público e os dados brutos da API não podem ficar abertos; ficam as 5 mais recentes. Custo zero e sem cota de tráfego: o GitHub não limita o tamanho total nem a banda das releases, só exige arquivos de até 2 GiB.

- **Base nova ou incompleta:** sem cópia nenhuma, a rodada começa do zero e `python -m moneyball pending-seasons` lista as temporadas encerradas (desde `HISTORY_FROM`, padrão 2022) que ainda não foram carregadas por inteiro. A carga busca essas e a atual, com teto de `REBUILD_MAX_REQUESTS` (padrão 6.000) chamadas; a base inteira (6 ligas × 5 temporadas) custa ~2.000. Se a cota acabar no meio, a cópia é salva assim mesmo e a rodada seguinte continua.
- **Segurança:** uma cópia que não abre (senha errada, arquivo corrompido) derruba a rodada; ela nunca recomeça do zero por cima das cópias existentes. Banco vazio não é salvo.
- **Consultar o banco no seu computador:** baixe a cópia da release, `gpg -d arquivo.dump.gpg > db.dump` (pede a senha) e `pg_restore --no-owner -d postgresql://... db.dump`.
- **Banco fora do ar na exportação:** a página não é publicada sem dados; sai com os últimos dados publicados (cache do Actions ou o último artefato do Pages) e o código novo.

O workflow tem três jobs: testes → carga + exportação → publicação no GitHub Pages. Para a publicação funcionar, ative em *Settings → Pages → Source: GitHub Actions*. Em repositório privado o Pages exige plano pago do GitHub. Sem ele, use `python -m moneyball serve` localmente; a carga agendada continua funcionando do mesmo jeito.

## Modelo

```mermaid
erDiagram
  competition ||--o{ season : tem
  season ||--o{ player_season_stats : "competição + temporada"
  player ||--o{ player_season_stats : joga
  team ||--o{ player_season_stats : por
  player ||--o{ player_wage : ganha
  player ||--o{ player_market_value : vale
  player ||--o{ player_contract : tem
  player ||--o{ player_role : "perfil manual"
  player ||--o{ player_role_auto : "função calculada"
  fixture ||--o{ fixture_lineup : "escalação"
  player ||--o{ fixture_lineup : "titular/reserva"
  external_id }o--|| player : "id por fonte"
  api_response ||--o{ player_season_stats : "origem (raw_id)"
```

| Schema | O que guarda |
|---|---|
| `raw` | `api_response`: cada resposta da API em JSONB, com hash para não gravar duas vezes. Dá para reprocessar sem gastar cota. |
| `core` | Entidades com **id interno** (`competition`, `season`, `team`, `player`) e `external_id`, que liga o id de cada fonte (API-Football, Capology, Transfermarkt) ao id interno. Fatos: `player_season_stats` (grão jogador × time × competição × temporada), `player_wage`, `player_market_value`, `player_contract`, `player_role`; partidas: `fixture`, `fixture_lineup` (jogador × partida, com formação e casa no desenho) e `player_role_auto` (função calculada). |
| `mart` (cobertura) | `team_coverage`: minutos somados por time contra a mediana da liga. Time bem abaixo de 100% provavelmente teve jogadores cortados pelo limite de páginas do plano. |
| `etl` | `load_run` (cada execução: status, requisições, linhas, erro) e `setting` (parâmetros das views). |
| `mart` (skills) | `competition_strength`/`competition_level` (nível da liga), `skill_def`/`skill_metric`, `player_metric_adj` (percentil ajustado entre ligas) e `player_skill`. |
| `mart` | Views: `player_season` (soma os times de quem trocou de clube, nota ponderada por minutos), `player_group`, `player_metric` (formato longo, uma linha por métrica) e `player_percentile`. `metric_def` é o catálogo de métricas, com rótulo e sentido. |

### Decisões

- **Mart materializado.** As etapas do `mart` (temporada, grupo, métricas, percentis, ajustado, score e skills) são views materializadas com índice, recalculadas por `mart.refresh()` ao fim de cada carga e antes de cada exportação. Depois de mudar pesos, nível de liga, perfis manuais ou `etl.setting` à mão, rode `python -m moneyball refresh` (ou `SELECT mart.refresh();`).

- **Id interno + mapa por fonte.** O id da API-Football não vira chave: quando entrarem salários (Capology) e valores (Transfermarkt), cada fonte só ganha linhas em `core.external_id`.
- **Upsert idempotente.** Rodar a mesma carga de novo não duplica nada. Cada página é uma transação: se uma falha, as anteriores ficam.
- **Campos nulos não apagam dados.** Na atualização de jogador/time, `COALESCE(novo, atual)`.
- **Percentil só no grupo de comparação.** Mesma competição, temporada e posição, com pelo menos `min_minutes` (450). Taxas (%) são puxadas para a média pelas tentativas (sem corte fixo). Mudar: `UPDATE etl.setting SET value = '600' WHERE key = 'min_minutes';`
- **Posição.** A API só diz Goalkeeper/Defender/Midfielder/Attacker; a função fina vem das escalações (veja *Função do jogador*).
- **`passes.accuracy`.** Guardado cru em `passes_accuracy_raw` e fora das métricas até confirmar o que a fonte manda nesse campo (contagem ou %).

## Testes

```bash
pytest                                                    # unitários
TEST_DATABASE_URL=postgresql://... pytest                 # + ponta a ponta num Postgres
```

A faixa de 80% do score e do nível (`uncertainty.py`) sai do erro t→t+1 por faixa de minutos, cresce com a puxada e, no mundo, com a incerteza de γ e do prior Opta. O componente de construção da PitchAPI para volante e meia central fica desligado (`build_up_weight` = 0) enquanto não for mais estável que `passes90`. `python -m moneyball regua` e o workflow `regua-anual.yml` relatam a régua mundo sem alterar γ.

Os testes de ponta a ponta **apagam os schemas** do banco apontado. Use um Postgres local de teste, nunca um com dados reais. Os dados de teste (`tests/fake_api.py`) são inventados, no formato da API.

## Próximos passos

1. Salários do Capology por CSV em `core.player_wage` (com faixa e `verified`).
2. Posse por jogo (`/fixtures/statistics`) para ajustar desarmes e interceptações pela posse do time.

Antes de publicar dados num site público, confira os termos da API: muitas proíbem republicar os dados brutos.

## Score pela função de cada jogo

Quem joga em mais de uma função (ex.: volante que fez parte dos jogos como meia central) não é mais julgado só
pela função principal. `roles_split.py` separa a produção jogo a jogo pela casa de cada partida na escalação
(quem entrou do banco conta na função principal; função com menos de `role_chunk_min_minutes` minutos volta para a
principal) e só para quem jogou pelo menos `role_split_min_other` minutos fora dela. Cada bloco recebe o mesmo
tratamento da temporada (reconciliação com o total da temporada, posse, banco, puxada para a média da função com o
K medido), é comparado com os jogadores daquela função (liga, país e mundo) e usa os pesos dela. O score da
temporada é a média dos blocos pesada pelos minutos (`mart.player_role_score`, `mart.player_role_blend`).

O combinado só vale se prever o ano seguinte pelo menos tão bem quanto o de uma função só: `predict.py` testa nos
jogadores que jogaram em mais de uma função, contra os dois alvos no ano t+1, e grava `role_blend` (1 ou 0;
`role_blend_fixed` força). `mart.player_score_final` entrega o score que vale, e é dele que leem o card, a
temporada e os modelos de valor. O perfil mostra a nota de cada função e o card "O score prevê o ano seguinte?"
mostra o teste.

No perfil, quem tem score combinado ganha um seletor no topo, preso no alto da tela ao rolar ("Ver 2026 como:
Combinado · Volante · Meia central…"). Ele vale para a página toda da temporada selecionada: o placar do topo (mundo,
país e liga), um ponto a mais no gráfico de score por temporada, a leitura (contribuições), o radar e as barras de
skills, a tabela de métricas, os parecidos (contra os jogadores daquela função), a produção × custo (valor pela
produção pelo modelo da função e produção pelo preço calculada no navegador com a mesma conta de `value.price_peers`,
contra os jogadores daquela função) e o jogo a jogo (só os jogos naquela função, pela casa na escalação; reserva e
função com pouco jogo contam na principal, como no score). Por função: os
números reais dos jogos naquela função e os percentis contra os jogadores dela (`mart.player_role_metric`,
`mart.player_role_skill`). Combinado: os percentis e as skills de cada função pesados pelos minutos, e as médias de
referência do radar também pesadas pelos minutos em cada função. Os dados vão no arquivo do jogador (`m/<id>.json`,
campo `r`).

No ranking, quem tem score combinado aparece no ranking de cada função que fez, com os minutos, o score (liga, país
e mundo), as métricas do perfil e a produção pelo preço só dos jogos naquela função (blocos `rs` de `data.json`, com
as métricas do perfil de cada função). A etiqueta "+ volante" diz em que outra função ele jogou; o link do nome abre
o perfil já naquela função e temporada.
