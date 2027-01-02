#!/usr/bin/env python3
"""Listas por serviço: rk, sm, ro, lugo e st (sl Brasil).

Cada lista leva só canais do seu serviço, com streams directos e
teste completo master, variante e segmento antes de publicar.
Canal que falha o teste fica fora e registado no estado da lista.
Streams portugueses com cerca geográfica fecham a ligação fora de
Portugal; esses canais ficam com teste «geo-pt» registado.
Sem extensão de lista nos ficheiros e sem nomes de marca nos nomes
dos ficheiros: canais-rk, canais-sm, canais-ro e canais-lugo.
"""
import copy
import gzip
import hashlib
import json
import os
import re
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin

BASE = Path(__file__).resolve().parent.parent
# MODO=epg: actualiza so os guias, sem testar emissoes nem mudar
# as listas publicadas. A verificacao das listas corre no
# agendamento de 5 em 5 dias, com MODO=lista.
MODO_EPG = os.environ.get("MODO", "lista") == "epg"
import sys as _sys98
_sys98.path.insert(0, str(BASE / "automation"))
import logos_98

# Cache de traducoes de resumos e subtitulos feita pelo Aelor:
# automation/traducoes.json guarda sha1 do texto original -> texto
# em portugues de Portugal. Titulos ficam como estao. Texto novo
# sem cache fica como vem, excepto o prefixo de temporada nos
# subtitulos, que passa de S para T (S01 : E843 -> T01 : E843).
_TRADUCOES = None


def traducoes():
    global _TRADUCOES
    if _TRADUCOES is None:
        try:
            dados = json.loads(
                (BASE / "automation" / "traducoes.json").read_text(
                    encoding="utf-8"))
            _TRADUCOES = dados if isinstance(dados, dict) else {}
        except Exception:
            _TRADUCOES = {}
    return _TRADUCOES


def traduzir(texto, subtitulo=False):
    if not texto:
        return texto
    traduzido = traducoes().get(
        hashlib.sha1(texto.encode("utf-8")).hexdigest())
    if traduzido:
        return traduzido
    if subtitulo:
        return re.sub(r"^S(\d{1,2})(\s*:\s*E\d)", r"T\1\2", texto)
    return texto

RAW = "https://raw.githubusercontent.com/riverpso/listas-portugal/main"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36")
UA_SM = ("Mozilla/5.0 (SMART-TV; Linux; Tizen 6.0) AppleWebKit/538.1 "
         "(KHTML, like Gecko) SamsungBrowser/4.0 TV Safari/538.1")


import threading
_CADEADO_PEDIDOS = threading.Lock()
_ULTIMO_PEDIDO = [0.0]
INTERVALO_PEDIDOS = 0.5


def _esperar_vez():
    """Espaca os pedidos para nao bater no limite do servidor."""
    with _CADEADO_PEDIDOS:
        agora = time.monotonic()
        espera = _ULTIMO_PEDIDO[0] + INTERVALO_PEDIDOS - agora
        if espera > 0:
            time.sleep(espera)
        _ULTIMO_PEDIDO[0] = time.monotonic()


def get(url, ua=UA, timeout=60):
    ultimo = None
    for tentativa in range(3):
        try:
            _esperar_vez()
            req = urllib.request.Request(url, headers={"User-Agent": ua})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:
            ultimo = e
            time.sleep(15 * (tentativa + 1) if "429" in str(e)
                       else 2 * (tentativa + 1))
    raise ultimo


def get1(url, ua=UA, headers=None, timeout=25):
    h = {"User-Agent": ua}
    h.update(headers or {})
    _esperar_vez()
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read(), r.geturl()


def testar(url, ua=UA):
    """Teste completo: master, variante e segmento."""
    st, m, url_final = get1(url, ua)
    m = m.decode("utf-8", "replace")
    linhas = [l.strip() for l in m.splitlines()
              if l.strip() and not l.startswith("#")]
    if not linhas:
        raise ValueError("sem variantes")
    v = urljoin(url_final, linhas[0])
    st2, m2, v_final = get1(v, ua)
    m2 = m2.decode("utf-8", "replace")
    segs = [l.strip() for l in m2.splitlines()
            if l.strip() and not l.startswith("#")]
    if not segs:
        raise ValueError("sem segmentos")
    seg = urljoin(v_final, segs[-1])
    st3, b, _ = get1(seg, ua, {"Range": "bytes=0-2047"})
    if st3 not in (200, 206) or len(b) < 100:
        raise ValueError(f"segmento {st3}")
    return {"master": st, "variante": st2, "segmento": st3}



def _curl_get(url, ua=UA, timeout=25, range_bytes=False):
    import subprocess
    _esperar_vez()
    cmd = ["curl", "-g", "-sL", "-m", str(timeout), "-A", ua,
           "-w", "\n%{http_code}\t%{url_effective}"]
    if range_bytes:
        cmd += ["-H", "Range: bytes=0-2047"]
    cmd.append(url)
    r = subprocess.run(cmd, capture_output=True)
    out = r.stdout
    code, efetivo = 0, url
    if b"\n" in out:
        body, resto = out.rsplit(b"\n", 1)
        partes = resto.decode("utf-8", "replace").strip().split("\t", 1)
        try:
            code = int(partes[0])
            if len(partes) > 1 and partes[1]:
                efetivo = partes[1]
        except Exception:
            code, body = 0, out
    else:
        body = out
    return code, body, efetivo


def testar_curl(url, ua=UA):
    """Teste completo com curl: master, variante e último segmento."""
    code, m, url_final = _curl_get(url, ua)
    if code not in (200, 206):
        raise ValueError(f"master {code}")
    txt = m.decode("utf-8", "replace")
    if "#EXTM3U" not in txt:
        raise ValueError("master sem EXTM3U")
    linhas = [l.strip() for l in txt.splitlines()
              if l.strip() and not l.startswith("#")]
    if "#EXT-X-STREAM-INF" in txt:
        if not linhas:
            raise ValueError("sem variantes")
        v = urljoin(url_final, linhas[0])
        code2, m2, v_final = _curl_get(v, ua)
        if code2 not in (200, 206):
            raise ValueError(f"variante {code2}")
        txt2 = m2.decode("utf-8", "replace")
        segs = [l.strip() for l in txt2.splitlines()
                if l.strip() and not l.startswith("#")]
        if not segs:
            raise ValueError("variante sem segmentos")
        seg = urljoin(v_final, segs[-1])
    else:
        if not linhas:
            raise ValueError("sem segmentos")
        seg = urljoin(url_final, linhas[-1])
    code3, b, _ = _curl_get(seg, ua, range_bytes=True)
    if code3 not in (200, 206) or len(b) < 100:
        raise ValueError(f"segmento {code3}")
    return {"master": code, "segmento": code3, "via": "curl"}

def testar_com_estado(url, ua=UA):
    erro = None
    try:
        return testar_curl(url, ua), None
    except Exception as e:
        erro = f"curl: {e}"
    if erro and "429" in erro:
        return "limite-pedidos", erro
    for _ in range(3):
        try:
            return testar(url, ua), None
        except Exception as e:
            erro = f"{erro} | {e}"
            if "429" in erro:
                return "limite-pedidos", erro
            time.sleep(2)
    if erro and any(s in erro for s in (
            "closed connection", "502", "403", "master 0",
            "Name or service not known",
            "Temporary failure in name resolution",
            "nodename nor servname", "timed out", "Connection reset",
            "Network is unreachable")):
        return "geo-pt", erro
    return None, erro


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
                  "animacao infantil", "criancas", "smurf", "pitufo",
                  "toon", "goggles", "watchit kid"]),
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
    "jornalismo": "Notícias", "esportes / games": "Desporto",
    "esportes": "Desporto", "gastronomia": "Estilo de vida",
    "cultura": "Documentários", "agronegocios": "Estilo de vida",
    "religioso": "Entretenimento", "regionais": "Entretenimento",
    "internacional": "Entretenimento", "variedades": "Entretenimento",
    "pet": "Estilo de vida", "destaques": "Entretenimento",
    "moda / beleza": "Estilo de vida", "viagens": "Estilo de vida",
    "shopping": "Estilo de vida",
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
    "Religião": "Entretenimento",
    "Anime": "Infantil",
    "Séries coreanas": "Séries",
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


def fundir_pequenos(entradas, minimo=3, preservar=()):
    """Entradas: lista de dicts com 'grupo'. Funde grupos < minimo,
    fora os grupos em preservar."""
    from collections import Counter
    while True:
        contagem = Counter(e["grupo"] for e in entradas)
        pequenos = [g for g, c in contagem.items()
                    if c < minimo and g not in preservar]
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


def ler_guia(ficheiro):
    p = BASE / ficheiro
    canais = {}
    if not p.exists():
        return canais
    root = ET.fromstring(gzip.decompress(p.read_bytes()))
    for c in root.findall("channel"):
        cid = c.get("id") or ""
        ic = c.find("icon")
        if cid:
            nomes = [dn.text.strip() for dn in c.findall("display-name")
                     if dn.text and dn.text.strip()]
            canais[cid] = {
                "nome": nomes[0] if nomes else cid,
                "nomes": nomes or [cid],
                "logo": ic.get("src") if ic is not None else "",
            }
    return canais


MARCAS = [
    "rakuten tv", "samsung tv plus", "samsung tv", "lg channels",
    "roku channel", "roku", "rakuten", "samsung", "soul tv", "soultv",
    "distro tv", "distrotv",
]


def limpar_nome(nome):
    """Tira marcas dos nomes visíveis, no início e no fim, com separadores."""
    n = nome.strip()
    sep = r"[-\u2013\u2014:\u00b7|]"
    mudou = True
    while mudou:
        mudou = False
        baixo = n.lower()
        for marca in MARCAS:
            m = re.escape(marca)
            padrao_fim = re.compile(rf"\s*{sep}\s*{m}\s*$", re.I)
            padrao_fim2 = re.compile(rf"\s+{m}\s*$", re.I)
            padrao_ini = re.compile(rf"^{m}\s*{sep}\s*", re.I)
            padrao_ini2 = re.compile(rf"^{m}\s+", re.I)
            for padrao in (padrao_fim, padrao_fim2, padrao_ini, padrao_ini2):
                novo_n = padrao.sub("", n)
                if novo_n != n:
                    n = novo_n
                    mudou = True
                    break
            if mudou:
                break
    n = re.sub(r"\s+", " ", n).strip(" -\u2013\u2014:\u00b7|")
    # Correcção do Pedro: Em Família com F maiúsculo.
    if n == "Em família":
        n = "Em Família"
    if not n or n.lower() in ("channel", "tv", "canal"):
        return nome.strip()
    return n


def norm(nome):
    """Chave de casamento por nome: dobra acentos e tira separadores.

    Mesma regra de gerar_listas_pt.norm. A regra anterior apagava
    acentos sem dobra (família virava famlia) e removia as cadeias
    «rakuten tv» e «hd» dentro de qualquer palavra.
    """
    n = unicodedata.normalize("NFKD", nome or "")
    n = "".join(c for c in n if not unicodedata.combining(c))
    n = re.sub(r"\s*\((portugal|geo)\)\s*", "", n.lower())
    return re.sub(r"[^a-z0-9]+", "", n)


def sem_numero(nome):
    """Tira o numero inicial do nome (225 Em família -> Em Família)."""
    return re.sub(r"^\d+\s+", "", (nome or "").strip())


def slug(nome):
    """Identificador de recurso para canal sem par no guia."""
    n = unicodedata.normalize("NFKD", nome or "")
    n = "".join(c for c in n if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "-", n.lower()).strip("-")


FALHAS_PARA_SAIR = 3


def _contadores_anteriores(ficheiro_estado, chaves_recusados=("recusados_detalhe",)):
    """Contadores de falhas consecutivas e presença na geração anterior.

    Regra de retenção: um canal só sai da lista depois de falhar o
    teste em 3 gerações seguidas. O estado de cada lista guarda por
    canal o contador de falhas consecutivas e o último erro; canal
    que passa o teste zera o contador. Canais geo-pt e provado_pt
    mantêm a retenção própria. Canais novos sem histórico entram
    com o teste actual.

    Refinamento de 20 de Dezembro de 2026: recusas geográficas 403
    no teste de fora não contam para o contador de saída. O contador
    aplica-se a falhas de morte ou de rede: 404, DNS, timeout e
    erros de servidor. Canais geo-pt e provado_pt nunca saem pelo
    contador. Canal com 403 geográfico sem prova portuguesa fica
    como geo-recusado fora da lista ou retido conforme o
    comportamento actual de cada lista, sem acumular contador de
    saída; só sai por decisão registada ou por prova portuguesa de
    falha.
    """
    contadores, presentes = {}, set()
    p = BASE / ficheiro_estado
    if p.exists():
        try:
            ant = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            ant = {}
        for r in ant.get("canais", []):
            presentes.add(r.get("tvg_id"))
            contadores[r.get("tvg_id")] = int(r.get("falhas_consecutivas") or 0)
        for chave in chaves_recusados:
            for r in ant.get(chave, []):
                if "falhas_consecutivas" in r:
                    contadores[r.get("tvg_id")] = (
                        0 if "429" in str(r.get("erro") or "")
                        else int(r.get("falhas_consecutivas") or 0))
                else:
                    # Estado anterior a regra: recusado por falha
                    # transitoria conta como uma falha e mantem a
                    # presenca para efeitos de retencao.
                    erro = (r.get("erro") or "") + (r.get("detalhe") or "")
                    transitoria = any(s in erro for s in (
                        "timed out", "master 0", "502", "closed connection",
                        "Network is unreachable", "Name or service not known",
                        "Temporary failure in name resolution",
                        "Connection reset")) and "403" not in erro \
                        and "404" not in erro
                    if transitoria:
                        contadores[r.get("tvg_id")] = 1
                        presentes.add(r.get("tvg_id"))
                    else:
                        contadores[r.get("tvg_id")] = 0
    return contadores, presentes


