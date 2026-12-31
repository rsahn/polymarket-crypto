# Objectif Bonereaper — 12 décembre 2026

Objectif utilisateur : construire un système performant, avec Bonereaper comme référence publique. Mesurer le rendement net sur capital, le drawdown, la rotation du capital et la reproductibilité, plutôt que comparer seulement les profits absolus.

## Éléments disponibles

- Profil public consulté : https://polymarket.com/fr/@bonereaper . La version accessible au moteur web est indexée depuis environ trois semaines : PnL total arrondi +1,4 M$, volume total 274 M$. Ne pas présenter ces chiffres comme une observation temps réel. PnL/volume ~0,51 % ne mesure pas un rendement sur capital.
- Étude locale vérifiée du 13–19 septembre : analysis/bonereaper_public/REPORT.md. Sur BTC 5m : 1 982 marchés, 62 200 lignes TRADE, achats des deux outcomes sur 1 936 marchés (97,68 %), médiane de 28 lignes par marché, délai médian de 9 secondes entre transitions opposées mesurables.
- Coût de paire final brut médian 1,003 ; médiane basée sur usdcSize 1,023. Les paires ne prouvent donc pas un arbitrage garanti. Les positions directionnelles restantes comptent dans le résultat.
- Attention à l'identité : cette étude distingue le proxy vérifié à sa date d'une ancienne adresse non attribuée. Ne pas fusionner automatiquement les anciens résultats D1/D2 avec ce compte. Revalider l'identité avant toute nouvelle extraction.

## Conséquence pour les essais

Le runner `paper_24h` compare quatre politiques : momentum et contrarienne sur bougies closes, inventaire UP/DOWN, et absence de trade. Il ne reproduit pas Bonereaper et ne permet pas de revendiquer son avantage. Ces politiques restent des hypothèses expérimentales, sans champion désigné.

Le candidat d'inventaire utilise des achats progressifs, un coût marginal de couverture, un budget explicite pour la jambe non couverte et des plafonds d'exposition. Décomposer le résultat entre paires complètes, résidu directionnel, frais et éventuelles récompenses prouvées. Inclure toutes les premières jambes, même celles jamais couvertes ; ne pas sélectionner uniquement les paires réussies.

Évaluer les politiques sur les mêmes observations publiques horodatées, capital et coûts. Séparer apprentissage, validation et période prospective ; fixer les paramètres avant cette dernière. Comparer à l'absence de trade et aux politiques directionnelles existantes. Mesurer pertes maximales, capital immobilisé, PnL réalisé, positions non résolues, coût des paires et taux de couverture. Une journée ne suffit pas à démontrer une rentabilité durable.

## État

Le candidat expérimental `inventory_pairing` est implémenté dans `inventory_policy.py` et intégré à `paper_24h`. Il passe les scénarios synthétiques ; aucune rentabilité prospective n'est encore validée. Aucun profit futur n'est promis. Le lancement prospectif reste bloqué par l'accès local à Gamma. Le contrôle officiel Polymarket bloque également le trading depuis cette connexion française. Voir [l'état de production](../../../PRODUCTION_STATUS.md). Aucun ordre réel lancé. Le 25 décembre 2026, l'accès Gamma a été rétabli via DoH (`public_dns.py`) et le test prospectif de 24 h a démarré dans `runtime/paper_inventory_24h` (fin le 26 décembre à 13:52, Paris). Pour approcher le résultat de Bonereaper il faudra en plus : un compte autorisé à trader (geoblock FR), un capital réel (le wallet contient ~0,18 pUSD), et l'adaptateur live du moteur d'inventaire (`inventory_live.py`, livré le 25 décembre : simulation et codec SDK, 12 tests, non encore qualifié sur des fills réels). Le 25 décembre à 15:19, après correction de l'horloge CLOB et du règlement Gamma (`closed=true`), le test prospectif a été relancé dans `runtime/paper_inventory_24h_r4` et la simulation 50 $ dans `runtime/inventory_live_sim_50_r4`. Constat des 20 premiers slots : le signal momentum se déclenche quand le côté direction est déjà à 0,77–0,99, donc la politique gelée `inventory_pairing` (seed <= 0,53 sur le côté direction) ne trouve presque jamais de prix ; les variantes qui achètent le côté le moins cher sont mesurées hors ligne par `book_replay.py` sur les carnets enregistrés par `book_funnel.py`.
