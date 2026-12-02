#!/usr/bin/env python3
"""Source lisible du référentiel Romans & Essais → data/novels_referentiel.json.

Ce socle garantit un catalogue équilibré en français sur 8 grandes catégories
(Fiction & Non-fiction : Littérature, Roman historique, SF & Fantasy, Polar,
Philosophie, Développement personnel & Psychologie, Histoire & Biographies,
Sciences & Société), enrichi ensuite par Hardcover (notes, votes, pages,
couvertures) et Wikipédia FR / Open Library (résumés et titres français).

Usage :
  python scripts/build_novels_referentiel.py
"""
import json
import re
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UPDATED_AT = "2026-12-02"

CATEGORIES = {
    "litterature": {"label": "Littérature & Classiques", "short": "Littérature", "emoji": "✒️", "kind": "fiction"},
    "historique": {"label": "Roman historique", "short": "Historique", "emoji": "🏰", "kind": "fiction"},
    "sff": {"label": "SF & Fantasy", "short": "SF & Fantasy", "emoji": "🚀", "kind": "fiction"},
    "polar": {"label": "Polar & Thriller", "short": "Polar", "emoji": "🕵️", "kind": "fiction"},
    "philo": {"label": "Philosophie", "short": "Philosophie", "emoji": "🦉", "kind": "nonfiction"},
    "devperso": {"label": "Dev perso & Psycho", "short": "Dev perso", "emoji": "🌱", "kind": "nonfiction"},
    "histoire": {"label": "Histoire & Biographies", "short": "Histoire & Bio", "emoji": "🌍", "kind": "nonfiction"},
    "sciences": {"label": "Sciences & Société", "short": "Sciences", "emoji": "🔬", "kind": "nonfiction"},
}