def _entradas_publicadas_completas(ficheiro_lista):
    """Entradas da lista publicada, com emissao, grupo e logotipo.

    No modo EPG sao estas que voltam a montar a lista, sem testes
    e sem canais novos nem saídas: a lista fica como publicada e
    so o guia e podado para os mesmos canais.
    """
    p = BASE / ficheiro_lista
    if not p.exists():
        return []
    entradas = []
    actual = None
    for linha in p.read_text(encoding="utf-8", errors="ignore").splitlines():
        if linha.startswith("#EXTINF"):
            attrs, _, nome = linha.partition(",")
            def _attr(chave):
                m = re.search(rf'{chave}="([^"]*)"', attrs)
                return m.group(1) if m else ""
            actual = {
                "tvg_id": _attr("tvg-id"),
                "nome": nome.strip(),
                "logo": _attr("tvg-logo"),
                "grupo": _attr("group-title") or "Portugal",
                "chno": _attr("tvg-chno"),
                "origem": "publicado",
            }
        elif actual is not None and linha.startswith("http"):
            actual["stream"] = linha.strip()
            if actual["tvg_id"]:
                entradas.append(actual)
            actual = None
    return entradas


def montar(ficheiro_lista, guia_ficheiro, entradas, ua=UA, vlcopt=None, manter_geo=True):
    # Decisao do Pedro em 2026-12-28: Top Movies no topo da
    # lista Rakuten TV. So a ordem desse canal muda.
    if ficheiro_lista == "canais-rk":
        entradas = sorted(
            entradas,
            key=lambda e: e.get("tvg_id") != "top-movies-rakuten-tv")
    preservar = any(e.get("preservar_grupo") for e in entradas)
    # Decisao do Pedro em 2026-12-28: grupo Religiao na Rakuten
    # TV com os canais religiosos claros. So o grupo muda.
    religiosos_rk = {"daystar-spa", "daystar-eng", "tv-evangelizar"}
    if ficheiro_lista == "canais-rk":
        for e in entradas:
            if e.get("tvg_id") in religiosos_rk:
                e["grupo"] = "Religião"
                e["grupo_fixo"] = True
            # Decisao do Pedro em 2026-12-28: O Homem que Veio
            # do Ceu fica no grupo Series, renomeado para
            # Filmes e Series na Rakuten TV. So o grupo muda.
            if e.get("tvg_id") == "filmrise-highway-to-heaven-pt":
                e["grupo"] = "Filmes e Séries"
                e["grupo_fixo"] = True
            # Decisao do Pedro em 2026-12-28: CSI New York
            # fica no grupo Series, renomeado para Filmes e
            # Series na Rakuten TV. So o grupo muda.
            if e.get("tvg_id") == "csi-new-york":
                e["grupo"] = "Filmes e Séries"
                e["grupo_fixo"] = True
            # Decisao do Pedro em 2026-12-28: Andromeda, canal
            # da serie de ficcao cientifica, fica no grupo
            # Filmes e Series na Rakuten TV. So o grupo muda.
            if e.get("tvg_id") == "andromeda":
                e["grupo"] = "Filmes e Séries"
                e["grupo_fixo"] = True
            # Decisao do Pedro em 2026-12-28: rever o grupo
            # Entretenimento da Rakuten TV e tirar de la os
            # canais de series. Novelissima transmite
            # telenovelas e Revry passa filmes e series, por
            # isso ficam em Filmes e Series. Fail Army e
            # People Are Awesome sao videos virais, Nerd Show
            # e Canal Like+ sao cultura pop e dicas de
            # entretenimento audiovisual, por isso ficam em
            # Entretenimento. So o grupo muda.
            if e.get("tvg_id") in {"novelissima", "revry"}:
                e["grupo"] = "Filmes e Séries"
                e["grupo_fixo"] = True
            # Correccao em 2026-12-28 depois da leitura da
            # execucao 127: Lone Star e Top Movies estavam em
            # Desporto e sao canais de filmes e series, por
            # isso ficam em Filmes e Series na Rakuten TV.
            # So o grupo muda.
            if e.get("tvg_id") in {"lone-star-new",
                                   "top-movies-rakuten-tv"}:
                e["grupo"] = "Filmes e Séries"
                e["grupo_fixo"] = True
            # Correccao do Pedro em 2026-12-28: SHIFT e de
            # estilo, moda de banho, e fica no grupo Estilo
            # de vida na Rakuten TV. So o grupo muda.
            if e.get("tvg_id") == "shift":
                e["grupo"] = "Estilo de vida"
                e["grupo_fixo"] = True
            # Correccao do Pedro em 2026-12-28: PortaTV e
            # mais entretenimento e fica no grupo
            # Entretenimento na Rakuten TV. So o grupo muda.
            if e.get("tvg_id") == "porta-tv":
                e["grupo"] = "Entretenimento"
                e["grupo_fixo"] = True
    # Decisao do Pedro em 2026-12-28: grupo Documentarios na
    # Rakuten TV com os canais claramente de documentarios e
    # factuais de natureza, animais, ciencia e viagens:
    # Documentarios e CGTN Documentary pelo nome, wedo Big
    # Stories canal factual e de documentarios da wedotv,
    # Travelxp viagens e documentarios de viagem, Weather Spy
    # tempo e natureza e Detetives Medicos, serie documental
    # de ciencia forense.
    # Correccao do Pedro em 2026-12-28: Drone TV nao e
    # documentarios e The Pet Collective tambem nao e
    # documentarios, fica em Entretenimento. Decisao seguinte
    # do Pedro em 2026-12-28:
    # grupo Ambiente na Rakuten TV com Stingray Naturescape,
    # paisagens e natureza calma, Deluxe Lounge HD, musica
    # lounge, e Drone TV, imagens aereas calmas. Verificados
    # os 96 canais, nao ha outro canal claramente de ambiente
    # e relaxar sem ser musica normal, infantil ou
    # documentarios. So o grupo muda.
    documentarios_rk = {"documentaries-rakuten-tv",
                        "cgtn-documentary", "wedo-big-stories-por",
                        "travelxp-pt", "weather-spy-new",
                        "filmrise-forensic-files-por"}
    if ficheiro_lista == "canais-rk":
        for e in entradas:
            if e.get("tvg_id") in documentarios_rk:
                e["grupo"] = "Documentários"
                e["grupo_fixo"] = True
            if e.get("tvg_id") in {"stingray-naturescape",
                                   "deluxe-lounge-hd", "drone-tv"}:
                e["grupo"] = "Ambiente"
                e["grupo_fixo"] = True
            # Correccao do Pedro em 2026-12-28: The Pet
            # Collective nao e documentarios e fica no grupo
            # Entretenimento na Rakuten TV. So o grupo muda.
            if e.get("tvg_id") == "the-pet-collective-new":
                e["grupo"] = "Entretenimento"
                e["grupo_fixo"] = True
    for e in entradas:
        if not e.get("preservar_grupo") and not e.get("grupo_fixo"):
            e["grupo"] = classificar(e["nome"], e.get("grupo", ""))
    # Decisao do Pedro em 2026-12-28: na Rakuten TV o grupo
    # Series passa a chamar-se Filmes e Series. So o nome do
    # grupo muda; as outras listas ficam como estavam.
    if ficheiro_lista == "canais-rk":
        for e in entradas:
            if e.get("grupo") == "Séries":
                e["grupo"] = "Filmes e Séries"
    if not preservar:
        fundir_pequenos(
            entradas,
            preservar=("Religião", "Documentários", "Ambiente",
                       "Filmes e Séries")
            if ficheiro_lista == "canais-rk"
            else ())
    if ficheiro_lista == "canais-rk":
        # A fusao de grupos pequenos pode ter destino Series
        # nas regras comuns; na Rakuten TV esse destino e o
        # mesmo grupo renomeado, sem deixar Series vazio.
        for e in entradas:
            if e.get("grupo") == "Séries":
                e["grupo"] = "Filmes e Séries"
    linhas = [f'#EXTM3U url-tvg="{RAW}/{guia_ficheiro}" '
              f'x-tvg-url="{RAW}/{guia_ficheiro}"']
    aceites, geo, recusados, geo_recusados, retidos = [], [], [], [], []
    contadores, presentes = _contadores_anteriores(
        f"estado-{ficheiro_lista.split('-', 1)[1]}.json")
    vistos = set()
    unicas = []
    excluidos = []
    for e in entradas:
        if e["tvg_id"] in vistos:
            continue
        vistos.add(e["tvg_id"])
        if e.get("excluido_decisao"):
            # Exclusão por decisão registada: fora da lista e do
            # teste, com a decisão escrita no estado. A retenção
            # não se aplica; só volta com decisão nova no registo.
            excluidos.append({
                "nome": e["nome"], "tvg_id": e["tvg_id"],
                "stream": e["stream"], "teste": "excluido_decisao",
                "data_decisao": e["excluido_decisao"].get("data_decisao", ""),
                "motivo": e["excluido_decisao"].get("motivo", ""),
                "contador_saida": False, "falhas_consecutivas": 0,
            })
            continue
        unicas.append(e)
    from concurrent.futures import ThreadPoolExecutor
    if ficheiro_lista == "canais-lugo" and not MODO_EPG:
        with ThreadPoolExecutor(max_workers=2) as ex:
            formas = list(ex.map(
                lambda e: resolver_forma_lugo(e["stream"], ua), unicas))
        for e, (stream_final, forma) in zip(unicas, formas):
            e["stream_publicado"] = e["stream"]
            e["stream"] = stream_final
            e["forma"] = forma
        provado_lugo = ler_provado_pt_lugo()
        for e in unicas:
            registo_pt = provado_lugo.get(e["tvg_id"])
            if not registo_pt:
                continue
            limpo = registo_pt.get("stream_limpo", "")
            if limpo and limpo.split("?")[0] == e["stream_publicado"].split("?")[0]:
                e["stream"] = limpo
                e["forma"] = "limpa_provado_pt"
                e["provado_pt"] = True
                e["prova_pt"] = {
                    "data": registo_pt.get("data", "2026-12-20"),
                    "resultado": registo_pt.get("resultado", ""),
                }
            else:
                print(f"lugo provado_pt base divergente: {e['tvg_id']}",
                      file=sys.stderr)
    def testar_entrada(e):
        estado, erro = testar_com_estado(e["stream"], ua)
        if estado and estado != "geo-pt":
            return estado, erro
        for alternativa in e.get("alternativas", []):
            estado2, erro2 = testar_com_estado(alternativa, ua)
            if estado2 and estado2 != "geo-pt":
                e["stream"] = alternativa
                return estado2, erro2
            erro = f"{erro} | alternativa: {erro2}"
        return estado, erro
    if MODO_EPG:
        # Sem verificacao de emissoes: todos os canais publicados
        # ficam, sem contador de saida.
        resultados = [("sem_verificacao_epg", None)] * len(unicas)
    else:
        with ThreadPoolExecutor(max_workers=2) as ex:
            resultados = list(ex.map(testar_entrada, unicas))
    aceites_e = [e for e, (estado, _erro) in zip(unicas, resultados)
                 if estado and (manter_geo or estado != "geo-pt")]
    if not preservar and not MODO_EPG:
        fundir_pequenos(
            aceites_e,
            preservar=("Religião", "Documentários", "Ambiente",
                       "Filmes e Séries")
            if ficheiro_lista == "canais-rk"
            else ())
    if ficheiro_lista == "canais-rk":
        for e in entradas:
            if e.get("grupo") == "Séries":
                e["grupo"] = "Filmes e Séries"
    for e, (estado, erro) in zip(unicas, resultados):
        registo = {"nome": e["nome"], "tvg_id": e["tvg_id"],
                   "stream": e["stream"], "falhas_consecutivas": 0,
                   "origem": e.get("origem", ""), "grupo": e.get("grupo", "")}
        if e.get("forma"):
            registo["forma"] = e["forma"]
        if e.get("prova_pt"):
            registo["prova_pt"] = e["prova_pt"]
        if e.get("chno"):
            registo["chno"] = e["chno"]
        if e.get("prova_falha_pt"):
            registo["prova_falha_pt"] = e["prova_falha_pt"]
        if e.get("incluir_decisao") and not estado:
            # Inclusão por decisão expressa: canal fica na lista e
            # no guia mesmo com teste externo falhado, com erro
            # registado no estado. Não apaga prova de falha.
            registo["teste"] = "incluido_decisao"
            registo["incluir_decisao"] = True
            registo["contador_saida"] = False
            registo["erro_teste_local"] = erro
            geo.append(registo)
        elif estado == "limite-pedidos":
            # 429: pedidos a mais nunca conta como falha nem
            # tira canal; fica retido sem contador de saida.
            registo["teste"] = "limite_pedidos_sem_contador"
            registo["contador_saida"] = False
            registo["falhas_consecutivas"] = contadores.get(e["tvg_id"], 0)
            registo["erro"] = erro
            retidos.append(registo)
        elif e.get("provado_pt") and (not estado or estado == "geo-pt"):
            # Prova portuguesa de reproducao ao vivo prevalece sobre o
            # teste fora de Portugal: canal fica, falha registada.
            registo["teste"] = "provado-pt"
            registo["provado_pt"] = True
            registo["contador_saida"] = False
            registo["erro_teste_local"] = erro
            geo.append(registo)
        elif e.get("separavel") and estado != "geo-pt" and not estado:
            registo["teste"] = "separavel_sem_prova_local"
            registo["erro"] = erro
            geo.append(registo)
        elif estado == "geo-pt" and not manter_geo:
            registo["teste"] = "geo-recusado"
            registo["erro"] = erro
            if erro and "403" in erro:
                # Recusa geografica: nao conta para o contador de
                # saida e nao acumula; fica fora como geo-recusado.
                registo["contador_saida"] = False
                registo["motivo"] = "recusa_geografica_403_sem_contador"
                registo["falhas_consecutivas"] = contadores.get(e["tvg_id"], 0)
                geo_recusados.append(registo)
                recusados.append(registo)
                continue
            registo["contador_saida"] = True
            falhas = contadores.get(e["tvg_id"], 0) + 1
            registo["falhas_consecutivas"] = falhas
            if e["tvg_id"] in presentes and falhas < FALHAS_PARA_SAIR:
                registo["teste"] = "retido_falhas"
                retidos.append(registo)
            else:
                geo_recusados.append(registo)
                recusados.append(registo)
                continue
        if e.get("sem_geo") and estado == "geo-pt":
            # Canal brasileiro sem prova portuguesa: recusa
            # geografica ou fecho fora do Brasil fica fora da
            # lista, sem contador perante 403.
            registo["teste"] = "geo-recusado"
            registo["erro"] = erro
            registo["contador_saida"] = not (erro and "403" in erro)
            geo_recusados.append(registo)
            recusados.append(registo)
            continue
        if estado == "limite-pedidos":
            pass  # ja retido sem contador
        elif estado == "geo-pt" and not e.get("provado_pt") \
                and registo.get("teste") != "retido_falhas":
            registo["teste"] = "geo-pt"
            registo["contador_saida"] = False
            registo["erro"] = erro
            geo.append(registo)
        elif estado and estado != "geo-pt" \
                and registo.get("teste") != "retido_falhas":
            registo["teste"] = estado
            if e.get("provado_pt"):
                registo["provado_pt"] = True
                registo["contador_saida"] = False
            aceites.append(registo)
        elif e.get("provado_pt") or registo.get("teste") in (
                "retido_falhas", "limite_pedidos_sem_contador"):
            pass  # ja registado em geo ou retido com contador de falhas
        else:
            registo["erro"] = erro
            registo["contador_saida"] = True
            falhas = contadores.get(e["tvg_id"], 0) + 1
            registo["falhas_consecutivas"] = falhas
            if e["tvg_id"] in presentes and falhas < FALHAS_PARA_SAIR:
                registo["teste"] = "retido_falhas"
                retidos.append(registo)
            else:
                recusados.append(registo)
                continue
        nome_limpo = limpar_nome(e["nome"])
        chno = f' tvg-chno="{e["chno"]}"' if e.get("chno") else ""
        linhas.append(
            f'#EXTINF:-1 tvg-id="{e["tvg_id"]}"{chno} tvg-name="{nome_limpo}" '
            f'tvg-logo="{e.get("logo", "")}" group-title="{e.get("grupo", "Portugal")}",{nome_limpo}')
        if vlcopt and not e.get("sem_cabecalho"):
            linhas.append(f"#EXTVLCOPT:http-user-agent={vlcopt}")
        stream_e = e["stream"].split("?")[0] if "frequency.stream" in e["stream"] and "[" in e["stream"] else e["stream"]
        linhas.append(stream_e)
    (BASE / ficheiro_lista).write_text("\n".join(linhas) + "\n", encoding="utf-8")
    return {
        "lista": ficheiro_lista,
        "guia": guia_ficheiro,
        "total_fonte": len(entradas),
        "aceites_teste_completo": len(aceites),
        "geo_pt_sem_teste_local": len(geo),
        "incluidos_decisao": sum(1 for r in geo if r.get("incluir_decisao")),
        "geo_recusados": len(geo_recusados),
        "recusados": len(recusados),
        "retidos_falhas": len(retidos),
        "excluidos_decisao": len(excluidos),
        "canais": aceites + geo + retidos,
        "recusados_detalhe": recusados,
        "excluidos_detalhe": excluidos,
    }


