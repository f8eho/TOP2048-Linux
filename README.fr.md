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

Le catalogue 2.52 et les 556 fichiers FPGA sont intégrés dans SQLite.
Aucune installation de TopWin ni aucun import ne sont requis. Rechercher
`X2816A` dans le catalogue. Brancher le TOP2048 avec le support ZIF vide,
puis cliquer sur **Détecter en USB**.

### Bibliothèques logiques et illustrations facultatives

Pour les ajouter, choisir **Fichier → Importer les ressources TopWin…** et
sélectionner `device2048.lst` dans un dossier TopWin En 2.52 ou 3.50 complet,
ou un ZIP de ce dossier. Conserver `Blib/`, `place/`, `Ttl74.lib`,
`Cmos40.lib` et `Cmos45.lib` à côté du fichier.

**L’import remplace le catalogue et les ressources matérielles.** Importer
une liste seule retire les configurations FPGA de la base personnelle.
Avant tout remplacement, fermer Qt et sauvegarder le fichier dont le chemin
figure dans **Fichier → Contenu de la base…**. En ligne de commande,
utiliser `top2048 import-catalog /chemin/vers/TopWin`.

SQLite conserve les lignes dans source_lines et les fichiers dans topwin_assets
avec leur chemin relatif, leur empreinte SHA-256 et leurs octets d’origine.
La base personnelle contient des ressources du fabricant. Ne pas la partager.

## Avant de brancher une puce

Vérifier boîtier, tension, orientation et adaptateur. Commencer par une pièce
de réserve. Une commande disponible peut avoir été éprouvée uniquement en
simulation. Sauvegarder avant écriture. Le test 6264 détruit les 8 192 octets.
Voir les [essais au banc](docs/bench.md). Une relecture identique ne garantit
pas que toutes les lignes d’adresse fonctionnent.
