SELECT setseed(0.42);

CREATE TABLE clients (
    id integer PRIMARY KEY,
    nom text NOT NULL,
    prenom text NOT NULL,
    email text NOT NULL,
    ville text NOT NULL,
    pays text NOT NULL,
    date_inscription date NOT NULL
);

CREATE TABLE produits (
    id integer PRIMARY KEY,
    nom text NOT NULL,
    categorie text NOT NULL,
    prix numeric(8, 2) NOT NULL
);

CREATE TABLE commandes (
    id integer PRIMARY KEY,
    client_id integer NOT NULL REFERENCES clients (id),
    date_commande timestamp NOT NULL,
    statut text NOT NULL,
    montant numeric(10, 2) NOT NULL
);

CREATE TABLE lignes_commande (
    id integer PRIMARY KEY,
    commande_id integer NOT NULL REFERENCES commandes (id),
    produit_id integer NOT NULL REFERENCES produits (id),
    quantite integer NOT NULL,
    prix_unitaire numeric(8, 2) NOT NULL
);

CREATE TEMPORARY TABLE lieux (numero integer, ville text, pays text);

INSERT INTO lieux
SELECT numero - 1, ville, pays
FROM unnest(ARRAY[
    'Paris', 'Lyon', 'Marseille', 'Toulouse', 'Lille',
    'Berlin', 'Munich', 'Hambourg', 'Cologne', 'Francfort',
    'Madrid', 'Barcelone', 'Valence', 'Séville', 'Bilbao',
    'Rome', 'Milan', 'Naples', 'Turin', 'Florence',
    'Londres', 'Manchester', 'Liverpool', 'Leeds', 'Bristol',
    'Lisbonne', 'Porto', 'Braga', 'Coimbra', 'Faro',
    'Bruxelles', 'Anvers', 'Gand', 'Liège', 'Bruges',
    'Amsterdam', 'Rotterdam', 'Utrecht', 'Eindhoven', 'La Haye',
    'Genève', 'Zurich', 'Bâle', 'Berne', 'Lausanne',
    'Vienne', 'Graz', 'Linz', 'Salzbourg', 'Innsbruck',
    'Varsovie', 'Cracovie', 'Gdansk', 'Wroclaw', 'Poznan',
    'Prague', 'Brno', 'Ostrava', 'Plzen', 'Olomouc',
    'Stockholm', 'Göteborg', 'Malmö', 'Uppsala', 'Västerås',
    'Oslo', 'Bergen', 'Trondheim', 'Stavanger', 'Tromso',
    'Copenhague', 'Aarhus', 'Odense', 'Aalborg', 'Esbjerg',
    'Dublin', 'Cork', 'Galway', 'Limerick', 'Waterford',
    'Athènes', 'Thessalonique', 'Patras', 'Héraklion', 'Larissa',
    'Alger', 'Oran', 'Constantine', 'Annaba', 'Blida',
    'Casablanca', 'Rabat', 'Marrakech', 'Fès', 'Tanger',
    'Tunis', 'Sfax', 'Sousse', 'Kairouan', 'Bizerte'
]) WITH ORDINALITY AS v (ville, numero)
JOIN unnest(ARRAY[
    'France', 'Allemagne', 'Espagne', 'Italie', 'Royaume-Uni',
    'Portugal', 'Belgique', 'Pays-Bas', 'Suisse', 'Autriche',
    'Pologne', 'Tchéquie', 'Suède', 'Norvège', 'Danemark',
    'Irlande', 'Grèce', 'Algérie', 'Maroc', 'Tunisie'
]) WITH ORDINALITY AS p (pays, rang) ON p.rang = (v.numero - 1) / 5 + 1;

INSERT INTO clients
SELECT i,
       (ARRAY['Martin', 'Bernard', 'Thomas', 'Petit', 'Robert', 'Richard', 'Durand', 'Dubois', 'Moreau', 'Laurent',
              'Simon', 'Michel', 'Lefebvre', 'Leroy', 'Roux', 'David', 'Bertrand', 'Morel', 'Fournier', 'Girard',
              'Bonnet', 'Dupont', 'Lambert', 'Fontaine', 'Rousseau', 'Vincent', 'Muller', 'Lefevre', 'Faure', 'Andre',
              'Mercier', 'Blanc', 'Guerin', 'Boyer', 'Garnier', 'Chevalier', 'Francois', 'Legrand', 'Gauthier', 'Garcia',
              'Perrin', 'Robin', 'Clement', 'Morin', 'Nicolas', 'Henry', 'Roussel', 'Mathieu', 'Gautier', 'Marchand'])[1 + floor(random() * 50)::int],
       (ARRAY['Camille', 'Louis', 'Emma', 'Gabriel', 'Léa', 'Raphaël', 'Chloé', 'Arthur', 'Inès', 'Jules',
              'Sarah', 'Adam', 'Yasmine', 'Lucas', 'Amira', 'Hugo', 'Nour', 'Nathan', 'Lina', 'Mohamed'])[1 + floor(random() * 20)::int],
       'client' || i || '@exemple.fr',
       l.ville,
       l.pays,
       date '2018-01-01' + floor(random() * 2900)::int
FROM generate_series(1, 100000) AS i
JOIN lieux AS l ON l.numero = (i * 37) % 100;

INSERT INTO produits
SELECT i,
       (ARRAY['Lampe', 'Chaise', 'Table', 'Stylo', 'Cahier', 'Casque', 'Clavier', 'Souris', 'Écran', 'Sac',
              'Montre', 'Tasse', 'Livre', 'Ballon', 'Veste', 'Chaussure', 'Câble', 'Batterie', 'Enceinte', 'Coussin'])[1 + i % 20]
           || ' modèle ' || i,
       (ARRAY['Maison', 'Bureau', 'Informatique', 'Sport', 'Mode', 'Livres', 'Audio', 'Cuisine'])[1 + i % 8],
       round((2 + random() * 300)::numeric, 2)
FROM generate_series(1, 10000) AS i;

INSERT INTO commandes
SELECT i,
       1 + floor(random() * 100000)::int,
       timestamp '2021-01-01' + random() * interval '1825 days',
       CASE
           WHEN r < 0.80 THEN 'livree'
           WHEN r < 0.90 THEN 'expediee'
           WHEN r < 0.97 THEN 'en_cours'
           ELSE 'annulee'
       END,
       round((5 + random() * 495)::numeric, 2)
FROM (SELECT i, random() AS r FROM generate_series(1, 1000000) AS i) AS g;

INSERT INTO lignes_commande
SELECT i,
       1 + floor(random() * 1000000)::int,
       1 + floor(random() * 9950)::int,
       1 + floor(random() * 5)::int,
       round((2 + random() * 300)::numeric, 2)
FROM generate_series(1, 3000000) AS i;

VACUUM ANALYZE;