INCLUIR_GCT = True  # Global Champions Tour: entrada separavel


def ler_streams_pt():
    """Enderecos portugueses recolhidos da gizmo pt, por tvg_id.

    Forma final por canal decidida com prova local e prova portuguesa:
    forma limpa sem parametros de consulta onde passa; onde a forma
    limpa falha por razao distinta de fecho geografico fica a forma
    minima registada (mercado pt ou parametros funcionais), sempre
    sem IP do utilizador e sem a cauda de publicidade inteira.
    """
    caminho = BASE / "automation" / "streams-pt.json"
    if not caminho.exists():
        return {}
    try:
        return json.loads(caminho.read_text(encoding="utf-8")).get("canais", {})
    except Exception:
        return {}


def forma_minima_xumo(stream):
    """Entrega Xumo/CloudFront: fica so o parametro funcional.

    Prova portuguesa de 20 de Dezembro de 2026 nos 11 canais desta
    entrega: a forma limpa sem parametros falha com 400 «Unable to
    resolve origin prefix after interpolation» e a forma minima so
    com ads.xumo_channelId passa master, variante e segmento. Os
    restantes parametros sao cauda de publicidade e saem.
    """
    m = re.search(r"[?&]ads\.xumo_channelId=([^&]+)", stream)
    if not m:
        return stream
    return stream.split("?")[0] + "?ads.xumo_channelId=" + m.group(1)


def _pares_query(stream):
    from urllib.parse import parse_qsl
    q = stream.partition("?")[2]
    return parse_qsl(q, keep_blank_values=True) if q else []


def _montar_query(base, pares):
    if not pares:
        return base
    return base + "?" + "&".join(f"{k}={v}" for k, v in pares)


def _master_ok(url, ua):
    code, corpo, _ = _curl_get(url, ua)
    return code in (200, 206) and b"#EXTM3U" in corpo


def _forma_minima_generica(stream, ua, teste_completo):
    """Subconjuntos do mais pequeno para cima: singulares primeiro,
    depois remocao gananciosa guiada pelo master. A forma final so
    entra com prova completa de master, variante e segmento."""
    base = stream.split("?")[0]
    pares = _pares_query(stream)
    if not pares:
        return None
    for k, v in pares:
        u = _montar_query(base, [(k, v)])
        estado, _erro = teste_completo(u)
        if estado and estado != "geo-pt":
            return u
    actuais = list(pares)
    mudou = True
    while mudou:
        mudou = False
        for par in list(actuais):
            resto = [p for p in actuais if p != par]
            if _master_ok(_montar_query(base, resto), ua):
                actuais = resto
                mudou = True
    if actuais == pares:
        return None
    u = _montar_query(base, actuais)
    estado, _erro = teste_completo(u)
    return u if estado and estado != "geo-pt" else None


def ler_provado_pt_lugo():
    """Canais lugo com forma limpa provada em Portugal.

    Registo automation/provado-pt-lugo.json: canais cuja forma limpa
    passou master, variante e segmento com reproducao real no
    navegador do telemovel do utilizador, saida Portugal confirmada
    (Lisboa, Europe/Lisbon), a 20 de Dezembro de 2026. A prova
    portuguesa prevalece sobre o fecho geografico do teste externo:
    o canal entra com a forma limpa registada, marcado provado_pt
    no estado, desde que a base do endereco da fonte continue igual
    a base registada.
    """
    caminho = BASE / "automation" / "provado-pt-lugo.json"
    if not caminho.exists():
        return {}
    try:
        dados = json.loads(caminho.read_text(encoding="utf-8"))
    except Exception:
        return {}
    canais = dados.get("canais", {})
    for registo in canais.values():
        registo.setdefault("data", dados.get("data", "2026-12-20"))
    return canais


def resolver_forma_lugo(stream, ua=UA):
    """Limpeza das caudas lugo, regra de 20 de Dezembro de 2026.

    Endereco base sem parametros preferido, com prova de master,
    variante e segmento. Perante falha da forma limpa por razao nao
    geografica fica a forma minima provada. Perante fecho geografico
    sem prova portuguesa fica a forma publicada, salvo nas entregas
    rk portuguesas, cuja forma limpa tem prova portuguesa da
    limpeza rk do mesmo dia. Entregas Xumo e newid seguem as formas
    minimas provadas: ads.xumo_channelId, e tp com channel_id.
    """
    base = stream.split("?")[0]
    if base == stream:
        return stream, "sem_cauda"
    if "ads.xumo_channelId=" in stream:
        return forma_minima_xumo(stream), "minima_xumo"
    if "its-newid.net" in stream:
        pares = [(k, v) for k, v in _pares_query(stream)
                 if k in ("tp", "channel_id")]
        return _montar_query(base, pares), "minima_newid"
    estado, _erro = testar_com_estado(base, ua)
    if estado and estado != "geo-pt":
        return base, "limpa"
    if estado == "geo-pt":
        if ".fast.rakuten.tv" in base:
            return base, "limpa_rakuten_pt"
        return stream, "geo_indeterminado_publicada"
    estado_p, _erro_p = testar_com_estado(stream, ua)
    if estado_p and estado_p != "geo-pt":
        minima = _forma_minima_generica(
            stream, ua, lambda u: testar_com_estado(u, ua))
        if minima:
            return minima, "minima"
        return stream, "publicada_sem_minima"
    return stream, "publicada_sem_prova"


STREAM_THATS_80S = "https://lightning-now80s-samsunguk.amagi.tv/playlist.m3u8"

# Qello Concerts by Stingray e Stingray Naturescape: a entrega
# Rakuten partiu na origem com 400: pedido invalido, 35 falhas
# seguidas. Decisao do Pedro em 2026-12-27: repor os dois com a
# entrega Samsung da Stingray, Full HD, provada sem geo bloqueado
# no navegador do aparelho dele em Portugal. Nome, identificador,
# grupo, logotipo e guia rk ficam como estao.
STREAMS_STINGRAY_SAMSUNG = {
    "qello-concerts-by-stingray":
        "https://lotus.stingray.com/manifest/qello-qello001-montreal/samsungtvplus/master.m3u8",
    "stingray-naturescape":
        "https://lotus.stingray.com/manifest/naturescape-a003-montreal/samsungtvplus/master.m3u8",
}


