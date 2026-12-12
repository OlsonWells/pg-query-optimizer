import csv
import pathlib
import time
from optimiseur import connecter, optimiser, bilan, rapport, mesurer
from requetes import EXEMPLES

VOLUMES = [10000, 30000, 100000, 300000, 1000000, 3000000]
DOSSIER = pathlib.Path("resultats")
INDEX_COMMANDES = [
    "CREATE INDEX ON commandes (client_id)",
    "CREATE INDEX ON commandes (statut, date_commande)",
    "CREATE INDEX ON commandes (date_commande)",
    "CREATE INDEX ON commandes (montant DESC)",
]


def comparer_requetes(connexion):
    lignes = []
    regles = []
    for numero, (nom, requete) in enumerate(EXEMPLES.items(), 1):
        debut = time.perf_counter()
        etapes = optimiser(connexion, requete)
        duree = time.perf_counter() - debut
        resume = bilan(etapes)
        (DOSSIER / "rapports" / f"{numero:02d}.md").write_text(rapport(etapes))
        proposees = [r for etape in etapes for r in etape["recommandations"]]
        retenues = [r for etape in etapes for r in etape["retenues"]]
        for etape in etapes:
            for resultat in etape["resultats"]:
                regles.append({"requete": numero, "regle": resultat["recommandation"]["regle"], "gain": resultat["gain"], "verdict": resultat["verdict"], "retenue": resultat["recommandation"] in etape["retenues"]})
        lignes.append({
            "numero": numero,
            "nom": nom,
            "avant_ms": resume["avant"]["Temps"],
            "apres_ms": resume["apres"]["Temps"],
            "gain": resume["gain"],
            "cout_avant": resume["avant"]["Plan"]["Total Cost"],
            "cout_apres": resume["apres"]["Plan"]["Total Cost"],
            "passes": len(etapes),
            "proposees": len(proposees),
            "retenues": len(retenues),
            "duree_outil_s": duree,
        })
        print(f"{numero:2d} {nom:40s} {resume['avant']['Temps']:>10.3f} -> {resume['apres']['Temps']:>9.3f} ms  ×{resume['gain']:.1f}  ({duree:.1f} s)")
    ecrire("requetes.csv", lignes)
    ecrire("regles.csv", regles)


def mesurer_volumes(connexion):
    lignes = []
    requete = "SELECT id, quantite FROM extrait WHERE commande_id = 777"
    for volume in VOLUMES:
        preparation = [f"CREATE TEMPORARY TABLE extrait AS SELECT * FROM lignes_commande WHERE id <= {volume}", "ANALYZE extrait"]
        sans_index = mesurer(connexion, requete, preparation)
        avec_index = mesurer(connexion, requete, preparation + ["CREATE INDEX ON extrait (commande_id)", "ANALYZE extrait"])
        lignes.append({"volume": volume, "sans_index_ms": sans_index["Temps"], "avec_index_ms": avec_index["Temps"], "cout_sans_index": sans_index["Plan"]["Total Cost"], "cout_avec_index": avec_index["Plan"]["Total Cost"]})
        print(f"{volume:>8d} {sans_index['Temps']:>9.3f} ms {avec_index['Temps']:>7.3f} ms")
    ecrire("volumes.csv", lignes)


def mesurer_ecritures(connexion):
    lignes = []
    insertion = "INSERT INTO commandes SELECT id + 2000000, client_id, date_commande, statut, montant FROM commandes WHERE id <= 100000"
    for nombre_index in range(len(INDEX_COMMANDES) + 1):
        try:
            for instruction in INDEX_COMMANDES[:nombre_index]:
                connexion.execute(instruction)
            debut = time.perf_counter()
            connexion.execute(insertion)
            duree = (time.perf_counter() - debut) * 1000
            taille = connexion.execute("SELECT coalesce(sum(pg_relation_size(indexrelid)), 0) FROM pg_index WHERE indrelid = 'commandes'::regclass AND indexrelid <> 'commandes_pkey'::regclass").fetchone()[0]
        finally:
            connexion.rollback()
        lignes.append({"index_ajoutes": nombre_index, "insertion_ms": duree, "taille_index_mo": taille / 1024 / 1024})
        print(f"{nombre_index} index : {duree:.0f} ms, {taille / 1024 / 1024:.1f} Mo")
    ecrire("ecritures.csv", lignes)


def ecrire(nom, lignes):
    with open(DOSSIER / nom, "w", newline="") as fichier:
        redacteur = csv.DictWriter(fichier, fieldnames=list(lignes[0]))
        redacteur.writeheader()
        redacteur.writerows(lignes)


(DOSSIER / "rapports").mkdir(parents=True, exist_ok=True)
connexion = connecter()
comparer_requetes(connexion)
mesurer_volumes(connexion)
mesurer_ecritures(connexion)
