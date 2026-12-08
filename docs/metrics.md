# Preuve de détection : injection de bugs

| Bug injecté | Détecté | Tests en échec | Remarque |
|---|---|---|---|
| bug-000 : `GET /room` renvoie 202 au lieu de 200 | non | 0 | masqué par la passerelle Next.js (direct : 202, passerelle : 200) |
| création de chambre renvoie 200 au lieu de 201 | non (analyse statique) | 0 | aucun test ne vérifie le code 201 |
| bug-001 : `GET /api/room` renvoie une liste vide | oui | 5 | workflow `bug-injection` #1 : 5 failed, 11 passed, 7 xfailed |

Tests qui détectent bug-001 :

- `test_room_list_returns_rooms` (gold)
- `test_get_room_list_contains_type_and_price` (TC-002-01)
- `test_room_101_is_single_and_available` (TC-006-03)
- `test_create_room_then_visible_in_list` (gold, effet de bord)
- `test_delete_room_succeeds` (gold, effet de bord)

Lecture : la suite détecte les défauts de contenu des réponses, mais pas les défauts de code de
statut masqués par la passerelle. Les 7 tests `xfail` correspondent à 2 défauts distincts
(DEF-001 et DEF-002), pas 3, et restent inchangés avec le bug. Résultat identique en local
et en CI (GitHub Actions, ubuntu-24.04).

## Score de couverture des tests générés

Score calculé sans appel LLM :

`cas générés ayant un fichier de test automatisé / nombre total de cas générés × 100`

| Mesure | Résultat |
|---|---:|
| Cas automatisés | 19 / 34 |
| Score de couverture automatisée | 55,9 % |
| Couverture API | 15 / 15 (100 %) |
| Couverture UI | 4 / 19 (21,1 %) |

Ce score mesure uniquement la présence d'un test automatisé correspondant à un cas. Il ne
mesure ni la justesse sémantique du contenu généré ni la qualité des assertions; ces aspects
nécessitent une référence validée ou une revue humaine.

## Évaluation textuelle rétrospective du LLM

Commande reproductible : `uv run python -m pipeline.evaluate_cases` (aucun appel LLM).
Le rapport généré ajoute une remarque par métrique, la couverture de l'appariement et les
limites d'interprétation, sans appliquer de seuils arbitraires de réussite.
Le candidat est la génération initiale (`61dc67c`); la référence est la version relue par un
humain (`9e7d616`). Les textes comparés comprennent le titre, les préconditions, les actions et
les résultats attendus. L'appariement se fait par ID de cas : 31/34 candidats sont appariés;
3 candidats et 3 références sans ID correspondant sont exclus des scores textuels.

| Métrique | Score |
|---|---:|
| Cas candidats valides selon le schéma | 34 / 34 |
| BLEU-1 | 44,94 |
| BLEU-4 | 23,99 |
| ROUGE-1 F1 (moyenne par cas) | 45,12 |
| ROUGE-2 F1 (moyenne par cas) | 26,69 |
| ROUGE-L F1 (moyenne par cas) | 36,42 |
| chrF (moyenne par cas, bêta 2) | 42,65 |
| Correspondance exacte après normalisation des tokens | 0 / 31 |

BLEU est calculé au niveau du corpus avec la tokenisation mots/ponctuation de NLTK et le
lissage method1. ROUGE est une moyenne macro par cas, sans racinisation; chrF utilise des
n-grammes de caractères de 1 à 6. L'exactitude compare les séquences de tokens après passage
en minuscules. Les scores sont présentés sur une échelle de 0 à 100. Il s'agit d'une comparaison
rétrospective sur une seule génération :
la référence est une sortie du LLM corrigée par une personne, pas une référence indépendante.
Un faible recouvrement ne prouve pas qu'un test est incorrect, et un recouvrement élevé ne prouve
pas qu'il est correct. BERTScore n'est pas calculé; la similarité cosinus BGE-M3 est une
métrique sémantique distincte. Sur les 31 cas appariés, le cosinus moyen mesuré localement avec
BGE-M3 est de 0,7746; ce score dépend du modèle et ne prouve pas la justesse des tests.

## Signaux additionnels calculables

Le même rapport calcule les signaux suivants à partir des exigences, des tests présents, du
JUnit local et des résultats d'injection de défauts structurés dans
`spec/mutation_results.json` :

