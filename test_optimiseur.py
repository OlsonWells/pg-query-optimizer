import psycopg
import pytest
from optimiseur import (
    comparaisons, expressions, creer_index, couvert, reecrire_dates, reecrire_not_in,
    parcourir, recommander, connecter, optimiser, bilan, identiques, mesurer,
)
from requetes import EXEMPLES

COLONNES = {"id": False, "statut": False, "date_commande": False, "email": False, "nom": False}


def test_comparaisons_egalite_et_intervalle():
    filtre = "((date_commande >= '2025-06-01 00:00:00'::timestamp without time zone) AND (statut = 'annulee'::text))"
    assert comparaisons(filtre, COLONNES) == [("date_commande", ">=", "'2025-06-01 00:00:00'"), ("statut", "=", "'annulee'")]


def test_comparaisons_ignore_les_fonctions():
    assert comparaisons("(lower(email) = 'a@b.fr'::text)", COLONNES) == []


def test_comparaisons_like():
    assert comparaisons("(nom ~~ 'Mar%'::text)", COLONNES) == [("nom", "~~", "'Mar%'")]


def test_expressions_fonction_et_conversion():
    assert expressions("(lower(email) = 'a@b.fr'::text)", COLONNES) == [("lower(email)", "email")]
    assert expressions("(date_trunc('day'::text, date_commande) = '2024-03-15'::timestamp)", COLONNES) == [("date_trunc('day'::text, date_commande)", "date_commande")]
    assert expressions("((date_commande)::date = '2024-03-15'::date)", COLONNES) == [("(date_commande)::date", "date_commande")]


def test_creer_index():
    assert creer_index("commandes", ["statut", "date_commande"]) == "CREATE INDEX idx_commandes_statut_date_commande ON commandes (statut, date_commande)"
    assert creer_index("clients", ["lower(email)"]) == "CREATE INDEX idx_clients_lower_email ON clients ((lower(email)))"
    assert creer_index("clients", ["email gin_trgm_ops"], "gin") == "CREATE INDEX idx_clients_email_gin_trgm_ops ON clients USING gin (email gin_trgm_ops)"


def test_couvert_par_prefixe():
    description = {"index": [["statut", "date_commande"], ["id"]]}
    assert couvert(description, ["statut"])
    assert couvert(description, ["statut", "date_commande"])
    assert not couvert(description, ["date_commande"])


def test_reecrire_dates():
    assert reecrire_dates("SELECT * FROM t WHERE date_trunc('day', d) = '2024-03-15'") == "SELECT * FROM t WHERE (d >= DATE '2024-03-15' AND d < DATE '2024-03-15' + 1)"
    assert reecrire_dates("SELECT * FROM t WHERE EXTRACT(YEAR FROM d) = 2023") == "SELECT * FROM t WHERE (d >= DATE '2023-01-01' AND d < DATE '2024-01-01')"
    assert reecrire_dates("SELECT * FROM t WHERE d::date = '2024-03-15'") == "SELECT * FROM t WHERE (d >= DATE '2024-03-15' AND d < DATE '2024-03-15' + 1)"


def test_reecrire_not_in():
    assert reecrire_not_in("SELECT id FROM produits WHERE id NOT IN (SELECT produit_id FROM lignes_commande)") == "SELECT id FROM produits WHERE NOT EXISTS (SELECT 1 FROM lignes_commande s WHERE s.produit_id = produits.id)"
    assert reecrire_not_in("SELECT p.id FROM produits p WHERE p.id NOT IN (SELECT l.produit_id FROM lignes_commande l WHERE l.quantite > 3)") == "SELECT p.id FROM produits p WHERE NOT EXISTS (SELECT 1 FROM lignes_commande l WHERE l.produit_id = p.id AND (l.quantite > 3))"


