import math
import re
import statistics
import psycopg

PARAMETRES = "host=localhost port=5433 dbname=boutique user=projet password=projet"
SEUIL_LIGNES = 10000
SEUIL_SELECTIVITE = 0.1
SEUIL_ESTIMATION = 10
SEUIL_GAIN = 1.2
REPETITIONS = 3
DUREE_LONGUE = 1000

COMPARAISON = re.compile(r"(?<!\w)\((?:\w+\.)?(\w+) (=|<>|<=|>=|<|>|~~\*|~~|!~~) ('(?:[^']|'')*'|[^)\s]+)")
FONCTION = re.compile(r"\b(\w+)\(((?:[^()]|\([^()]*\))*)\)")
CONVERSION = re.compile(r"\((\w+)\)::(\w+)")
EGALITE_JOINTURE = re.compile(r"(\w+)\.(\w+) = (\w+)\.(\w+)")
CLE_TRI = re.compile(r"^(?:\w+\.)?(\w+)((?: DESC)?(?: NULLS (?:FIRST|LAST))?)$")
JOUR = re.compile(r"date_trunc\(\s*'day'\s*,\s*([\w.]+)\s*\)\s*=\s*'(\d{4}-\d{2}-\d{2})'", re.I)
CONVERSION_DATE = re.compile(r"([\w.]+)::date\s*=\s*'(\d{4}-\d{2}-\d{2})'", re.I)
ANNEE = re.compile(r"EXTRACT\(\s*YEAR\s+FROM\s+([\w.]+)\s*\)\s*=\s*(\d{4})", re.I)
NOT_IN = re.compile(r"([\w.]+)\s+NOT\s+IN\s*\(\s*SELECT\s+([\w.]+)\s+FROM\s+(\w+)(?:\s+(?:AS\s+)?(?!WHERE\b)(\w+))?(?:\s+WHERE\s+([^()]*?))?\s*\)", re.I)
PREMIERE_TABLE = re.compile(r"\bFROM\s+(\w+)(?:\s+(?:AS\s+)?(\w+))?", re.I)
SELECT_ETOILE = re.compile(r"\bSELECT\s+\*", re.I)
MOTS_CLES = {"WHERE", "JOIN", "INNER", "LEFT", "RIGHT", "FULL", "CROSS", "NATURAL", "GROUP", "ORDER", "LIMIT", "ON"}
JOINTURES = {"Hash Join", "Merge Join", "Nested Loop"}
SCANS = {"Seq Scan", "Index Scan", "Index Only Scan", "Bitmap Heap Scan"}

INDEX_TABLE = """
SELECT ARRAY(SELECT pg_get_indexdef(i.indexrelid, k, true) FROM generate_series(1, i.indnkeyatts) AS k)
FROM pg_index AS i
WHERE i.indrelid = %s::regclass
"""
COLONNES_TABLE = """
SELECT attname, NOT attnotnull
FROM pg_attribute
WHERE attrelid = %s::regclass AND attnum > 0 AND NOT attisdropped
"""


def nombre(valeur):
    return f"{valeur:,.0f}".replace(",", " ")


def pourcentage(valeur):
    return f"{100 * valeur:.2f} %".replace(".", ",")


def connecter(parametres=PARAMETRES):
    connexion = psycopg.connect(parametres)
    connexion.execute("SET max_parallel_workers_per_gather = 0")
    connexion.execute("SET statement_timeout = '60s'")
    connexion.commit()
    return connexion


def expliquer(connexion, requete, analyser=True):
    options = "ANALYZE, BUFFERS, FORMAT JSON" if analyser else "FORMAT JSON"
    ligne = connexion.execute(f"EXPLAIN ({options}) {requete}").fetchone()
    return ligne[0][0]


def preparer(connexion, preparation):
    for instruction in preparation:
        connexion.execute(instruction)


def executer(connexion, requete, preparation):
    preparer(connexion, preparation)
    resultat = expliquer(connexion, requete)
    temps = [resultat["Execution Time"]]
    if temps[0] < DUREE_LONGUE:
        for _ in range(REPETITIONS):
            resultat = expliquer(connexion, requete)
            temps.append(resultat["Execution Time"])
        temps = temps[1:]
    resultat["Temps"] = statistics.median(temps)
    return resultat


