"""Language for the main Qt controls. Hardware notes retain their source language."""
import os
import locale

ENGLISH = {
    "Importer les ressources TopWin…": "Import TopWin resources…",
    "Remplacer le catalogue et les ressources TopWin ?": "Replace the catalog and TopWin resources?",
    "Catalogue intégré · pour le matériel, utiliser Fichier → Importer les ressources TopWin…":
        "Built-in catalog · for hardware support use File → Import TopWin resources…",
    "Contenu de la base…": "Database contents…",
    "Base SQLite locale · catalogue, profils électriques, configurations FPGA, "
    "placements, tests logiques et validations. Les dumps restent séparés.":
        "Local SQLite database · catalog, electrical profiles, FPGA configurations, "
        "placements, logic tests and validations. Memory dumps are stored separately.",
    "Fichier": "File", "Opérations": "Operations", "Ouvrir un .bin…": "Open .bin…",
    "Enregistrer le .bin…": "Save .bin…", "Détecter en USB": "Detect USB",
    "Tester SRAM 6264…": "Test 6264 SRAM…", "Tester des portes…": "Test logic…",
    "Lire": "Read", "Vérifier si vierge": "Blank check", "Programmer": "Program",
    "Vérifier le contenu": "Verify", "Effacer la puce": "Erase chip",
    "Rechercher une référence ou un fabricant": "Search by part or manufacturer",
    "Toutes les familles": "All families", "Tous les fabricants": "All manufacturers",
    "Recherche": "Search", "Famille": "Family", "Fabricant": "Manufacturer",
    "Lecture USB disponible": "USB read available", "Référence": "Part",
    "Tampon": "Buffer", "Fiche du circuit": "Device details", "Placement ZIF": "ZIF placement",
    "Journal": "Log", "Catalogue local": "Local catalog", "Profil matériel à qualifier": "Unqualified profile",
    "Essai de lecture enregistré": "Recorded read test",
    "Lecture reconstruite à partir de TopWin": "Reconstructed read sequence",
    "Séquence de lecture mesurée au banc": "Bench-measured read sequence",
    "Séquence adaptée d’après la fiche constructeur, à qualifier au banc": "Datasheet-based, untested",
    "Opération indisponible pour cette sélection": "Unavailable for this device",
}


def tr(text):
    lang = os.getenv("TOP2048_LANG") or locale.getlocale()[0] or "fr"
    return ENGLISH.get(text, text) if lang.lower().startswith("en") else text