# Tuple : (titre_fr, catégorie, auteur(s), année, extras)
# extras optionnels :
#   hc     : titre anglais / requête Hardcover précise
#   alt    : titre original affiché en sous-titre
#   awards : liste de distinctions (ex. ["Prix Goncourt 2013"])
#   fr     : True si auteur francophone
#   pages  : estimation de pages (écrasée si Hardcover fournit un chiffre fiable)
#   wiki   : titre exact de l'article Wikipédia FR si ambigu
T = [
    # =========================================================================
    # 1. LITTÉRATURE & CLASSIQUES
    # =========================================================================
    ("L'Étranger", "litterature", "Albert Camus", 1942, {"hc": "The Stranger Albert Camus", "fr": True, "pages": 185, "awards": ["Nobel de littérature"], "wiki": "L'Étranger"}),
    ("La Peste", "litterature", "Albert Camus", 1947, {"hc": "The Plague Albert Camus", "fr": True, "pages": 320, "awards": ["Nobel de littérature"]}),
    ("Les Misérables", "litterature", "Victor Hugo", 1862, {"hc": "Les Miserables", "fr": True, "pages": 1463}),
    ("Le Petit Prince", "litterature", "Antoine de Saint-Exupéry", 1943, {"hc": "The Little Prince Saint-Exupery", "fr": True, "pages": 96}),
    ("Madame Bovary", "litterature", "Gustave Flaubert", 1857, {"hc": "Madame Bovary Flaubert", "fr": True, "pages": 448}),
    ("Germinal", "litterature", "Émile Zola", 1885, {"hc": "Germinal Emile Zola", "fr": True, "pages": 592}),
    ("Au Bonheur des Dames", "litterature", "Émile Zola", 1883, {"hc": "The Ladies' Paradise Emile Zola", "fr": True, "pages": 512}),
    ("Le Rouge et le Noir", "litterature", "Stendhal", 1830, {"hc": "The Red and the Black Stendhal", "fr": True, "pages": 608}),
    ("Bel-Ami", "litterature", "Guy de Maupassant", 1885, {"hc": "Bel-Ami Maupassant", "fr": True, "pages": 416}),
    ("Voyage au bout de la nuit", "litterature", "Louis-Ferdinand Céline", 1932, {"hc": "Journey to the End of the Night Celine", "fr": True, "pages": 505, "awards": ["Prix Renaudot"]}),
    ("Du côté de chez Swann", "litterature", "Marcel Proust", 1913, {"hc": "Swann's Way Marcel Proust", "fr": True, "pages": 528}),
    ("La Promesse de l'aube", "litterature", "Romain Gary", 1960, {"hc": "Promise at Dawn Romain Gary", "fr": True, "pages": 384}),
    ("La Vie devant soi", "litterature", "Romain Gary", 1975, {"hc": "The Life Before Us Romain Gary", "fr": True, "pages": 272, "awards": ["Prix Goncourt 1975"]}),
    ("L'Amant", "litterature", "Marguerite Duras", 1984, {"hc": "The Lover Marguerite Duras", "fr": True, "pages": 144, "awards": ["Prix Goncourt 1984"]}),
    ("Petit Pays", "litterature", "Gaël Faye", 2016, {"hc": "Small Country Gael Faye", "fr": True, "pages": 224, "awards": ["Goncourt des lycéens"]}),
    ("L'Anomalie", "litterature", "Hervé Le Tellier", 2020, {"hc": "The Anomaly Herve Le Tellier", "fr": True, "pages": 336, "awards": ["Prix Goncourt 2020"]}),
    ("La Plus Secrète Mémoire des hommes", "litterature", "Mohamed Mbougar Sarr", 2021, {"hc": "The Most Secret Memory of Men", "fr": True, "pages": 464, "awards": ["Prix Goncourt 2021"]}),
    ("Chanson douce", "litterature", "Leïla Slimani", 2016, {"hc": "The Perfect Nanny Leila Slimani", "fr": True, "pages": 240, "awards": ["Prix Goncourt 2016"]}),
    ("Changer l'eau des fleurs", "litterature", "Valérie Perrin", 2018, {"hc": "Fresh Water for Flowers Valerie Perrin", "fr": True, "pages": 664}),
    ("Soumission", "litterature", "Michel Houellebecq", 2015, {"hc": "Submission Michel Houellebecq", "fr": True, "pages": 304}),
    ("Crime et Châtiment", "litterature", "Fiodor Dostoïevski", 1866, {"hc": "Crime and Punishment", "alt": "Crime and Punishment", "pages": 671}),
    ("Les Frères Karamazov", "litterature", "Fiodor Dostoïevski", 1880, {"hc": "The Brothers Karamazov Dostoevsky", "pages": 824}),
    ("Guerre et Paix", "litterature", "Léon Tolstoï", 1869, {"hc": "War and Peace Leo Tolstoy", "pages": 1225}),
    ("Anna Karénine", "litterature", "Léon Tolstoï", 1877, {"hc": "Anna Karenina Leo Tolstoy", "pages": 864}),
    ("Cent ans de solitude", "litterature", "Gabriel García Márquez", 1967, {"hc": "One Hundred Years of Solitude Garcia Marquez", "alt": "Cien años de soledad", "pages": 448, "awards": ["Nobel de littérature"]}),
    ("Ne tirez pas sur l'oiseau moqueur", "litterature", "Harper Lee", 1960, {"hc": "To Kill a Mockingbird Harper Lee", "alt": "To Kill a Mockingbird", "pages": 336, "awards": ["Prix Pulitzer"]}),
    ("Les Raisins de la colère", "litterature", "John Steinbeck", 1939, {"hc": "The Grapes of Wrath Steinbeck", "alt": "The Grapes of Wrath", "pages": 464, "awards": ["Prix Pulitzer", "Nobel de littérature"]}),
    ("Des souris et des hommes", "litterature", "John Steinbeck", 1937, {"hc": "Of Mice and Men Steinbeck", "alt": "Of Mice and Men", "pages": 112}),
    ("Gatsby le Magnifique", "litterature", "F. Scott Fitzgerald", 1925, {"hc": "The Great Gatsby Fitzgerald", "alt": "The Great Gatsby", "pages": 180}),
    ("L'Attrape-cœurs", "litterature", "J.D. Salinger", 1951, {"hc": "The Catcher in the Rye Salinger", "alt": "The Catcher in the Rye", "pages": 234}),
    ("Orgueil et Préjugés", "litterature", "Jane Austen", 1813, {"hc": "Pride and Prejudice Jane Austen", "alt": "Pride and Prejudice", "pages": 432}),
    ("Le Portrait de Dorian Gray", "litterature", "Oscar Wilde", 1890, {"hc": "The Picture of Dorian Gray Oscar Wilde", "alt": "The Picture of Dorian Gray", "pages": 254}),
    ("La Métamorphose", "litterature", "Franz Kafka", 1915, {"hc": "The Metamorphosis Franz Kafka", "alt": "Die Verwandlung", "pages": 96}),
    ("Le Procès", "litterature", "Franz Kafka", 1925, {"hc": "The Trial Franz Kafka", "alt": "Der Process", "pages": 256}),
    ("Le Maître et Marguerite", "litterature", "Mikhaïl Boulgakov", 1967, {"hc": "The Master and Margarita Bulgakov", "pages": 480}),
    ("L'Insoutenable Légèreté de l'être", "litterature", "Milan Kundera", 1984, {"hc": "The Unbearable Lightness of Being Kundera", "pages": 320}),
    ("Kafka sur le rivage", "litterature", "Haruki Murakami", 2002, {"hc": "Kafka on the Shore Murakami", "pages": 505}),
    ("La Ballade de l'impossible", "litterature", "Haruki Murakami", 1987, {"hc": "Norwegian Wood Murakami", "alt": "Norwegian Wood", "pages": 384}),
    ("L'Ombre du vent", "litterature", "Carlos Ruiz Zafón", 2001, {"hc": "The Shadow of the Wind Zafon", "alt": "La sombra del viento", "pages": 560}),
    ("L'Amie prodigieuse", "litterature", "Elena Ferrante", 2011, {"hc": "My Brilliant Friend Elena Ferrante", "alt": "L'amica geniale", "pages": 336}),
    ("La Route", "litterature", "Cormac McCarthy", 2006, {"hc": "The Road Cormac McCarthy", "alt": "The Road", "pages": 256, "awards": ["Prix Pulitzer"]}),
    ("Le Vieil Homme et la Mer", "litterature", "Ernest Hemingway", 1952, {"hc": "The Old Man and the Sea Hemingway", "alt": "The Old Man and the Sea", "pages": 128, "awards": ["Prix Pulitzer", "Nobel de littérature"]}),
    ("Frankenstein", "litterature", "Mary Shelley", 1818, {"hc": "Frankenstein Mary Shelley", "pages": 280}),
    ("Moby-Dick", "litterature", "Herman Melville", 1851, {"hc": "Moby-Dick Herman Melville", "pages": 635, "canon": True}),
    ("Don Quichotte", "litterature", "Miguel de Cervantes", 1605, {"hc": "Don Quixote Cervantes", "alt": "Don Quijote", "pages": 992, "canon": True}),
    ("L'Odyssée", "litterature", "Homère", -750, {"hc": "The Odyssey Homer", "alt": "The Odyssey", "pages": 541, "canon": True}),
    ("L'Iliade", "litterature", "Homère", -750, {"hc": "The Iliad Homer", "alt": "The Iliad", "pages": 683, "canon": True}),
    ("La Divine Comédie", "litterature", "Dante Alighieri", 1320, {"hc": "The Divine Comedy Dante", "alt": "Divina Commedia", "pages": 798, "canon": True}),
    ("Ulysse", "litterature", "James Joyce", 1922, {"hc": "Ulysses James Joyce", "alt": "Ulysses", "pages": 732, "canon": True}),
    ("Les Hauts de Hurlevent", "litterature", "Emily Brontë", 1847, {"hc": "Wuthering Heights Emily Bronte", "alt": "Wuthering Heights", "pages": 416, "canon": True}),
    ("Jane Eyre", "litterature", "Charlotte Brontë", 1847, {"hc": "Jane Eyre Charlotte Bronte", "pages": 532, "canon": True}),
    ("Dracula", "litterature", "Bram Stoker", 1897, {"hc": "Dracula Bram Stoker", "pages": 418}),
    ("Lolita", "litterature", "Vladimir Nabokov", 1955, {"hc": "Lolita Vladimir Nabokov", "pages": 368, "canon": True}),
    ("Le Père Goriot", "litterature", "Honoré de Balzac", 1835, {"hc": "Pere Goriot Balzac", "fr": True, "pages": 352, "canon": True}),
    ("Illusions perdues", "litterature", "Honoré de Balzac", 1843, {"hc": "Lost Illusions Balzac", "fr": True, "pages": 736, "canon": True}),
    ("Les Liaisons dangereuses", "litterature", "Pierre Choderlos de Laclos", 1782, {"hc": "Dangerous Liaisons Laclos", "fr": True, "pages": 448, "canon": True}),
    ("Le Désert des Tartares", "litterature", "Dino Buzzati", 1940, {"hc": "The Tartar Steppe Dino Buzzati", "alt": "Il deserto dei Tartari", "pages": 256, "canon": True}),
    ("La Montagne magique", "litterature", "Thomas Mann", 1924, {"hc": "The Magic Mountain Thomas Mann", "alt": "Der Zauberberg", "pages": 720, "awards": ["Nobel de littérature"], "canon": True}),
    ("Siddhartha", "litterature", "Hermann Hesse", 1922, {"hc": "Siddhartha Hermann Hesse", "pages": 152, "awards": ["Nobel de littérature"], "canon": True}),
    ("Le Loup des steppes", "litterature", "Hermann Hesse", 1927, {"hc": "Steppenwolf Hermann Hesse", "alt": "Der Steppenwolf", "pages": 256, "awards": ["Nobel de littérature"]}),
    ("Beloved", "litterature", "Toni Morrison", 1987, {"hc": "Beloved Toni Morrison", "pages": 324, "awards": ["Prix Pulitzer", "Nobel de littérature"], "canon": True}),
    ("Au cœur des ténèbres", "litterature", "Joseph Conrad", 1899, {"hc": "Heart of Darkness Joseph Conrad", "alt": "Heart of Darkness", "pages": 160, "canon": True}),
    ("L'Île au trésor", "litterature", "Robert Louis Stevenson", 1883, {"hc": "Treasure Island Stevenson", "alt": "Treasure Island", "pages": 288}),
    ("La Nausée", "litterature", "Jean-Paul Sartre", 1938, {"hc": "Nausea Jean-Paul Sartre", "fr": True, "pages": 256, "awards": ["Nobel de littérature"]}),
    ("Le Château", "litterature", "Franz Kafka", 1926, {"hc": "The Castle Franz Kafka", "alt": "Das Schloss", "pages": 416}),

    # =========================================================================
    # 2. ROMAN HISTORIQUE
    # =========================================================================
    ("Le Comte de Monte-Cristo", "historique", "Alexandre Dumas", 1844, {"hc": "The Count of Monte Cristo Dumas", "fr": True, "pages": 1276}),
    ("Les Trois Mousquetaires", "historique", "Alexandre Dumas", 1844, {"hc": "The Three Musketeers Dumas", "fr": True, "pages": 704}),
    ("Notre-Dame de Paris", "historique", "Victor Hugo", 1831, {"hc": "The Hunchback of Notre-Dame Victor Hugo", "fr": True, "pages": 544}),
    ("Les Rois maudits", "historique", "Maurice Druon", 1955, {"hc": "The Iron King Maurice Druon", "fr": True, "pages": 352}),
    ("Mémoires d'Hadrien", "historique", "Marguerite Yourcenar", 1951, {"hc": "Memoirs of Hadrian Yourcenar", "fr": True, "pages": 352}),
    ("L'Œuvre au noir", "historique", "Marguerite Yourcenar", 1968, {"hc": "The Abyss Marguerite Yourcenar", "fr": True, "pages": 416, "awards": ["Prix Femina"]}),
    ("Au revoir là-haut", "historique", "Pierre Lemaitre", 2013, {"hc": "The Great Swindle Pierre Lemaitre", "fr": True, "pages": 624, "awards": ["Prix Goncourt 2013"]}),
    ("Les Bienveillantes", "historique", "Jonathan Littell", 2006, {"hc": "The Kindly Ones Jonathan Littell", "fr": True, "pages": 912, "awards": ["Prix Goncourt 2006"]}),
    ("L'Ordre du jour", "historique", "Éric Vuillard", 2017, {"hc": "The Order of the Day Eric Vuillard", "fr": True, "pages": 160, "awards": ["Prix Goncourt 2017"]}),
    ("HHhH", "historique", "Laurent Binet", 2010, {"hc": "HHhH Laurent Binet", "fr": True, "pages": 448, "awards": ["Goncourt du premier roman"]}),
    ("Léon l'Africain", "historique", "Amin Maalouf", 1986, {"hc": "Leo Africanus Amin Maalouf", "fr": True, "pages": 368}),
    ("Samarcande", "historique", "Amin Maalouf", 1988, {"hc": "Samarkand Amin Maalouf", "fr": True, "pages": 384}),
    ("Les Piliers de la Terre", "historique", "Ken Follett", 1989, {"hc": "The Pillars of the Earth Ken Follett", "alt": "The Pillars of the Earth", "pages": 1008}),
    ("La Chute des géants", "historique", "Ken Follett", 2010, {"hc": "Fall of Giants Ken Follett", "alt": "Fall of Giants", "pages": 1008}),
    ("Le Nom de la rose", "historique", "Umberto Eco", 1980, {"hc": "The Name of the Rose Umberto Eco", "alt": "Il nome della rosa", "pages": 592, "awards": ["Prix Médicis étranger"]}),
    ("Shōgun", "historique", "James Clavell", 1975, {"hc": "Shogun James Clavell", "pages": 1152}),
    ("La Pierre et le Sabre", "historique", "Eiji Yoshikawa", 1935, {"hc": "Musashi Eiji Yoshikawa", "alt": "Musashi", "pages": 720}),
    ("La Voleuse de livres", "historique", "Markus Zusak", 2005, {"hc": "The Book Thief Markus Zusak", "alt": "The Book Thief", "pages": 584}),
    ("Toute la lumière que nous ne pouvons voir", "historique", "Anthony Doerr", 2014, {"hc": "All the Light We Cannot See Anthony Doerr", "alt": "All the Light We Cannot See", "pages": 544, "awards": ["Prix Pulitzer"]}),
    ("Moi, Claude", "historique", "Robert Graves", 1934, {"hc": "I, Claudius Robert Graves", "alt": "I, Claudius", "pages": 468}),
    ("Dans l'ombre des Tudors", "historique", "Hilary Mantel", 2009, {"hc": "Wolf Hall Hilary Mantel", "alt": "Wolf Hall", "pages": 650, "awards": ["Booker Prize"]}),
    ("Le Chant d'Achille", "historique", "Madeline Miller", 2011, {"hc": "The Song of Achilles Madeline Miller", "alt": "The Song of Achilles", "pages": 384}),
    ("Circé", "historique", "Madeline Miller", 2018, {"hc": "Circe Madeline Miller", "alt": "Circe", "pages": 400}),
    ("Pachinko", "historique", "Min Jin Lee", 2017, {"hc": "Pachinko Min Jin Lee", "pages": 512}),
    ("Le Dernier Royaume", "historique", "Bernard Cornwell", 2004, {"hc": "The Last Kingdom Bernard Cornwell", "alt": "The Last Kingdom", "pages": 352}),
    ("Le Médecin d'Ispahan", "historique", "Noah Gordon", 1986, {"hc": "The Physician Noah Gordon", "alt": "The Physician", "pages": 720}),
    ("Quo vadis", "historique", "Henryk Sienkiewicz", 1896, {"hc": "Quo Vadis Sienkiewicz", "pages": 592, "awards": ["Nobel de littérature"]}),
    ("Le Sympathisant", "historique", "Viet Thanh Nguyen", 2015, {"hc": "The Sympathizer Viet Thanh Nguyen", "alt": "The Sympathizer", "pages": 480, "awards": ["Prix Pulitzer"]}),
    ("Les Cerfs-volants de Kaboul", "historique", "Khaled Hosseini", 2003, {"hc": "The Kite Runner Khaled Hosseini", "alt": "The Kite Runner", "pages": 384}),
    ("Mille soleils splendides", "historique", "Khaled Hosseini", 2007, {"hc": "A Thousand Splendid Suns Khaled Hosseini", "alt": "A Thousand Splendid Suns", "pages": 416}),
    ("Un gentleman à Moscou", "historique", "Amor Towles", 2016, {"hc": "A Gentleman in Moscow Amor Towles", "alt": "A Gentleman in Moscow", "pages": 480}),
    ("La Maison aux esprits", "historique", "Isabel Allende", 1982, {"hc": "The House of the Spirits Isabel Allende", "alt": "La casa de los espíritus", "pages": 480}),
    ("À l'Ouest, rien de nouveau", "historique", "Erich Maria Remarque", 1929, {"hc": "All Quiet on the Western Front Remarque", "alt": "Im Westen nichts Neues", "pages": 296, "canon": True}),
    ("Le Guépard", "historique", "Giuseppe Tomasi di Lampedusa", 1958, {"hc": "The Leopard Lampedusa", "alt": "Il Gattopardo", "pages": 320, "canon": True}),

    # =========================================================================
    # 3. SF & FANTASY
    # =========================================================================
    ("Dune", "sff", "Frank Herbert", 1965, {"hc": "Dune Frank Herbert", "pages": 688, "awards": ["Prix Hugo", "Prix Nebula"]}),
    ("Fondation", "sff", "Isaac Asimov", 1951, {"hc": "Foundation Isaac Asimov", "alt": "Foundation", "pages": 256, "awards": ["Prix Hugo"]}),
    ("Les Robots", "sff", "Isaac Asimov", 1950, {"hc": "I, Robot Isaac Asimov", "alt": "I, Robot", "pages": 288}),
    ("1984", "sff", "George Orwell", 1949, {"hc": "1984 George Orwell", "pages": 328}),
    ("La Ferme des animaux", "sff", "George Orwell", 1945, {"hc": "Animal Farm George Orwell", "alt": "Animal Farm", "pages": 144}),
    ("Le Meilleur des mondes", "sff", "Aldous Huxley", 1932, {"hc": "Brave New World Aldous Huxley", "alt": "Brave New World", "pages": 288}),
    ("Fahrenheit 451", "sff", "Ray Bradbury", 1953, {"hc": "Fahrenheit 451 Ray Bradbury", "pages": 224}),
    ("Le Problème à trois corps", "sff", "Liu Cixin", 2008, {"hc": "The Three-Body Problem Cixin Liu", "alt": "The Three-Body Problem", "pages": 432, "awards": ["Prix Hugo"]}),
    ("Hypérion", "sff", "Dan Simmons", 1989, {"hc": "Hyperion Dan Simmons", "pages": 512, "awards": ["Prix Hugo"]}),
    ("La Stratégie Ender", "sff", "Orson Scott Card", 1985, {"hc": "Ender's Game Orson Scott Card", "alt": "Ender's Game", "pages": 352, "awards": ["Prix Hugo", "Prix Nebula"]}),
    ("Des fleurs pour Algernon", "sff", "Daniel Keyes", 1966, {"hc": "Flowers for Algernon Daniel Keyes", "alt": "Flowers for Algernon", "pages": 312, "awards": ["Prix Hugo", "Prix Nebula"]}),
    ("Projet Dernière Chance", "sff", "Andy Weir", 2021, {"hc": "Project Hail Mary Andy Weir", "alt": "Project Hail Mary", "pages": 496}),
    ("Seul sur Mars", "sff", "Andy Weir", 2011, {"hc": "The Martian Andy Weir", "alt": "The Martian", "pages": 384}),
    ("Le Guide du voyageur galactique", "sff", "Douglas Adams", 1979, {"hc": "The Hitchhiker's Guide to the Galaxy Douglas Adams", "alt": "The Hitchhiker's Guide to the Galaxy", "pages": 224}),
    ("Ubik", "sff", "Philip K. Dick", 1969, {"hc": "Ubik Philip K. Dick", "pages": 256}),
    ("Les androïdes rêvent-ils de moutons électriques ?", "sff", "Philip K. Dick", 1968, {"hc": "Do Androids Dream of Electric Sheep Philip K. Dick", "alt": "Blade Runner", "pages": 244}),
    ("La Main gauche de la nuit", "sff", "Ursula K. Le Guin", 1969, {"hc": "The Left Hand of Darkness Ursula K. Le Guin", "alt": "The Left Hand of Darkness", "pages": 320, "awards": ["Prix Hugo", "Prix Nebula"]}),
    ("La Nuit des temps", "sff", "René Barjavel", 1968, {"hc": "The Ice People Rene Barjavel", "fr": True, "pages": 416}),
    ("Ravage", "sff", "René Barjavel", 1943, {"hc": "Ashes, Ashes Rene Barjavel", "fr": True, "pages": 320}),
    ("Vingt Mille Lieues sous les mers", "sff", "Jules Verne", 1870, {"hc": "Twenty Thousand Leagues Under the Sea Jules Verne", "fr": True, "pages": 576}),
    ("Silo", "sff", "Hugh Howey", 2012, {"hc": "Wool Hugh Howey", "alt": "Wool", "pages": 576}),
    ("Red Rising", "sff", "Pierce Brown", 2014, {"hc": "Red Rising Pierce Brown", "pages": 416}),
    ("La Servante écarlate", "sff", "Margaret Atwood", 1985, {"hc": "The Handmaid's Tale Margaret Atwood", "alt": "The Handmaid's Tale", "pages": 368}),
    ("Le Seigneur des Anneaux", "sff", "J.R.R. Tolkien", 1954, {"hc": "The Fellowship of the Ring Tolkien", "alt": "The Lord of the Rings", "pages": 1216}),
    ("Le Hobbit", "sff", "J.R.R. Tolkien", 1937, {"hc": "The Hobbit Tolkien", "alt": "The Hobbit", "pages": 320}),
    ("Le Trône de fer", "sff", "George R.R. Martin", 1996, {"hc": "A Game of Thrones George R.R. Martin", "alt": "A Game of Thrones", "pages": 835}),
    ("Le Nom du Vent", "sff", "Patrick Rothfuss", 2007, {"hc": "The Name of the Wind Patrick Rothfuss", "alt": "The Name of the Wind", "pages": 662}),
    ("La Voie des rois", "sff", "Brandon Sanderson", 2010, {"hc": "The Way of Kings Brandon Sanderson", "alt": "The Way of Kings", "pages": 1007}),
    ("Fils-des-brumes : L'Empire ultime", "sff", "Brandon Sanderson", 2006, {"hc": "The Final Empire Brandon Sanderson", "alt": "Mistborn: The Final Empire", "pages": 647}),
    ("L'Assassin royal", "sff", "Robin Hobb", 1995, {"hc": "Assassin's Apprentice Robin Hobb", "alt": "Assassin's Apprentice", "pages": 448}),
    ("La Horde du Contrevent", "sff", "Alain Damasio", 2004, {"hc": "La Horde du Contrevent Alain Damasio", "fr": True, "pages": 704, "awards": ["Grand Prix de l'Imaginaire"]}),
    ("Gagner la guerre", "sff", "Jean-Philippe Jaworski", 2009, {"hc": "Gagner la guerre Jaworski", "fr": True, "pages": 688, "awards": ["Prix Imaginales"]}),
    ("La Passe-Miroir : Les Fiancés de l'hiver", "sff", "Christelle Dabos", 2013, {"hc": "A Winter's Promise Christelle Dabos", "fr": True, "pages": 528}),
    ("Le Sorceleur : Le Dernier Vœu", "sff", "Andrzej Sapkowski", 1993, {"hc": "The Last Wish Andrzej Sapkowski", "alt": "The Witcher", "pages": 320}),
    ("Harry Potter à l'école des sorciers", "sff", "J.K. Rowling", 1997, {"hc": "Harry Potter and the Philosopher's Stone Rowling", "pages": 320}),
    ("Les Royaumes du Nord", "sff", "Philip Pullman", 1995, {"hc": "The Golden Compass Philip Pullman", "alt": "Northern Lights", "pages": 400}),
    ("Les Mensonges de Locke Lamora", "sff", "Scott Lynch", 2006, {"hc": "The Lies of Locke Lamora Scott Lynch", "alt": "The Lies of Locke Lamora", "pages": 560}),
    ("Les Fourmis", "sff", "Bernard Werber", 1991, {"hc": "Empire of the Ants Bernard Werber", "fr": True, "pages": 352}),

    # =========================================================================
    # 4. POLAR & THRILLER
    # =========================================================================
    ("Ils étaient dix", "polar", "Agatha Christie", 1939, {"hc": "And Then There Were None Agatha Christie", "alt": "And Then There Were None", "pages": 256}),
    ("Le Crime de l'Orient-Express", "polar", "Agatha Christie", 1934, {"hc": "Murder on the Orient Express Agatha Christie", "alt": "Murder on the Orient Express", "pages": 256}),
    ("Le Meurtre de Roger Ackroyd", "polar", "Agatha Christie", 1926, {"hc": "The Murder of Roger Ackroyd Agatha Christie", "alt": "The Murder of Roger Ackroyd", "pages": 288}),
    ("Le Chien des Baskerville", "polar", "Arthur Conan Doyle", 1902, {"hc": "The Hound of the Baskervilles Arthur Conan Doyle", "alt": "The Hound of the Baskervilles", "pages": 224}),
    ("Millénium : Les Hommes qui n'aimaient pas les femmes", "polar", "Stieg Larsson", 2005, {"hc": "The Girl with the Dragon Tattoo Stieg Larsson", "alt": "The Girl with the Dragon Tattoo", "pages": 576}),
    ("La Vérité sur l'affaire Harry Quebert", "polar", "Joël Dicker", 2012, {"hc": "The Truth About the Harry Quebert Affair Joel Dicker", "fr": True, "pages": 672, "awards": ["Grand prix du roman de l'Académie française"]}),
    ("Shutter Island", "polar", "Dennis Lehane", 2003, {"hc": "Shutter Island Dennis Lehane", "pages": 384}),
    ("Mystic River", "polar", "Dennis Lehane", 2001, {"hc": "Mystic River Dennis Lehane", "pages": 416}),
    ("Le Silence des agneaux", "polar", "Thomas Harris", 1988, {"hc": "The Silence of the Lambs Thomas Harris", "alt": "The Silence of the Lambs", "pages": 368}),
    ("Les Apparences", "polar", "Gillian Flynn", 2012, {"hc": "Gone Girl Gillian Flynn", "alt": "Gone Girl", "pages": 432}),
    ("Da Vinci Code", "polar", "Dan Brown", 2003, {"hc": "The Da Vinci Code Dan Brown", "alt": "The Da Vinci Code", "pages": 576}),
    ("Les Rivières pourpres", "polar", "Jean-Christophe Grangé", 1998, {"hc": "Blood-Red Rivers Jean-Christophe Grange", "fr": True, "pages": 448}),
    ("Pars vite et reviens tard", "polar", "Fred Vargas", 2001, {"hc": "Have Mercy on Us All Fred Vargas", "fr": True, "pages": 352}),
    ("Alex", "polar", "Pierre Lemaitre", 2011, {"hc": "Alex Pierre Lemaitre", "fr": True, "pages": 400}),
    ("La Patiente silencieuse", "polar", "Alex Michaelides", 2019, {"hc": "The Silent Patient Alex Michaelides", "alt": "The Silent Patient", "pages": 336}),
    ("Le Chuchoteur", "polar", "Donato Carrisi", 2009, {"hc": "The Whisperer Donato Carrisi", "alt": "Il suggeritore", "pages": 464}),
    ("Misery", "polar", "Stephen King", 1987, {"hc": "Misery Stephen King", "pages": 368}),
    ("Shining", "polar", "Stephen King", 1977, {"hc": "The Shining Stephen King", "alt": "The Shining", "pages": 496}),
    ("Ça", "polar", "Stephen King", 1986, {"hc": "It Stephen King", "alt": "It", "pages": 1138}),
    ("L'Aliéniste", "polar", "Caleb Carr", 1994, {"hc": "The Alienist Caleb Carr", "alt": "The Alienist", "pages": 512}),
    ("Le Dahlia noir", "polar", "James Ellroy", 1987, {"hc": "The Black Dahlia James Ellroy", "alt": "The Black Dahlia", "pages": 384}),
    ("De sang-froid", "polar", "Truman Capote", 1966, {"hc": "In Cold Blood Truman Capote", "alt": "In Cold Blood", "pages": 368}),
    ("La Fille du train", "polar", "Paula Hawkins", 2015, {"hc": "The Girl on the Train Paula Hawkins", "alt": "The Girl on the Train", "pages": 336}),
    ("Surface", "polar", "Olivier Norek", 2019, {"hc": "Surface Olivier Norek", "fr": True, "pages": 432}),
    ("Avant d'aller dormir", "polar", "S.J. Watson", 2011, {"hc": "Before I Go to Sleep S.J. Watson", "alt": "Before I Go to Sleep", "pages": 384}),

    # =========================================================================
    # 5. PHILOSOPHIE
    # =========================================================================
    ("Pensées pour moi-même", "philo", "Marc Aurèle", 180, {"hc": "Meditations Marcus Aurelius", "alt": "Meditations", "pages": 256}),
    ("Lettres à Lucilius", "philo", "Sénèque", 65, {"hc": "Letters from a Stoic Seneca", "alt": "Epistulae Morales ad Lucilium", "pages": 256}),
    ("De la brièveté de la vie", "philo", "Sénèque", 49, {"hc": "On the Shortness of Life Seneca", "alt": "De brevitate vitae", "pages": 112}),
    ("Manuel d'Épictète", "philo", "Épictète", 125, {"hc": "Enchiridion Epictetus", "alt": "Enchiridion", "pages": 96}),
    ("La République", "philo", "Platon", -375, {"hc": "The Republic Plato", "pages": 416}),
    ("Apologie de Socrate", "philo", "Platon", -399, {"hc": "Apology Plato", "pages": 112}),
    ("Éthique à Nicomaque", "philo", "Aristote", -340, {"hc": "Nicomachean Ethics Aristotle", "pages": 384}),
    ("Lettre à Ménécée", "philo", "Épicure", -300, {"hc": "Letter to Menoeceus Epicurus", "pages": 80}),
    ("L'Art de la guerre", "philo", "Sun Tzu", -500, {"hc": "The Art of War Sun Tzu", "pages": 128}),
    ("Tao Te King", "philo", "Lao Tseu", -400, {"hc": "Tao Te Ching Lao Tzu", "pages": 128}),
    ("Les Essais", "philo", "Michel de Montaigne", 1580, {"hc": "The Complete Essays Montaigne", "fr": True, "pages": 1200}),
    ("Le Prince", "philo", "Nicolas Machiavel", 1532, {"hc": "The Prince Niccolo Machiavelli", "alt": "Il Principe", "pages": 144}),
    ("Discours de la méthode", "philo", "René Descartes", 1637, {"hc": "Discourse on the Method Descartes", "fr": True, "pages": 128}),
    ("Éthique", "philo", "Baruch Spinoza", 1677, {"hc": "Ethics Baruch Spinoza", "pages": 320, "wiki": "Éthique (Spinoza)"}),
    ("Pensées", "philo", "Blaise Pascal", 1670, {"hc": "Pensees Blaise Pascal", "fr": True, "pages": 384, "wiki": "Pensées (Pascal)"}),
    ("Du contrat social", "philo", "Jean-Jacques Rousseau", 1762, {"hc": "The Social Contract Rousseau", "fr": True, "pages": 192}),
    ("Candide", "philo", "Voltaire", 1759, {"hc": "Candide Voltaire", "fr": True, "pages": 144}),
    ("Critique de la raison pure", "philo", "Emmanuel Kant", 1781, {"hc": "Critique of Pure Reason Immanuel Kant", "pages": 750}),
    ("L'Art d'avoir toujours raison", "philo", "Arthur Schopenhauer", 1831, {"hc": "The Art of Being Right Schopenhauer", "pages": 112}),
    ("Ainsi parlait Zarathoustra", "philo", "Friedrich Nietzsche", 1883, {"hc": "Thus Spoke Zarathustra Nietzsche", "alt": "Also sprach Zarathustra", "pages": 352}),
    ("Par-delà bien et mal", "philo", "Friedrich Nietzsche", 1886, {"hc": "Beyond Good and Evil Nietzsche", "pages": 256}),
    ("Le Mythe de Sisyphe", "philo", "Albert Camus", 1942, {"hc": "The Myth of Sisyphus Albert Camus", "fr": True, "pages": 192, "awards": ["Nobel de littérature"]}),
    ("L'Existentialisme est un humanisme", "philo", "Jean-Paul Sartre", 1946, {"hc": "Existentialism Is a Humanism Sartre", "fr": True, "pages": 112}),
    ("Le Deuxième Sexe", "philo", "Simone de Beauvoir", 1949, {"hc": "The Second Sex Simone de Beauvoir", "fr": True, "pages": 800}),
    ("Les Origines du totalitarisme", "philo", "Hannah Arendt", 1951, {"hc": "The Origins of Totalitarianism Hannah Arendt", "pages": 672}),
    ("Eichmann à Jérusalem", "philo", "Hannah Arendt", 1963, {"hc": "Eichmann in Jerusalem Hannah Arendt", "pages": 336}),
    ("Surveiller et punir", "philo", "Michel Foucault", 1975, {"hc": "Discipline and Punish Michel Foucault", "fr": True, "pages": 368}),
    ("Le Monde de Sophie", "philo", "Jostein Gaarder", 1991, {"hc": "Sophie's World Jostein Gaarder", "alt": "Sophie's World", "pages": 544}),
    ("Les Consolations de la philosophie", "philo", "Alain de Botton", 2000, {"hc": "The Consolations of Philosophy Alain de Botton", "pages": 272}),
    ("La Société du spectacle", "philo", "Guy Debord", 1967, {"hc": "The Society of the Spectacle Guy Debord", "fr": True, "pages": 224}),
    ("Le Banquet", "philo", "Platon", -380, {"hc": "The Symposium Plato", "pages": 128, "canon": True}),
    ("Léviathan", "philo", "Thomas Hobbes", 1651, {"hc": "Leviathan Thomas Hobbes", "pages": 520, "canon": True}),
    ("De la démocratie en Amérique", "philo", "Alexis de Tocqueville", 1835, {"hc": "Democracy in America Tocqueville", "fr": True, "pages": 800, "canon": True}),

    # =========================================================================
    # 6. DÉVELOPPEMENT PERSONNEL & PSYCHOLOGIE
    # =========================================================================
    ("Un rien peut tout changer", "devperso", "James Clear", 2018, {"hc": "Atomic Habits", "alt": "Atomic Habits", "pages": 320}),
    ("Système 1 / Système 2 : Les deux vitesses de la pensée", "devperso", "Daniel Kahneman", 2011, {"hc": "Thinking, Fast and Slow Daniel Kahneman", "alt": "Thinking, Fast and Slow", "pages": 512, "awards": ["Nobel d'économie"]}),
    ("Découvrir un sens à sa vie", "devperso", "Viktor E. Frankl", 1946, {"hc": "Man's Search for Meaning Viktor Frankl", "alt": "Man's Search for Meaning", "pages": 176}),
    ("Deep Work : Retrouver la concentration", "devperso", "Cal Newport", 2016, {"hc": "Deep Work Cal Newport", "alt": "Deep Work", "pages": 304}),
    ("Les 7 Habitudes de ceux qui réalisent tout ce qu'ils entreprennent", "devperso", "Stephen R. Covey", 1989, {"hc": "The 7 Habits of Highly Effective People Stephen Covey", "alt": "The 7 Habits of Highly Effective People", "pages": 432}),
    ("Influence et Manipulation", "devperso", "Robert B. Cialdini", 1984, {"hc": "Influence: The Psychology of Persuasion Cialdini", "alt": "Influence", "pages": 336}),
    ("Comment se faire des amis", "devperso", "Dale Carnegie", 1936, {"hc": "How to Win Friends and Influence People Dale Carnegie", "alt": "How to Win Friends and Influence People", "pages": 288}),
    ("La Psychologie de l'argent", "devperso", "Morgan Housel", 2020, {"hc": "The Psychology of Money Morgan Housel", "alt": "The Psychology of Money", "pages": 256}),
    ("Oser réussir : Changer d'état d'esprit", "devperso", "Carol S. Dweck", 2006, {"hc": "Mindset The New Psychology of Success Carol Dweck", "alt": "Mindset", "pages": 320}),
    ("Vivre : La psychologie du bonheur (Flow)", "devperso", "Mihaly Csikszentmihalyi", 1990, {"hc": "Flow Mihaly Csikszentmihalyi", "alt": "Flow", "pages": 336}),
    ("Le Pouvoir du moment présent", "devperso", "Eckhart Tolle", 1997, {"hc": "The Power of Now Eckhart Tolle", "alt": "The Power of Now", "pages": 256}),
    ("Les Quatre Accords toltèques", "devperso", "Don Miguel Ruiz", 1997, {"hc": "The Four Agreements Don Miguel Ruiz", "alt": "The Four Agreements", "pages": 160}),
    ("L'Art subtil de s'en foutre", "devperso", "Mark Manson", 2016, {"hc": "The Subtle Art of Not Giving a F*ck Mark Manson", "alt": "The Subtle Art of Not Giving a F*ck", "pages": 224}),
    ("Avoir le courage de ne pas être aimé", "devperso", "Ichiro Kishimi, Fumitake Koga", 2013, {"hc": "The Courage to Be Disliked Kishimi", "alt": "The Courage to Be Disliked", "pages": 288}),
    ("L'Essentialisme", "devperso", "Greg McKeown", 2014, {"hc": "Essentialism Greg McKeown", "alt": "Essentialism", "pages": 272}),
    ("S'organiser pour réussir (GTD)", "devperso", "David Allen", 2001, {"hc": "Getting Things Done David Allen", "alt": "Getting Things Done", "pages": 352}),
    ("La Semaine de 4 heures", "devperso", "Tim Ferriss", 2007, {"hc": "The 4-Hour Workweek", "alt": "The 4-Hour Workweek", "pages": 416}),
    ("L'Obstacle est le chemin", "devperso", "Ryan Holiday", 2014, {"hc": "The Obstacle Is the Way Ryan Holiday", "alt": "The Obstacle Is the Way", "pages": 224}),
    ("Pourquoi nous dormons", "devperso", "Matthew Walker", 2017, {"hc": "Why We Sleep Matthew Walker", "alt": "Why We Sleep", "pages": 368}),
    ("Le Corps n'oublie rien", "devperso", "Bessel van der Kolk", 2014, {"hc": "The Body Keeps the Score Bessel van der Kolk", "alt": "The Body Keeps the Score", "pages": 464}),
    ("Les Mots sont des fenêtres (Communication NonViolente)", "devperso", "Marshall B. Rosenberg", 1999, {"hc": "Nonviolent Communication Marshall Rosenberg", "alt": "Nonviolent Communication", "pages": 264}),
    ("L'Intelligence émotionnelle", "devperso", "Daniel Goleman", 1995, {"hc": "Emotional Intelligence Daniel Goleman", "alt": "Emotional Intelligence", "pages": 384}),
    ("La Force des discrets", "devperso", "Susan Cain", 2012, {"hc": "Quiet The Power of Introverts Susan Cain", "alt": "Quiet", "pages": 352}),
    ("Imparfaits, libres et heureux", "devperso", "Christophe André", 2006, {"hc": "Imparfaits, libres et heureux Christophe Andre", "fr": True, "pages": 464}),
    ("Méditer, jour après jour", "devperso", "Christophe André", 2011, {"hc": "Mediter jour apres jour Christophe Andre", "fr": True, "pages": 304}),
    ("L'Alchimiste", "devperso", "Paulo Coelho", 1988, {"hc": "The Alchemist Paulo Coelho", "alt": "O Alquimista", "pages": 208}),
    ("Père riche, père pauvre", "devperso", "Robert T. Kiyosaki", 1997, {"hc": "Rich Dad Poor Dad Robert Kiyosaki", "alt": "Rich Dad Poor Dad", "pages": 336}),
    ("Les 48 Lois du pouvoir", "devperso", "Robert Greene", 1998, {"hc": "The 48 Laws of Power Robert Greene", "alt": "The 48 Laws of Power", "pages": 480}),
    ("L'Effet cumulé", "devperso", "Darren Hardy", 2010, {"hc": "The Compound Effect Darren Hardy", "alt": "The Compound Effect", "pages": 192}),
    ("Miracle Morning", "devperso", "Hal Elrod", 2012, {"hc": "The Miracle Morning Hal Elrod", "alt": "The Miracle Morning", "pages": 208}),
    ("Zéro à Un", "devperso", "Peter Thiel, Blake Masters", 2014, {"hc": "Zero to One Peter Thiel", "alt": "Zero to One", "pages": 224}),
    ("Ne coupez jamais la poire en deux", "devperso", "Chris Voss", 2016, {"hc": "Never Split the Difference Chris Voss", "alt": "Never Split the Difference", "pages": 288}),
    ("Le Pouvoir des habitudes", "devperso", "Charles Duhigg", 2012, {"hc": "The Power of Habit Charles Duhigg", "alt": "The Power of Habit", "pages": 400}),

    # =========================================================================
    # 7. HISTOIRE & BIOGRAPHIES
    # =========================================================================
    ("Sapiens : Une brève histoire de l'humanité", "histoire", "Yuval Noah Harari", 2011, {"hc": "Sapiens Yuval Noah Harari", "alt": "Sapiens", "pages": 512}),
    ("De l'inégalité parmi les sociétés", "histoire", "Jared Diamond", 1997, {"hc": "Guns, Germs, and Steel Jared Diamond", "alt": "Guns, Germs, and Steel", "pages": 528, "awards": ["Prix Pulitzer"]}),
    ("Les Routes de la soie", "histoire", "Peter Frankopan", 2015, {"hc": "The Silk Roads Peter Frankopan", "alt": "The Silk Roads", "pages": 656}),
    ("SPQR : Histoire de l'ancienne Rome", "histoire", "Mary Beard", 2015, {"hc": "SPQR Mary Beard", "alt": "SPQR", "pages": 608}),
    ("Les Somnambules : Été 1914", "histoire", "Christopher Clark", 2012, {"hc": "The Sleepwalkers Christopher Clark", "alt": "The Sleepwalkers", "pages": 720}),
    ("Stalingrad", "histoire", "Antony Beevor", 1998, {"hc": "Stalingrad Antony Beevor", "pages": 512}),
    ("Si c'est un homme", "histoire", "Primo Levi", 1947, {"hc": "If This Is a Man Primo Levi", "alt": "Se questo è un uomo", "pages": 216}),
    ("Le Journal d'Anne Frank", "histoire", "Anne Frank", 1947, {"hc": "The Diary of a Young Girl Anne Frank", "pages": 352}),
    ("L'Archipel du Goulag", "histoire", "Alexandre Soljenitsyne", 1973, {"hc": "The Gulag Archipelago Solzhenitsyn", "pages": 528, "awards": ["Nobel de littérature"]}),
    ("Un long chemin vers la liberté", "histoire", "Nelson Mandela", 1994, {"hc": "Long Walk to Freedom Nelson Mandela", "alt": "Long Walk to Freedom", "pages": 656, "awards": ["Nobel de la paix"]}),
    ("Steve Jobs", "histoire", "Walter Isaacson", 2011, {"hc": "Steve Jobs Walter Isaacson", "pages": 656}),
    ("Léonard de Vinci", "histoire", "Walter Isaacson", 2017, {"hc": "Leonardo da Vinci Walter Isaacson", "pages": 624}),
    ("Elon Musk", "histoire", "Walter Isaacson", 2023, {"hc": "Elon Musk Walter Isaacson", "pages": 688}),
    ("L'Art de la victoire", "histoire", "Phil Knight", 2016, {"hc": "Shoe Dog Phil Knight", "alt": "Shoe Dog", "pages": 400}),
    ("Open", "histoire", "Andre Agassi", 2009, {"hc": "Open Andre Agassi", "pages": 400}),
    ("Une éducation", "histoire", "Tara Westover", 2018, {"hc": "Educated Tara Westover", "alt": "Educated", "pages": 352}),
    ("Devenir", "histoire", "Michelle Obama", 2018, {"hc": "Becoming Michelle Obama", "alt": "Becoming", "pages": 448}),
    ("Une terre promise", "histoire", "Barack Obama", 2020, {"hc": "A Promised Land Barack Obama", "alt": "A Promised Land", "pages": 768}),
    ("Voyage au bout de la solitude", "histoire", "Jon Krakauer", 1996, {"hc": "Into the Wild Jon Krakauer", "alt": "Into the Wild", "pages": 224}),
    ("Tragédie à l'Everest", "histoire", "Jon Krakauer", 1997, {"hc": "Into Thin Air Jon Krakauer", "alt": "Into Thin Air", "pages": 336}),
    ("L'Étrange Défaite", "histoire", "Marc Bloch", 1946, {"hc": "Strange Defeat Marc Bloch", "fr": True, "pages": 240}),
    ("Gengis Khan et la naissance du monde moderne", "histoire", "Jack Weatherford", 2004, {"hc": "Genghis Khan and the Making of the Modern World Weatherford", "pages": 352}),
    ("La Conquête de l'Amérique", "histoire", "Tzvetan Todorov", 1982, {"hc": "The Conquest of America Tzvetan Todorov", "fr": True, "pages": 352}),
    ("Les Croisades vues par les Arabes", "histoire", "Amin Maalouf", 1983, {"hc": "The Crusades Through Arab Eyes Amin Maalouf", "fr": True, "pages": 320}),
    ("La Fin de l'homme rouge", "histoire", "Svetlana Alexievitch", 2013, {"hc": "Secondhand Time Svetlana Alexievich", "pages": 544, "awards": ["Nobel de littérature"]}),

    # =========================================================================
    # 8. SCIENCES, ÉCONOMIE & SOCIÉTÉ
    # =========================================================================
    ("Une brève histoire du temps", "sciences", "Stephen Hawking", 1988, {"hc": "A Brief History of Time Stephen Hawking", "alt": "A Brief History of Time", "pages": 256}),
    ("Cosmos", "sciences", "Carl Sagan", 1980, {"hc": "Cosmos Carl Sagan", "pages": 384}),
    ("Une histoire de tout, ou presque…", "sciences", "Bill Bryson", 2003, {"hc": "A Short History of Nearly Everything Bill Bryson", "alt": "A Short History of Nearly Everything", "pages": 544}),
    ("Le Gène égoïste", "sciences", "Richard Dawkins", 1976, {"hc": "The Selfish Gene Richard Dawkins", "alt": "The Selfish Gene", "pages": 384}),
    ("L'Origine des espèces", "sciences", "Charles Darwin", 1859, {"hc": "On the Origin of Species Charles Darwin", "pages": 512}),
    ("Sept brèves leçons de physique", "sciences", "Carlo Rovelli", 2014, {"hc": "Seven Brief Lessons on Physics Carlo Rovelli", "pages": 96}),
    ("L'Ordre du temps", "sciences", "Carlo Rovelli", 2017, {"hc": "The Order of Time Carlo Rovelli", "pages": 240}),
    ("Astrophysique pour gens pressés", "sciences", "Neil deGrasse Tyson", 2017, {"hc": "Astrophysics for People in a Hurry Neil deGrasse Tyson", "alt": "Astrophysics for People in a Hurry", "pages": 224}),
    ("L'Homme qui prenait sa femme pour un chapeau", "sciences", "Oliver Sacks", 1985, {"hc": "The Man Who Mistook His Wife for a Hat Oliver Sacks", "pages": 256}),
    ("Le Bug humain", "sciences", "Sébastien Bohler", 2019, {"hc": "Le Bug humain Sebastien Bohler", "fr": True, "pages": 272}),
    ("Et si… ?", "sciences", "Randall Munroe", 2014, {"hc": "What If Serious Scientific Answers Randall Munroe", "alt": "What If?", "pages": 320}),
    ("Factfulness", "sciences", "Hans Rosling", 2018, {"hc": "Factfulness Hans Rosling", "pages": 352}),
    ("Le Cygne noir", "sciences", "Nassim Nicholas Taleb", 2007, {"hc": "The Black Swan Nassim Nicholas Taleb", "alt": "The Black Swan", "pages": 448}),
    ("Antifragile", "sciences", "Nassim Nicholas Taleb", 2012, {"hc": "Antifragile Nassim Nicholas Taleb", "pages": 544}),
    ("Freakonomics", "sciences", "Steven D. Levitt, Stephen J. Dubner", 2005, {"hc": "Freakonomics Levitt Dubner", "pages": 320}),
    ("Le Capital au XXIe siècle", "sciences", "Thomas Piketty", 2013, {"hc": "Capital in the Twenty-First Century Thomas Piketty", "fr": True, "pages": 976}),
    ("Pourquoi les nations échouent", "sciences", "Daron Acemoglu, James A. Robinson", 2012, {"hc": "Why Nations Fail Acemoglu", "alt": "Why Nations Fail", "pages": 544, "awards": ["Nobel d'économie"]}),
    ("Homo Deus : Une brève histoire de l'avenir", "sciences", "Yuval Noah Harari", 2015, {"hc": "Homo Deus Yuval Noah Harari", "alt": "Homo Deus", "pages": 464}),
    ("21 leçons pour le XXIe siècle", "sciences", "Yuval Noah Harari", 2018, {"hc": "21 Lessons for the 21st Century Yuval Noah Harari", "pages": 384}),
    ("La Sixième Extinction", "sciences", "Elizabeth Kolbert", 2014, {"hc": "The Sixth Extinction Elizabeth Kolbert", "alt": "The Sixth Extinction", "pages": 336, "awards": ["Prix Pulitzer"]}),
    ("La Vie secrète des arbres", "sciences", "Peter Wohlleben", 2015, {"hc": "The Hidden Life of Trees Peter Wohlleben", "pages": 272}),
    ("Printemps silencieux", "sciences", "Rachel Carson", 1962, {"hc": "Silent Spring Rachel Carson", "alt": "Silent Spring", "pages": 368}),
    ("Gödel, Escher, Bach : Les Brins d'une Guirlande Éternelle", "sciences", "Douglas Hofstadter", 1979, {"hc": "Godel, Escher, Bach Douglas Hofstadter", "pages": 824, "awards": ["Prix Pulitzer"]}),
    ("L'Âge du capitalisme de surveillance", "sciences", "Shoshana Zuboff", 2019, {"hc": "The Age of Surveillance Capitalism Shoshana Zuboff", "pages": 704}),
    ("Superintelligence", "sciences", "Nick Bostrom", 2014, {"hc": "Superintelligence Nick Bostrom", "pages": 352}),
    ("La Richesse des nations", "sciences", "Adam Smith", 1776, {"hc": "The Wealth of Nations Adam Smith", "pages": 640}),
]