def estimer(connexion, requete, preparation):
    preparer(connexion, preparation)
    resultat = expliquer(connexion, requete, analyser=False)
    resultat["Temps"] = None
    return resultat


def mesurer(connexion, requete, preparation=()):
    try:
        resultat = executer(connexion, requete, preparation)
    except psycopg.errors.QueryCanceled:
        connexion.rollback()
        resultat = estimer(connexion, requete, preparation)
    finally:
        connexion.rollback()
    return resultat


def identiques(connexion, premiere, seconde):
    try:
        lignes_premiere = connexion.execute(premiere).fetchall()
        lignes_seconde = connexion.execute(seconde).fetchall()
    finally:
        connexion.rollback()
    return sorted(map(repr, lignes_premiere)) == sorted(map(repr, lignes_seconde))


def decrire(connexion, table):
    colonnes = connexion.execute(COLONNES_TABLE, (table,)).fetchall()
    lignes = connexion.execute("SELECT reltuples FROM pg_class WHERE oid = %s::regclass", (table,)).fetchone()[0]
    index = connexion.execute(INDEX_TABLE, (table,)).fetchall()
    return {"colonnes": dict(colonnes), "lignes": max(lignes, 1), "index": [ligne[0] for ligne in index]}


def catalogue(connexion, noeuds):
    tables = {noeud["Relation Name"] for noeud in noeuds if "Relation Name" in noeud}
    return {table: decrire(connexion, table) for table in tables}


def parcourir(noeud):
    liste = [noeud]
    for enfant in noeud.get("Plans", []):
        liste += parcourir(enfant)
    return liste


def contient(arbre, noeud):
    return any(element is noeud for element in parcourir(arbre))


def reelles(noeud):
    return noeud.get("Actual Rows", noeud["Plan Rows"]) * noeud.get("Actual Loops", 1)


def duree(noeud):
    return noeud.get("Actual Total Time", noeud["Total Cost"]) * noeud.get("Actual Loops", 1)


def gravite(noeud, racine):
    part = duree(noeud) / max(duree(racine), 0.001)
    if part >= 0.5:
        return "élevée"
    if part >= 0.1:
        return "moyenne"
    return "faible"


def facteur_estimation(noeud):
    estimees = noeud["Plan Rows"]
    observees = noeud.get("Actual Rows", estimees)
    return max(estimees, observees) / max(min(estimees, observees), 1)


def erreur_estimation(racine):
    return max(facteur_estimation(noeud) for noeud in parcourir(racine))


def comparaisons(filtre, colonnes):
    return [(colonne, operateur, valeur) for colonne, operateur, valeur in COMPARAISON.findall(filtre) if colonne in colonnes]


def expressions(filtre, colonnes):
    resultat = []
    for nom, arguments in FONCTION.findall(filtre):
        utilisees = [mot for mot in re.findall(r"\w+", arguments) if mot in colonnes]
        if utilisees:
            resultat.append((f"{nom}({arguments})", utilisees[0]))
    for colonne, type_cible in CONVERSION.findall(filtre):
        if colonne in colonnes:
            resultat.append((f"({colonne})::{type_cible}", colonne))
    return resultat


def nom_objet(prefixe, table, elements):
    mots = re.findall(r"[a-z0-9]+", " ".join(elements).lower())
    return "_".join([prefixe, table] + mots)[:63]


def creer_index(table, elements, methode="btree"):
    nom = nom_objet("idx", table, elements)
    liste = ", ".join(element if "(" not in element else f"({element})" for element in elements)
    if methode == "btree":
        return f"CREATE INDEX {nom} ON {table} ({liste})"
    return f"CREATE INDEX {nom} ON {table} USING {methode} ({liste})"


def couvert(description, elements):
    return any(index[:len(elements)] == elements for index in description["index"])


def recommandation(regle, niveau, constat, conseil, preparation=(), requete=None, position=None):
    return {
        "regle": regle,
        "gravite": niveau,
        "constat": constat,
        "conseil": conseil,
        "preparation": list(preparation),
        "requete": requete,
        "noeud": position,
    }


def scans_filtres(noeuds, catalogue_tables):
    for position, noeud in enumerate(noeuds):
        if noeud["Node Type"] != "Seq Scan" or "Filter" not in noeud:
            continue
        description = catalogue_tables[noeud["Relation Name"]]
        if description["lignes"] < SEUIL_LIGNES:
            continue
        conservees = noeud.get("Actual Rows", noeud["Plan Rows"]) / description["lignes"]
        if conservees > SEUIL_SELECTIVITE:
            continue
        yield position, noeud, description, conservees


