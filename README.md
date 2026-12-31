# Poly Quant Lab

Recherche et simulation de stratégies sur les marchés crypto courts de Polymarket.

## État au 25 décembre 2026

**Production non qualifiée.** La connexion actuelle retourne `blocked=true` au contrôle officiel Polymarket (France) : le trading réel depuis cette machine n'est pas établi ; sous VPN Surfshark Lisbonne, `blocked=false` (PT). L'accès public à Gamma est rétabli par résolution DNS-over-HTTPS dans `paper_24h.get()` (`public_dns.py`), le fichier hosts local pointant encore Gamma vers une adresse qui répond 421. Le test prospectif de 24 h a été relancé le 25 décembre à 15:19 (Paris) dans `runtime/paper_inventory_24h_r4` (fin le 26 décembre à 13:50) après correction de deux causes racines du zéro trade : tolérance d'horloge de 2 s sur les carnets CLOB et requête de règlement Gamma avec `closed=true`. La simulation 50 $ tourne dans `runtime/inventory_live_sim_50_r4`. Les carnets sont enregistrés dans `runtime/book_funnel` et rejouables hors ligne avec `book_replay.py`. L'adaptateur d'exécution du candidat est livré dans `inventory_live.py` (mode simulé ou SDK, voir `PRODUCTION_STATUS.md`) mais n'est pas encore qualifié sur des fills réels. Aucun ordre réel n'est lancé par le nouveau candidat.

Le candidat `paper_24h` compare, sur les mêmes carnets publics :

- momentum sur bougies Binance clôturées ;
- variante contrarienne ;
- inventaire UP/DOWN : petites premières positions puis couvertures conditionnées au coût total ;
- absence de trade, comme référence.

L'inspiration Bonereaper est une hypothèse publique, pas une reproduction de ses règles privées ni une promesse de profit. Les moteurs live historiques du dépôt ne constituent pas une validation du nouveau candidat.

## Test prospectif

Depuis la racine du dépôt, après disponibilité des API publiques :

```powershell
python -m analysis.d6.real_execution_calibration_v1.paper_24h --hours 24 --directory runtime/paper_inventory_24h
```

Les contrôles réseau passent avant le démarrage du chronomètre. Un échec produit `launch_status.json` avec le statut BLOCKED. Une exécution démarrée conserve son capital, ses positions, ses paramètres et sa date de fin dans un checkpoint vérifié. Réutiliser le même dossier reprend ce checkpoint sans réinitialiser les pertes ou les 24 h. Un changement de code nécessite un nouveau dossier.

Le dossier contient `events.jsonl`, `state.json` et `report.json`. Créer un fichier `STOP` dans ce dossier arrête le processus. La machine doit rester éveillée ; aucun service de redémarrage système n'est installé. Les positions non résolues restent visibles après l'arrêt.

Le test ne charge pas de clés et ne soumet pas d'ordres. Les achats simulés consomment une fraction de la profondeur réellement observée, avec glissement défavorable et frais de stress. Il n'y a pas de prix d'achat fictif à 0,50 $ ni de remboursement automatique des positions après timeout.

## Validation

```powershell
python -m pytest analysis/d6/real_execution_calibration_v1 -q --junitxml=runtime/calibration_tests.xml
python -m pytest backend/tests -q --junitxml=runtime/backend_tests.xml
python -m analysis.d6.real_execution_calibration_v1.production_readiness --tests runtime/calibration_tests.xml --experiment runtime/paper_inventory_24h
```

Les scénarios de 24 h et 72 h sont des tests synthétiques accélérés. Les tests SDK emploient des clés éphémères de fixture et des soumissions simulées. Aucun de ces tests ne démontre la rentabilité d'une stratégie sur le marché réel.

## Documents

- [Objectif Bonereaper](analysis/d6/real_execution_calibration_v1/TARGET_BONEREAPER.md)
- [Étude publique historique de septembre](analysis/bonereaper_public/REPORT.md)
- [Revue de fiabilité initiale](analysis/d6/real_execution_calibration_v1/RELIABILITY_20261212.md)
- [État de préparation à la production](PRODUCTION_STATUS.md)

Le plan `PROJECT_PLAN.md` décrit les phases historiques du projet ; les résultats de validation datés font foi pour l'état actuel.
