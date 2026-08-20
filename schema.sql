-- Created automatically by sync.py; here for reference.
CREATE TABLE IF NOT EXISTS role_evaluation_fonciere_qc (
    id               bigserial PRIMARY KEY,
    municipalite     text,   -- RLM01A
    annee_role       text,   -- RLM02A
    matricule        text,   -- RL0104A + RL0104B + RL0104C
    nom_rue          text,   -- RL0101Gx
    valeur_terrain              numeric,  -- RL0402A
    valeur_batiment             numeric,  -- RL0403A
    valeur_immeuble             numeric,  -- RL0404A (= terrain + bâtiment)
    valeur_immeuble_anterieure  numeric,  -- RL0405A
    data             jsonb   -- every leaf tag of the évaluation unit, verbatim
);
CREATE INDEX IF NOT EXISTS role_qc_matricule_idx    ON role_evaluation_fonciere_qc (matricule);
CREATE INDEX IF NOT EXISTS role_qc_municipalite_idx ON role_evaluation_fonciere_qc (municipalite);
ALTER TABLE role_evaluation_fonciere_qc ENABLE ROW LEVEL SECURITY;

-- Everything the MEFQ schema carries is in `data`. Query raw tags directly, e.g.:
--   SELECT matricule, data->>'RL0402A' AS valeur_terrain_brut
--     FROM role_evaluation_fonciere_qc WHERE municipalite = '66023';
