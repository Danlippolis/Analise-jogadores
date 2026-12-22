#!/usr/bin/env bash
# Cópia do banco guardada numa release do próprio repositório, criptografada (AES-256, senha no secret
# DB_BACKUP_KEY). O banco roda dentro do GitHub Actions: cada rodada restaura a cópia mais recente, trabalha e
# salva uma nova. Ficam as DB_BACKUP_KEEP cópias mais recentes.
#
#   scripts/dbbackup.sh restore   # restaura a mais recente; sem cópia nenhuma, sai com restored=none (base nova)
#   scripts/dbbackup.sh save      # salva uma cópia nova (não salva banco vazio)
#
# Precisa de: DATABASE_URL, DB_BACKUP_KEY, GITHUB_REPOSITORY, GH_TOKEN, docker (pg_dump/pg_restore da imagem
# do Postgres, a mesma versão do serviço), gpg e gh.
set -euo pipefail

TAG="${DB_BACKUP_TAG:-db-backup}"
KEEP="${DB_BACKUP_KEEP:-5}"
PG_IMAGE="${PG_IMAGE:-postgres:16}"
WORK="${RUNNER_TEMP:-/tmp}/dbbackup"
OUT="${GITHUB_OUTPUT:-/dev/null}"
: "${DATABASE_URL:?}" "${DB_BACKUP_KEY:?falta o secret DB_BACKUP_KEY}" "${GITHUB_REPOSITORY:?}"
mkdir -p "$WORK"

if [ -n "${PG_BIN:-}" ]; then pg() { "$PG_BIN/$1" "${@:2}"; }   # teste local: ferramentas do Postgres instalado
else pg() { docker run -i --rm --network host "$PG_IMAGE" "$@"; }
fi
assets() {  # nomes das cópias na release, da mais antiga para a mais recente
  jq -r '.assets[].name' "$WORK/release.json" | grep -E '^db-[0-9]{14}-[0-9]+\.dump\.gpg$' | sort || true
}
release() {  # 0 = existe (grava release.json), 1 = não existe; qualquer outro erro derruba o script
  if gh api "repos/$GITHUB_REPOSITORY/releases/tags/$TAG" > "$WORK/release.json" 2> "$WORK/err"; then return 0; fi
  if grep -q "Not Found" "$WORK/err"; then return 1; fi
  cat "$WORK/err" >&2; exit 1
}

case "${1:-}" in
  restore)
    if ! release; then
      echo "restored=none" >> "$OUT"; echo "Nenhuma cópia do banco: começa uma base nova"; exit 0
    fi
    name="$(assets | tail -1)"
    if [ -z "$name" ]; then
      echo "restored=none" >> "$OUT"; echo "Nenhuma cópia do banco: começa uma base nova"; exit 0
    fi
    gh release download "$TAG" -R "$GITHUB_REPOSITORY" -p "$name" -D "$WORK" --clobber
    gpg --batch --yes --quiet --pinentry-mode loopback --passphrase-fd 3 -d "$WORK/$name" 3<<< "$DB_BACKUP_KEY" \
      | pg pg_restore --no-owner --no-privileges --exit-on-error -d "$DATABASE_URL"
    echo "restored=$name" >> "$OUT"
    echo "Banco restaurado de $name"
    ;;
  save)
    n="$(pg psql "$DATABASE_URL" -Atc "SELECT count(*) FROM core.player_season_stats" 2>/dev/null || echo 0)"
    if [ "${n:-0}" -eq 0 ]; then echo "::warning::Banco vazio: a cópia não foi salva"; exit 0; fi
    name="db-$(date -u +%Y%m%d%H%M%S)-${GITHUB_RUN_ID:-0}.dump.gpg"
    pg pg_dump -Fc -Z 9 "$DATABASE_URL" \
      | gpg --batch --yes --quiet --pinentry-mode loopback --passphrase-fd 3 --symmetric --cipher-algo AES256 \
            --compress-algo none -o "$WORK/$name" 3<<< "$DB_BACKUP_KEY"
    if ! release; then
      gh release create "$TAG" -R "$GITHUB_REPOSITORY" --prerelease --title "Cópia do banco (criptografada)" \
        --notes "Cópias do banco usadas pelo workflow ingest. Criptografadas: só abrem com o secret DB_BACKUP_KEY."
      release
    fi
    gh release upload "$TAG" "$WORK/$name" -R "$GITHUB_REPOSITORY"
    release
    assets | head -n "-$KEEP" | while read -r old; do gh release delete-asset "$TAG" "$old" -R "$GITHUB_REPOSITORY" -y; done
    echo "Cópia salva: $name ($(du -h "$WORK/$name" | cut -f1), $n linhas de temporada)"
    ;;
  *) echo "uso: $0 restore|save" >&2; exit 2 ;;
esac
