-- Transferências (para o custo da contratação no perfil).
--
-- Duas fontes: a base aberta da Transfermarkt (transfers.csv.gz, até 07/2026; valor pago em euro, 0 para
-- livre/empréstimo/volta de empréstimo, vazio quando não divulgado) e o /transfers da API-Football (janelas
-- recentes; "type" traz o valor quando divulgado, ou Free / Loan / N/A). market.py e pipeline.py gravam aqui.
-- kind: 'compra' (valor pago > 0), 'sem custo' (livre ou empréstimo sem taxa), 'emprestimo' (API: Loan),
-- 'nao divulgado'.
CREATE TABLE core.transfer (
  source        text NOT NULL CHECK (source IN ('transfermarkt', 'api_football')),
  player_id     int  NOT NULL,
  transfer_date date NOT NULL,
  from_club     text,
  to_club       text NOT NULL,
  to_team_id    int,                -- time nosso, quando a fonte dá o id (API-Football)
  fee_eur       bigint,
  kind          text NOT NULL,
  PRIMARY KEY (source, player_id, transfer_date, to_club)
);
CREATE INDEX ON core.transfer (player_id);

-- a contratação que trouxe o jogador ao time da temporada (value.py)
ALTER TABLE mart.player_value
  ADD COLUMN buy_fee_eur bigint,
  ADD COLUMN buy_date    date,
  ADD COLUMN buy_from    text,
  ADD COLUMN buy_kind    text,
  ADD COLUMN buy_source  text;

INSERT INTO etl.setting (key, value, note) VALUES
  ('transfers_fetched_at', '', 'última busca do /transfers da API-Football (refeita a cada 7 dias)')
ON CONFLICT (key) DO NOTHING;
