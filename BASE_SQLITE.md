# TOP2048-Linux · Contenu de la base SQLite

La base de départ inclut device2048.lst de TopWin En 2.52 en table et en copie originale. Les 556 fichiers FPGA .bit sont intégrés sous forme de BLOB dans topwin_assets et consultables dans la vue bitstreams. Les bibliothèques de tests logiques et les illustrations peuvent être ajoutées par **Fichier → Importer les ressources TopWin…**.

Le fichier `catalog.sqlite3` regroupe le catalogue, les ressources matérielles et les réglages locaux. Son chemin est affiché dans **Fichier → Contenu de la base…**.

| Tables ou vues | Contenu |
| --- | --- |
| `source_lines`, `devices` | Lignes de device2048.lst et vue des références TopWin sans doublons |
| `device_index`, `operations` | Références TopWin et ajouts Linux, capacités et opérations proposées |
| `profiles`, `profile_families`, `profile_dispatch` | Paramètres par famille et numéro de profil, y compris les champs encore bruts |
| `voltages`, `placements`, `timings` | Tensions de lecture, placement ZIF et codes de temporisation identifiés |
| `topwin_assets`, `bitstreams` | Listes originales, bibliothèques, images et fichiers FPGA avec empreinte SHA-256 |
| `logic_vectors` | Vecteurs bruts des bibliothèques logiques reconnues |
| `validations`, `settings`, `schema_version` | Essais consignés, géométrie de la fenêtre et versions du schéma |

Une opération proposée ne garantit pas un essai sur puce. Les pilotes Python contrôlent les séquences électriques. Les dumps restent séparés. Fermer l’application avant de copier la base et la conserver en privé.

Pour retrouver les opérations de la Xicor de l’ADRET, utiliser son nom de catalogue.

```sql
SELECT manufacturer, reference, capacity_bytes, operation
FROM device_index JOIN operations USING (fingerprint)
WHERE reference = 'X2816A';
```
