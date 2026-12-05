# Suivi des enchères rugby MatchWornShirt

Site qui suit tout seul les ventes de maillots **portés et signés** de rugby sur
MatchWornShirt : historique des prix par joueur, enchères en cours avec un score
d'aide au choix, et statistiques.

## Ce qui tourne toutes les heures (GitHub Actions)

1. **MWS** : un navigateur sans écran ouvre la page rugby, repère les enchères en
   cours et les 362+ ventes passées, lit chaque événement (joueur, prix, statut)
   et note le prix des enchères en cours à chaque passage.
2. **ESPN** (API publique) : score, victoire/défaite, type de match, titulaire ou
   remplaçant, capitaine du jour, essais marqués.
3. **Wikipedia (en + fr), Wikidata, RugbyPass** : sélections, palmarès, parcours
   en club (ancienneté), formation au club, capitanat. Les valeurs de chaque
   source sont gardées et visibles sur la fiche joueur.
4. Les données sont enregistrées dans `data/`, puis le site est republié.

Le premier passage rattrape l'historique par tranches (80 événements, 150 pages
produit, 60 joueurs par heure) : tout est à jour après quelques heures.

## Mise en ligne (une seule fois)

1. Créer un dépôt GitHub (public, sinon GitHub Pages est payant) et y envoyer ce dossier.
2. **Settings → Pages → Build and deployment → Source : GitHub Actions**.
3. **Actions → « Mise à jour des enchères » → Run workflow** pour le premier passage.
4. Le site est à l'adresse `https://<ton-pseudo>.github.io/<nom-du-depot>/`.

GitHub met en pause les tâches planifiées d'un dépôt sans activité pendant
60 jours ; si cela arrive, un clic sur « Enable workflow » suffit.

## Corriger une fiche à la main

Si un joueur est mal reconnu (homonyme sur Wikipedia, etc.), ajouter une entrée
dans `data/overrides.json`, avec l'identifiant affiché dans l'adresse de sa fiche :

```json
{ "antoine-dupont": { "caps": 60, "captain": true } }
```

## Lancer en local

```bash
pip install -r requirements.txt && python -m playwright install chromium
python -m scraper.run
python -m http.server -d . 8000   # puis ouvrir http://localhost:8000/site/ après avoir copié data/ dans site/
```

Tests des analyseurs : `python -m pytest tests`.
