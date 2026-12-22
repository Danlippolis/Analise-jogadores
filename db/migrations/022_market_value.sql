-- Valor de mercado (Transfermarkt, base aberta CC0 de dcaribou/transfermarkt-datasets) e câmbio do euro.
--
-- O jogador da Transfermarkt é casado com o nosso pela data de nascimento e pelo nome (market.py) e o
-- vínculo fica em core.external_id (source 'transfermarkt'). core.market_value guarda o histórico de
-- valores só dos jogadores casados. core.fx_rate guarda o PTAX de venda do euro (Banco Central) para
-- mostrar os valores em reais.
--
-- mart.player_value: para cada jogador-competição-temporada, o valor de mercado no fim da temporada e o
-- "valor pela produção": quanto valem, no mercado, jogadores da mesma função com o mesmo score mundo e a
-- mesma idade (regressão por função em value.py). A razão entre os dois diz se ele custa menos ou mais do
-- que produz.

CREATE TABLE core.market_value (
  tm_player_id bigint NOT NULL,
  value_date   date   NOT NULL,
  value_eur    bigint NOT NULL CHECK (value_eur >= 0),
  club_name    text,
  comp_code    text,
  PRIMARY KEY (tm_player_id, value_date)
);

CREATE TABLE core.fx_rate (
  currency  text NOT NULL,
  rate_date date NOT NULL,
  brl       numeric(10, 4) NOT NULL,
  PRIMARY KEY (currency, rate_date)
);

CREATE TABLE mart.player_value (
  player_id      int  NOT NULL,
  competition_id int  NOT NULL,
  season         int  NOT NULL,
  value_eur      bigint,
  value_date     date,
  fair_eur       bigint,             -- pelo mercado da própria liga (mesma função, score mundo e idade)
  fair_world_eur bigint,             -- pelo mercado de todas as ligas carregadas
  ratio          real,               -- fair_eur / value_eur: acima de 1, custa menos do que produz
  age            real,
  PRIMARY KEY (player_id, competition_id, season)
);

CREATE TABLE mart.value_model (
  position_group text NOT NULL,
  kind           text NOT NULL CHECK (kind IN ('liga', 'mundo')),
  n              int  NOT NULL,
  r2             real NOT NULL,
  coef           jsonb NOT NULL,     -- {"a", "score", "age", "age2", "sd", "league": {competition_id: desvio}}
  computed_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (position_group, kind)
);

INSERT INTO etl.setting (key, value, note) VALUES
  ('tm_base_url', 'https://pub-e682421888d945d684bcae8890b0ec20.r2.dev/data/',
   'endereço dos CSVs da base aberta da Transfermarkt (players.csv.gz e player_valuations.csv.gz)'),
  ('tm_etag', '', 'versão dos CSVs já carregada (para não baixar de novo sem mudança)'),
  ('value_min_minutes', '900', 'minutos na temporada para entrar no ajuste do valor pela produção')
ON CONFLICT (key) DO NOTHING;