def constat_scan(noeud, description, conservees):
    table = noeud["Relation Name"]
    lues = nombre(description["lignes"])
    gardees = nombre(noeud.get("Actual Rows", noeud["Plan Rows"]))
    return f"Parcours séquentiel complet de {table} : {lues} lignes lues pour {gardees} conservées ({pourcentage(conservees)}) par le filtre {noeud['Filter']}."


def regle_filtre(noeuds, catalogue_tables, requete):
    resultat = []
    for position, noeud, description, conservees in scans_filtres(noeuds, catalogue_tables):
        comparees = comparaisons(noeud["Filter"], description["colonnes"])
        egalites = [colonne for colonne, operateur, _ in comparees if operateur == "="]
        intervalles = [colonne for colonne, operateur, _ in comparees if operateur in ("<", ">", "<=", ">=")]
        elements = list(dict.fromkeys(egalites + intervalles[:1]))
        if not elements or couvert(description, elements):
            continue
        conseil = f"Créer un index B-tree sur ({', '.join(elements)}) pour accéder directement aux lignes qui vérifient le filtre au lieu de lire toute la table."
        if len(elements) > 1:
            conseil += " Les colonnes testées par égalité sont placées en premier et la colonne d'intervalle en dernier, afin que les lignes recherchées forment une seule plage contiguë de l'index."
        index = creer_index(noeud["Relation Name"], elements)
        resultat.append(recommandation("Index manquant sur un filtre", gravite(noeud, noeuds[0]), constat_scan(noeud, description, conservees), conseil, [index], None, position))
    return resultat


def regle_jointure(noeuds, catalogue_tables, requete):
    resultat = []
    scans = {noeud.get("Alias"): noeud for noeud in noeuds if noeud["Node Type"] == "Seq Scan"}
    for noeud in noeuds:
        if noeud["Node Type"] not in JOINTURES:
            continue
        condition = noeud.get("Hash Cond", noeud.get("Merge Cond", noeud.get("Join Filter", "")))
        for alias_gauche, colonne_gauche, alias_droit, colonne_droite in EGALITE_JOINTURE.findall(condition):
            for alias, colonne in ((alias_gauche, colonne_gauche), (alias_droit, colonne_droite)):
                scan = scans.get(alias)
                if scan is None:
                    continue
                table = scan["Relation Name"]
                description = catalogue_tables[table]
                if description["lignes"] < SEUIL_LIGNES or couvert(description, [colonne]):
                    continue
                autre = [enfant for enfant in noeud["Plans"] if not contient(enfant, scan)][0]
                ratio = reelles(autre) / description["lignes"]
                if ratio > SEUIL_SELECTIVITE:
                    continue
                constat = f"{noeud['Node Type']} sur la condition {condition} : la table {table} ({nombre(description['lignes'])} lignes) est lue entièrement alors que l'autre côté de la jointure ne fournit que {nombre(reelles(autre))} ligne(s)."
                conseil = f"Créer un index sur la clé de jointure {table}.{colonne}. PostgreSQL n'indexe pas automatiquement les clés étrangères : avec cet index, l'optimiseur peut chercher directement les lignes associées (boucle imbriquée avec parcours d'index)."
                position = noeuds.index(scan)
                resultat.append(recommandation("Clé de jointure non indexée", gravite(scan, noeuds[0]), constat, conseil, [creer_index(table, [colonne])], None, position))
    return resultat


def reecrire_dates(requete):
    requete = JOUR.sub(r"(\1 >= DATE '\2' AND \1 < DATE '\2' + 1)", requete)
    requete = CONVERSION_DATE.sub(r"(\1 >= DATE '\2' AND \1 < DATE '\2' + 1)", requete)
    return ANNEE.sub(lambda m: f"({m[1]} >= DATE '{m[2]}-01-01' AND {m[1]} < DATE '{int(m[2]) + 1}-01-01')", requete)


