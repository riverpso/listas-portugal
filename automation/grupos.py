"""Classificação por grupos das listas por serviço.

Grupos finais: Notícias, Infantil, Desporto, Entretenimento, Música,
Séries, Filmes, Documentários e Estilo de vida. Nenhum grupo final
fica com 1 ou 2 canais: grupos pequenos juntam-se ao grupo maior
mais próximo, culinária em Estilo de vida, natureza em
Documentários e concursos em Entretenimento.
"""
import re
import unicodedata

GRUPOS = ["Notícias", "Infantil", "Desporto", "Entretenimento",
          "Música", "Séries", "Filmes", "Documentários", "Estilo de vida"]

REGRAS = [
    ("Notícias", ["news", "noticia", "euronews", "bloomberg", "cnn",
                  "reuters", "africanews", "france 24", "cgtn", "dw",
                  "sky news", "weather", "meteo", "livenow", "cheddar",
                  "newsmax", "abc news", "nbc news", "fox weather",
                  "weathernation", "noticias", "jornal", "actualidad",
                  "tve 24", "24 horas", "bbc news", "i24", "cnbc"]),
    ("Infantil", ["kids", "infantil", "pingu", "baby", "barbie",
                  "cartoon", "nickelodeon", "nick jr", "winx", "teletubbies",
                  "garfield", "moonbug", "kidoodle", "filmRise kids",
                  "happy kids", "lego", "bob the builder", "wiggles",
                  "cocomelon", "panda", "disney junior", "boomerang",
                  "animacao infantil", "criancas"]),
    ("Desporto", ["sport", "desporto", "fifa", "tennis", "tenis", "surf",
                  "poker", "mma", "kickboxing", "nascar", "racer",
                  "billiards", "bilhar", "golf", "futebol", "football",
                  "soccer", "nba", "nfl", "ufc", "wrestling", "boxe",
                  "boxing", "stadium", "beIN", "edgesport", "estv",
                  "free live sports", "eurovision sport", "world surf",
                  "glory", "pfl", "racing", "motorsport", "skate",
                  "snowboard", "fishing", "pesca", "hunting", "caca",
                  "outdoor sports", "adventure sports"]),
    ("Música", ["music", "musica", "stingray", "qwest", "vevo", "mtv",
                "rock", "metal", "that's 70s", "that's 80s", "that's 90s",
                "fado", "jazz", "concert", "concerto", "radio", "hits",
                "80s", "90s", "70s", "pop", "country music", "kpop",
                "latino music", "dance music"]),
    ("Filmes", ["movie", "filme", "cine", "cinema", "film", "top movies",
                "moviesphere", "hallmark movies", "lifetime movie",
                "gravitas movies", "cinevault", "western", "horror",
                "terror", "thriller movies", "action movies"]),
    ("Séries", ["series", "serie", "novela", "drama", "telenovela",
                "crime", "mystery", "misterio", "detective", "law",
                "sitcom", "comedy series", "western series", "sci-fi",
                "ficcao", "anime", "naruto", "one piece", "dragon ball",
                "soap", "novelas", "tv shows", "programas de tv"]),
    ("Documentários", ["documentar", "documentario", "history", "historia",
                       "nature", "natureza", "discovery", "wild", "animal",
                       "science", "ciencia", "space", "espaco", "planet",
                       "earth", "terra", "ocean", "oceano", "nat geo",
                       "national geographic", "smithsonian", "expedition",
                       "explore", "factual", "docs", "biography",
                       "true crime docs", "forensic", "pet collective",
                       "pets", "animais", "naturescape", "weather spy",
                       "scenic", "paisagens", "relax", "fireplace",
                       "aquarium", "zen", "vibes", "ambience"]),
    ("Estilo de vida", ["food", "cooking", "chef", "culinaria", "kitchen",
                        "cozinha", "travel", "viagem", "home", "casa",
                        "fashion", "moda", "design", "lifestyle", "gusto",
                        "tastemade", "bon appetit", "food52", "garden",
                        "jardim", "diy", "craft", "crafts", "makeup",
                        "beleza", "health", "saude", "fitness", "yoga",
                        "wedding", "casamento", "real estate", "imobiliario",
                        "travelxp", "tourism", "turismo", "cars", "carros",
                        "auto", "motors", "luxury", "luxo"]),
    ("Entretenimento", ["entertainment", "entretenimento", "comedy",
                        "comedia", "reality", "game show", "concursos",
                        "game", "family feud", "price is right", "deal or no deal",
                        "talent", "variedades", "talk", "celebrity",
                        "people are awesome", "fail army", "funny",
                        "just for laughs", "gags", "magic", "magia",
                        "dhar mann", "mark rober", "quantum", "makers",
                        "science entertainment"]),
]

