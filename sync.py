#!/usr/bin/env python3
"""Sync the Québec property-assessment roll (open data) into Supabase.

Downloads donneesouvertes.affmunqc.net's Roles_Donnees_Ouvertes_<year>.zip only
when it has changed, unzips its per-municipality XML files, flattens each
évaluation unit and loads them into a Supabase table.

Change detection: a HEAD request compares ETag / Last-Modified / Content-Length
against the state stored in `dataset_sync_state`. If the server exposes none of
those, the file is downloaded and compared by SHA-256.

Load: rows go into a staging table via COPY, then the staging table is swapped
in atomically, so readers never see a half-loaded table.

Required env:
  SUPABASE_DB_URL   Postgres URI (Supabase *session pooler*, port 5432).

Optional env:
  ROLE_ZIP_URL      default https://donneesouvertes.affmunqc.net/role/Roles_Donnees_Ouvertes_2026.zip
  TARGET_TABLE      default role_evaluation_fonciere_qc
  MUNI_FILTER       comma-separated municipality codes to keep (e.g. "66023" for
                    Montréal); default empty = load everything.
  FORCE_SYNC        "true" to reload even if the file is unchanged.
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import sys
import tempfile
import zipfile

import psycopg
import requests
from psycopg import sql

import roleqc

ZIP_URL = os.environ.get(
    "ROLE_ZIP_URL",
    "https://donneesouvertes.affmunqc.net/role/Roles_Donnees_Ouvertes_2026.zip",
)
TARGET_TABLE = os.environ.get("TARGET_TABLE", "role_evaluation_fonciere_qc")
STATE_TABLE = "dataset_sync_state"
DATASET_ID = os.environ.get("DATASET_ID", "roles-qc-role")
MUNI_FILTER = {c.strip() for c in os.environ.get("MUNI_FILTER", "").split(",") if c.strip()}
FORCE = os.environ.get("FORCE_SYNC", "").lower() in ("1", "true", "yes")
HTTP_TIMEOUT = 120
COPY_BATCH = 5000

COLUMNS = ["municipalite", "annee_role", "matricule", "nom_rue",
           "valeur_terrain", "valeur_batiment", "valeur_immeuble",
           "valeur_immeuble_anterieure", "data"]


def log(msg: str) -> None:
    print(msg, flush=True)


def _code_from_name(member: str) -> str | None:
    """'…/RLNR971_2026.xml' -> 'NR971' (the RLM01A municipality code)."""
    m = re.match(r"RL(.+?)_\d{4}\.xml$", os.path.basename(member), re.IGNORECASE)
    return m.group(1) if m else None


def head_signature() -> dict:
    try:
        resp = requests.head(ZIP_URL, timeout=HTTP_TIMEOUT, allow_redirects=True)
        resp.raise_for_status()
        h = resp.headers
        return {
            "etag": h.get("ETag"),
            "last_modified": h.get("Last-Modified"),
            "content_length": h.get("Content-Length"),
        }
    except Exception as exc:  # noqa: BLE001 - HEAD may be unsupported
        log(f"  HEAD not usable ({exc}); will rely on SHA-256.")
        return {}


def download_zip() -> tuple[str, str, int]:
    digest = hashlib.sha256()
    fd, path = tempfile.mkstemp(suffix=".zip")
    size = 0
    with os.fdopen(fd, "wb") as out, requests.get(ZIP_URL, stream=True, timeout=HTTP_TIMEOUT) as r:
        r.raise_for_status()
        for chunk in r.iter_content(chunk_size=1 << 20):
            out.write(chunk)
            digest.update(chunk)
            size += len(chunk)
    return path, digest.hexdigest(), size


def ensure_state_table(conn) -> None:
    conn.execute(
        sql.SQL(
            """
            CREATE TABLE IF NOT EXISTS {} (
                dataset_id     text PRIMARY KEY,
                etag           text,
                last_modified  text,
                content_length text,
                file_sha256    text,
                row_count      bigint,
                synced_at      timestamptz NOT NULL DEFAULT now()
            )
            """
        ).format(sql.Identifier(STATE_TABLE))
    )
    # The state table may already exist from a sibling sync with fewer columns
    # (all these projects share one Supabase DB). Add what we need, idempotently.
    for col in ("etag text", "last_modified text", "content_length text",
                "file_sha256 text", "row_count bigint"):
        conn.execute(
            sql.SQL("ALTER TABLE {} ADD COLUMN IF NOT EXISTS " + col).format(sql.Identifier(STATE_TABLE))
        )
    conn.execute(sql.SQL("ALTER TABLE {} ENABLE ROW LEVEL SECURITY").format(sql.Identifier(STATE_TABLE)))
    conn.commit()


def get_state(conn) -> dict | None:
    row = conn.execute(
        sql.SQL("SELECT etag, last_modified, content_length, file_sha256 FROM {} WHERE dataset_id = %s")
        .format(sql.Identifier(STATE_TABLE)),
        (DATASET_ID,),
    ).fetchone()
    if not row:
        return None
    return {"etag": row[0], "last_modified": row[1], "content_length": row[2], "file_sha256": row[3]}


def save_state(conn, sig, sha256, row_count) -> None:
    conn.execute(
        sql.SQL(
            """
            INSERT INTO {} (dataset_id, etag, last_modified, content_length, file_sha256, row_count, synced_at)
            VALUES (%s, %s, %s, %s, %s, %s, now())
            ON CONFLICT (dataset_id) DO UPDATE SET
              etag = EXCLUDED.etag, last_modified = EXCLUDED.last_modified,
              content_length = EXCLUDED.content_length, file_sha256 = EXCLUDED.file_sha256,
              row_count = EXCLUDED.row_count, synced_at = now()
            """
        ).format(sql.Identifier(STATE_TABLE)),
        (DATASET_ID, sig.get("etag"), sig.get("last_modified"), sig.get("content_length"), sha256, row_count),
    )
    conn.commit()


def table_exists(conn, name) -> bool:
    return conn.execute(
        "SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name=%s",
        (name,),
    ).fetchone() is not None


def signature_matches(state: dict | None, sig: dict) -> bool:
    if not state or not sig:
        return False
    if sig.get("etag") and state.get("etag"):
        return sig["etag"] == state["etag"]
    lm = sig.get("last_modified") and state.get("last_modified") and sig["last_modified"] == state["last_modified"]
    cl = sig.get("content_length") and state.get("content_length") and sig["content_length"] == state["content_length"]
    return bool(lm and cl)


def create_staging(conn, staging) -> None:
    conn.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(sql.Identifier(staging)))
    conn.execute(
        sql.SQL(
            """
            CREATE TABLE {} (
                id            bigserial PRIMARY KEY,
                municipalite  text,
                annee_role    text,
                matricule     text,
                nom_rue       text,
                valeur_terrain              numeric,
                valeur_batiment             numeric,
                valeur_immeuble             numeric,
                valeur_immeuble_anterieure  numeric,
                data          jsonb
            )
            """
        ).format(sql.Identifier(staging))
    )


def load_zip_into_staging(conn, zip_path, staging) -> int:
    import json
    copy_stmt = sql.SQL("COPY {} ({}) FROM STDIN").format(
        sql.Identifier(staging),
        sql.SQL(", ").join(sql.Identifier(c) for c in COLUMNS),
    )
    count = 0
    with zipfile.ZipFile(zip_path) as zf:
        members = [m for m in zf.namelist() if m.lower().endswith(".xml")]
        if MUNI_FILTER:
            # Files are named RL<code>_<year>.xml; skip whole files up front so a
            # single-municipality load doesn't parse all of Québec.
            members = [m for m in members if _code_from_name(m) in MUNI_FILTER or _code_from_name(m) is None]
        log(f"  {len(members)} XML files to process"
            f"{' (filtered)' if MUNI_FILTER else ''}.")
        with conn.cursor() as cur, cur.copy(copy_stmt) as copy:
            for member in members:
                with zf.open(member) as fh:
                    for header, leaves in roleqc.iter_units(fh):
                        row = roleqc.unit_to_row(header, leaves)
                        if MUNI_FILTER and row["municipalite"] not in MUNI_FILTER:
                            continue
                        copy.write_row([
                            row["municipalite"], row["annee_role"], row["matricule"],
                            row["nom_rue"], row["valeur_terrain"], row["valeur_batiment"],
                            row["valeur_immeuble"], row["valeur_immeuble_anterieure"],
                            json.dumps(row["data"], ensure_ascii=False),
                        ])
                        count += 1
                        if count % 100000 == 0:
                            log(f"  ... {count} units loaded")
    return count


def swap_in(conn, staging) -> None:
    old = f"{TARGET_TABLE}_old"
    conn.execute(sql.SQL("CREATE INDEX ON {} (matricule)").format(sql.Identifier(staging)))
    conn.execute(sql.SQL("CREATE INDEX ON {} (municipalite)").format(sql.Identifier(staging)))
    conn.execute(sql.SQL("ALTER TABLE {} ENABLE ROW LEVEL SECURITY").format(sql.Identifier(staging)))
    conn.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(sql.Identifier(old)))
    conn.execute(sql.SQL("ALTER TABLE IF EXISTS {} RENAME TO {}").format(
        sql.Identifier(TARGET_TABLE), sql.Identifier(old)))
    conn.execute(sql.SQL("ALTER TABLE {} RENAME TO {}").format(
        sql.Identifier(staging), sql.Identifier(TARGET_TABLE)))
    conn.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(sql.Identifier(old)))
    conn.commit()
    conn.execute(sql.SQL("ANALYZE {}").format(sql.Identifier(TARGET_TABLE)))
    conn.commit()


def main() -> int:
    db_url = os.environ.get("SUPABASE_DB_URL")
    if not db_url:
        log("ERROR: SUPABASE_DB_URL is not set."); return 1

    log(f"Checking {ZIP_URL} ...")
    sig = head_signature()
    if sig:
        log(f"  ETag={sig.get('etag')} Last-Modified={sig.get('last_modified')} "
            f"Content-Length={sig.get('content_length')}")

    with psycopg.connect(db_url) as conn:
        ensure_state_table(conn)
        state = get_state(conn)
        exists = table_exists(conn, TARGET_TABLE)

        if exists and not FORCE and signature_matches(state, sig):
            log("No change detected (HTTP signature matches). Nothing to do."); return 0

        log("Downloading ZIP ...")
        zip_path, sha256, size = download_zip()
        try:
            log(f"  downloaded {size / (1<<20):.1f} MiB, sha256={sha256[:16]}...")
            if exists and not FORCE and state and state.get("file_sha256") == sha256:
                log("File content unchanged (same SHA-256). Updating state only.")
                save_state(conn, sig, sha256, None); return 0

            staging = f"{TARGET_TABLE}_staging"
            create_staging(conn, staging)
            log("Loading units into staging ...")
            count = load_zip_into_staging(conn, zip_path, staging)
            conn.commit()
            log(f"  {count} units. Swapping into '{TARGET_TABLE}' ...")
            swap_in(conn, staging)
            save_state(conn, sig, sha256, count)
            log(f"Done: '{TARGET_TABLE}' now has {count} rows.")
        finally:
            os.unlink(zip_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
