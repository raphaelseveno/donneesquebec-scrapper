# donneesquebec-scrapper — rôle d'évaluation foncière du Québec → Supabase

Sync du **rôle d'évaluation foncière du Québec** publié en données ouvertes
([Données Québec](https://www.donneesquebec.ca/recherche/dataset/roles-d-evaluation-fonciere-du-quebec),
fichier `Roles_Donnees_Ouvertes_<année>.zip` sur `donneesouvertes.affmunqc.net`)
vers une base Supabase (Postgres) — même patron que les syncs Montréal.

C'est la **source officielle et propre** pour les valeurs foncières : aucun
scraping de site protégé, aucune session ni CAPTCHA. Les **noms et adresses des
propriétaires y sont caviardés** — ce jeu ne contient donc pas de données
personnelles.

## Fonctionnement

Un workflow GitHub Actions ([`.github/workflows/sync.yml`](.github/workflows/sync.yml))
exécute [`sync.py`](sync.py) chaque jour :

1. **Détection de changement** — une requête `HEAD` compare `ETag` /
   `Last-Modified` / `Content-Length` du ZIP à l'état stocké dans
   `dataset_sync_state`. Si le serveur n'expose rien d'exploitable, on télécharge
   et on compare par SHA-256.
2. **Rien n'a changé** → on s'arrête sans toucher aux données.
3. **Le fichier a changé** → téléchargement du ZIP, lecture en flux des ~1 140
   fichiers XML (un par municipalité, format ouvert MEFQ), aplatissement de
   chaque unité d'évaluation, chargement dans une table de staging via `COPY`,
   puis **bascule atomique** vers `role_evaluation_fonciere_qc`.

Le premier run crée les tables automatiquement.

## Schéma XML — vérifié

Les noms de tags ont été **confirmés sur un vrai fichier 2026** (`RL.xsd`
VERSION 2.9). Racine `<RL>` ; municipalité `RLM01A`, année `RLM02A` ; chaque
unité est un `<RLUEx>`. Valeurs vérifiées (invariant `RL0402A + RL0403A =
RL0404A` respecté sur toutes les unités testées) :

| Colonne                       | Tag       | Sens                            |
| ----------------------------- | --------- | ------------------------------- |
| `municipalite`                | `RLM01A`  | code municipalité (ex. `NR971`) |
| `annee_role`                  | `RLM02A`  | année de référence              |
| `matricule`                   | `RL0104A/B/C` | matricule (parts concaténées) |
| `nom_rue`                     | `RL0101Gx`| nom de rue                      |
| `valeur_terrain`              | `RL0402A` | valeur du terrain               |
| `valeur_batiment`             | `RL0403A` | valeur du bâtiment              |
| `valeur_immeuble`             | `RL0404A` | valeur de l'immeuble            |
| `valeur_immeuble_anterieure`  | `RL0405A` | valeur au rôle antérieur        |

La colonne `data` (jsonb) contient **tous** les tags de l'unité tels quels
(ex. `data->>'RL0302A'` pour la superficie), donc rien n'est perdu au-delà des
colonnes typées ci-dessus.

## Volume — important

C'est **tout le Québec** : plusieurs millions d'unités, un ZIP potentiellement
lourd. Deux conséquences :

- Sur le forfait gratuit Supabase (~500 Mo), charger tout le Québec peut dépasser
  la limite. Utilise le filtre **`MUNI_FILTER`** pour ne garder que certaines
  municipalités. Le filtre attend les **codes `RLM01A`** (ex. `NR971`), visibles
  dans les noms de fichiers du ZIP (`RL<code>_2026.xml`) ; un fichier non retenu
  est ignoré sans être parsé.
- Le workflow lit les XML **en flux depuis le ZIP** (pas d'extraction disque
  complète) et charge par `COPY`, mais un run « tout le Québec » peut être long.
  Pour de gros volumes récurrents, une machine dédiée est préférable à Actions.

## Setup

1. Secret GitHub `SUPABASE_DB_URL` = URI *Session pooler* de Supabase (port 5432).
2. **Actions → « Sync Québec roll (open data) to Supabase » → Run workflow**.
   Renseigne `muni_filter` (ex. `66023`) pour un premier essai ciblé.

## Configuration (env)

| Variable          | Défaut                                             | Rôle                                   |
| ----------------- | -------------------------------------------------- | -------------------------------------- |
| `SUPABASE_DB_URL` | — (requis)                                         | URI Postgres                           |
| `ROLE_ZIP_URL`    | `…/role/Roles_Donnees_Ouvertes_2026.zip`           | Fichier à suivre (change l'année ici)  |
| `TARGET_TABLE`    | `role_evaluation_fonciere_qc`                      | Table cible                            |
| `MUNI_FILTER`     | *(vide = tout)*                                     | Codes de municipalités à garder        |
| `FORCE_SYNC`      | `false`                                             | Recharger même si inchangé             |

## Tests

```bash
pip install -r requirements.txt pytest
python -m pytest -q
```

Couvrent le parsing en flux (fixture XML synthétique), l'extraction typée +
jsonb, la lecture directe depuis un membre de ZIP, et le parsing des nombres.
Le mappage vers les vrais tags MEFQ reste à figer sur un fichier réel.