def entradas_rk():
    guia = ler_guia("rk-epg.xml.gz")
    streams_pt = ler_streams_pt()
    txt = get("https://www.apsattv.com/rakuten_pt.m3u").decode("utf-8", "replace")
    out = []
    for attrs, nome, stream in re.findall(
            r"#EXTINF:-1 ([^\n]*),([^\n]+)\n(http[^\n]+)", txt):
        m = re.search(r'tvg-id="([^"]*)"', attrs)
        g = re.search(r'group-title="([^"]*)"', attrs)
        tvg_id = m.group(1) if m else ""
        registo = streams_pt.get(tvg_id, {})
        out.append({
            "nome": nome.strip(),
            "tvg_id": tvg_id,
            "logo": guia.get(tvg_id, {}).get("logo", ""),
            "grupo": g.group(1) if g else "Portugal",
            # That's 80s: emissão Samsung UK; nome, identificador,
            # grupo, logótipo e guia rk ficam como estão.
            "stream": (STREAM_THATS_80S if tvg_id == "that-s-80s"
                       else STREAMS_STINGRAY_SAMSUNG.get(tvg_id)
                       or forma_minima_xumo(
                           registo.get("url") or stream.strip())),
        })
    vistos = {e["tvg_id"] for e in out}
    for tid, registo in streams_pt.items():
        if registo.get("retido") and tid not in vistos and registo.get("url"):
            out.append({
                "nome": registo.get("nome", tid),
                "tvg_id": tid,
                "logo": guia.get(tid, {}).get("logo", ""),
                "grupo": registo.get("grupo", "Desporto"),
                "stream": forma_minima_xumo(registo["url"]),
            })
    if INCLUIR_GCT:
        tid = "global-champions-tour-gctv-eng"
        registo = streams_pt.get(tid, {})
        if registo.get("url"):
            out.append({
                "nome": "Global Champions Tour",
                "tvg_id": tid,
                "logo": guia.get(tid, {}).get("logo", ""),
                "grupo": "Desporto",
                "stream": forma_minima_xumo(registo["url"]),
                "separavel": True,
            })
    # Andromeda: canal brasileiro unico 720p provado pelo Pedro
    # na aplicacao dele em 2026-12-27. Decisao dele: meter na
    # Rakuten e deixar a cauda ads.xumo_channelId, necessaria
    # porque sem ela a origem nao resolve.
    out.append({
        "nome": "Andromeda",
        "tvg_id": "andromeda",
        "logo": "",
        "grupo": "Séries de TV",
        "stream": ("https://dotjw4onyd4re.cloudfront.net/v1/master/"
                   "3fec3e5cac39a52b2132f9c66c83dae043dc17d4/"
                   "prod-tcl/master.m3u8?ads.xumo_channelId=88884607"),
        "provado_pt": True,
    })
    # Hunter x Hunter: canal brasileiro unico provado pelo Pedro
    # na aplicacao dele em 2026-12-27. Decisao dele: Rakuten.
    out.append({
        "nome": "Hunter x Hunter",
        "tvg_id": "hunter-x-hunter",
        "logo": "",
        "grupo": "Infantil",
        "stream": ("https://ffalconnow.api.leiniao.com/"
                   "media-channel-api/ffalconLive/v1/"
                   "68ed0ab66453bd1522dfe9b3/bunnycontent_main.m3u8"),
        "provado_pt": True,
    })
    # CSI New York: canal brasileiro unico provado pelo Pedro na
    # aplicacao dele em 2026-12-27. Decisao dele: Rakuten.
    out.append({
        "nome": "CSI New York",
        "tvg_id": "csi-new-york",
        "logo": "",
        "grupo": "Séries de TV",
        "stream": ("https://ffalconnow.api.leiniao.com/"
                   "media-channel-api/ffalconLive/v1/"
                   "6aaff44baba16f4fd4fd83b1/bunnycontent_main.m3u8"),
        "provado_pt": True,
    })
    # Novelissima brasileira: unica, provada pelo Pedro na
    # aplicacao dele em 2026-12-27. Decisao dele: Rakuten.
    out.append({
        "nome": "Novelíssima",
        "tvg_id": "novelissima",
        "logo": "",
        "grupo": "Séries de TV",
        "stream": ("https://ssai2-ads.api.leiniao.com/"
                   "global-adinsertion-api/hls/live/v2/"
                   "12d72d1a2d184982808da4e7dc859aed/playlist.m3u8"),
        "provado_pt": True,
    })
    # Record News: canal brasileiro unico 720p provado pelo Pedro
    # na aplicacao dele em 2026-12-27. Decisao dele: Rakuten.
    # A cauda network_id e necessaria, sem ela 400: pedido
    # invalido.
    out.append({
        "nome": "Record News",
        "tvg_id": "record-news",
        "logo": "",
        "grupo": "Notícias",
        "stream": ("https://stream.ads.ottera.tv/playlist.m3u8"
                   "?network_id=7359"),
        "provado_pt": True,
    })
    # CBN: canal brasileiro unico provado pelo Pedro na aplicacao
    # dele em 2026-12-27. Decisao dele: Rakuten.
    out.append({
        "nome": "CBN",
        "tvg_id": "cbn",
        "logo": "",
        "grupo": "Notícias",
        "stream": ("https://ffalconnow-us.api.leiniao.com/"
                   "media-channel-api/ffalcon/RestreamLive/v1/"
                   "685e4ad9298d37c2bc151f8c/main.m3u8"),
        "provado_pt": True,
    })
    # CBN Rio: ja esta na MPT, mas o Pedro pediu expressamente
    # em 2026-12-27 para meter tambem na Rakuten.
    out.append({
        "nome": "CBN Rio",
        "tvg_id": "cbn-rio",
        "logo": "",
        "grupo": "Notícias",
        "stream": ("https://ffalconnow-us.api.leiniao.com/"
                   "media-channel-api/ffalcon/RestreamLive/v1/"
                   "685e4ad9298d37c2bc151f8d/main.m3u8"),
        "provado_pt": True,
    })
    # Euronews Portugues, emissao para o Brasil: Pedro pediu
    # expressamente em 2026-12-27 para meter na Rakuten. A
    # portuguesa ja esta na MPT.
    out.append({
        "nome": "Euronews Português",
        "tvg_id": "euronews-portugues",
        "logo": "",
        "grupo": "Notícias",
        "stream": ("https://eae43398.wurl.com/master/"
                   "f36d25e7e52f1ba8d7e56eb859c636563214f541/"
                   "VENMLWJyX0V1cm9uZXdzUG9ydHVndWVzX0hMUw/"
                   "playlist.m3u8"),
        "provado_pt": True,
    })
    # Dum Dum: canal brasileiro unico provado pelo Pedro na
    # aplicacao dele em 2026-12-27. Decisao dele: Rakuten.
    out.append({
        "nome": "Dum Dum",
        "tvg_id": "dum-dum",
        "logo": "",
        "grupo": "Infantil",
        "stream": ("https://ffalconnow.api.leiniao.com/"
                   "media-channel-api/ffalconLive/v1/"
                   "66d1621a454d46374a1e7c49/bunnycontent_main.m3u8"),
        "provado_pt": True,
    })
    # Ducktv: canal unico provado pelo Pedro na aplicacao dele
    # em 2026-12-27. Decisao dele: Rakuten. Cauda network_id
    # necessaria.
    out.append({
        "nome": "Ducktv",
        "tvg_id": "ducktv",
        "logo": "",
        "grupo": "Infantil",
        "stream": ("https://stream.ads.ottera.tv/playlist.m3u8"
                   "?network_id=10958"),
        "provado_pt": True,
    })
    # Ola, Mundo: canal brasileiro unico, numero 85 da lista de
    # teste, provado pelo Pedro na aplicacao dele em 2026-12-27.
    # Decisao dele: Rakuten.
    out.append({
        "nome": "Olá Mundo",  # sem virgula, parte o nome na lista
        "tvg_id": "ola-mundo",
        "logo": "",
        "grupo": "Infantil",
        "stream": ("https://ffalconnow.api.leiniao.com/"
                   "media-channel-api/ffalconLive/v1/"
                   "69ba63ecdd8e6418eb54997f/bunnycontent_main.m3u8"),
        "provado_pt": True,
    })
    # X Sports brasileiro: unico, provado pelo Pedro na
    # aplicacao dele em 2026-12-27. Decisao dele: Rakuten.
    out.append({
        "nome": "X Sports",
        "tvg_id": "x-sports",
        "logo": "",
        "grupo": "Desporto",
        "stream": ("https://ssai2-ads.api.leiniao.com/"
                   "global-adinsertion-api/hls/live/v2/"
                   "bd3a464ef79742bc9a6e0266c0ceb668/playlist.m3u8"),
        "provado_pt": True,
    })
    # Strongman Champions League: unico Full HD sem cauda,
    # provado pelo Pedro na aplicacao dele em 2026-12-27.
    # Decisao dele: Rakuten.
    out.append({
        "nome": "Strongman Champions League",
        "tvg_id": "strongman-champions-league",
        "logo": "",
        "grupo": "Desporto",
        "stream": ("https://0c980051264040239f8f4a41ce47612f."
                   "mediatailor.us-east-1.amazonaws.com/v1/master/"
                   "44f73ba4d03e9607dcd9bebdcb8494d86964f1d8/"
                   "TCL-br_StrongmanChampionsLeague/playlist.m3u8"),
        "provado_pt": True,
    })
    # TV Evangelizar, catolica brasileira: unica, provada pelo
    # Pedro na aplicacao dele em 2026-12-27. Decisao dele:
    # Rakuten.
    out.append({
        "nome": "TV Evangelizar",
        "tvg_id": "tv-evangelizar",
        "logo": "",
        "grupo": "Religião",
        "stream": ("https://ssai2-ads.api.leiniao.com/"
                   "global-adinsertion-api/hls/live/v2/"
                   "a9de7f7ba36a492a8493b23c421ca16f/playlist.m3u8"),
        "provado_pt": True,
    })
    # Nerd Show: canal brasileiro unico provado pelo Pedro na
    # aplicacao dele em 2026-12-27. Decisao dele: Rakuten.
    out.append({
        "nome": "Nerd Show",
        "tvg_id": "nerd-show",
        "logo": "",
        "grupo": "Entretenimento",
        "stream": ("https://ffalconnow.api.leiniao.com/"
                   "media-channel-api/ffalconLive/v1/"
                   "690c7a306453bd1522fa6018/bunnycontent_main.m3u8"),
        "provado_pt": True,
    })
    # SHIFT: canal unico provado pelo Pedro na aplicacao dele em
    # 2026-12-27. Decisao dele: Rakuten. Cauda network_id
    # necessaria.
    out.append({
        "nome": "SHIFT",
        "tvg_id": "shift",
        "logo": "",
        "grupo": "Entretenimento",
        "stream": ("https://stream.ads.ottera.tv/playlist.m3u8"
                   "?network_id=12118"),
        "provado_pt": True,
    })
    # Drone TV: canal unico provado pelo Pedro na aplicacao dele
    # em 2026-12-27. Decisao dele: Rakuten.
    out.append({
        "nome": "Drone TV",
        "tvg_id": "drone-tv",
        "logo": "",
        "grupo": "Estilo de vida",
        "stream": ("https://d9281d8aeed84fee8326422095eca182."
                   "mediatailor.us-east-1.amazonaws.com/v1/master/"
                   "f4e8c53a8367a5b58e20ce054ea3ce25a3e904d3/"
                   "TCL-br_DroneTV/playlist.m3u8"),
        "provado_pt": True,
    })
    # Inuyasha: canal unico provado pelo Pedro na aplicacao
    # dele em 2026-12-27. Decisao dele: Rakuten.
    out.append({
        "nome": "Inuyasha",
        "tvg_id": "inu-yasha",
        "logo": "",
        "grupo": "Infantil",
        "stream": ("https://ffalconnow.api.leiniao.com/"
                   "media-channel-api/ffalconLive/v1/"
                   "68ed0b996453bd1522dfe9b4/bunnycontent_main.m3u8"),
        "provado_pt": True,
    })
    # Os Smurfs brasileiro: unico provado pelo Pedro na
    # aplicacao dele em 2026-12-27. Decisao dele: Rakuten.
    out.append({
        "nome": "Os Smurfs",
        "tvg_id": "os-smurfs",
        "logo": "",
        "grupo": "Infantil",
        "stream": ("https://ffalconnow.api.leiniao.com/"
                   "media-channel-api/ffalconLive/v1/"
                   "6a4625d4aba16f4fd4dba021/bunnycontent_main.m3u8"),
        "provado_pt": True,
    })
    # Inspetor Bugiganga: canal unico provado pelo Pedro na
    # aplicacao dele em 2026-12-27. Decisao dele: Rakuten.
    out.append({
        "nome": "Inspetor Bugiganga",
        "tvg_id": "inspetor-bugiganga",
        "logo": "",
        "grupo": "Infantil",
        "stream": ("https://d3f4oii5n0oeqi.cloudfront.net/11701/"
                   "88884657/hls/master.m3u8"
                   "?declaredCC1Language=pt"
                   "&ads.xumo_channelId=88884657"
                   "&ads.xumo_streamId=88884657"),
        "provado_pt": True,
    })
    # O Show do Garfield brasileiro: unico provado pelo Pedro
    # na aplicacao dele em 2026-12-27. Decisao dele: Rakuten.
    out.append({
        "nome": "O Show do Garfield",
        "tvg_id": "o-show-do-garfield",
        "logo": "",
        "grupo": "Infantil",
        "stream": ("https://ffalconnow.api.leiniao.com/"
                   "media-channel-api/ffalconLive/v1/"
                   "6b06840faba16f4fd41bc32d/bunnycontent_main.m3u8"),
        "provado_pt": True,
    })
    # Canal Like+: canal unico provado pelo Pedro na aplicacao
    # dele em 2026-12-27. Decisao dele: Rakuten. Cauda
    # network_id necessaria.
    out.append({
        "nome": "Canal Like+",
        "tvg_id": "canal-like-mais",
        "logo": "",
        "grupo": "Entretenimento",
        "stream": ("https://stream.ads.ottera.tv/playlist.m3u8"
                   "?network_id=11768"),
        "provado_pt": True,
    })
    # Stingray Brazilian Pop: canal unico provado pelo Pedro na
    # aplicacao dele em 2026-12-27. Decisao dele: Rakuten.
    out.append({
        "nome": "Stingray Brazilian Pop",
        "tvg_id": "stingray-brazilian-pop",
        "logo": "",
        "grupo": "Música",
        "stream": ("https://ssai2-ads.api.leiniao.com/"
                   "global-adinsertion-api/hls/live/v2/"
                   "bb3311a60bfc4354bcfdcc56f132c6e6/playlist.m3u8"),
        "provado_pt": True,
    })
    # Trace Latina, Trace Brazuca e Trace Urban: Pedro pediu
    # em 2026-12-27 para meter todas na Rakuten. Latina e Urban
    # ja estao na MPT.
    for nome, tid, emissao in [
        ("Trace Latina", "trace-latina",
         "https://ssai2-ads.api.leiniao.com/global-adinsertion-api/hls/live/pipAd/692b462f15854a7fbeb7672ebcd14a04/playlist.m3u8"),
        ("Trace Brazuca", "trace-brazuca",
         "https://cdn-uw2-prod.tsv2.amagi.tv/linear/amg00520-tcl-tracebrazuca-tcl/playlist.m3u8"),
        ("Trace Urban", "trace-urban",
         "https://cdn-uw2-prod.tsv2.amagi.tv/linear/amg00520-tcl-traceurban-tcl/playlist.m3u8"),
    ]:
        out.append({
            "nome": nome,
            "tvg_id": tid,
            "logo": "",
            "grupo": "Música",
            "stream": emissao,
            "provado_pt": True,
        })
    return logos_98.aplicar("rakuten", out)