def regle_fonction(noeuds, catalogue_tables, requete):
    resultat = []
    for position, noeud, description, conservees in scans_filtres(noeuds, catalogue_tables):
        table = noeud["Relation Name"]
        for expression, colonne in expressions(noeud["Filter"], description["colonnes"]):
            constat = constat_scan(noeud, description, conservees) + f" La colonne {colonne} est enveloppée dans l'expression {expression} : un index sur {colonne} ne peut pas servir."
            reecrite = reecrire_dates(requete)
            if reecrite != requete:
                preparation = [] if couvert(description, [colonne]) else [creer_index(table, [colonne])]
                conseil = f"Réécrire la condition sous forme d'intervalle sur la colonne brute {colonne} (prédicat « sargable »), puis l'indexer : la condition devient une simple plage de l'index B-tree."
                resultat.append(recommandation("Fonction appliquée à une colonne", gravite(noeud, noeuds[0]), constat, conseil, preparation, reecrite, position))
            elif not couvert(description, [expression]):
                conseil = f"Créer un index sur l'expression {expression} : l'index stocke la valeur calculée et la condition peut alors l'utiliser. ANALYZE collecte ensuite les statistiques de l'expression."
                preparation = [creer_index(table, [expression]), f"ANALYZE {table}"]
                resultat.append(recommandation("Fonction appliquée à une colonne", gravite(noeud, noeuds[0]), constat, conseil, preparation, None, position))
    return resultat


def regle_motif(noeuds, catalogue_tables, requete):
    resultat = []
    for position, noeud, description, conservees in scans_filtres(noeuds, catalogue_tables):
        table = noeud["Relation Name"]
        for colonne, operateur, valeur in comparaisons(noeud["Filter"], description["colonnes"]):
            if operateur not in ("~~", "~~*"):
                continue
            motif = valeur.strip("'")
            constat = constat_scan(noeud, description, conservees)
            if operateur == "~~*" or motif[:1] in ("%", "_"):
                element = f"{colonne} gin_trgm_ops"
                conseil = f"Le motif {motif} commence par un joker : aucun index B-tree ne peut l'exploiter. Un index GIN sur les trigrammes (extension pg_trgm) découpe {colonne} en séquences de trois caractères et permet de retrouver les sous-chaînes."
                preparation = ["CREATE EXTENSION IF NOT EXISTS pg_trgm", creer_index(table, [element], "gin"), f"ANALYZE {table}"]
            else:
                element = f"{colonne} text_pattern_ops"
                conseil = f"Le motif {motif} a un préfixe fixe : c'est une plage de valeurs. Avec une collation autre que C, un index B-tree ordinaire ne sert pas pour LIKE ; il faut la classe d'opérateurs text_pattern_ops, qui compare caractère par caractère."
                preparation = [creer_index(table, [element])]
            if not couvert(description, [element]):
                resultat.append(recommandation("Recherche de motif LIKE", gravite(noeud, noeuds[0]), constat, conseil, preparation, None, position))
    return resultat


def regle_tri(noeuds, catalogue_tables, requete):
    resultat = []
    for position, noeud in enumerate(noeuds):
        if noeud["Node Type"] != "Sort":
            continue
        cles = ", ".join(noeud["Sort Key"])
        if noeud.get("Sort Space Type") == "Disk":
            memoire = math.ceil(noeud["Sort Space Used"] * 3 / 1024)
            constat = f"Tri sur {cles} effectué sur disque (méthode {noeud['Sort Method']}, {nombre(noeud['Sort Space Used'])} ko écrits) car il dépasse work_mem."
            conseil = f"Augmenter work_mem pour cette requête (environ {memoire} Mo) afin que le tri se fasse en mémoire. SET LOCAL limite le changement à la transaction."
            resultat.append(recommandation("Tri sur disque", gravite(noeud, noeuds[0]), constat, conseil, [f"SET LOCAL work_mem = '{memoire}MB'"], None, position))
        source = noeud["Plans"][0]
        if position == 0 or noeuds[position - 1]["Node Type"] != "Limit" or source["Node Type"] != "Seq Scan":
            continue
        table = source["Relation Name"]
        description = catalogue_tables[table]
        correspondances = [CLE_TRI.match(cle) for cle in noeud["Sort Key"]]
        if description["lignes"] < SEUIL_LIGNES or not all(correspondances):
            continue
        elements = [m[1] + m[2] for m in correspondances]
        if any(m[1] not in description["colonnes"] for m in correspondances) or couvert(description, elements):
            continue
        constat = f"Pour ne garder que {nombre(noeuds[position - 1]['Plan Rows'])} lignes, toute la table {table} ({nombre(description['lignes'])} lignes) est lue puis triée sur {cles}."
        conseil = f"Créer un index sur ({', '.join(elements)}) : l'index fournit les lignes déjà triées et l'exécution s'arrête dès que la limite est atteinte, sans lire le reste de la table."
        resultat.append(recommandation("Tri évitable par un index", gravite(noeud, noeuds[0]), constat, conseil, [creer_index(table, elements)], None, position))
    return resultat


