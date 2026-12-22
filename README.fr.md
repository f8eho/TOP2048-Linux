# TOP2048-Linux · Bêta 2

[Contenu de la base SQLite](BASE_SQLITE.md)
Pour dépanner du matériel ancien sous Linux, l’interface Qt et la CLI utilisent
les mêmes pilotes. Les commandes principales suivent la langue du système.
Utiliser `TOP2048_LANG=fr top2048-gui` pour forcer le français. Certaines
consignes matérielles restent en français en mode anglais.

## Installation Debian et Kubuntu

Depuis le dossier contenant le paquet, exécuter les commandes suivantes.

    sudo apt install ./top2048-linux_0.1.0.beta2_all.deb
    top2048-gui

Le paquet fournit l’entrée du menu et la règle udev. Rebrancher le TOP2048.
Pour une installation Python, suivre le [guide](README.md).

## Premier démarrage

**TOP2048-Linux est livré avec une base SQLite complète, prête à l’emploi.**
Elle contient 3 162 références, 665 profils matériels, 556 configurations FPGA,
trois bibliothèques logiques avec 3 974 vecteurs de test et 44 illustrations
de placement. Aucune installation de TopWin, aucun téléchargement ni aucun
import ne sont nécessaires.

Rechercher `X2816A` dans le catalogue. Brancher le TOP2048 avec le support
ZIF vide, puis cliquer sur **Détecter en USB**.

L’application utilise une copie de la base fournie pour enregistrer les
réglages et les résultats d’essais locaux. **Fichier → Contenu de la base…**
indique son emplacement.

## Avant de brancher une puce

Vérifier boîtier, tension, orientation et adaptateur. Commencer par une pièce
de réserve. Une commande disponible peut avoir été éprouvée uniquement en
simulation. Sauvegarder avant écriture. Le test 6264 détruit les 8 192 octets.
Voir les [essais au banc](docs/bench.md). Une relecture identique ne garantit
pas que toutes les lignes d’adresse fonctionnent.