def ler_streams_sm_pt():
    """Registo PT da lista sm: grelha oficial de 44 canais.

    Entregas provadas ao vivo em Portugal a 20 de Dezembro de 2026
    (master, variante e segmentos no navegador do utilizador, masters
    sem parametros de consulta). A API oficial exige pedido assinado
    e recusou com code 4000; as entregas sao as dos agregadores que
    servem a grelha PT. Canais da grelha sem entrega encontrada ficam
    fora da lista e registados em sem_entrega no estado.
    """
    caminho = BASE / "automation" / "streams-sm-pt.json"
    if not caminho.exists():
        return {"canais": {}, "sem_entrega": []}
    try:
        return json.loads(caminho.read_text(encoding="utf-8"))
    except Exception:
        return {"canais": {}, "sem_entrega": []}


def entradas_sm():
    """Portugal primeiro, Brasil depois, numa so lista sm.

    Canais de Portugal ficam como estao, provados em Portugal.
    Canais brasileiros entram depois, nos grupos que ja existem
    ou em grupo novo em portugues de Portugal quando o genero
    passa de tres canais. Canal brasileiro com nome igual a canal
    de Portugal fica fora, registado no estado pela ausencia.
    Geo bloqueado brasileiro fica fora da lista.
    """
    guia = ler_guia("sm-epg.xml.gz")
    registo = ler_streams_sm_pt()
    out = []
    canais = registo.get("canais", {})
    for tvg_id, dados in sorted(
            canais.items(), key=lambda kv: kv[1].get("numero", 0)):
        if not dados.get("url"):
            continue
        out.append({
            "nome": dados.get("nome", tvg_id),
            "tvg_id": tvg_id,
            "chno": dados.get("numero"),
            "logo": dados.get("logo") or guia.get(tvg_id, {}).get("logo", ""),
            "grupo": dados.get("grupo", "Entretenimento"),
            "preservar_grupo": True,
            "provado_pt": True,
            "origem": "portugal",
            "stream": dados["url"].strip(),
        })
    import sys as _sys
    _sys.path.insert(0, str(BASE / "automation"))
    import smbr
    nomes_pt = {smbr.norm(e["nome"]) for e in out}
    _entradas_br, canais_br = smbr.ler_canais()
    # Adrenalina Pura TV Halloween sai da Samsung por decisao
    # do Pedro em 2026-12-27: 403: geo bloqueado em Portugal
    # na entrega TCL e na entrega directa.
    canais_br = [c for c in canais_br
                 if c["nome"] != "Adrenalina Pura TV Halloween"]
    # Real Madrid TV: a entrega brasileira partiu com 404: nao
    # encontrado, 32 falhas seguidas. Decisao do Pedro em
    # 2026-12-27: meter a entrega da lista MPT, sem caudas, 720p.
    stream_real_madrid_mpt = (
        "https://rmtv.akamaized.net/hls/live/2043154/"
        "rmtv-en-web/master.m3u8")
    # Cozy Vibes e Hard Knocks Fight Championship: entregas
    # inglesas Full HD sem caudas, decisao do Pedro em 2026-12-27,
    # so entram se provadas sem geo bloqueado no aparelho dele.
    # Adrenalina Pura TV: entrega Pluto TV Brasil provada pelo
    # Pedro na aplicacao dele em 2026-12-27. O atalho redirecciona
    # para entrega com chave temporaria, por isso resolve-se em
    # cada geracao e nunca se guarda chave velha. Halloween ficou
    # fora: TCL 403: geo bloqueado, sem alternativa brasileira.
    def resolver_pluto(atalho):
        class SemSeguir(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None
        for _tentativa in range(3):
            try:
                abridor = urllib.request.build_opener(SemSeguir)
                pedido = urllib.request.Request(
                    atalho, headers={"User-Agent": UA})
                try:
                    with abridor.open(pedido, timeout=30) as resposta:
                        return resposta.geturl()
                except urllib.error.HTTPError as erro:
                    destino = erro.headers.get("Location")
                    if destino:
                        return destino
            except Exception:
                continue
        return atalho
    streams_ingleses_sm = {
        # Cozy Vibes: entrega Samsung de Espanha sem caudas,
        # provada pelo Pedro na aplicacao dele em 2026-12-27,
        # Reino Unido e Espanha a tocar perfeitamente. No
        # navegador ficava preto pelo codec HEVC, sem geo.
        "Cozy Vibes":
            "https://sis-global.prod.samsungtv.plus/v1/tvpprd/"
            "sc-r93sewsp9fw7d.m3u8",
        "Hard Knocks Fight Championship":
            "https://d3uyzhwvmemdyf.cloudfront.net/v1/master/"
            "9d062541f2ff39b5c0f48b743c6411d25f62fc25/"
            "HardKnocks-PLEX/121.m3u8",
        "Real Madrid TV": stream_real_madrid_mpt,
        # Car City Adventures: entrega Samsung da Alemanha sem
        # caudas, 720p, provada pelo Pedro na aplicacao dele em
        # 2026-12-27. Unico dos recusados sem estar noutra lista.
        # Adrenalina Pura TV e Halloween ficaram fora: TCL com
        # erro TLS e 403: geo bloqueado na aplicacao dele.
        "Adrenalina Pura TV": resolver_pluto(
            "https://jmp2.uk/plu-61b790b985706b00072cb797.m3u8"),
        "Car City Adventures":
            "https://d39cercsbaavbw.cloudfront.net/v1/master/"
            "3722c60a815c199d9c0ef36c5b73da68a62b09d1/"
            "cc-o8nbwykvjaevc/master.m3u8",
    }
    seq = 6000
    for canal in canais_br:
        if smbr.norm(canal["nome"]) in nomes_pt:
            continue
        seq += 1
        logo = ""
        if (BASE / "logos-smbr" / f"{canal['slug']}.png").exists():
            logo = f"{RAW}/logos-smbr/{canal['slug']}.png"
        out.append({
            "nome": canal["nome"],
            "tvg_id": canal["tvg_id"],
            "chno": seq,
            "logo": logo,
            "grupo": canal["grupo"],
            "preservar_grupo": True,
            "origem": "brasil",
            "stream": (streams_ingleses_sm.get(canal["nome"])
                       or canal["formas"][0]),
            "alternativas": ([] if canal["nome"] in streams_ingleses_sm
                             else canal["formas"][1:]),
            "sem_cabecalho": canal["nome"] == "CNN Brasil",
            "provado_pt": canal["nome"] == "CNN Brasil",
        })
    # Cine Familia: canal brasileiro unico, fora da fonte Samsung
    # e sem estar noutra lista do Pedro, entrega TCL Brasil 720p
    # provada por ele na aplicacao em 2026-12-27. Decisao dele:
    # meter na Samsung. Sessao Trash e AdoroCinema ficaram fora
    # por ja estarem na LG em brasileiro, repetidos.
    seq += 1
    out.append({
        "nome": "Cine Família",
        "tvg_id": "cine-familia",
        "chno": seq,
        "logo": "",
        "grupo": "Filmes",
        "preservar_grupo": True,
        "origem": "brasil",
        "stream": ("https://ssai2-ads.api.leiniao.com/"
                   "global-adinsertion-api/hls/live/v2/"
                   "ebdd098e1daf4002a64bb6e5014cd704/playlist.m3u8"),
        "alternativas": [],
        "provado_pt": True,
    })
    # Acao Total TV e Medo TV: canais brasileiros unicos, fora da
    # fonte Samsung e sem estar noutra lista do Pedro, entregas
    # TCL Brasil Full HD provadas por ele na aplicacao em
    # 2026-12-27. Decisao dele: meter os dois na Samsung.
    for nome_extra, tid_extra, stream_extra in (
            ("Ação Total TV", "acao-total-tv",
             "https://ffalconnow.api.leiniao.com/media-channel-api/"
             "ffalconLive/v1/68c7aa01e9e90f4e11dd3dee/"
             "bunnycontent_main.m3u8"),
            ("Film Plus Action", "film-plus-action",
             "https://ssai2-ads.api.leiniao.com/"
             "global-adinsertion-api/hls/live/v2/"
             "3454e59a9e684ebfa9efc1a3feb15bb7/playlist.m3u8"),
            ("Film Plus Emotion", "film-plus-emotion",
             "https://ssai2-ads.api.leiniao.com/"
             "global-adinsertion-api/hls/live/v2/"
             "c2483f88d9b34e3abbea1544f72ddb16/playlist.m3u8"),
            ("Film Plus Shorts", "film-plus-shorts",
             "https://ssai2-ads.api.leiniao.com/"
             "global-adinsertion-api/hls/live/v2/"
             "fc0d4c63094142a2afe9600b98fda7b2/playlist.m3u8"),
            ("Film Plus Family", "film-plus-family",
             "https://ssai2-ads.api.leiniao.com/"
             "global-adinsertion-api/hls/live/v2/"
             "ad9587541ca94b08aefe8b63f11537fa/playlist.m3u8"),
            ("Netmovies", "netmovies",
             "https://ffalconnow.api.leiniao.com/media-channel-api/"
             "ffalcon/RestreamLive/v1/6a731cc3056f7bc47781e9fc/"
             "main.m3u8"),
            ("Jesus", "jesus",
             "https://ffalconnow.api.leiniao.com/media-channel-api/"
             "ffalconLive/v1/693bd7bc2df9f443e2855c2d/"
             "bunnycontent_main.m3u8"),
            ("Booh!", "booh",
             "https://ssai2-ads.api.leiniao.com/"
             "global-adinsertion-api/hls/live/v2/"
             "ae48d90078af4f5e960904810501e546/playlist.m3u8"),
            ("Os Arquivos do FBI", "os-arquivos-do-fbi",
             "https://ffalconnow.api.leiniao.com/media-channel-api/"
             "ffalconLive/v1/68773c30e9e90f4e11b35d9e/"
             "bunnycontent_main.m3u8"),
            ("Assombrações", "assombracoes",
             "https://ffalconnow.api.leiniao.com/media-channel-api/"
             "ffalconLive/v1/68773ba2e9e90f4e11b35d9d/"
             "bunnycontent_main.m3u8"),
            ("Medo TV", "medo-tv",
             "https://ffalconnow.api.leiniao.com/media-channel-api/"
             "ffalconLive/v1/68c7aa9ee9e90f4e11dd42ea/"
             "bunnycontent_main.m3u8")):
        seq += 1
        out.append({
            "nome": nome_extra,
            "tvg_id": tid_extra,
            "chno": seq,
            "logo": "",
            "grupo": "Filmes",
            "preservar_grupo": True,
            "origem": "brasil",
            "stream": stream_extra,
            "alternativas": [],
            "provado_pt": True,
        })
    # FIFA+ brasileiro: Pedro pediu em 2026-12-27 para meter na
    # Samsung, porque nao e a versao portuguesa que ja esta na
    # Rakuten. Full HD, provado na aplicacao dele.
    seq += 1
    out.append({
        "nome": "FIFA+ Brasil",
        "tvg_id": "fifa-plus-brasil",
        "chno": seq,
        "logo": "",
        "grupo": "Desporto",
        "preservar_grupo": True,
        "origem": "brasil",
        "stream": ("https://2eefbe2c.wurl.com/master/"
                   "f36d25e7e52f1ba8d7e56eb859c636563214f541/"
                   "VENMLWJyX0ZJRkFQbHVzUG9ydHVndWVzZV9ITFM/"
                   "playlist.m3u8"),
        "alternativas": [],
        "provado_pt": True,
    })
    # GLORY Kickboxing brasileiro: Pedro pediu em 2026-12-27
    # para meter na Samsung. A emissao europeia ja esta na
    # Rakuten. Full HD, provado na aplicacao dele.
    seq += 1
    out.append({
        "nome": "GLORY Kickboxing Brasil",
        "tvg_id": "glory-kickboxing-brasil",
        "chno": seq,
        "logo": "",
        "grupo": "Desporto",
        "preservar_grupo": True,
        "origem": "brasil",
        "stream": ("https://87e5452b.wurl.com/master/"
                   "f36d25e7e52f1ba8d7e56eb859c636563214f541/"
                   "VENMLWJyX0dsb3J5S2lja2JveGluZ19ITFM/"
                   "playlist.m3u8"),
        "alternativas": [],
        "provado_pt": True,
    })
    # Red Bull TV brasileiro: Pedro pediu em 2026-12-27 para
    # meter na Samsung. A europeia em ingles ja esta na Rakuten.
    seq += 1
    out.append({
        "nome": "Red Bull TV Brasil",
        "tvg_id": "red-bull-tv-brasil",
        "chno": seq,
        "logo": "",
        "grupo": "Desporto",
        "preservar_grupo": True,
        "origem": "brasil",
        "stream": ("https://ssai2-ads.api.leiniao.com/"
                   "global-adinsertion-api/hls/live/v2/"
                   "7f1acf7c00bf4d13a0170e0e8c4bcf3b/playlist.m3u8"),
        "alternativas": [],
        "provado_pt": True,
    })
    return logos_98.aplicar("samsung", out)

def entradas_ro():
    guia = ler_guia("ro-epg.xml.gz")
    txt = get("https://raw.githubusercontent.com/BuddyChewChew/"
              "app-m3u-generator/main/playlists/roku_all.m3u").decode("utf-8", "replace")
    out = []
    for attrs, nome, stream in re.findall(
            r"#EXTINF:-1 ([^\n]*),([^\n]+)\n(http[^\n]+)", txt):
        m = re.search(r'tvg-id="([^"]*)"', attrs)
        lg = re.search(r'tvg-logo="([^"]*)"', attrs)
        g = re.search(r'group-title="([^"]*)"', attrs)
        tvg_id = m.group(1) if m else ""
        out.append({
            "nome": nome.strip(),
            "tvg_id": tvg_id,
            "logo": guia.get(tvg_id, {}).get("logo", "") or (lg.group(1) if lg else ""),
            "grupo": g.group(1) if g else "Portugal",
            "stream": stream.strip(),
        })
    return out


def entradas_lugo():
    # O guia lugo emite o identificador original do canal e dois nomes:
    # sem numero e com numero (o nome da fonte). A lista adopta o
    # identificador do guia, conjunto unico e estavel partilhado por
    # lista e guia, como nas listas rk e ro. O indice cobre todos os
    # nomes do guia, com e sem numero inicial; perante nome repetido
    # no guia (alias duplicado), o primeiro canal do guia vence.
    guia = ler_guia("lugo-epg.xml.gz")
    por_nome = {}
    for cid, dados in guia.items():
        for nome_guia in dados["nomes"]:
            for chave in (norm(nome_guia), norm(sem_numero(nome_guia))):
                if chave:
                    por_nome.setdefault(chave, (cid, dados["logo"]))
    txt = get("https://www.apsattv.com/ptlg.m3u").decode("utf-8", "replace")
    out = []
    for attrs, nome, stream in re.findall(
            r"#EXTINF:-1 ([^\n]*),([^\n]+)\n(http[^\n]+)", txt):
        # Daystar TV sai da LG por decisao do Pedro em
        # 2026-12-27, canal evangelico. Fica na Rakuten.
        if sem_numero(nome) == "Daystar TV":
            continue
        achado = por_nome.get(norm(nome)) or por_nome.get(norm(sem_numero(nome)))
        if achado:
            cid, logo = achado
        else:
            cid, logo = slug(nome), ""
            print(f"lugo sem guia: {nome.strip()}", file=sys.stderr)
        out.append({
            # Nome visível sem número inicial (960 that's 80s
            # fica that's 80s); identificador, grupo, logótipo
            # e emissão ficam como estão.
            "nome": sem_numero(nome),
            "tvg_id": cid,
            "logo": logo,
            "grupo": "Portugal",
            "origem": "portugal",
            # That's 80s: emissão Samsung UK; nome, identificador,
            # grupo, logótipo e guia lugo ficam como estão.
            "stream": (STREAM_THATS_80S
                       if cid == "now80ses_now80ses_PT"
                       else stream.strip()),
        })
    # Brasil depois de Portugal, na mesma lista. Grupo existente
    # pela classificacao comum, ou genero novo em portugues de
    # Portugal quando o genero tem mais de tres canais na fonte:
    # Religiao, Anime e Series coreanas. Grupo pequeno depois do
    # teste funde no grupo proximo, pela regra comum.
    # Canal brasileiro repetido de Portugal fica fora, versao
    # portuguesa fica. Comparacao por nome limpo sem numero,
    # acentos nem pontuacao.
    def _chave(nome):
        n = unicodedata.normalize("NFKD", sem_numero(nome).lower())
        n = "".join(c for c in n if not unicodedata.combining(c))
        return re.sub(r"[^a-z0-9]+", "", n)
    nomes_pt = {_chave(e["nome"]) for e in out}
    excluidos_br = {_chave(x) for x in ['Record News', 'Z Nation Brazil', 'Homeful', 'Sony One Shark Tank Brasil', 'Baby Shark TV', 'SFT Combat', 'Runtime', 'Euronews Português', 'CBS News 24/7', 'Pluto TV Canal UOL', 'O Encantador de Cães', 'Comedy Central Pluto TV', 'Pluto TV Natureza', 'Smithsonian Channel Pluto TV', 'Pluto TV Negócio Fechado', 'MTV Catfish', 'Pluto TV Animais', 'Pluto TV Vida Real', 'Pluto TV História', 'Pluto TV Investigação', 'Os Arquivos do FBI', 'Assombrações', 'Pluto TV Mistérios', 'MTV Pluto TV', 'MTV Com o Ex', 'MTV Are you the One?', 'MTV Jovens e Mães', 'MTV Shore', 'Pluto TV Retrô', 'Detetives Médicos', 'Pluto TV KFOOD', 'Pluto TV Turbo', 'BET Pluto TV', 'Pluto TV Esportes', 'Super Onze', 'Pluto TV Junior', 'Pluto TV Kids', 'Bob Esponja Calça Quadrada', 'Oggy e as Baratas Tontas', 'Os Padrinhos Mágicos', 'Nickelodeon Toons', 'Beyblade', 'Nickelodeon Teen', 'Kenan & Kel', 'Nickelodeon iCarly', 'Hunter x Hunter', 'Pluto TV Anime', 'Pluto TV Anime Ação', 'Naruto', 'Death Note', 'Tokusato', 'Boruto: Naruto Next Generations', 'PFL MMA', 'MTV Biggest Pop', 'Pluto TV Cine Sucessos', 'Pluto TV Filmes Ação', 'Pluto TV Cine Comédia', 'Pluto TV Cine Drama', 'Pluto TV Cine Terror', 'Filmes Suspense', 'Pluto TV Filmes Nacionais', 'Pluto TV Cine Clássicos', 'Pluto TV Cine Romance', 'Pluto TV Cine Comédia Romântica', 'Pluto TV Ficção Científica', 'Pluto TV Cine Família', 'SBT News', 'CNN Brasil', 'TV Aparecida', 'Redevida', 'Rede Vida', 'Canal Rural', 'BR IN TV', 'BRINTV', 'Receitas Fast', 'Receitas FAST', 'Tastemade', 'Zenlife by Stingray', 'Stingray Naturescape', 'Sato +', 'Sato+', 'DiaTV', 'GE TV', 'Canal Goat', 'Fuel TV', 'Racer Brasil', 'Trace Brasil', 'Porta TV', 'Just for Laughs Gags', 'Manual do Mundo', 'Heartland', 'The Chosen', 'Rookie Blue', 'Sony One Emoções', 'Runtime Ação', 'Adrenalina Pura TV', 'Adrenalina Pura TV Halloween', 'Filmelier TV', 'Moviesphere', 'Jovem Pan', 'Rádio BandNews FM', 'Metropoles', 'Metrópoles', 'Malhacao', 'Malhação', 'Amor de Aluguel by Noverama TV', 'Amor de Aluguel', 'MasterChef Brasil', 'DPA', 'D.P.A', 'Ubisoft TV Brasil', 'UBISOFT TV Brasil', 'Canal Like', 'Canal Like+', 'Caras+', 'Caras', 'TV Flow', 'Top Barca Spanish', 'Top Barca', 'Spark TV Luz E Amor', 'Spark TV', 'Filmelier TV Esperança', 'Filmelier Esperanca', 'Filmelier Esperança']}
    repetidos = []
    txt_br = get("https://www.apsattv.com/brlg.m3u").decode(
        "utf-8", "replace")
    for attrs, nome, stream in re.findall(
            r"#EXTINF:-1 ([^\n]*),([^\n]+)\n(http[^\n]+)", txt_br):
        nome_limpo = sem_numero(nome)
        if _chave(nome_limpo) in nomes_pt or _chave(nome_limpo) in excluidos_br:
            repetidos.append(nome_limpo)
            continue
        # CNN MONEY sai por decisao e CNN Brasil entra no mesmo
        # lugar da lista, com emissao provada em Portugal.
        # Nome pedido pelo Pedro em 2026-12-27: TikTok Radio
        # Brasil, sem By Stingray. Identificador fica o antigo
        # para casar com o guia.
        tvg_id_br = slug(nome_limpo) + "-br"
        if nome_limpo == "Tik Tok Radio By Stingray Brasil":
            nome_limpo = "TikTok Radio"
        substituicao_cnn = _chave(nome_limpo) == _chave("CNN MONEY")
        if substituicao_cnn:
            nome_limpo = "CNN Brasil"
            stream = ("https://cdn-aovivo-atualplay.nxtv.com.br/"
                      "CNN_BRASIL/index.m3u8")
        logo_branco = ""
        if (BASE / "logos-lugobr" / f"{slug(nome_limpo)}.png").exists():
            logo_branco = f"{RAW}/logos-lugobr/{slug(nome_limpo)}.png"
        out.append({
            "nome": nome_limpo,
            "tvg_id": tvg_id_br,
            "logo": logo_branco,
            "grupo": "Notícias" if substituicao_cnn else _genero_br(nome_limpo),
            "grupo_fixo": True,
            "sem_geo": not substituicao_cnn,
            "provado_pt": substituicao_cnn,
            "sem_cabecalho": substituicao_cnn,
            "origem": "brasil",
            "stream": stream.strip(),
        })
    print(f"lugo repetidos brasil fora: {len(repetidos)} {repetidos}",
          file=sys.stderr)
    return logos_98.aplicar("lg", out)

def _genero_br(nome):
    n = _sem_acentos(nome)
    if any(k in n for k in ("aparecida", "rede vida", "the chosen",
                            "dove channel", "refresh my soul",
                            "highway to heaven")):
        return "Religião"
    if any(k in n for k in ("anime", "naruto", "boruto", "death note",
                            "hunter x hunter", "tokusato", "sato+")):
        return "Anime"
    if any(k in n for k in ("k-drama", "kdrama", "minha venus",
                            "friendly rivalry", "herdeiros",
                            "where stars land", "k-vibe")):
        return "Séries coreanas"
    return classificar(nome, "")



SOUL_API = "https://prod-serverless.soultv.com.br/v1"


def _get_json_curl(url):
    code, body, _ = _curl_get(url, timeout=60)
    if code != 200:
        raise ValueError(f"HTTP {code} em {url}")
    return json.loads(body.decode("utf-8", "replace"))


def gerar_soul_epg(entradas):
    """Guia sl a partir de schedules/all, 7 dias, fuso America/Sao_Paulo."""
    from datetime import date, timedelta
    from xml.sax.saxutils import escape
    por_id = {e["tvg_id"]: e for e in entradas}
    hoje = date.today()
    programas = []
    vistos = set()
    for delta in range(7):
        dia = hoje + timedelta(days=delta)
        url = (f"{SOUL_API}/schedules/all?date={dia.strftime('%d/%m/%Y')}"
               "&platform=web&country=BR&language=pt"
               "&time_zone=America/Sao_Paulo")
        try:
            dados = _get_json_curl(url).get("data") or []
        except Exception as e:
            print("sl-epg", dia, "ERRO", e, file=sys.stderr)
            continue
        for canal in dados:
            cid = f"soul-{canal.get('id')}"
            if cid not in por_id:
                continue
            for item in canal.get("schedules") or []:
                nome = (item.get("name") or "").strip()
                if not nome:
                    continue
                t_ini = (item.get("time_start") or "00:00:00")[:8]
                t_fim = (item.get("time_end") or "00:00:00")[:8]
                dia_fim = dia + timedelta(days=1) if t_fim <= t_ini else dia
                ini = f"{dia.strftime('%Y%m%d')}{t_ini.replace(':', '')} -0300"
                fim = f"{dia_fim.strftime('%Y%m%d')}{t_fim.replace(':', '')} -0300"
                chave = (cid, ini, nome)
                if chave in vistos:
                    continue
                vistos.add(chave)
                prog = item.get("program") or {}
                desc = (item.get("program_description")
                        or prog.get("description") or "").strip()
                categoria = str(prog.get("genre")
                                or por_id[cid].get("grupo") or "").strip()
                sub = (prog.get("name") or "").strip()
                linhas = [f'<programme start="{ini}" stop="{fim}" channel="{cid}">',
                          f'<title lang="pt">{escape(nome)}</title>']
                if sub and sub != nome:
                    linhas.append(
                        f'<sub-title lang="pt">'
                        f'{escape(traduzir(sub, subtitulo=True))}</sub-title>')
                if desc:
                    linhas.append(
                        f'<desc lang="pt">{escape(traduzir(desc))}</desc>')
                if categoria:
                    linhas.append(f'<category lang="pt">{escape(categoria)}</category>')
                linhas.append("</programme>")
                programas.append((cid, ini, "\n".join(linhas)))
    oficiais = {cid for cid, _, _ in programas}
    programas.extend(
        programas_grelhas_proprias(por_id, oficiais, hoje, vistos))
    programas.sort(key=lambda x: (x[0], x[1]))
    partes = ['<?xml version="1.0" encoding="UTF-8"?>', "<tv>"]
    for e in entradas:
        partes.append(f'<channel id="{e["tvg_id"]}">')
        partes.append(f'<display-name lang="pt">{escape(limpar_nome(e["nome"]))}</display-name>')
        if e.get("logo"):
            partes.append(f'<icon src="{escape(e["logo"], {chr(34): "&quot;"})}"/>')
        partes.append("</channel>")
        # Repetida a cores para escolha manual. Branca casa
        # automaticamente pelo identificador da lista.
        partes.append(f'<channel id="{e["tvg_id"]}.cor">')
        partes.append(f'<display-name lang="pt">{escape(limpar_nome(e["nome"]))} (Color)</display-name>')
        logo_cor = e.get("logo_cor") or e.get("logo") or ""
        if logo_cor:
            partes.append(f'<icon src="{escape(logo_cor, {chr(34): "&quot;"})}"/>')
        partes.append("</channel>")
    partes.extend(x[2] for x in programas)
    for cid, _ini, xml_prog in programas:
        partes.append(xml_prog.replace(
            f'channel="{cid}"', f'channel="{cid}.cor"', 1))
    partes.append("</tv>")
    (BASE / "sl-epg.xml.gz").write_bytes(
        gzip.compress("\n".join(partes).encode("utf-8")))
    return len(programas)


def ler_grelhas_proprias_st():
    """Grelhas próprias dos canais sl sem grelha oficial.

    Registo automation/grelhas-proprias-sl.json: horários semanais
    publicados pelos próprios canais nos sítios oficiais, recolhidos
    página a página com a prova de cada horário. A recolha repete-se
    semanalmente e a data fica registada; com mais de 14 dias o
    gerador avisa no registo da execução. Só entram canais sem
    programas da grelha oficial sl na geração: a grelha
    oficial prevalece sempre. Sem episódios nem datas inventadas:
    os programas gerados são o padrão semanal publicado pelo canal,
    marcados como horário semanal no resumo.
    """
    caminho = BASE / "automation" / "grelhas-proprias-sl.json"
    if not caminho.exists():
        return {}
    try:
        dados = json.loads(caminho.read_text(encoding="utf-8"))
    except Exception:
        return {}
    recolha = dados.get("recolha") or {}
    data = recolha.get("data") or ""
    try:
        from datetime import date as _date
        idade = (_date.today() - _date.fromisoformat(data)).days
        if idade > 14:
            print("grelhas-proprias-st AVISO recolha com", idade,
                  "dias; repetir a recolha semanal", file=sys.stderr)
    except Exception:
        pass
    return dados.get("canais", {})


def programas_grelhas_proprias(por_id, oficiais, hoje, vistos):
    """Expande o padrão semanal recolhido para a janela de 7 dias."""
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    from xml.sax.saxutils import escape
    grelhas = ler_grelhas_proprias_st()
    out = []
    for cid, grelha in grelhas.items():
        if cid not in por_id or cid in oficiais:
            continue
        try:
            fuso = ZoneInfo(grelha.get("fuso") or "America/Sao_Paulo")
        except Exception:
            fuso = ZoneInfo("America/Sao_Paulo")
        programas = grelha.get("programas") or []
        ocupados = []
        for delta in range(7):
            dia = hoje + timedelta(days=delta)
            do_dia = sorted(
                (p for p in programas if dia.weekday() in (p.get("dias") or [])),
                key=lambda p: p.get("inicio") or "00:00")
            for i, p in enumerate(do_dia):
                titulo = (p.get("titulo") or "").strip()
                if not titulo:
                    continue
                h_ini, m_ini = (p.get("inicio") or "00:00").split(":")[:2]
                ini_local = datetime(dia.year, dia.month, dia.day,
                                     int(h_ini), int(m_ini), tzinfo=fuso)
                prox = None
                if i + 1 < len(do_dia):
                    h_p, m_p = (do_dia[i + 1].get("inicio")
                                or "00:00").split(":")[:2]
                    prox = datetime(dia.year, dia.month, dia.day,
                                    int(h_p), int(m_p), tzinfo=fuso)
                if p.get("fim"):
                    h_fim, m_fim = p["fim"].split(":")[:2]
                    fim_local = datetime(dia.year, dia.month, dia.day,
                                         int(h_fim), int(m_fim), tzinfo=fuso)
                    if fim_local <= ini_local and int(h_ini) >= 18:
                        fim_local += timedelta(days=1)
                    elif fim_local <= ini_local:
                        fim_local = prox if prox is not None else (
                            ini_local + timedelta(hours=1))
                elif prox is not None:
                    fim_local = prox
                    if fim_local - ini_local > timedelta(hours=3):
                        fim_local = ini_local + timedelta(hours=2)
                else:
                    fim_local = ini_local + timedelta(hours=1)
                if prox is not None and ini_local < prox < fim_local:
                    fim_local = prox
                if fim_local <= ini_local:
                    continue
                ini = ini_local.strftime("%Y%m%d%H%M%S %z")
                fim = fim_local.strftime("%Y%m%d%H%M%S %z")
                chave = (cid, ini, titulo)
                if chave in vistos:
                    continue
                vistos.add(chave)
                resumo = (p.get("resumo") or "").strip()
                marca = "Horário semanal publicado pelo canal."
                desc = f"{resumo} {marca}" if resumo else marca
                categoria = str(por_id[cid].get("grupo") or "").strip()
                linhas = [f'<programme start="{ini}" stop="{fim}" channel="{cid}">',
                          f'<title lang="pt">{escape(titulo)}</title>',
                          f'<desc lang="pt">{escape(traduzir(desc))}</desc>']
                if categoria:
                    linhas.append(f'<category lang="pt">{escape(categoria)}</category>')
                linhas.append("</programme>")
                out.append((cid, ini, "\n".join(linhas)))
                ocupados.append((ini_local, fim_local))
        preenchimento = grelha.get("preenchimento") or {}
        titulo_bloco = (preenchimento.get("titulo") or "").strip()
        if titulo_bloco:
            categoria = str(por_id[cid].get("grupo") or "").strip()
            janela_ini = datetime(hoje.year, hoje.month, hoje.day,
                                  tzinfo=fuso)
            janela_fim = janela_ini + timedelta(days=7)
            cursor = janela_ini
            for o_ini, o_fim in sorted(ocupados):
                while cursor < o_ini:
                    bloco_fim = min(cursor + timedelta(hours=1), o_ini)
                    ini = cursor.strftime("%Y%m%d%H%M%S %z")
                    fim = bloco_fim.strftime("%Y%m%d%H%M%S %z")
                    chave = (cid, ini, titulo_bloco)
                    if chave not in vistos:
                        vistos.add(chave)
                        linhas = [f'<programme start="{ini}" stop="{fim}" channel="{cid}">',
                                  f'<title lang="pt">{escape(titulo_bloco)}</title>']
                        if categoria:
                            linhas.append(f'<category lang="pt">{escape(categoria)}</category>')
                        linhas.append("</programme>")
                        out.append((cid, ini, "\n".join(linhas)))
                    cursor = bloco_fim
                cursor = max(cursor, o_fim)
            while cursor < janela_fim:
                bloco_fim = min(cursor + timedelta(hours=1), janela_fim)
                ini = cursor.strftime("%Y%m%d%H%M%S %z")
                fim = bloco_fim.strftime("%Y%m%d%H%M%S %z")
                chave = (cid, ini, titulo_bloco)
                if chave not in vistos:
                    vistos.add(chave)
                    linhas = [f'<programme start="{ini}" stop="{fim}" channel="{cid}">',
                              f'<title lang="pt">{escape(titulo_bloco)}</title>']
                    if categoria:
                        linhas.append(f'<category lang="pt">{escape(categoria)}</category>')
                    linhas.append("</programme>")
                    out.append((cid, ini, "\n".join(linhas)))
                cursor = bloco_fim
    print("grelhas-proprias-st programas:", len(out))
    return out


def ler_provado_pt_st():
    """Canais sl com reproducao provada em Portugal.

    Registo automation/provado-pt-sl.json: canais que abriram no
    aparelho do utilizador em Portugal mas falham o teste fora de
    Portugal (403 ao IP externo). A prova portuguesa prevalece: o
    canal entra na lista com o stream provado, marcado provado_pt
    no estado, e a falha do teste externo fica registada.
    """
    caminho = BASE / "automation" / "provado-pt-sl.json"
    if not caminho.exists():
        return {}, {}
    try:
        dados = json.loads(caminho.read_text(encoding="utf-8"))
    except Exception:
        return {}, {}
    falhas_pt = {r.get("tvg_id"): r.get("resultado")
                 for r in dados.get("testados_sem_abertura_2026-12-20", [])}
    return dados.get("canais", {}), falhas_pt


def ler_excluido_st():
    """Canais sl excluídos por decisão do utilizador.

    Registo automation/excluido-sl.json: canais retirados da lista
    canais-sl por decisão registada, com data e motivo. A decisão
    prevalece sobre o teste e sobre a retenção: o canal fica fora
    da lista e do guia em todas as regenerações, com a decisão
    escrita no estado, e só volta com decisão nova neste registo.
    É o mecanismo inverso do registo de provados em Portugal.
    """
    caminho = BASE / "automation" / "excluido-sl.json"
    if not caminho.exists():
        return {}
    try:
        dados = json.loads(caminho.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return dados.get("canais", {})


def entradas_st():
    """sl: só canais originais da API oficial sl."""
    provado_pt, falhas_pt = ler_provado_pt_st()
    excluidos = ler_excluido_st()
    brand = _get_json_curl(
        f"{SOUL_API}/brand/all?country=BR&language=pt&platform=web").get("data") or []
    categorias = {c["code"]: c["name"] for c in
                  _get_json_curl(f"{SOUL_API}/categories").get("data") or []}
    out = []
    for c in brand:
        cid = str(c.get("id"))
        stream = (c.get("url_live_streaming") or "").strip()
        if not stream:
            continue
        grupo_fonte = ""
        for code in c.get("category") or []:
            if code in ("ALL", "FAV", "16"):
                continue
            grupo_fonte = categorias.get(code, "")
            break
        tvg_id = f"soul-{cid}"
        logo_branco = BASE / "logos" / "sl-branco" / f"{tvg_id}.png"
        logo_cor = BASE / "logos" / "sl-cor" / f"{tvg_id}.png"
        entrada = {
            "nome": (c.get("name") or cid).strip(),
            "tvg_id": tvg_id,
            "logo": (f"{RAW}/logos/sl-branco/{tvg_id}.png"
                     if logo_branco.exists()
                     else c.get("image") or c.get("image2") or ""),
            "logo_cor": (f"{RAW}/logos/sl-cor/{tvg_id}.png"
                         if logo_cor.exists()
                         else c.get("image") or c.get("image2") or ""),
            "grupo": grupo_fonte,
            "stream": stream,
        }
        # Decisão expressa de 24 de Dezembro de 2026: Latina
        # TEST INTERNO e TV Sonata entram, com prova de
        # reprodução no navegador do Pedro. Futbol1 e Futbol2
        # ficam fora porque não tocam. SescTV fica fora por
        # 403: geo bloqueado e TV A Folha sem emissão.
        if tvg_id in ("soul-321", "soul-322"):
            continue
        if tvg_id in ("soul-319", "soul-105"):
            entrada["incluir_decisao"] = True
            entrada["provado_pt"] = True
        prova = provado_pt.get(entrada["tvg_id"])
        if prova:
            entrada["provado_pt"] = True
            if prova.get("stream"):
                entrada["stream"] = prova["stream"]
        if entrada["tvg_id"] in falhas_pt:
            entrada["prova_falha_pt"] = falhas_pt[entrada["tvg_id"]]
        decisao = excluidos.get(entrada["tvg_id"])
        if decisao and entrada["tvg_id"] != "soul-105":
            entrada["excluido_decisao"] = {
                "data_decisao": decisao.get("data_decisao", ""),
                "motivo": decisao.get("motivo", ""),
            }
        out.append(entrada)
    n_prog = gerar_soul_epg(
        [e for e in out if not e.get("excluido_decisao")])
    print("sl-epg programas:", n_prog)
    return out


def _entradas_lista_publicada(ficheiro_lista):
    """Canais da lista acabada de montar, por ordem da lista."""
    p = BASE / ficheiro_lista
    if not p.exists():
        return []
    txt = p.read_text(encoding="utf-8", errors="ignore")
    entradas = []
    vistos = set()
    for attrs, nome in re.findall(r"#EXTINF:-1 ([^\n]*),([^\n]+)", txt):
        m_id = re.search(r'tvg-id="([^"]*)"', attrs)
        m_logo = re.search(r'tvg-logo="([^"]*)"', attrs)
        tvg_id = m_id.group(1) if m_id else ""
        if not tvg_id or tvg_id in vistos:
            continue
        vistos.add(tvg_id)
        entradas.append({
            "tvg_id": tvg_id,
            "nome": nome.strip(),
            "logo": m_logo.group(1) if m_logo else "",
        })
    return entradas


def podar_guia(ficheiro, ficheiro_lista, permitir_cor=False,
               duplicar_cor_ro=False):
    """Deixa no guia só canais da lista própria correspondente.

    Entradas repetidas a cores com sufixo .cor ficam apenas onde já
    foram ordenadas, Samsung, Rakuten, Roku e LG, e só com canal base
    na lista. No Roku, a entrada branca usa o logótipo HUD branco
    oficial e a repetida usa a arte a cores oficial do canal na
    fonte Roku, com o logótipo do canal na arte.
    Canal da lista sem entrada no guia entra sem programas, com nome
    e logótipo da lista, para o casamento ficar completo. Programas
    de canais retirados saem com os canais. Canais primeiro e
    programas depois.
    """
    p = BASE / ficheiro
    entradas = _entradas_lista_publicada(ficheiro_lista)
    if not p.exists() or not entradas:
        return {"canais": 0, "retirados": 0, "acrescentados": 0,
                "programas": 0, "nomes_limpos": 0}
    ids = {e["tvg_id"] for e in entradas}

    def fica(cid):
        if cid in ids:
            return True
        return bool(permitir_cor and cid.endswith(".cor")
                    and cid[:-4] in ids)

    root = ET.fromstring(gzip.decompress(p.read_bytes()))
    lista98 = {"canais-rk": "rakuten", "canais-sm": "samsung",
               "canais-lugo": "lg"}.get(ficheiro_lista, "")
    por_id98 = {e["tvg_id"]: e for e in entradas}
    canais = []
    programas = []
    retirados = 0
    nomes_limpos = 0
    presentes = set()
    for c in root.findall("channel"):
        cid = c.get("id") or ""
        if not fica(cid) or cid in presentes:
            retirados += 1
            continue
        presentes.add(cid)
        # Logotipos refeitos: branco na entrada principal, cor
        # original na repetida Color.
        if lista98:
            entrada98 = por_id98.get(cid[:-4] if cid.endswith(".cor")
                                     else cid, {})
            par98 = logos_98.urls(lista98, entrada98.get("nome", ""),
                                  entrada98.get("tvg_id", ""))
            if par98:
                for icone in c.findall("icon"):
                    c.remove(icone)
                ET.SubElement(c, "icon", {
                    "src": par98[1] if cid.endswith(".cor") else par98[0]})
        for dn in c.findall("display-name"):
            if dn.text:
                cor = (dn.text or "").endswith(" (Color)")
                base_nome = dn.text[:-8] if cor else dn.text
                novo = limpar_nome(base_nome) + (" (Color)" if cor else "")
                if novo != dn.text:
                    dn.text = novo
                    nomes_limpos += 1
        canais.append(c)
    acrescentados = 0
    for e in entradas:
        if e["tvg_id"] in presentes:
            continue
        c = ET.Element("channel", {"id": e["tvg_id"]})
        dn = ET.SubElement(c, "display-name", {"lang": "pt"})
        dn.text = limpar_nome(e["nome"])
        if e.get("logo"):
            ET.SubElement(c, "icon", {"src": e["logo"]})
        canais.append(c)
        presentes.add(e["tvg_id"])
        acrescentados += 1
    if lista98 and permitir_cor:
        canais_por_id98 = {c.get("id"): c for c in canais}
        for e in entradas:
            par98 = logos_98.urls(lista98, e["nome"], e["tvg_id"])
            cor_id = e["tvg_id"] + ".cor"
            if not par98 or cor_id in presentes:
                continue
            base98 = canais_por_id98.get(e["tvg_id"])
            if base98 is None:
                continue
            copia98 = copy.deepcopy(base98)
            copia98.set("id", cor_id)
            for dn in copia98.findall("display-name"):
                if dn.text and not dn.text.endswith(" (Color)"):
                    dn.text = limpar_nome(dn.text) + " (Color)"
            for icone in copia98.findall("icon"):
                copia98.remove(icone)
            ET.SubElement(copia98, "icon", {"src": par98[1]})
            canais.append(copia98)
            presentes.add(cor_id)
            acrescentados += 1
    # Canal da lista sem entrada repetida (Color) ganha a entrada
    # com o logotipo a cores correspondente ao da lista, por
    # exemplo CNN Brasil na LG Channels: branco em
    # logos-lugobr/cnn-brasil.png e cor em
    # logos-lugobr-cor/cnn-brasil.png, com os mesmos programas
    # duplicados abaixo. Sem pasta a cores conhecida fica o mesmo
    # logotipo da lista. Entrada principal sem icone ganha o
    # logotipo da lista. Nome, identificador e emissao nao mudam
    # e nenhum canal sai.
    if lista98 and permitir_cor:
        _por_id = {c.get("id"): c for c in canais}
        for e in entradas:
            _principal = _por_id.get(e["tvg_id"])
            if _principal is not None and e.get("logo") and not any(
                    (i.get("src") or "").strip()
                    for i in _principal.findall("icon")):
                for _icone in _principal.findall("icon"):
                    _principal.remove(_icone)
                ET.SubElement(_principal, "icon", {"src": e["logo"]})
            _cor_id = e["tvg_id"] + ".cor"
            if _cor_id in presentes:
                continue
            _logo_cor = e.get("logo") or ""
            for _branco, _cor in (("/logos-lugobr/", "/logos-lugobr-cor/"),
                                  ("/logos-smbr/", "/logos-smbr-cor/"),
                                  ("/logos-rk/", "/logos-rk-cor/")):
                if _branco in _logo_cor:
                    _logo_cor = _logo_cor.replace(_branco, _cor, 1)
                    break
            _canal_cor = ET.Element("channel", {"id": _cor_id})
            _dn_cor = ET.SubElement(_canal_cor, "display-name",
                                    {"lang": "pt"})
            _dn_cor.text = limpar_nome(e["nome"]) + " (Color)"
            if _logo_cor:
                ET.SubElement(_canal_cor, "icon", {"src": _logo_cor})
            canais.append(_canal_cor)
            _por_id[_cor_id] = _canal_cor
            presentes.add(_cor_id)
            acrescentados += 1
    programas_base = [prog for prog in root.findall("programme")
                      if (prog.get("channel") or "") in ids]
    if duplicar_cor_ro:
        try:
            fonte_ro = json.loads(get(
                "https://i.mjh.nz/Roku/.channels.json").decode(
                    "utf-8", "replace")).get("channels", {})
        except Exception:
            fonte_ro = {}
        canais_por_id = {c.get("id"): c for c in canais}
        for e in entradas:
            cid = e["tvg_id"]
            cor_id = cid + ".cor"
            if cor_id in presentes:
                continue
            base = canais_por_id.get(cid)
            if base is None:
                continue
            copia = copy.deepcopy(base)
            copia.set("id", cor_id)
            for dn in copia.findall("display-name"):
                if dn.text and not dn.text.endswith(" (Color)"):
                    dn.text = limpar_nome(dn.text) + " (Color)"
            arte_cor = (fonte_ro.get(cid, {}).get("fanart")
                        or e.get("logo") or "")
            for icone in copia.findall("icon"):
                copia.remove(icone)
            if arte_cor:
                ET.SubElement(copia, "icon", {"src": arte_cor})
            canais.append(copia)
            presentes.add(cor_id)
    for prog in root.findall("programme"):
        if fica(prog.get("channel") or ""):
            programas.append(prog)
    if permitir_cor:
        com_prog_cor = {p.get("channel") for p in programas
                        if (p.get("channel") or "").endswith(".cor")}
        for prog in programas_base:
            cor_id = (prog.get("channel") or "") + ".cor"
            if cor_id in presentes and cor_id not in com_prog_cor:
                copia_prog = copy.deepcopy(prog)
                copia_prog.set("channel", cor_id)
                programas.append(copia_prog)
    if duplicar_cor_ro:
        existentes_cor = {p.get("channel") for p in programas
                          if (p.get("channel") or "").endswith(".cor")}
        for prog in programas_base:
            cor_id = (prog.get("channel") or "") + ".cor"
            if cor_id in existentes_cor:
                continue
            copia = copy.deepcopy(prog)
            copia.set("channel", cor_id)
            programas.append(copia)
    # Programas extra para canais de televisao sem programas,
    # correspondencias explicitas em automation/epg_extra.py.
    # Resumos e subtitulos traduzidos so em Rakuten TV, LG
    # Channels e Soul TV, ambito decidido; titulos como estao.
    _servico_epg = {"canais-rk": "rakuten", "canais-sm": "samsung",
                    "canais-lugo": "lg", "canais-sl": "soul"}.get(
                        ficheiro_lista)
    _extra_estado = {}
    if _servico_epg:
        _com = {p.get("channel") for p in programas}
        _sem = [e["tvg_id"] for e in entradas
                if e["tvg_id"] not in _com]
        if _sem:
            _mod_epg = _epg_extra()
            _extra, _extra_estado = _mod_epg.programas_extra(
                _servico_epg, _sem,
                nomes={e["tvg_id"]: e["nome"] for e in entradas},
                traduzir=traduzir,
                traduzir_resumos=_servico_epg in ("rakuten", "lg",
                                                  "soul"))
            for _cid, _progs in _extra.items():
                programas.extend(_progs)
                if permitir_cor and _cid + ".cor" in presentes:
                    for _prog in _progs:
                        _copia = copy.deepcopy(_prog)
                        _copia.set("channel", _cid + ".cor")
                        programas.append(_copia)
    # Zero sobreposicoes e duplicados exactos fora em todo o guia.
    programas, _sobre_removidas = _epg_extra().resolver_sobreposicoes(
        programas)
    novo_root = ET.Element("tv", dict(root.attrib))
    for c in canais:
        novo_root.append(c)
    for prog in programas:
        novo_root.append(prog)
    xml = ET.tostring(novo_root, encoding="utf-8", xml_declaration=True)
    p.write_bytes(gzip.compress(xml))
    return {"canais": len(canais), "retirados": retirados,
            "acrescentados": acrescentados,
            "programas": len(programas), "nomes_limpos": nomes_limpos,
            "epg_extra": _extra_estado,
            "sobreposicoes_removidas": _sobre_removidas}

def _extrair_logos_embutidos():
    import importlib.util
    caminho = BASE / "automation" / "extrair_logos.py"
    spec = importlib.util.spec_from_file_location("extrair_logos", caminho)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo.extrair_logos()

def _epg_extra():
    import importlib.util
    caminho = BASE / "automation" / "epg_extra.py"
    spec = importlib.util.spec_from_file_location("epg_extra", caminho)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def main():
    _extrair_logos_embutidos()
    agora = datetime.now(timezone.utc).isoformat()
    relatorio = {"gerado_em": agora, "listas": {}}
    trabalhos = [
        ("canais-rk", "rk-epg.xml.gz", entradas_rk, UA, None, True),
        ("canais-sm", "sm-epg.xml.gz", entradas_sm, UA_SM, UA_SM, False),
        ("canais-ro", "ro-epg.xml.gz", entradas_ro, "rokuandroid", None, True),
        ("canais-lugo", "lugo-epg.xml.gz", entradas_lugo, UA, None, True),
        ("canais-sl", "sl-epg.xml.gz", entradas_st, UA, None, False),
    ]
    for ficheiro, guia_f, fonte, ua, vlcopt, manter_geo in trabalhos:
        try:
            if MODO_EPG:
                if ficheiro == "canais-sl":
                    # O guia Soul gera-se dentro da fonte; chama-se
                    # so pelo guia, a lista fica a publicada.
                    fonte()
                entradas = _entradas_publicadas_completas(ficheiro)
            else:
                entradas = fonte()
            estado = montar(ficheiro, guia_f, entradas, ua, vlcopt,
                                manter_geo=manter_geo)
        except Exception as e:
            estado = {"lista": ficheiro, "erro": str(e)[:300]}
            print(ficheiro, "ERRO", e, file=sys.stderr)
        ids = {c["tvg_id"] for c in estado.get("canais", [])}
        if ids:
            # Guia só com canais da lista própria. Poda no guia
            # antigo e só depois copia para o gémeo de código, para
            # os dois ficarem iguais. Repetidos a cores ficam em
            # Samsung, Rakuten, Roku, LG e Soul. No rk podam-se o guia traduzido e o
            # gémeo antigo sem tradução, sem apagar nenhum ficheiro.
            permitir_cor = ficheiro in ("canais-rk", "canais-sm", "canais-ro",
                                        "canais-lugo", "canais-sl")
            estado["guia_so_lista"] = podar_guia(
                guia_f, ficheiro, permitir_cor,
                duplicar_cor_ro=(ficheiro == "canais-ro"))
            estado["nomes_guia_limpos"] = (
                estado["guia_so_lista"].get("nomes_limpos", 0)
                if isinstance(estado["guia_so_lista"], dict)
                and "nomes_limpos" in estado["guia_so_lista"]
                else sum(v.get("nomes_limpos", 0)
                         for v in estado["guia_so_lista"].values()))
        if ficheiro == "canais-sm":
            registo_sm = ler_streams_sm_pt()
            estado["grelha_total"] = registo_sm.get("grelha_total")
            estado["sem_entrega"] = registo_sm.get("sem_entrega", [])
            estado["sem_entrega_total"] = len(estado["sem_entrega"])
            p_es = BASE / "estado-sm-guia.json"
            if p_es.exists():
                try:
                    estado["guia_pt"] = json.loads(
                        p_es.read_text(encoding="utf-8")).get("pt", {})
                except Exception:
                    estado["guia_pt"] = {}
        relatorio["listas"][ficheiro] = estado
        (BASE / f"estado-{ficheiro.split('-', 1)[1]}.json").write_text(
            json.dumps(estado, ensure_ascii=False, indent=1), encoding="utf-8")
        print(ficheiro, estado.get("aceites_teste_completo"),
              "aceites,", estado.get("geo_pt_sem_teste_local"),
              "geo-pt,", estado.get("recusados"), "recusados")
    (BASE / "estado-listas.json").write_text(
        json.dumps(relatorio, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