def test_regle_sur_plan_synthetique():
    plan = {"Plan": {"Node Type": "Seq Scan", "Relation Name": "commandes", "Alias": "commandes", "Filter": "(statut = 'annulee'::text)", "Plan Rows": 30000, "Total Cost": 20000, "Actual Rows": 30000, "Actual Loops": 1, "Actual Total Time": 50}}
    catalogue_tables = {"commandes": {"colonnes": COLONNES, "lignes": 1000000, "index": [["id"]]}}
    recommandations = recommander(plan, catalogue_tables, "SELECT id FROM commandes WHERE statut = 'annulee'")
    assert [r["regle"] for r in recommandations] == ["Index manquant sur un filtre"]
    assert recommandations[0]["preparation"] == ["CREATE INDEX idx_commandes_statut ON commandes (statut)"]


def test_pas_de_recommandation_si_peu_selectif():
    plan = {"Plan": {"Node Type": "Seq Scan", "Relation Name": "commandes", "Alias": "commandes", "Filter": "(statut = 'livree'::text)", "Plan Rows": 800000, "Total Cost": 20000, "Actual Rows": 800000, "Actual Loops": 1, "Actual Total Time": 50}}
    catalogue_tables = {"commandes": {"colonnes": COLONNES, "lignes": 1000000, "index": [["id"]]}}
    assert recommander(plan, catalogue_tables, "SELECT id FROM commandes WHERE statut = 'livree'") == []


@pytest.fixture(scope="module")
def connexion():
    try:
        connexion = connecter()
    except psycopg.OperationalError:
        pytest.skip("base PostgreSQL inaccessible (docker compose up -d)")
    yield connexion
    connexion.close()


ATTENDUES = {
    "Filtre sélectif sur deux colonnes": "Index manquant sur un filtre",
    "Jointure sur une clé étrangère": "Clé de jointure non indexée",
    "Détail d'une commande": "Index manquant sur un filtre",
    "Fonction sur une colonne texte": "Fonction appliquée à une colonne",
    "Fonction sur une date": "Fonction appliquée à une colonne",
    "Année extraite d'une date": "Fonction appliquée à une colonne",
    "Recherche par préfixe": "Recherche de motif LIKE",
    "Recherche par sous-chaîne": "Recherche de motif LIKE",
    "Tri avec limite": "Tri évitable par un index",
    "Colonnes corrélées": "Estimation de cardinalité erronée",
}


@pytest.mark.parametrize("nom", ATTENDUES)
def test_optimisation_validee(connexion, nom):
    etapes = optimiser(connexion, EXEMPLES[nom])
    retenues = [r["regle"] for etape in etapes for r in etape["retenues"]]
    assert ATTENDUES[nom] in retenues
    assert bilan(etapes)["gain"] > 1.2


def test_requete_optimale_sans_recommandation(connexion):
    etapes = optimiser(connexion, EXEMPLES["Requête déjà optimale"])
    assert len(etapes) == 1
    assert etapes[0]["recommandations"] == []


@pytest.mark.parametrize("nom", ["Fonction sur une date", "Année extraite d'une date"])
def test_reecriture_meme_resultat(connexion, nom):
    requete = EXEMPLES[nom]
    assert identiques(connexion, requete, reecrire_dates(requete))


def test_not_in_meme_resultat(connexion):
    requete = "SELECT id, nom FROM produits WHERE id NOT IN (SELECT produit_id FROM lignes_commande WHERE commande_id < 1000)"
    assert identiques(connexion, requete, reecrire_not_in(requete))


def test_base_inchangee(connexion):
    avant = connexion.execute("SELECT count(*) FROM pg_indexes WHERE schemaname = 'public'").fetchone()
    connexion.rollback()
    optimiser(connexion, EXEMPLES["Recherche par sous-chaîne"])
    apres = connexion.execute("SELECT count(*) FROM pg_indexes WHERE schemaname = 'public'").fetchone()
    extensions = connexion.execute("SELECT count(*) FROM pg_extension WHERE extname = 'pg_trgm'").fetchone()
    connexion.rollback()
    assert avant == apres
    assert extensions == (0,)


def test_requete_trop_longue_interrompue(connexion):
    connexion.execute("SET statement_timeout = '200ms'")
    connexion.commit()
    try:
        mesure = mesurer(connexion, EXEMPLES["Sous-requête NOT IN"])
    finally:
        connexion.execute("SET statement_timeout = '60s'")
        connexion.commit()
    assert mesure["Temps"] is None
    assert parcourir(mesure["Plan"])[0]["Node Type"] == "Seq Scan"
