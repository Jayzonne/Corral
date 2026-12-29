<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/banner-dark.png">
    <img src="docs/banner-light.png" alt="Corral" width="100%">
  </picture>
</p>

<p align="center"><a href="README.md">English</a> · <b>Français</b></p>

Créer un jeu avec l'IA, c'est ouvrir en même temps Unreal, Blender, Claude Code, Ollama et quelques serveurs. Quand tu t'arrêtes, la moitié continue de tourner et tu ne sais plus ce qui appartient à quoi.

**Corral regroupe ces programmes par projet.** Lance-les ensemble, vois ce qu'ils consomment et coupe-les d'un seul bouton. Ils restent des programmes Windows ordinaires, avec un accès complet à ton GPU : ni conteneur, ni machine virtuelle.

> ⭐ **Cet outil te serait utile ?** [Mets une étoile au dépôt](https://github.com/Jayzonne/Corral) pour aider d'autres personnes à le trouver.

## Vois ce que coûte chaque projet

CPU, mémoire, GPU, mémoire GPU et activité disque, pour le projet, chaque application et chaque processus.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/stats-dark.png">
  <img src="docs/stats-light.png" alt="Graphiques en direct d'un projet">
</picture>

## Coupe tout, sans rien perdre

**Arrêter** demande d'abord à chaque fenêtre de se fermer. Si Unreal te propose d'enregistrer, Corral attend ta réponse. Il coupe ensuite le reste, y compris les processus que ton agent IA a laissés en arrière-plan.

<img src="docs/closing-dark.png" alt="Corral attend qu'Unreal enregistre avant d'arrêter le projet">

## Garde une copie avant un changement risqué

Une sauvegarde copie les fichiers du projet, avec une note. La restauration crée toujours un nouveau dossier : rien n'est écrasé. Le `.git` de ton projet n'est jamais touché.

## Laisse ton IA le configurer

Connecte Claude Code, Codex ou tout autre client MCP local, puis demande : *« Prépare ce projet dans Corral. »* Ton agent trouve les outils installés et propose une configuration. **Rien de nouveau ne se lance sans ton accord.**

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/request-dark.png">
  <img src="docs/request-light.png" alt="Claude Code demande à créer un projet, avec le chemin de chaque programme">
</picture>

Pas de MCP ? N'importe quelle IA peut écrire un fichier `corral.json` dans le dossier du projet. [Connecter un agent (en anglais)](docs/ai-agents.md)

*Les captures montrent des données d'exemple.*

## Installer

Il te faut Windows 10 ou 11 et [Python 3](https://www.python.org/downloads/). Les sauvegardes demandent aussi [Git pour Windows](https://git-scm.com/download/win).

1. [Télécharge Corral](https://github.com/Jayzonne/Corral/archive/refs/heads/main.zip) et décompresse-le là où tu veux le garder.
2. Double-clique sur `Corral.bat`. Le premier lancement installe une dépendance, `psutil`, dans son propre environnement.
3. Clique sur **Nouveau projet**, colle le dossier de ton projet, puis **Détecter mes outils**. Corral cherche Unreal Engine, Blender, Claude Code et Ollama. Tu peux ajouter tout autre programme à la main.

## Bon à savoir

- Fermer Corral ferme tout ce qu'il a lancé, après t'avoir laissé enregistrer. C'est vrai aussi s'il plante. Tu peux désactiver ce comportement dans les réglages.
- Une sauvegarde copie des fichiers. Elle ne fige pas les programmes ouverts : enregistre d'abord ton travail.
- Lance tes outils depuis Corral. Un programme ouvert ailleurs n'est coupé que si tu le rattaches.
- Les conteneurs Docker, WSL, les services Windows et les programmes lancés en administrateur ne sont pas pris en charge.
- Corral sépare les projets pour les mesurer et les couper. Ce n'est pas un bac à sable de sécurité.
- Il n'écoute que sur `127.0.0.1` et n'envoie aucune donnée. Tout est rangé dans `%LOCALAPPDATA%\Corral`.

## Contribuer

[Ouvre un ticket](https://github.com/Jayzonne/Corral/issues) si un outil s'échappe, si une mesure paraît fausse ou si une traduction sonne mal. Pour ajouter une langue, il suffit de copier un fichier : voir [CONTRIBUTING.md](CONTRIBUTING.md).

Si Corral t'a rendu un peu de mémoire, **[mets-lui une étoile](https://github.com/Jayzonne/Corral)** ⭐

## Licence

[Apache 2.0](LICENSE)