def interrompus(noeuds):
    resultat = set()
    for noeud in noeuds:
        if noeud["Node Type"] == "Limit":
            resultat.update(id(element) for element in parcourir(noeud))
    return resultat


def regle_estimation(noeuds, catalogue_tables, requete):
    resultat = []
    partiels = interrompus(noeuds)
    for position, noeud in enumerate(noeuds):
        if noeud["Node Type"] not in SCANS or "Actual Rows" not in noeud:
            continue
        if noeud["Actual Loops"] > 1 or id(noeud) in partiels:
            continue
        estimees = noeud["Plan Rows"]
        observees = noeud["Actual Rows"]
        if facteur_estimation(noeud) < SEUIL_ESTIMATION or max(estimees, observees) < 100:
            continue
        table = noeud["Relation Name"]
        description = catalogue_tables[table]
        texte = " ".join(noeud.get(cle, "") for cle in ("Filter", "Index Cond", "Recheck Cond"))
        if "SubPlan" in texte or expressions(texte, description["colonnes"]):
            continue
        colonnes = list(dict.fromkeys(colonne for colonne, _, _ in comparaisons(texte, description["colonnes"])))
        if not colonnes:
            continue
        constat = f"Sur {table}, l'optimiseur estimait {nombre(estimees)} lignes mais en a obtenu {nombre(observees)} (erreur d'un facteur {facteur_estimation(noeud):.0f}). Une mauvaise estimation peut conduire à un mauvais choix de plan."
        if len(colonnes) >= 2:
            nom = nom_objet("stat", table, colonnes)
            conseil = f"Les colonnes {', '.join(colonnes)} sont corrélées : PostgreSQL suppose par défaut leur indépendance et multiplie les sélectivités. Des statistiques étendues (CREATE STATISTICS) mesurent les dépendances fonctionnelles entre ces colonnes."
            preparation = [f"CREATE STATISTICS {nom} ON {', '.join(colonnes)} FROM {table}", f"ANALYZE {table}"]
        else:
            conseil = f"Les statistiques de {table} sont probablement obsolètes : exécuter ANALYZE pour les recalculer."
            preparation = [f"ANALYZE {table}"]
        resultat.append(recommandation("Estimation de cardinalité erronée", gravite(noeud, noeuds[0]), constat, conseil, preparation, None, position))
    return resultat


def alias_valide(table, alias):
    if alias is None or alias.upper() in MOTS_CLES:
        return table
    return alias


def reecrire_not_in(requete):
    correspondance = NOT_IN.search(requete)
    if correspondance is None:
        return requete
    externe, interne, table, alias, filtre = correspondance.groups()
    if "." not in externe:
        premiere = PREMIERE_TABLE.search(requete)
        externe = f"{alias_valide(premiere[1], premiere[2])}.{externe}"
    alias = alias_valide("s", alias)
    condition = f"{alias}.{interne.split('.')[-1]} = {externe}"
    if filtre:
        condition += f" AND ({filtre.strip()})"
    remplacement = f"NOT EXISTS (SELECT 1 FROM {table} {alias} WHERE {condition})"
    return requete[:correspondance.start()] + remplacement + requete[correspondance.end():]


def regle_not_in(noeuds, catalogue_tables, requete):
    correspondance = NOT_IN.search(requete)
    if correspondance is None:
        return []
    filtres = [noeud for noeud in noeuds if "SubPlan" in noeud.get("Filter", "")]
    noeud = filtres[0] if filtres else noeuds[0]
    table = correspondance[3]
    colonne = correspondance[2].split(".")[-1]
    nullable = catalogue_tables.get(table, {"colonnes": {}})["colonnes"].get(colonne, True)
    constat = f"La condition NOT IN (sous-requête) est évaluée par un {'SubPlan haché' if 'hashed' in noeud.get('Filter', '') else 'SubPlan rejoué pour chaque ligne'} : {noeud.get('Filter', '')}."
    conseil = "Réécrire NOT IN en NOT EXISTS : l'optimiseur le transforme en anti-jointure (Anti Join) par hachage ou par index, au lieu de parcourir la sous-requête pour chaque ligne."
    if nullable:
        conseil += f" Attention : {table}.{colonne} accepte NULL, et NOT IN renvoie alors un résultat vide si la sous-requête contient un NULL ; vérifier que la réécriture correspond à l'intention."
    else:
        conseil += f" La réécriture est équivalente car {table}.{colonne} est déclarée NOT NULL."
    return [recommandation("Sous-requête NOT IN", gravite(noeud, noeuds[0]), constat, conseil, [], reecrire_not_in(requete), noeuds.index(noeud))]


