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

## ⚠️ Un point à vérifier sur un vrai fichier

Le code a été écrit **sans accès au fichier** (le proxy de développement ne
pouvait pas atteindre `affmunqc.net`). Le pipeline complet — détection,
téléchargement, décompression en flux, chargement, bascule — est testé et
fonctionnel. Le seul élément à confirmer est le **nom des tags XML** :

- La colonne `data` (jsonb) stocke **tous** les tags de chaque unité *tels
  quels* → aucune donnée n'est perdue, quoi qu'il arrive.
- Les colonnes typées `valeur_terrain` / `valeur_batiment` / `valeur_immeuble`,
  `matricule` et `municipalite` reposent sur des noms de tags **best-effort**
  (voir les constantes `MATRICULE_TAG`, `KNOWN_VALUE_TAGS`, `HEADER_MUNI_TAGS`
  et `UNIT_TAG` dans [`roleqc.py`](roleqc.py), marquées `VERIFY`).

Pour les confirmer : ouvre un XML d'une municipalité du ZIP et le
[guide officiel du format ouvert](https://www.donneesquebec.ca/recherche/dataset/roles-d-evaluation-fonciere-du-quebec/resource/6f2599be-e49d-4b9a-8702-b12ad0f56141),
ajuste les constantes, et relance. Même si tu ne le fais pas, les données brutes
sont déjà exploitables via `data->>'RLxxxx'`.

## Volume — important

C'est **tout le Québec** : plusieurs millions d'unités, un ZIP potentiellement
lourd. Deux conséquences :

- Sur le forfait gratuit Supabase (~500 Mo), charger tout le Québec peut dépasser
  la limite. Utilise le filtre **`MUNI_FILTER`** pour ne garder que ce qui
  t'intéresse — par exemple `66023` pour Montréal (le lien avec ta table
  `unites_evaluation_fonciere` se fait alors par `matricule`).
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
