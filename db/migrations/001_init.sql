-- Moneyball (mundo real): modelo inicial.
--
-- Camadas
--   raw  : resposta da API como veio (JSONB), para reprocessar sem gastar cota.
--   core : entidades e fatos normalizados, com id interno próprio e mapa de ids por fonte.
--   etl  : controle das cargas.
--   mart : visões prontas para análise (por 90 minutos e percentis), definidas em 002_mart.sql.
--
-- Chaves: cada entidade tem um id interno (identity). O id de cada fonte externa fica em
-- core.external_id, para juntar API-Football, Capology, Transfermarkt etc. no mesmo jogador.

CREATE SCHEMA IF NOT EXISTS raw;
CREATE SCHEMA IF NOT EXISTS core;
CREATE SCHEMA IF NOT EXISTS etl;
CREATE SCHEMA IF NOT EXISTS mart;

-- ---------- controle ----------

CREATE TABLE etl.load_run (
  run_id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  job           text        NOT NULL,              -- ex.: 'api_football.players'
  params        jsonb       NOT NULL DEFAULT '{}',
  started_at    timestamptz NOT NULL DEFAULT now(),
  finished_at   timestamptz,
  status        text        NOT NULL DEFAULT 'running' CHECK (status IN ('running', 'ok', 'failed')),
  requests_used int         NOT NULL DEFAULT 0,
  rows_upserted int         NOT NULL DEFAULT 0,
  error         text
);

-- ---------- raw ----------

CREATE TABLE raw.api_response (
  raw_id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  source       text        NOT NULL,               -- 'api_football'
  endpoint     text        NOT NULL,               -- 'players', 'leagues'
  params       jsonb       NOT NULL,
  page         int,
  payload      jsonb       NOT NULL,
  payload_hash text        NOT NULL,               -- sha256 do JSON canônico: a mesma resposta não é gravada duas vezes
  fetched_at   timestamptz NOT NULL DEFAULT now(),
  run_id       bigint      REFERENCES etl.load_run (run_id),
  UNIQUE (source, endpoint, payload_hash)
);
CREATE INDEX api_response_lookup ON raw.api_response (source, endpoint, fetched_at DESC);

-- ---------- core: dimensões ----------