def regle_etoile(noeuds, catalogue_tables, requete):
    if not SELECT_ETOILE.search(requete):
        return []
    constat = "La requête sélectionne toutes les colonnes avec SELECT *."
    conseil = "Lister uniquement les colonnes utiles : moins de données lues et transférées, et un index couvrant peut alors répondre seul (Index Only Scan)."
    return [recommandation("SELECT *", "info", constat, conseil)]


REECRITURES = {"Fonction appliquée à une colonne": reecrire_dates, "Sous-requête NOT IN": reecrire_not_in}
REGLES = [regle_filtre, regle_jointure, regle_fonction, regle_motif, regle_tri, regle_estimation, regle_not_in, regle_etoile]


def dedoublonner(recommandations):
    vues = set()
    resultat = []
    for element in recommandations:
        cle = (tuple(element["preparation"]), element["requete"], element["regle"])
        if cle not in vues:
            vues.add(cle)
            resultat.append(element)
    return resultat


def recommander(plan, catalogue_tables, requete):
    noeuds = parcourir(plan["Plan"])
    recommandations = []
    for regle in REGLES:
        recommandations += regle(noeuds, catalogue_tables, requete)
    return dedoublonner(recommandations)


def analyser(connexion, requete, preparation=()):
    mesure = mesurer(connexion, requete, preparation)
    try:
        preparer(connexion, preparation)
        catalogue_tables = catalogue(connexion, parcourir(mesure["Plan"]))
    finally:
        connexion.rollback()
    return mesure, recommander(mesure, catalogue_tables, requete)


def combiner(instructions):
    uniques = list(dict.fromkeys(instructions))
    return sorted(uniques, key=lambda instruction: instruction.startswith("ANALYZE"))


def appliquer(requete, recommandations):
    preparation = []
    for element in recommandations:
        preparation += element["preparation"]
        if element["requete"] is not None:
            requete = REECRITURES[element["regle"]](requete)
    return requete, preparation


def verdict(avant, apres):
    if avant["Temps"] is None and apres["Temps"] is not None:
        return "validée"
    if avant["Temps"] is None or apres["Temps"] is None:
        return "non mesurable"
    if avant["Temps"] / max(apres["Temps"], 0.001) >= SEUIL_GAIN:
        return "validée"
    if erreur_estimation(apres["Plan"]) * 2 <= erreur_estimation(avant["Plan"]):
        return "estimation corrigée"
    return "sans effet"


def gain(avant, apres):
    if avant["Temps"] is None or apres["Temps"] is None:
        return None
    return avant["Temps"] / max(apres["Temps"], 0.001)


def evaluer(connexion, requete, recommandations, avant, base=()):
    resultats = []
    for element in recommandations:
        if not element["preparation"] and element["requete"] is None:
            continue
        version, preparation = appliquer(requete, [element])
        apres = mesurer(connexion, version, combiner(list(base) + preparation))
        resultats.append({"recommandation": element, "apres": apres, "gain": gain(avant, apres), "verdict": verdict(avant, apres)})
    retenues = []
    meilleure = avant
    for resultat in sorted(resultats, key=lambda r: r["gain"] or 0, reverse=True):
        essai = retenues + [resultat["recommandation"]]
        version, preparation = appliquer(requete, essai)
        mesure = resultat["apres"] if not retenues else mesurer(connexion, version, combiner(list(base) + preparation))
        if verdict(meilleure, mesure) != "sans effet":
            retenues = essai
            meilleure = mesure
    return resultats, retenues, meilleure


