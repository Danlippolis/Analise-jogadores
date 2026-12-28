# Como o score é calculado

O site mostra dois números:

- **Nível**: o quanto o jogador é bom na função, com o histórico das três últimas temporadas, nas réguas liga, país e mundo (seções 1 a 5). É o score principal do perfil; no ranking, o nível mundo aparece só como selo ao lado do jogador.
- **Desempenho na temporada**: o quanto ele jogou bem só naquela temporada e naquela competição, contra os da mesma função nela (seção 4, régua da liga). Não usa o histórico nem o nível das outras ligas. É a base do ranking (# e ordenação).

O resto deste documento usa "score" para o que vale para os dois.

O score diz **o quanto um jogador é bom na função em que joga**, comparado com os da mesma função em três réguas:

- **Liga**: só a competição dele;
- **País**: as competições carregadas do país (ex.: Série A + Série B), com o nível de cada uma;
- **Mundo**: todas as ligas carregadas, de todos os países, com o nível de cada uma.

Vai de 0 a 100 e se lê como "melhor que X% dos jogadores da mesma função nessa régua". O número pequeno ao lado (σ) é quantos desvios-padrão ele está acima da média. Ele separa o topo, onde os scores se juntam perto de 100.

Tudo é recalculado sozinho a cada carga (`python -m moneyball refresh`, chamado pelo workflow `ingest.yml`). Os números de validação abaixo são de 25/12/2026; os atuais ficam em `mart.predictive_check` (e em `predictive` e `validation` no `data.json`).

---

## 1. Métricas da temporada

Cada jogador tem, por temporada e competição, as métricas da sua função (por 90 minutos ou taxas). Elas vêm da API-Football e da PitchAPI (passes e conduções progressivas, xA, xT, xG sem pênalti, gols evitados etc.; ver o README).

Antes de comparar, cada métrica é tratada (`mart.player_metric`):

1. **Posse.** Métricas defensivas são ajustadas pela posse do time, porque quem defende mais tem mais chance de desarmar.
2. **Banco.** Quem entra muito do banco joga contra adversários cansados. O fator de cada métrica é medido nos dados (`metric_bench_factor`).
3. **Puxada para a média.** Com poucos minutos, a métrica é puxada para a média da função na liga. A força da puxada de cada métrica vem de quanto ela se repete entre metades da temporada (`metric_shrink`).
4. **Nível da liga.** Para as réguas país e mundo, o valor é multiplicado pela força da liga. A força é medida com jogadores que trocaram de liga: quanto a produção deles muda, já descontada a variação esperada para a idade (`calibrate.py`). Só uma parte dessa força entra no score (escala λ), a que deixa o score de quem troca de liga, em média, igual antes e depois. Hoje λ = 0,36. Força usada contra o Brasileirão Série A: Premier League 1,07, La Liga 1,03, Serie A 1,03, Ligue 1 1,02, Série B 0,98.

   **Goleiro é exceção** (`gk_level.py`). Gols sofridos e % de defesas dependem dos ataques da liga, então compará-los entre ligas dava nota alta a quem joga contra ataques fracos (o goleiro médio da Série B tinha score mundo 77). O goleiro é medido contra os da própria liga e recebe a distância dela até a liga principal do país, em desvios-padrão, medida com goleiros que trocaram de liga e puxada para a dos jogadores de linha. Hoje a Série B está a −0,67. Entre países, as ligas principais contam como iguais para goleiros, porque só um goleiro trocou o Brasil pela Europa com minutos suficientes. Os percentis de cada métrica na página continuam com a conta geral. Validação em 28/12/2026: o erro ao prever quem trocou entre as Séries A e B caiu de 1,51 para 1,15 (26 trocas; amostra pequena, o intervalo de 95% ainda inclui zero).

## 2. De métrica para pontos

Cada métrica vira **pontos**: 50 + 50/3 × (desvios-padrão acima da média da função na régua), limitados a ±3 desvios, ou seja, de 0 a 100. A régua é quem tem o mínimo de minutos (450).

Usar pontos em vez de percentis evita o teto do percentil: quem está muito acima de todos não ganha o mesmo 100 de quem está só um pouco acima do segundo. Para voltar ao método antigo, use `etl.setting score_method = pct`.

## 3. Pesos de cada função

O score da temporada é a média pesada dos pontos (`mart.profile_weight`). Os pesos de cada função (zagueiro, lateral, volante, meia central, meia ofensivo, ponta, centroavante, goleiro) são ajustados para que a média dos jogadores da função em cada time acompanhe o resultado do time (`weights.py`):

- **Ajuste:** regressão com ridge, puxada para pesos iniciais definidos à mão.
- **Teste fora da amostra:** treino em 2022–2024 e teste em 2025.
- **Métricas de estilo** (dribles, faltas sofridas, duelos) do volante e do meia central só ficam se tirá-las piorar a previsão do resultado ou a estabilidade.
- **Métricas da PitchAPI** só entram numa função se passarem em todos os critérios:
  - melhorar a correlação com o **saldo de xG** do time em pelo menos 0,01 (o goleiro é testado contra o saldo de gols, porque o xG não enxerga defesas);
  - melhorar também na temporada seguinte;
  - não deixar o score menos estável, nem entre quem trocou de time.

  Métrica quase igual a uma que já pesa (correlação ≥ 0,85) não entra. O xG na construção não concorre, porque mede o ataque do time.
- **Resultado atual:**

  | Função | Métricas da PitchAPI que entraram |
  |---|---|
  | Zagueiro | xG sem pênalti, xT |
  | Volante | passes progressivos, conduções até o último terço |
  | Lateral | xG sem pênalti |
  | Centroavante | ações que geram finalização com bola rolando, xA |
  | Goleiro, meia central, meia ofensivo, ponta | nenhuma |

## 4. Score de uma temporada por função

Quem joga em mais de uma função tem os jogos separados pela casa em que começou (`roles_split.py`). Cada bloco (ex.: só os jogos como volante) tem as próprias métricas e é comparado só com os jogadores daquela função, com os pesos dela.

A média dos pontos vira 0 a 100 pela distribuição normal dos scores da mesma régua: score = 100 / (1 + e^(−1,7017 × σ)).

## 5. Nível: o histórico do jogador

O score de uma temporada só diz quão bem ele jogou naquele ano. Um pico de 1.000 minutos empataria com quem faz isso todo ano. Por isso o score mostrado é o **nível** (`level.py`). Para cada função e temporada:

1. **Últimas três temporadas na função:** pega o score mundo de cada uma, em σ. O que ele fez em outras funções entra com peso ρ = 0,5.
2. **Força dos adversários:** cada temporada é corrigida pela força média dos adversários que ele enfrentou. A força é o saldo de xG por jogo do adversário, padronizado na liga, e o efeito é medido nos dados: −1,37 σ por desvio de força acima da média da liga.
3. **Idade:** temporadas antigas são trazidas para o ano atual com a variação típica da idade. São +0,42 σ por ano até os 18 anos, +0,15 entre 19 e 20, perto de zero entre 23 e 28 e −0,11 depois dos 31.
4. **Peso e puxada:** cada temporada pesa pelos minutos (minutos/900; hoje sem desconto por antiguidade). O resultado é puxado para a média da função na liga com peso k = 2, ou seja, o peso de duas temporadas cheias.
5. **Calibragem:** os parâmetros (desconto por antiguidade, k e ρ) são os que melhor preveem a temporada seguinte na mesma função, usando só o que se sabia até ali. São medidos só com jogadores de linha, assim como o efeito dos adversários e da idade, para o score do goleiro não mexer no nível dos outros.
6. **Réguas:** o nível vira 0 a 100 nas réguas da liga, do país e do mundo, contra quem tem 900+ minutos naquela função.

No site, o perfil abre na função principal; o seletor troca tudo (score, liga, país, mundo e o gráfico por temporada) para outra função ou para o combinado (média das funções pelos minutos).

### Copa do Brasil e jogos grandes

A Copa do Brasil (`cup.py`) nunca entra no score da temporada, no ranking, nos pesos nem nas réguas. Ela só pode contar no **nível**, nos jogos em que os dois times estão numa liga carregada, com desconto pela força do adversário. O peso do minuto de copa é o que melhor prevê a temporada seguinte e é medido de novo a cada recálculo; se nenhum melhora a previsão fora da amostra, é zero.

Medido em 27/12/2026 (643 jogos de 2022 a 2026; 316 com estatística por jogador; 224 dentro do critério; 1.039 pares de temporadas), variação do erro ao quadrado da previsão, só nesses pares:

| Peso do minuto de copa | 0,25 | 0,5 | 0,75 | 1 |
|---|---|---|---|---|
| Erro da previsão | +0,06% | +0,20% | +0,41% | +0,69% |

Nenhum peso ajudou, então hoje a copa **vale zero no nível** e aparece só no jogo a jogo. `cup_weight_fixed` em `etl.setting` força outro valor.

Dar peso diferente a **jogos grandes** (`biggames.py`, `python -m moneyball big-games`) também não passou:

| Peso | 0,5 | 1,5 | 2 | 3 |
|---|---|---|---|---|
| Contra o terço de cima (3.574 pares) | +1,0% | +0,3% | +1,4% | +4,3% |
| Confronto direto no terço de cima (1.292 pares) | +0,4% | +0,5% | +1,5% | +4,2% |

A diferença de rendimento de um jogador entre jogos grandes e os outros quase não se repete no ano seguinte (correlação 0,10 nas duas definições). O score já trata do que há de real aí: a força dos adversários enfrentados é descontada no nível.

## 6. Validação

| Teste | Score | Comparação |
|---|---|---|
| Nível prevê a temporada seguinte na mesma função (4.596 jogadores) | **0,60** | só a temporada atual: 0,55 |
| Score mundo da temporada no ano t × ano t+1, mesmo jogador (5.901) | **0,63** | nota média da API: 0,35 |
| Quem trocou de liga: score mundo t × t+1 (843) | **0,52** | score dentro da liga: 0,17 |
| Quem jogou em mais de uma função, t × t+1 (2.625) | **0,64** | score de uma função só: 0,61 |
| Score médio do elenco × saldo de gols do time, 2025, fora da amostra (118 times) | **0,83** | pesos manuais: 0,80; só a nota da API: 0,89 |
| Elenco de t+1 avaliado pelo score de t × saldo de gols em t+1 (407 times) | **0,59** | saldo do próprio time em t: 0,65 |

Quem trocou de liga, variação média de um ano para o outro:

| Movimento | Jogadores | Δ score liga | Δ score mundo |
|---|---|---|---|
| Foi para liga mais forte | 321 | −17,9 | +3,6 |
| Liga de nível parecido | 175 | −1,1 | −2,4 |
| Foi para liga mais fraca | 347 | +19,1 | −2,6 |
| Ficou na mesma liga | 5.058 | −1,0 | −0,1 |

O score liga muda muito quando o jogador troca de liga, e o score mundo quase não muda. É o esperado se o ajuste de nível estiver certo.

Correlação: 0 = nenhuma relação, 1 = perfeita.

## 7. Limites conhecidos

- **Pouca história da PitchAPI:** são só duas temporadas no plano grátis. A escolha das métricas avançadas pode mudar a cada carga, e as temporadas de 2022 a 2024 não têm essas métricas.
- **Seleção de quem troca de liga:** quem sai do Brasil costuma ter feito uma temporada acima do normal, e a queda no ano seguinte pode ser volta à média e não liga mais difícil. A idade já é descontada; esse efeito não.
- **Começo dos dados:** em 2022 o nível usa uma temporada só, porque os dados começam nesse ano.
- **Função por jogo:** nos jogos em que o jogador entrou do banco, a escalação não diz a casa, então eles contam na função principal.

## Onde mexer

| O quê | Onde |
|---|---|
| Métricas e tratamento | `db/migrations/031_score_points.sql` (definição atual de `mart.player_metric`) |
| Nível da liga | `src/moneyball/calibrate.py` |
| Pesos e testes de métricas | `src/moneyball/weights.py` |
| Score por função | `src/moneyball/roles_split.py` |
| Nível (histórico) | `src/moneyball/level.py` |
| Copa no nível | `src/moneyball/cup.py`, `etl.setting` `cup_weight_fixed` |
| Checagens | `src/moneyball/predict.py`, `level.py`, `value.py` → `mart.predictive_check` |
| Chaves de configuração | `etl.setting`: `score_method`, `min_minutes`, `score_min_minutes`, `role_blend`, `level_fit` (resultado do ajuste do nível), `adv_test` (resultado do teste da PitchAPI) |