CREATE TABLE core.competition (
  competition_id int GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  name           text NOT NULL,
  country        text,
  kind           text,                             -- 'League' | 'Cup'
  logo_url       text,
  updated_at     timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE core.season (
  competition_id int  NOT NULL REFERENCES core.competition,
  season         int  NOT NULL,                    -- ano de início (Brasileirão: o próprio ano)
  start_date     date,
  end_date       date,
  is_current     boolean,
  PRIMARY KEY (competition_id, season)
);

CREATE TABLE core.team (
  team_id    int GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  name       text NOT NULL,
  country    text,
  logo_url   text,
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE core.player (
  player_id      int GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  name           text NOT NULL,
  first_name     text,
  last_name      text,
  birth_date     date,
  birth_place    text,
  birth_country  text,
  nationality    text,
  height_cm      smallint CHECK (height_cm BETWEEN 140 AND 220),
  weight_kg      smallint CHECK (weight_kg BETWEEN 40 AND 130),
  photo_url      text,
  updated_at     timestamptz NOT NULL DEFAULT now()
);

-- Id de cada fonte para cada entidade. Uma linha por (fonte, tipo, id externo).
CREATE TABLE core.external_id (
  source      text NOT NULL,                       -- 'api_football', 'capology', 'transfermarkt'
  entity      text NOT NULL CHECK (entity IN ('competition', 'team', 'player')),
  external_id text NOT NULL,
  internal_id int  NOT NULL,
  PRIMARY KEY (source, entity, external_id),
  UNIQUE (source, entity, internal_id)
);

-- A API só dá 4 posições (Goalkeeper/Defender/Midfielder/Attacker). O perfil fino
-- (volante, lateral, extremo...) é marcado à mão aqui até haver uma fonte com posição detalhada.
CREATE TABLE core.player_role (
  player_id  int  NOT NULL REFERENCES core.player,
  season     int  NOT NULL,
  profile    text NOT NULL CHECK (profile IN ('gk', 'cb', 'fb', 'dm', 'b2b', 'am', 'w', 'st')),
  note       text,
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (player_id, season)
);

-- ---------- core: fatos ----------

-- Grão: jogador × time × competição × temporada (quem troca de time no meio do campeonato tem duas linhas).
CREATE TABLE core.player_season_stats (
  player_id        int  NOT NULL REFERENCES core.player,
  team_id          int  NOT NULL REFERENCES core.team,
  competition_id   int  NOT NULL,
  season           int  NOT NULL,
  source           text NOT NULL DEFAULT 'api_football',
  position         text,                           -- como a fonte manda
  appearances      int,
  lineups          int,
  minutes          int,
  rating           numeric(4, 2),                  -- nota média da fonte
  captain          boolean,
  sub_in           int,
  sub_out          int,
  bench            int,
  shots_total      int,
  shots_on         int,
  goals            int,
  goals_conceded   int,
  assists          int,
  saves            int,
  passes_total     int,
  passes_key       int,
  passes_accuracy_raw int,                         -- semântica a confirmar na fonte: guardado cru, não usado nas taxas
  tackles          int,
  blocks           int,
  interceptions    int,
  duels_total      int,
  duels_won        int,
  dribbles_attempts int,
  dribbles_success int,
  dribbled_past    int,
  fouls_drawn      int,
  fouls_committed  int,
  yellow           int,
  yellow_red       int,
  red              int,
  pen_won          int,
  pen_committed    int,
  pen_scored       int,
  pen_missed       int,
  pen_saved        int,
  raw_id           bigint REFERENCES raw.api_response (raw_id),
  loaded_at        timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (player_id, team_id, competition_id, season, source),
  FOREIGN KEY (competition_id, season) REFERENCES core.season,
  CHECK (minutes IS NULL OR minutes >= 0),
  CHECK (duels_won IS NULL OR duels_total IS NULL OR duels_won <= duels_total),
  CHECK (shots_on IS NULL OR shots_total IS NULL OR shots_on <= shots_total)
);
CREATE INDEX player_season_stats_comp ON core.player_season_stats (competition_id, season);

-- Salário: sempre estimativa (Capology não tem API; carga por CSV). Guarda faixa e se é verificado.
CREATE TABLE core.player_wage (
  player_id     int     NOT NULL REFERENCES core.player,
  season        int     NOT NULL,
  source        text    NOT NULL,                  -- 'capology', 'manual'
  currency      char(3) NOT NULL,                  -- 'EUR', 'BRL'
  annual_gross  numeric(14, 2) NOT NULL CHECK (annual_gross >= 0),
  annual_low    numeric(14, 2),
  annual_high   numeric(14, 2),
  verified      boolean NOT NULL DEFAULT false,
  as_of         date    NOT NULL,
  note          text,
  PRIMARY KEY (player_id, season, source),
  CHECK (annual_low IS NULL OR annual_high IS NULL OR annual_low <= annual_high)
);

-- Valor de mercado: série no tempo, para ver tendência.
CREATE TABLE core.player_market_value (
  player_id  int     NOT NULL REFERENCES core.player,
  as_of      date    NOT NULL,
  source     text    NOT NULL,
  currency   char(3) NOT NULL,
  value      numeric(14, 2) NOT NULL CHECK (value >= 0),
  PRIMARY KEY (player_id, as_of, source)
);

-- Contrato: término e fonte (para "contrato acabando").
CREATE TABLE core.player_contract (
  player_id  int  NOT NULL REFERENCES core.player,
  team_id    int  NOT NULL REFERENCES core.team,
  source     text NOT NULL,
  ends_on    date,
  as_of      date NOT NULL,
  PRIMARY KEY (player_id, team_id, source)
);