def optimiser(connexion, requete, passes=3):
    etapes = []
    preparation = []
    version = requete
    for _ in range(passes):
        avant, recommandations = analyser(connexion, version, preparation)
        resultats, retenues, apres = evaluer(connexion, version, recommandations, avant, preparation)
        etapes.append({"requete": version, "preparation": preparation, "avant": avant, "recommandations": recommandations, "resultats": resultats, "retenues": retenues, "apres": apres})
        if not retenues:
            break
        version, ajout = appliquer(version, retenues)
        preparation = combiner(preparation + ajout)
    return etapes


def bilan(etapes):
    version, ajout = appliquer(etapes[-1]["requete"], etapes[-1]["retenues"])
    preparation = combiner(etapes[-1]["preparation"] + ajout)
    avant = etapes[0]["avant"]
    apres = etapes[-1]["apres"]
    return {"requete": version, "preparation": preparation, "avant": avant, "apres": apres, "gain": gain(avant, apres)}


def libelle(noeud):
    lignes = [noeud["Node Type"]]
    if "Relation Name" in noeud:
        lignes.append(noeud["Relation Name"])
    if "Index Name" in noeud:
        lignes.append(noeud["Index Name"])
    lignes.append(f"{nombre(reelles(noeud))} ligne(s), estimé {nombre(noeud['Plan Rows'])}")
    if "Actual Total Time" in noeud:
        lignes.append(f"{duree(noeud):.1f} ms".replace(".", ","))
    return "\\n".join(lignes)


def aretes(noeud, position, liste):
    suivant = position + 1
    for enfant in noeud.get("Plans", []):
        liste.append((position, suivant))
        suivant = aretes(enfant, suivant, liste)
    return suivant


def vers_dot(racine, signales=()):
    lignes = ["digraph {", 'node [shape=box, style="rounded,filled", fillcolor=white, fontname=Helvetica, fontsize=10];']
    for position, noeud in enumerate(parcourir(racine)):
        couleur = 'fillcolor="#fde3d3", color="#c2410c"' if position in signales else 'color="#1e3a8a"'
        lignes.append(f'{position} [label="{libelle(noeud)}", {couleur}];')
    liste = []
    aretes(racine, 0, liste)
    for parent, enfant in liste:
        lignes.append(f"{parent} -> {enfant};")
    lignes.append("}")
    return "\n".join(lignes)


def temps(valeur):
    if valeur is None:
        return "interrompue (> 60 s)"
    if valeur < 1:
        return f"{valeur:.3f} ms".replace(".", ",")
    return f"{nombre(valeur)} ms"


def facteur(valeur):
    if valeur is None:
        return "—"
    return f"× {valeur:,.1f}".replace(",", " ").replace(".", ",")


def rapport(etapes):
    resume = bilan(etapes)
    lignes = ["# Rapport d'optimisation", "", "## Requête initiale", "", "```sql", etapes[0]["requete"], "```", ""]
    lignes += [f"- Temps initial : {temps(resume['avant']['Temps'])}", f"- Temps optimisé : {temps(resume['apres']['Temps'])}", f"- Gain : {facteur(resume['gain'])}", f"- Passes : {len(etapes)}", ""]
    for numero, etape in enumerate(etapes, 1):
        lignes += [f"## Passe {numero}", "", "```sql", etape["requete"], "```", "", f"Temps mesuré : {temps(etape['avant']['Temps'])}", ""]
        for element in etape["recommandations"]:
            lignes += [f"### {element['regle']} (gravité {element['gravite']})", "", f"**Constat.** {element['constat']}", "", f"**Recommandation.** {element['conseil']}", ""]
            if element["preparation"] or element["requete"]:
                lignes += ["```sql"] + [f"{instruction};" for instruction in element["preparation"]] + ([element["requete"]] if element["requete"] else []) + ["```", ""]
        if etape["resultats"]:
            lignes += ["| Recommandation | Temps après | Gain | Verdict |", "|---|---|---|---|"]
            for resultat in etape["resultats"]:
                lignes.append(f"| {resultat['recommandation']['regle']} | {temps(resultat['apres']['Temps'])} | {facteur(resultat['gain'])} | {resultat['verdict']} |")
            lignes.append("")
        lignes += [f"Retenues : {', '.join(element['regle'] for element in etape['retenues']) or 'aucune'}", ""]
    lignes += ["## Version optimisée", "", "```sql"] + [f"{instruction};" for instruction in resume["preparation"]] + ["", resume["requete"], "```", ""]
    return "\n".join(lignes)
