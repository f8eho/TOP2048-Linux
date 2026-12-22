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

## Importer ses ressources

Le catalogue 2.52 et les 556 fichiers FPGA sont déjà intégrés. Pour ajouter les bibliothèques logiques et les illustrations, choisir **Fichier → Importer les ressources TopWin…** et sélectionner le fichier device2048.lst de sa copie de TopWin En 2.52 ou 3.50
ou un ZIP du dossier décompressé. Conserver l’arborescence et la casse de Blib,
place et des bibliothèques logiques. La liste seule suffit pour consulter les
références, mais les pilotes USB dépendent des fichiers FPGA. Aucun programme
Windows n’est exécuté. Pour remplacer l’import, fermer Qt puis utiliser
`top2048 import-catalog /chemin/vers/TopWin`.

SQLite conserve les lignes dans source_lines et les fichiers dans topwin_assets
avec leur chemin relatif, leur empreinte SHA-256 et leurs octets d’origine.
La base personnelle contient des ressources du fabricant. Ne pas la partager.

## Avant de brancher une puce

Vérifier boîtier, tension, orientation et adaptateur. Commencer par une pièce
de réserve. Une commande disponible peut avoir été éprouvée uniquement en
simulation. Sauvegarder avant écriture. Le test 6264 détruit les 8 192 octets.
Voir les [essais au banc](docs/bench.md). Une relecture identique ne garantit
pas que toutes les lignes d’adresse fonctionnent.