MAPA_FONTE = {
    "news": "Notícias", "noticias": "Notícias", "notícias": "Notícias",
    "kids": "Infantil", "infantil": "Infantil", "children": "Infantil",
    "sports": "Desporto", "sport": "Desporto", "desporto": "Desporto",
    "music": "Música", "música": "Música", "musica": "Música",
    "movies": "Filmes", "filmes": "Filmes", "film": "Filmes",
    "series": "Séries", "séries": "Séries", "tv shows": "Séries",
    "programas de tv": "Séries", "crime & mystery": "Séries",
    "docs & factual": "Documentários", "documentaries": "Documentários",
    "documentários": "Documentários", "nature": "Documentários",
    "natureza": "Documentários",
    "lifestyle": "Estilo de vida", "estilo de vida": "Estilo de vida",
    "culinária": "Estilo de vida", "culinaria": "Estilo de vida",
    "food": "Estilo de vida", "travel": "Estilo de vida",
    "entertainment": "Entretenimento", "entretenimento": "Entretenimento",
    "comedy": "Entretenimento", "reality": "Entretenimento",
    "game shows": "Entretenimento", "concursos": "Entretenimento",
    "novidades": "Entretenimento", "general": "Entretenimento",
    "portugal": "Entretenimento",
}

PROXIMO = {
    "Culinária": "Estilo de vida",
    "Natureza": "Documentários",
    "Concursos": "Entretenimento",
    "Crime": "Séries",
    "Comédia": "Entretenimento",
    "Reality": "Entretenimento",
    "Novidades": "Entretenimento",
    "Infantil": "Entretenimento",
    "Música": "Entretenimento",
    "Filmes": "Séries",
    "Séries": "Filmes",
    "Documentários": "Entretenimento",
    "Estilo de vida": "Entretenimento",
    "Desporto": "Entretenimento",
    "Notícias": "Entretenimento",
    "Entretenimento": "Séries",
}


def _sem_acentos(s):
    return "".join(c for c in unicodedata.normalize("NFKD", s.lower())
                   if not unicodedata.combining(c))


def classificar(nome, grupo_fonte=""):
    n = _sem_acentos(nome)
    for grupo, chaves in REGRAS:
        for chave in chaves:
            if _sem_acentos(chave) in n:
                return grupo
    g = MAPA_FONTE.get(_sem_acentos(grupo_fonte).strip())
    if g:
        return g
    g = MAPA_FONTE.get(grupo_fonte.strip().lower())
    if g:
        return g
    return "Entretenimento"


def fundir_pequenos(entradas, minimo=3):
    """Entradas: lista de dicts com 'grupo'. Funde grupos < minimo."""
    from collections import Counter
    while True:
        contagem = Counter(e["grupo"] for e in entradas)
        pequenos = [g for g, c in contagem.items() if c < minimo]
        if not pequenos or len(contagem) <= 1:
            return dict(contagem)
        for g in pequenos:
            destino = PROXIMO.get(g, "Entretenimento")
            if destino == g or destino not in contagem:
                # maior grupo restante
                destino = max((x for x in contagem if x != g),
                              key=lambda x: contagem[x], default=g)
            for e in entradas:
                if e["grupo"] == g:
                    e["grupo"] = destino
