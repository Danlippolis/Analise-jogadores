# Copa do Brasil no nível do jogador, ações por jogo e teste dos jogos grandes

**Por quê.** A Copa do Brasil é informação real sobre o jogador que hoje se perde. O risco é bagunçar os scores: poucos
jogos por jogador e adversários de nível muito diferente.

## Decidido com o usuário

- Carregar 2022 até a temporada atual (o período do Brasileirão) e atualizar todo dia.
- A Copa entra **só no nível** (histórico). Ranking e desempenho na temporada não mudam.
- O perfil mostra o **número de ações em cada jogo**.
- Avaliar, sem ligar, se **jogos grandes** podem compor o score.
- Ensaio numa cópia do banco, com antes e depois. Publicar só com o ok do usuário.

## Caminhos considerados

1. **Copa como mais uma liga:** quase ninguém chega a 450 minutos, a força dos times sairia de 1 ou 2 jogos, e os pesos
   e funções mudariam. Descartado.
2. **Somar a Copa às estatísticas da temporada:** muda o ranking e as réguas. Descartado.
3. **Copa como evidência extra só no nível (escolhido).** Réguas, pesos e parâmetros saem só das ligas.

## Como funciona

- **Fontes.** API-Football, liga 73, só jogo a jogo. A PitchAPI não tem a competição (lista de 27/12/2026); se passar a
  ter, o casamento de ligas a encontra sozinho.
- **Isolamento.** `core.competition.kind = 'Cup'` fica fora de: função do jogador, pesos, força dos adversários da liga,
  transferências por time e estilo dos times. O resto já é por competição e parte de `player_season_stats`.
- **Quais jogos contam.** O time do jogador e o adversário estão numa liga carregada naquela temporada, e o jogador tem
  score nessa liga.
- **Conta (`cup.py`).** Para cada métrica do score, soma a Copa à temporada antes da puxada para a média:
  `(vm·(n+k) + w·x_copa) / (n + k + w·n_copa)`. O valor vai para a régua do mundo que já existe. A diferença em σ,
  menos o efeito da força dos adversários, entra na temporada em `level.py`, com mais `w × minutos de Copa` no peso.
- **Força do adversário.** z dele na própria liga, levado à liga do jogador pela distância entre as ligas nos jogos de
  Copa entre elas. O efeito é medido **no mesmo jogador** (jogos contra fortes × contra fracos), porque o β da liga
  compara jogadores de times diferentes.
- **Peso w** em {0; 0,25; 0,5; 0,75; 1}. Vale o que melhor prevê a temporada seguinte (alvo só de liga). Só é ligado se
  também ganhar fora da amostra: w escolhido sem a temporada testada, soma positiva e ganho na maioria das temporadas.
  Senão, 0. `etl.setting cup_weight_fixed` força um valor.
- **Quem não jogou a Copa** fica com o nível idêntico ao de antes: as réguas do nível saem do cálculo sem Copa.

## Ações por jogo

Passes, finalizações, dribles tentados, desarmes, interceptações, bloqueios e defesas do goleiro, pela API-Football em
todas as competições (a mesma conta em todos os jogos). Duelos ficam fora: repetem dribles e desarmes.

## Jogos grandes (`biggames.py`, só avaliação)

Definições: adversário no terço de cima da tabela; confronto direto (os dois no terço de cima).

1. Existe jogador de jogo grande? A diferença de rendimento em jogos grandes × outros se repete no ano seguinte?
2. Dar mais peso a esses jogos (0,5; 1,5; 2; 3) prevê melhor a temporada seguinte do que peso igual?

## Resultado do ensaio (27/12/2026, cópia do banco)

- Ranking, funções, pesos e força das ligas: zero linhas alteradas.
- Copa: nenhum peso melhorou a previsão; ficou em 0. Jogos grandes: nenhum peso melhorou; não entram no score.
- Números em `docs/score.md`.

## Tarefas

1. Carga da Copa (`pipeline.ingest_cups`, `--cup`, `CUP_ID`) e isolamento. Teste: com Copa carregada e w = 0, todas as
   tabelas do mart ficam idênticas.
2. `cup.py` + `level.py` + migration 036. Teste: quem não jogou Copa não muda; adversário sem liga não conta.
3. Ações e Copa no jogo a jogo (`matches.py`, `app.js`); pênaltis de desempate não são gols.
4. `biggames.py` e o ensaio `copa` em `probe.yml`, com antes e depois.
5. Rodar o ensaio, documentar o resultado e levar ao usuário.