| Signal | Résultat actuel | Interprétation |
|---|---:|---|
| Exigences avec au moins un cas | 12 / 12 (100 %) | Toutes les exigences sont représentées. |
| Exigences avec au moins un test automatisé | 8 / 12 (66,7 %) | REQ-007, REQ-008, REQ-009 et REQ-011 restent sans automatisation. |
| Cas relus avec un fichier de test | 19 / 34 (55,9 %) | Mesure la présence d'automatisation, pas sa justesse. |
| Tests générés exécutés | 15 réussis, 4 `xfail`, 0 échec inattendu | Les 4 `xfail` correspondent au défaut connu DEF-002. |
| Score d'injection de défauts | 1 / 3 (33,3 %) | Le score porte sur la suite de tests, pas uniquement sur le LLM. |
| Acceptation humaine sans modification majeure | À mesurer | Les 34 décisions sont `pending` dans le fichier de revue. |
| Similarité sémantique | 0,7746 (BGE-M3) | Cosinus moyen sur 31 paires de cas; similarité, pas justesse. |

Pour calculer le taux d'acceptation, mettre à jour `spec/human_acceptance.csv` avec une décision
par cas : `accepted`, `minor_edit`, `major_edit` ou `rejected`. Le taux affiché est
`(accepted + minor_edit) / cas évalués`; les lignes `pending` sont exclues. L'absence de verdict
humain ne doit pas être interprétée comme un rejet.

Pour reproduire le score sémantique, télécharger une fois `bge-m3` avec `ollama pull bge-m3`,
puis lancer `uv run python -m pipeline.evaluate_cases --semantic`. Les textes sont envoyés
uniquement à Ollama sur localhost. Sans `--semantic`, le rapport indique que le score n'a pas
été calculé.

## Reproductibilité

| Vérification | Résultat |
|---|---|
| Deux exports locaux successifs (`make sync`), dossier supprimé entre les deux | 34 fichiers, empreintes identiques |
| Export local (Windows) contre export CI (ubuntu-24.04) | `MOCK-1.json` identique : 89AB77B1…668D |
| Deux runs CI consécutifs sur `main` (statuts des 23 tests, `scripts/compare_runs.py`) | 0 différence |
| Run CI contre exécution locale | à compléter après l'étape 1 |

Limite : le commentaire du LLM n'est pas reproductible (pas de cache en CI), alors que les chiffres du
rapport, l'export et les statuts le sont. Les durées varient d'un run à l'autre et sont exclues de la comparaison.

## Consommation du LLM (journal local `reports/llm_log.jsonl`)

Modèle : `openai/gpt-oss-120b` (Groq, plan gratuit, coût monétaire nul).

| Jour | Appels | Tokens d'entrée | Tokens de sortie |
|---|---|---|---|
| 2026-10-30 | 108 | 164 581 | 77 326 |
| 2026-10-31 | 3 | 8 120 | 1 224 |
| 2026-11-07 | 12 | 28 349 | 10 603 |
| 2026-11-08 | 4 | 8 139 | 1 281 |
| **Total** | **127** | **209 189** | **90 434** |

Durée moyenne par appel : 6,6 s.

Lecture :
- Les chiffres incluent la mise au point (prompts durcis, régénérations avec `--force`) :
  ils mesurent l'effort de développement, pas le coût d'une génération à froid.
- Les tentatives échouées (429, erreurs de format) et les réponses servies par le cache
  ne sont pas journalisées.
- Les appels de la CI (commentaire du rapport) ne sont pas inclus : le journal est local.
- La génération des tests UI est la plus coûteuse par appel, car chaque prompt embarque
  les notes d'interface et les tests de référence.
- La contrainte réelle est le quota de tokens par jour du plan gratuit (200 000), pas le coût.

## LLM consumption (local log `reports/llm_log.jsonl`)

Model: `openai/gpt-oss-120b` (Groq free plan, no monetary cost).

| Day | Real calls | Input tokens | Output tokens |
|---|---|---|---|
| 2026-10-30 | 108 | 164,581 | 77,326 |
| 2026-10-31 | 3 | 8,120 | 1,224 |
| 2026-11-07 | 11 | 28,349 | 10,603 |
| 2026-11-08 | 3 | 8,139 | 1,281 |
| **Total** | **125** | **209,189** | **90,434** |

Plus 2 responses served from the cache (0 tokens). Average duration: 6.7 s per real call.

Reading:
- 86 % of the calls (108 of 125) happened on the first day: case generation, first API tests,
  prompt tuning and regenerations. The figures measure development effort, not the cost of a
  clean generation.
- Failed attempts (429 rate limits, format errors) are not logged, and the log is local:
  CI calls (report commentary) and other machines are not included.
- UI test generation costs the most per call, because each prompt embeds the UI notes and the
  reference tests.
- The real constraint is the free plan's daily token quota, not money.
- Not measured: the share of valid output on the first attempt, because validation retries are
  not logged.