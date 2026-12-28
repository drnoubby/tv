# Page TV — Changer un lien

Cette page affiche de gros boutons pour ouvrir des sites depuis le navigateur d'une télé Samsung (Tizen).

## Modifier un lien depuis GitHub (sans toucher à la télé)

1. Ouvrez le fichier [`liens.json`](liens.json) sur GitHub.
2. Cliquez sur l'icône crayon (**Edit this file** / **Modifier ce fichier**) en haut à droite.
3. Remplacez le nom ou l'adresse d'un site, ou ajoutez une nouvelle entrée en suivant ce format :

```json
[
  {
    "nom": "Mon site",
    "url": "https://nouvelle-adresse.example"
  },
  {
    "nom": "Autre site",
    "url": "https://autre-adresse.example"
  }
]
```

4. Cliquez sur **Commit changes...**, puis confirmez.
5. Attendez environ 1 à 2 minutes que GitHub Pages mette le site à jour, puis rechargez la page sur la télé.

## Règles à respecter

- Chaque adresse doit commencer par `http://` ou `https://`.
- Conservez les guillemets `"..."` autour des textes et les virgules `,` entre chaque bloc `{ ... }` (mais pas de virgule après le dernier bloc).
- En cas d'erreur de syntaxe dans `liens.json`, la page affiche automatiquement la dernière liste valide enregistrée sur l'appareil.
