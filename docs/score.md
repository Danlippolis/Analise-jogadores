# Como o score é calculado

O site mostra dois números:

- **Nível**: o quanto o jogador é bom na função, com o histórico das três últimas temporadas, nas réguas liga, país e mundo (seções 1 a 5). É o score principal do perfil; no ranking, o nível mundo aparece só como selo ao lado do jogador. A régua **liga** compara só com os da mesma função naquela competição.
- **Desempenho na temporada**: o quanto ele jogou bem só naquela temporada e naquela competição, contra os da mesma função nela (seção 4, régua da liga). Não usa o histórico nem o nível das outras ligas. É a base do ranking (# e ordenação). Um 97 de desempenho na Série B **não** é o mesmo que 97 no mundo.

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
4. **Nível da liga.** Para as réguas país e mundo, o valor é multiplicado pela força da liga. A força medida com quem trocou de liga é corrigida pelo viés de seleção: em cada liga, o excesso de produção ofensiva de quem sai em relação a quem fica (mesma temporada, 900+ min) é descontado do θ medido. Depois mistura com o prior da Opta (`009_league_levels.sql`): θ = (n·θ_medido + n0·θ_Opta)/(n + n0). O prior pesa pelo menos `movers_prior_min_share` (0,5): n0 efetivo ≥ n. O n0 base sai de uma grade (40…480) pela previsão t→t+1 de quem trocou de liga.
   Só uma parte dessa força entra no score: dois λ, ataque e passe/ações defensivas, cada um medido para o score mundo daquele grupo não saltar em quem troca de liga. **O λ não pode achatar o prior.** A força usada fica a ±`league_prior_band` (5%) do prior Opta. Na Série B, prior 0,853, a faixa é 0,810–0,896.
   O repositório só tem o Opta de **jul/2026** (`009`, `011`). Não há prior por temporada; todas as temporadas usam esse valor.
   Volume defensivo (desarmes, interceptações, recuperações, bloqueios, cortes) **não** é multiplicado pela força da liga (`league_scale_defensive` = 0). Em 2025–2026, a correlação entre o prior da liga e a média de desarmes de volante é +0,66: ligas mais fortes desarmam mais, não menos. Multiplicar a Série B por 0,853 abriria um vão maior que o observado.
   Além do fator nas métricas, o nível recebe γ·ln(prior Opta de jul/2026), com γ ≥ 0. Liga abaixo da referência nunca ganha bônus; Premier League, La Liga e as outras acima de 1 sobem. O padrão provisório é γ = 2, o segundo valor da tabela de sensibilidade; o valor final será escolhido pelo Danilo. O viés de quem troca de liga fica só como diagnóstico em `predictive` (`vies_troca_liga`): essa amostra é selecionada e não escolhe γ. O efeito com grupo de controle (`efeito_liga_controle`, seção 5e) estima o vão e grava uma proposta; também não altera `league_shift_gamma`.
   A multiplicação das métricas ofensivas e de passe pela força da liga **continua**, junto com o deslocamento. A multiplicação coloca o score de uma temporada na régua mundo. O deslocamento corrige o nível histórico, que a multiplicação sozinha ainda deixava alto na Série B. Os dois se somam; γ menor evita contar o vão duas vezes com força total. O Danilo escolhe γ com essa soma em mente.
5. **Gols misturados com npxG.** No score, gols sem pênalti, G+A e conversão usam (1 − α)·gols + α·npxG quando os jogos com finalização cobrem 80%+ dos minutos. A tabela continua mostrando os gols reais. α sai da grade 0; 0,05; …; 1 pelo menor erro ao prever o G+A/90 da temporada seguinte. No `data.json` publicado, 792 pares com 900+ min em 2025 e 2026: α = 0,60 (MSE 0,0276 contra 0,0299 só com gols); o npxG sozinho prevê os gols de t+1 melhor que os gols (correlação 0,75 contra 0,68). Sem xG, ficam os gols.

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
  | Meia central, no dado publicado de 31/12/2026 | nenhuma |
  | Goleiro, meia ofensivo, ponta | nenhuma |

## 4. Score de uma temporada por função

Quem joga em mais de uma função tem os jogos separados pela casa em que começou (`roles_split.py`). Cada bloco (ex.: só os jogos como volante) tem as próprias métricas e é comparado só com os jogadores daquela função, com os pesos dela.

A média dos pontos vira 0 a 100 pela distribuição normal dos scores da mesma régua: score = 100 / (1 + e^(−1,7017 × σ)).

## 5. Nível: o histórico do jogador

O score de uma temporada só diz quão bem ele jogou naquele ano. Um pico de 1.000 minutos empataria com quem faz isso todo ano. Por isso o score mostrado é o **nível** (`level.py`). Para cada função e temporada:

1. **Últimas três temporadas na função:** pega o score mundo de cada uma, em σ. O que ele fez em outras funções entra com peso ρ, no máximo `rho_max` (0,5). A grade de calibração não inclui 1,0: tratar outra função como a mesma inflava quem mudou de função. O ganho publicado de `funcao_mista` (0,614 contra 0,586) é do score combinado da temporada, não justifica ρ = 1 no nível.
2. **Força dos adversários:** cada temporada é corrigida pela força média dos adversários que ele enfrentou. A força é o saldo de xG por jogo do adversário, padronizado na liga, e o efeito é medido nos dados: −1,40 σ por desvio de força acima da média da liga.
3. **Idade:** temporadas antigas são trazidas para o ano atual com a variação típica da idade. São +0,38 σ por ano até os 18 anos, +0,15 entre 19 e 20, perto de zero entre 23 e 28 e −0,11 depois dos 31.
4. **Peso e puxada:** cada temporada pesa pelos minutos (minutos/900). O resultado é puxado para a **média da função na liga do jogador**, já em σ mundo (o score da temporada traz o ajuste de força). Puxar para a média mundo favorecia quem joga numa liga abaixo dela. Com menos de 900 min na função, k cresce na proporção 900/min, até 3k. No dado de 31/12/2026, k = 1,5 e ρ tinha ido a 1,0; o teto de ρ volta a 0,5.
5. **Calibragem:** os parâmetros (desconto por antiguidade, k e ρ) são os que melhor preveem a temporada seguinte na mesma função, usando só o que se sabia até ali. ρ = 0,5 permanece enquanto os dados não apontarem outro valor da grade.
6. **Deslocamento da liga:** depois da puxada, o nível soma γ·ln(prior Opta de jul/2026), com γ ≥ 0. Na Série B, prior 0,853, o deslocamento é negativo. Na Premier League, prior 1,098, é positivo. O padrão provisório é γ = 2; o Danilo escolhe o valor final. O viés de quem troca de liga aparece em `predictive` só como diagnóstico, porque essa amostra é selecionada. A proposta medida com controles fica em `league_shift_gamma_hat` e não substitui o γ em uso.
7. **Réguas:** o nível vira 0 a 100 nas réguas da liga, do país e do mundo, contra quem tem 900+ minutos naquela função.

O “+X vs ano anterior” no perfil compara o nível na função em vista. Ao lado aparecem os minutos naquela função nos dois anos; se a função principal mudou (ex.: ponta em 2025, meia central em 2026), a página avisa.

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

## 5b. Faixa de incerteza

O perfil e o ranking mostram o nível mundo com uma faixa de 80%, por exemplo 81 ± 6. No celular o ranking guarda a faixa no título do selo, para não alargar a linha.

A meia-largura é o percentil 80 de |score em t − score em t+1|, por faixa de minutos (300–449, 450–899, 900–1799, 1800+), só com quem ficou na mesma liga. Ela cresce quando a confiabilidade cai, porque a puxada para a média pesa mais. Na régua mundo entra também a incerteza do ajuste de liga: a faixa de 5% do prior Opta e o γ provisório, com erro padrão 1. O nível usa o mesmo método, com o erro do próprio nível.

A última janela não entra no ajuste. A cobertura dela fica em `predictive` (`intervalo`) e deve ficar perto de 80%. No `data.json` publicado de 31/12/2026, ajustando até 2024→2025 e validando 2025→2026, a cobertura do nível ficou entre 0,79 e 0,82 por faixa de minutos. Essa conta é estimativa: o arquivo publicado ainda não tem γ = 2.

## 5c. Construção na PitchAPI

O teste `avancadas` não descarta tudo no volante. No `data.json` publicado, o volante ficou com passes progressivos e conduções até o último terço. O meia central ficou sem nenhuma métrica da PitchAPI.

Por que o meia central ficou de fora, no teste publicado (temporada de teste 2025, confirmação 2026, alvo saldo de xG, 83 times):
- passes progressivos não melhoraram a correlação com o time (0,748 contra 0,750), embora sejam estáveis (0,747);
- xT, VAEP ofensivo e outras sobem um pouco o time e pioram a temporada seguinte ou a estabilidade;
- VAEP defensivo sobe o time (0,783) e derruba a estabilidade (0,522 contra 0,686);
- o xG na construção nem concorre: soma o xG das jogadas do time;
- os pares com a métrica são cerca de 93, acima do mínimo de 30. O plano grátis só traz a temporada atual e a anterior, então o teste não tem 2022–2024.

Um componente de construção (passes progressivos e xG na construção) ficou menos estável que `passes90` no dado publicado: volante 0,715 contra 0,749 (108 pares); meia central 0,757 contra 0,789 (92 pares). Inversões não estão na carga. Por isso `build_up_weight` fica 0. O efeito estimado, se o componente tomasse 35% do peso de `passes90`, está no PR. Ligar o parâmetro só vale se a avaliação passar.

## 5d. Régua mundo, uma vez por ano

`regua.py` compara, em cada temporada, o nível mundo de quem trocou de liga com o score na liga nova, separado em subiu, desceu e mesmo nível. Quem troca é amostra selecionada. O relatório diz se γ = 2 parece alto ou baixo e sugere revisão. Não altera γ, e γ continua ≥ 0. O workflow `regua-anual.yml` gera o relatório sem mudar parâmetro.

## 5e. Efeito de liga com grupo de controle

`league_effect.py` mede o vão de liga corrigindo a volta à média. Entram jogadores de linha com 450+ minutos em t e em t+1, na mesma função. Quem mudou de função fica de fora da conta principal e entra só na sensibilidade. Goleiro fica de fora.

O controle é quem ficou na liga de origem. O pareamento exige a mesma temporada, a mesma liga de origem e a mesma função; depois pega até 3 vizinhos mais próximos em σ do score da liga, σ do nível sem o deslocamento γ, idade e minutos, com cáliper de 0,40 σ e 5 anos. Propensity score não é o método principal: o destino tem várias ligas, e um modelo errado da chance de sair esconderia desbalanceamento. Os estratos exatos já separam ano, liga e função.

O efeito é a diferença em diferenças do score da temporada, em σ (`ln(s/(100−s))/1,7017`), não na escala 0–100. A régua liga mede a posição relativa. A régua mundo mede o que ainda salta no score que alimenta o nível. Um γ sai da regressão −DiD = γ·Δln(prior Opta), com intervalo por bootstrap do jogador. O γ da régua liga é o vão bruto. O γ residual da régua mundo é o que o deslocamento do nível ainda teria de corrigir. Se o residual for negativo, a proposta fica em 0, porque γ continua ≥ 0. Nada disso grava `league_shift_gamma`.

No `data.json` publicado de 31/12/2026, com 450+ min e mesma função: 576 trocadores, 515 pareados, 61 sem controle. Sem controle, o γ da régua liga sai 5,27. Com controle, 3,89 (IC 95% 3,12–4,69). Subir de liga: DiD −0,55 σ. Descer: +0,50 σ. Mesmo nível: +0,10 σ, intervalo cruza zero. Placebo com falsos trocadores: −0,004 σ. Série A↔B tem amostra grande (119 e 107). Os pares Brasil↔Europa têm menos de 10 jogadores cada. A relação com Δln(prior) é razoavelmente linear nos pares com 15+ jogadores (correlação 0,91).

O residual da régua mundo tem o sinal contrário: quem sobe ganha 0,35 σ no score mundo depois do controle, e quem desce perde 0,48 σ. O γ residual sai −3,69 (IC −4,26 a −3,08). A proposta para o deslocamento do nível é γ = 0. O γ = 2 em uso não é alterado por este diagnóstico. Esses números são estimativa sobre o arquivo publicado, não uma carga nova.

## 5f. Força do time por temporada

`team_effect.py` pergunta se o residual do score mundo, depois do controle da seção 5e, vem da força do time de origem e de destino. A força é o saldo de gols por jogo, padronizado dentro da liga-temporada. O saldo existe em toda partida encerrada. O xG falta no Brasil em 2022 e é ralo na Série B em 2023–24; entra só como sensibilidade. Não há Elo no banco.

A correlação dentro da liga, no `data.json` de 31/12/2026 13:33 UTC, é 0,45 entre a força do time e o score da liga, e 0,37 com o score mundo (11.371 jogadores-temporada com 450+ min). Na Série B a correlação é menor (0,24 e 0,21).

No mesmo arquivo, o residual mundo sem controle de time é −3,75 (IC −4,30 a −3,19). Controlando a diferença em diferenças da força do time, o residual vai a −5,59 (IC −6,38 a −4,76). A fração explicada é −0,49 (IC −0,66 a −0,33): o time não explica o residual; controlá-lo aumenta o vão. Quem sobe da Série B sai de time forte (z 0,80) e chega a time fraco na Série A (z −0,72). O score mundo sobe mesmo assim. Entre ligas europeias o residual sem time já cruza zero, e a fração não se lê. O placebo com falsos trocadores deixa o γ ajustado em −0,05, com intervalo cruzando zero.

Isto é estimativa sobre o arquivo publicado e os `m/<id>.json`. Não altera o score nem `league_shift_gamma`. A força do time acompanha o score dentro da liga, mas não fecha o residual de quem troca entre Série A e Série B. O mundo continua secundário.

## 5g. Modelo conjunto

`joint_model.py` estima, no score mundo da temporada em σ, a habilidade encolhida do jogador, o efeito da liga pelos trocadores, o efeito do time-temporada relativo à liga e encolhido para zero, e uma curva de idade quadrática por função. A ponte Brasil↔Europa usa o prior da Opta com peso fraco. Nada disso entra no score publicado.

No `data.json` de 31/12/2026 13:33 UTC, a previsão de t+1 ajustada até t, na mesma amostra de 5.892 pares, fica assim na escala 0–100: liga 0,444 na régua atual e 0,441 no modelo; país 0,540 e 0,487. O ganho de liga é +0,004 em σ, com IC de −0,015 a +0,020. O país piora 0,045, com IC de −0,060 a −0,029. Quem troca de liga melhora; quem fica piora. O vão Série A menos Série B sai 0,63 σ (IC 0,53 a 0,65), contra 0,32 do prior Opta com γ = 2. O modelo conjunto não substitui as réguas do site.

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
- **Seleção de quem troca de liga:** quem sai do Brasil costuma ter feito uma temporada acima do normal, e a queda no ano seguinte pode ser volta à média e não liga mais difícil. O grupo de controle da seção 5e desconta essa volta na média dos pareados. Os pares Brasil↔Europa continuam pequenos. A idade já é descontada; o n0 maior dá mais peso ao prior da Opta.
- **Começo dos dados:** em 2022 o nível usa uma temporada só, porque os dados começam nesse ano.
- **Função por jogo:** nos jogos em que o jogador entrou do banco, a escalação não diz a casa, então eles contam na função principal.

## Onde mexer

| O quê | Onde |
|---|---|
| Métricas e tratamento | `db/migrations/031_score_points.sql` (definição atual de `mart.player_metric`) |
| Nível da liga | `src/moneyball/calibrate.py` |
| Gols misturados com xG | `src/moneyball/xgblend.py` |
| Pesos e testes de métricas | `src/moneyball/weights.py` |
| Score por função | `src/moneyball/roles_split.py` |
| Nível (histórico) | `src/moneyball/level.py` |
| Copa no nível | `src/moneyball/cup.py`, `etl.setting` `cup_weight_fixed` |
| Checagens | `src/moneyball/predict.py`, `level.py`, `league_effect.py`, `value.py` → `mart.predictive_check` |
| Efeito de liga com controle | `src/moneyball/league_effect.py` → `predictive` `efeito_liga_controle`; proposta em `league_shift_gamma_hat` |
| Força do time por temporada | `src/moneyball/team_effect.py` → `predictive` `forca_time_temporada`; diagnóstico, sem alterar score nem γ |
| Modelo conjunto | `src/moneyball/joint_model.py` → `predictive` `modelo_conjunto`; diagnóstico, sem alterar score nem γ |
| Chaves de configuração | `etl.setting`: `score_method`, `min_minutes`, `score_min_minutes`, `role_blend`, `level_fit` (resultado do ajuste do nível), `level_scale_attack`, `level_scale_other`, `movers_prior`, `goals_xg_share`, `league_shift_gamma`, `league_shift_gamma_hat` (proposta, não usada no nível), `adv_test` (resultado do teste da PitchAPI) |