def slugify(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def main() -> None:
    seen: set[str] = set()
    titles = []
    for title, category, authors, year, extra in T:
        assert category in CATEGORIES, f"Catégorie inconnue: {category}"
        sid = slugify(title)
        if sid in seen:
            sid = slugify(f"{title}-{authors.split(',')[0]}")
        assert sid not in seen, f"Doublon slug: {sid}"
        seen.add(sid)
        row = {
            "id": sid,
            "title": title,
            "kind": CATEGORIES[category]["kind"],
            "category": category,
            "authors": authors,
            "year": year,
        }
        for k in ("hc", "alt", "awards", "fr", "pages", "wiki", "canon"):
            if k in extra:
                row[k] = extra[k]
        # Les classiques majeurs antérieurs à 1975 du socle curaté (littérature & philo) sont considérés canoniques
        if "canon" not in row and year < 1975 and category in ("litterature", "philo", "historique", "sff"):
            row["canon"] = True
        titles.append(row)

    out = ROOT / "data" / "novels_referentiel.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {"updatedAt": UPDATED_AT, "categories": CATEGORIES, "titles": titles}
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    per_cat = {c: sum(1 for x in titles if x["category"] == c) for c in CATEGORIES}
    print(f"✅ {len(titles)} titres → {out} ({per_cat})")


if __name__ == "__main__":
    main()
