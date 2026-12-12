import altair as alt
import pandas as pd
import psycopg
import streamlit as st
from optimiseur import connecter, optimiser, bilan, vers_dot, identiques, rapport, temps, facteur
from requetes import EXEMPLES

st.set_page_config(page_title="Assistant d'optimisation SQL", layout="wide")
st.title("Assistant d'optimisation de requêtes SQL")
st.caption("PostgreSQL 16 · EXPLAIN ANALYZE · base boutique : 100 000 clients, 10 000 produits, 1 000 000 commandes, 3 000 000 lignes de commande")


@st.cache_resource
def obtenir_connexion():
    return connecter()


try:
    connexion = obtenir_connexion()
except psycopg.OperationalError:
    st.error("Base inaccessible : lancer « docker compose up -d » dans le dossier du projet.")
    st.stop()

exemple = st.selectbox("Exemple", list(EXEMPLES))
requete = st.text_area("Requête SQL", EXEMPLES[exemple], height=90)

if st.button("Analyser et optimiser", type="primary"):
    with st.spinner("EXPLAIN ANALYZE, application des règles et mesure des recommandations…"):
        try:
            st.session_state.etapes = optimiser(connexion, requete)
            st.session_state.requete = requete
        except psycopg.Error as erreur:
            connexion.rollback()
            st.error(str(erreur))
            st.stop()

if st.session_state.get("requete") != requete:
    st.stop()

etapes = st.session_state.etapes
resume = bilan(etapes)

colonnes = st.columns(4)
colonnes[0].metric("Temps initial", temps(resume["avant"]["Temps"]))
colonnes[1].metric("Temps optimisé", temps(resume["apres"]["Temps"]))
colonnes[2].metric("Gain", facteur(resume["gain"]))
colonnes[3].metric("Passes d'analyse", len(etapes))

onglets = st.tabs([f"Passe {numero}" for numero in range(1, len(etapes) + 1)] + ["Bilan"])

for onglet, etape in zip(onglets, etapes):
    with onglet:
        st.code(etape["requete"], language="sql")
        if etape["preparation"]:
            st.caption("Objets créés par les passes précédentes (dans une transaction annulée après la mesure) :")
            st.code(";\n".join(etape["preparation"]) + ";", language="sql")
        signales = [element["noeud"] for element in etape["recommandations"] if element["noeud"] is not None]
        gauche, droite = st.columns(2)
        gauche.write(f"Plan d'exécution mesuré — {temps(etape['avant']['Temps'])}")
        gauche.graphviz_chart(vers_dot(etape["avant"]["Plan"], signales))
        droite.write(f"Plan avec les recommandations retenues — {temps(etape['apres']['Temps'])}")
        droite.graphviz_chart(vers_dot(etape["apres"]["Plan"]))
        verdicts = {id(r["recommandation"]): r for r in etape["resultats"]}
        if not etape["recommandations"]:
            st.success("Aucun problème détecté dans ce plan.")
        for element in etape["recommandations"]:
            mesure = verdicts.get(id(element))
            titre = f"{element['regle']} — gravité {element['gravite']}"
            if mesure:
                titre += f" — {mesure['verdict']} ({facteur(mesure['gain'])})"
            if element in etape["retenues"]:
                titre += " — retenue"
            with st.expander(titre, expanded=element in etape["retenues"]):
                st.write(f"**Constat.** {element['constat']}")
                st.write(f"**Recommandation.** {element['conseil']}")
                if element["preparation"]:
                    st.code(";\n".join(element["preparation"]) + ";", language="sql")
                if element["requete"]:
                    st.code(element["requete"], language="sql")
                if mesure:
                    st.write(f"Temps mesuré avec cette seule recommandation : {temps(mesure['apres']['Temps'])}")
        lignes = [{"Recommandation": r["recommandation"]["regle"], "Temps après": temps(r["apres"]["Temps"]), "Gain": facteur(r["gain"]), "Verdict": r["verdict"], "Retenue": "oui" if r["recommandation"] in etape["retenues"] else "non"} for r in etape["resultats"]]
        if lignes:
            st.table(lignes)

with onglets[-1]:
    st.write("Version optimisée à appliquer :")
    script = [f"{instruction};" for instruction in resume["preparation"]] + ["", resume["requete"]]
    st.code("\n".join(script).strip(), language="sql")
    evolution = [{"Étape": "Initiale", "Temps (ms)": etapes[0]["avant"]["Temps"] or 60000}]
    evolution += [{"Étape": f"Après passe {numero}", "Temps (ms)": etape["apres"]["Temps"] or 60000} for numero, etape in enumerate(etapes, 1)]
    graphique = alt.Chart(pd.DataFrame(evolution)).mark_bar(color="#1e3a8a").encode(x=alt.X("Étape:N", sort=None, axis=alt.Axis(labelAngle=0)), y=alt.Y("Temps (ms):Q", scale=alt.Scale(type="log")), y2=alt.datum(0.01))
    st.altair_chart(graphique, width="stretch")
    if resume["requete"] != etapes[0]["requete"] and st.button("Vérifier que la requête réécrite renvoie les mêmes lignes"):
        with st.spinner("Exécution des deux requêtes…"):
            if identiques(connexion, etapes[0]["requete"], resume["requete"]):
                st.success("Résultats identiques.")
            else:
                st.error("Les résultats diffèrent.")
    st.download_button("Télécharger le rapport (Markdown)", rapport(etapes), "rapport_optimisation.md")
