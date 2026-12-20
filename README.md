# Análise de jogadores (Moneyball com dados reais)

Coleta estatísticas de jogadores da API-Football, grava num Postgres (Neon) e calcula métricas por 90 minutos e percentis por posição. É a versão "mundo real" da seção Moneyball do FM23 Positioning Viewer.

A carga é feita pelo próprio código (upserts em Python com psycopg), sem passo manual.

## Configuração (uma vez)

1. **DATABASE_URL (Neon).** Em console.neon.tech, abra o projeto **Analise-Jogadores** e clique em **Connect**. Escolha o branch `production`, o banco `neondb` e o papel dono. Deixe **Connection pooling** ligado (host com `-pooler`) e copie a string.
2. **APIFOOTBALL_KEY.** Crie a conta grátis em dashboard.api-football.com/register e confirme o e-mail. A chave fica em **Account → My Access**.
3. **GitHub.** Em *Settings → Secrets and variables → Actions → New repository secret*, crie `DATABASE_URL` e `APIFOOTBALL_KEY` com os valores acima. Em *Settings → Pages → Build and deployment → Source*, escolha **GitHub Actions**.
4. Em *Actions → ingest → Run workflow*, rode a primeira carga.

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

`site/` é uma página estática (HTML + JS, sem build) que lê `site/data.json`, gerado do banco por `python -m moneyball export`. Mostra:

- KPIs da competição e do grupo;
- dispersão com eixos escolhidos. Com salário carregado, o eixo de custo ganha a linha do esperado e marca barganhas;
- radar de percentis comparando até 3 jogadores;
- busca de jogadores parecidos;
- ranking ordenável com as células coloridas pelo percentil.

Para ver no seu computador: `python -m moneyball serve` e abra http://localhost:8000. O comando exporta e fecha a conexão com o banco antes de servir, para o Neon poder suspender.

### Perfil do jogador

Aba **Perfil do jogador** (link direto: `#perfil-<id>`): cabeçalho com time, idade, altura, peso, minutos, nota, gols e assistências; radar e barras de **skills**; tabela de métricas com o percentil na liga e o ajustado; e jogadores parecidos em todas as ligas.

- **Skills** (`mart.skill_def` + `mart.skill_metric`): Finalização, Criação, Passe, Drible, Defesa, Duelos e Disciplina para jogador de linha; Defesas e Gols evitados para goleiro. Cada skill é a média ponderada dos percentis das suas métricas.
- **Nível da competição** (`mart.competition_strength`): a produção de cada liga é levada à escala da referência antes do percentil, que passa a ser calculado com todas as ligas da temporada juntas. Por 90: × nível (ou ÷ quando menos é melhor); taxas: × √nível; nota: 6 + (nota − 6) × nível. Série A = 1,00 (Opta Power Rankings, ago/2026: 80,1 pontos); Série B = 0,85, **estimativa**, porque a Opta não publica a Série B. Para mudar: `UPDATE mart.competition_strength SET strength = 0.8 WHERE external_id = '72';`
- O radar mostra o ajustado (cheio) e o da própria liga (tracejado). Um botão troca para só a própria liga.

### Agendado (GitHub Actions)

`.github/workflows/ingest.yml` roda os testes e depois a carga todo dia às 06:37 (Brasília), e também pelo botão *Run workflow*. Cadastre em *Settings → Secrets and variables → Actions*:

| Secret | Valor |
|---|---|
| `DATABASE_URL` | connection string do Neon (de preferência o host `-pooler`, com `sslmode=require`) |
| `APIFOOTBALL_KEY` | chave da API-Football |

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
  external_id }o--|| player : "id por fonte"
  api_response ||--o{ player_season_stats : "origem (raw_id)"
```

| Schema | O que guarda |
|---|---|
| `raw` | `api_response`: cada resposta da API em JSONB, com hash para não gravar duas vezes. Dá para reprocessar sem gastar cota. |
| `core` | Entidades com **id interno** (`competition`, `season`, `team`, `player`) e `external_id`, que liga o id de cada fonte (API-Football, Capology, Transfermarkt) ao id interno. Fatos: `player_season_stats` (grão jogador × time × competição × temporada), `player_wage`, `player_market_value`, `player_contract`, `player_role`. |
| `mart` (cobertura) | `team_coverage`: minutos somados por time contra a mediana da liga. Time bem abaixo de 100% provavelmente teve jogadores cortados pelo limite de páginas do plano. |
| `etl` | `load_run` (cada execução: status, requisições, linhas, erro) e `setting` (parâmetros das views). |
| `mart` (skills) | `competition_strength`/`competition_level` (nível da liga), `skill_def`/`skill_metric`, `player_metric_adj` (percentil ajustado entre ligas) e `player_skill`. |
| `mart` | Views: `player_season` (soma os times de quem trocou de clube, nota ponderada por minutos), `player_group`, `player_metric` (formato longo, uma linha por métrica) e `player_percentile`. `metric_def` é o catálogo de métricas, com rótulo e sentido. |

### Decisões

- **Mart materializado.** As etapas do `mart` (temporada, grupo, métricas, percentis, ajustado, score e skills) são views materializadas com índice, recalculadas por `mart.refresh()` ao fim de cada carga e antes de cada exportação. Depois de mudar pesos, nível de liga, perfis manuais ou `etl.setting` à mão, rode `python -m moneyball refresh` (ou `SELECT mart.refresh();`).

- **Id interno + mapa por fonte.** O id da API-Football não vira chave: quando entrarem salários (Capology) e valores (Transfermarkt), cada fonte só ganha linhas em `core.external_id`.
- **Upsert idempotente.** Rodar a mesma carga de novo não duplica nada. Cada página é uma transação: se uma falha, as anteriores ficam.
- **Campos nulos não apagam dados.** Na atualização de jogador/time, `COALESCE(novo, atual)`.
- **Percentil só no grupo de comparação.** Mesma competição, temporada e posição, com pelo menos `min_minutes` (450). Taxas (%) só valem com `min_attempts` (5) tentativas. Mudar: `UPDATE etl.setting SET value = '600' WHERE key = 'min_minutes';`
- **Posição.** A API só diz Goalkeeper/Defender/Midfielder/Attacker. Para separar volante de meia, ou lateral de zagueiro, marque o perfil em `core.player_role`; ele passa a valer como grupo de comparação.
- **`passes.accuracy`.** Guardado cru em `passes_accuracy_raw` e fora das métricas até confirmar o que a fonte manda nesse campo (contagem ou %).

## Testes

```bash
pytest                                                    # unitários
TEST_DATABASE_URL=postgresql://... pytest                 # + ponta a ponta num Postgres
```

Os testes de ponta a ponta **apagam os schemas** do banco apontado. Use um Postgres local ou um branch de teste do Neon, nunca o de produção. Os dados de teste (`tests/fake_api.py`) são inventados, no formato da API.

## Próximos passos

1. Salários do Capology por CSV em `core.player_wage` (com faixa e `verified`).
2. Posse por jogo (`/fixtures/statistics`) para ajustar desarmes e interceptações pela posse do time.

Antes de publicar dados num site público, confira os termos da API: muitas proíbem republicar os dados brutos.
