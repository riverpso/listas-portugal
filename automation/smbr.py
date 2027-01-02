#!/usr/bin/env python3
"""Canais brasileiros da lista sm, depois dos canais de Portugal.

Fonte publica da grelha brasileira. Cada canal entra na lista sm
depois dos canais de Portugal, nos grupos que ja existem na lista
ou em grupo novo em portugues de Portugal quando o genero passa
de tres canais. Superficie visivel so com codigo smbr nos nomes
de ficheiros e pastas. Dentro dos ficheiros os nomes dos canais
ficam como sao.
"""
import gzip
import hashlib
import io
import re
import unicodedata
import urllib.request
import xml.etree.ElementTree as ET

import threading as _threading_pedidos
import time as _time_pedidos
_CADEADO_PEDIDOS = _threading_pedidos.Lock()
_ULTIMO_PEDIDO = [0.0]
INTERVALO_PEDIDOS = 0.5

def _esperar_vez():
    """Espaca os pedidos para nao bater no limite do servidor."""
    with _CADEADO_PEDIDOS:
        agora = _time_pedidos.monotonic()
        espera = _ULTIMO_PEDIDO[0] + INTERVALO_PEDIDOS - agora
        if espera > 0:
            _time_pedidos.sleep(espera)
        _ULTIMO_PEDIDO[0] = _time_pedidos.monotonic()

def _urlopen_espacado(*args, **kwargs):
    _esperar_vez()
    return urllib.request.urlopen(*args, **kwargs)


UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36")
FONTE = "https://www.apsattv.com/ssungbra.m3u"
FONTE_LOGOS = "https://www.apsattv.com/brlg.m3u"
FONTE_LOGOS_2 = "https://iptv-org.github.io/iptv/countries/br.m3u"
GUIA_FONTE = ("https://raw.githubusercontent.com/BuddyChewChew/"
              "lg-playlist-generator/main/LG_Channels_EPG_output/"
              "LG_Channels_BR.xml")
EXCLUIDOS_DECISAO = {
    "Record News",
    "Sony One Shark Tank Brasil",
    "Inspetor Bugiganga",
    "SFT Combat",
    "The Pet Collective",
    "FailArmy",
    "Z Nation",
    "Clube do Terror",
    "O Homem que Veio do Céu",
    "Novelisima em Português",
    "BM&C News",
    "Euronews Português",
    "MTV Catfish",
    "MTV Jovens e Mães",
    "TV Turma da Mônica",
    "Baby Shark TV",
    "O Reino Infantil",
    "Os Padrinhos Mágicos",
    "As Tartarugas Ninja",
    "Naruto",
    "One Piece",
    "Death Note",
    "Hunter x Hunter",
    "Pluto TV Anime",
    "Kenan & Kel",
    "Nickelodeon iCarly",
    "Sobrevivi",
    "Assombrações",
    "Smithsonian Channel Pluto TV",
}
GUIA_LOGOS = ("https://raw.githubusercontent.com/riverpso/"
              "listas-portugal/main/plt-epg.xml.gz")
RAW = "https://raw.githubusercontent.com/riverpso/listas-portugal/main"
# Emissao provada em Portugal, 720p, sem cauda nem cabecalho.
# A fonte trazia endereco de outro canal para este nome.
SUBSTITUICOES = {"CNN Brasil": "https://cdn-aovivo-atualplay.nxtv.com.br/CNN_BRASIL/index.m3u8"}

# Grupos que ja existem na lista sm de Portugal.
GRUPOS_EXISTENTES = ["Notícias", "Entretenimento", "Documentários",
                     "Lifestyle", "Desporto", "Música e ambiente",
                     "Infantil", "Séries de TV", "Filmes"]
# Generos brasileiros com mais de tres canais, grupo novo em
# portugues de Portugal.
GRUPOS_NOVOS = ["Novelas", "Anime", "Culinária",
                "Natureza e animais", "Reality e concursos"]

REGRAS = [
    ("Notícias", ["news", "noticia", "jornal", "cnn", "bloomberg",
                  "euronews", "leadstory", "metropoles", "oeste tv",
                  "tvt", "veja mais", "bandnews", "cnbc", "uol"]),
    ("Anime", ["anime", "boruto", "one piece", "death note",
               "hunter x hunter", "naruto", "pokemon", "dragon ball"]),
    ("Infantil", ["kids", "infantil", "baby shark", "toon goggles",
                  "padrinhos magicos", "sonic", "inspetor bugiganga",
                  "d.p.a", "nick", "turma da monica", "3 palavrinhas",
                  "kenan", "mr bean", "tartarugas ninja", "bob esponja",
                  "reino infantil", "car city", "moranguinhos",
                  "icarly", "pocoyo", "duck tv"]),
    ("Desporto", ["sport", "desporto", "esporte", "fifa", "tennis",
                  "tenis", "surf", "poker", "ufc", "combat", "racer",
                  "fuel tv", "goat", "ge tv", "nsports", "desimpedidos",
                  "caze", "acelerados", "barca", "real madrid",
                  "red bull", "hard knocks", "gptv", "kickboxing",
                  "mma", "futebol", "wrestling", "boxe"]),
    ("Novelas", ["novela", "novelisima", "malhacao", "reis",
                 "amor de aluguel", "dez mandamentos", "escrava isaura"]),
    ("Reality e concursos", ["masterchef", "shark tank", "topa ou nao topa",
                             "negocio fechado", "60 dias", "pequenas grandes",
                             "jovens e maes", "catfish", "reality",
                             "concurso", "game show"]),
    ("Culinária", ["receitas", "tastemade", "culinaria", "cozinha",
                   "sabor and arte", "sabor & arte", "chef"]),
    ("Natureza e animais", ["love nature", "wild earth", "naturescape",
                            "zenlife", "zen life", "luxe fireplace",
                            "weather spy", "pet collective", "animais",
                            "natureza", "cozy vibes", "fireplace"]),
    ("Música e ambiente", ["music", "musica", "stingray", "qwest",
                           "trace", "classica", "qello", "concert",
                           "radio", "hits", "rock", "jazz", "mtv"]),
    ("Filmes", ["movie", "filme", "cine", "cinema", "film", "moviesphere",
                "runtime", "adrenalina pura", "clube do terror",
                "faroeste", "western bound", "cindie", "spark tv",
                "filmelier", "vida real", "terror", "horror"]),
    ("Séries de TV", ["series", "serie", "drama", "z nation", "heartland",
                      "the chosen", "rookie blue", "emocoes", "sato",
                      "assombracoes", "sobrevivi", "royalworld",
                      "blacklist", "lista negra"]),
    ("Documentários", ["documentar", "history", "historia", "discovery",
                       "smithsonian", "manual do mundo", "mark rober",
                       "ideias incriveis", "fatos desconhecidos",
                       "demand africa", "cultne", "ciencia", "science"]),
    ("Lifestyle", ["homeful", "salon line", "travel", "viagem", "casa",
                   "home", "fashion", "moda", "beleza", "canal rural",
                   "artesanato", "lifestyle", "turismo", "carros"]),
    ("Entretenimento", ["entertainment", "comedy", "comedia", "failarmy",
                        "just for laughs", "people are awesome",
                        "porta tv", "ubisoft", "dia tv", "caras tv",
                        "flow tv", "canal l!ke", "pod pah", "aparecida",
                        "redevida", "br in tv", "whe play", "religioso"]),
]


def _sem_acentos(texto):
    texto = unicodedata.normalize("NFKD", (texto or "").lower())
    return "".join(c for c in texto if not unicodedata.combining(c))


def norm(texto):
    return re.sub(r"[^a-z0-9]+", "", _sem_acentos(texto))


def slug(nome):
    texto = re.sub(r"[^a-z0-9]+", "-", _sem_acentos(nome)).strip("-")
    return texto or hashlib.sha1(nome.encode()).hexdigest()[:10]


def limpar_nome(nome):
    n = re.sub(r"^\d+\s+", "", (nome or "").strip())
    n = re.sub(r"\s*\((?:BR|Substituto[^)]*)\)\s*", " ", n, flags=re.I)
    n = re.sub(r"\s+(?:alt\b.*|via\s+.*|Substituto\s+.*)$", "", n,
               flags=re.I)
    n = re.sub(r"\s+", " ", n).strip(" -")
    return n or (nome or "").strip()


def grupo_br(nome):
    n = _sem_acentos(nome)
    for grupo, chaves in REGRAS:
        for chave in chaves:
            if _sem_acentos(chave) in n:
                return grupo
    return "Entretenimento"


def get(url, timeout=40):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with _urlopen_espacado(req, timeout=timeout) as r:
        return r.status, r.read()


def preencher(url):
    """Campos de publicidade por preencher ficam com valor neutro,
    sem dados do utilizador."""
    valores = {
        "DEVICE_ID": "codigos", "DID": "codigos", "IFA": "codigos",
        "IFA_TYPE": "rida", "LMT": "0", "DNS": "0", "UA": "codigos",
        "IP": "0.0.0.0", "NONCE": "1", "FCK": "1",
        "VIEWSIZE": "1280x720", "APP_BUNDLE": "codigos",
        "APP_NAME": "codigos", "APP_STOREURL": "codigos",
        "APP_VERSION": "1", "DEVICE_MAKE": "codigos",
        "DEVICE_MODEL": "codigos", "DEVICE_TYPE": "tv",
        "COUNTRY": "BR", "GDPR": "0", "GDPR_CONSENT": "0",
        "US_PRIVACY": "1---", "COPPA": "0",
        "TARGETAD_ALLOWED": "0", "URL": "codigos", "IC": "1",
        "IU": "codigos", "IDTYPE": "rida", "CHANNEL_NAME": "codigos",
        "NETWORK_NAME": "codigos", "GPP": "", "GPP_SID": "",
        "PRODQ": "1", "INV_PARTNER_DOMAIN": "codigos",
        "SCHAIN": "codigos", "DNT": "0", "appPackage": "codigos",
        "appName": "codigos", "AppStoreUrl": "codigos",
        "DeviceMake": "codigos", "DeviceModel": "codigos",
        "Gdpr": "0", "UsPrivacy": "1---", "GdprConsent": "0",
        "AppDomain": "codigos", "Coppa": "0", "AppVersion": "1",
        "AppCat": "codigos",
    }

    def troca(m):
        return valores.get(m.group(1).strip(), "codigos")

    url = re.sub(r"\{\{([^}]+)\}\}", troca, url)
    return re.sub(r"\[([A-Z0-9_]+)\]", troca, url)


def formas(url):
    """Forma limpa sem parametros primeiro, forma da fonte depois."""
    saida = []
    limpa = url.split("?")[0]
    if "?" in url:
        saida.append(limpa)
    fonte = preencher(url)
    if fonte not in saida:
        saida.append(fonte)
    return saida


def ler_canais():
    """Canais brasileiros da fonte, um por nome limpo, com todas
    as emissoes alternativas do mesmo canal."""
    estado, bruto = get(FONTE, timeout=60)
    if estado != 200:
        raise RuntimeError(f"fonte brasileira {estado}")
    entradas = []
    pendente = None
    for linha in bruto.decode("utf-8", "replace").splitlines():
        linha = linha.strip()
        if linha.startswith("#EXTINF"):
            nome = linha.split(",", 1)[1] if "," in linha else ""
            m = re.search(r"^(\d+)\s+", nome.strip())
            pendente = {"nome_fonte": nome.strip(),
                        "nome": limpar_nome(nome),
                        "numero_fonte": int(m.group(1)) if m else 0}
        elif linha and not linha.startswith("#") and pendente:
            pendente["url"] = linha
            entradas.append(pendente)
            pendente = None
    canais = []
    por_nome = {}
    excluidos = {norm(x) for x in EXCLUIDOS_DECISAO}
    for entrada in entradas:
        if norm(entrada["nome"]) in excluidos:
            continue
        chave = norm(entrada["nome"])
        if chave not in por_nome:
            canal = {"nome": entrada["nome"],
                     "numero_fonte": entrada["numero_fonte"],
                     "grupo": grupo_br(entrada["nome"]),
                     "origem": "brasil", "formas": []}
            por_nome[chave] = canal
            canais.append(canal)
        if entrada["nome"] in SUBSTITUICOES:
            por_nome[chave]["formas"] = [SUBSTITUICOES[entrada["nome"]]]
            continue
        for forma in formas(entrada["url"]):
            if forma not in por_nome[chave]["formas"]:
                por_nome[chave]["formas"].append(forma)
    usados = {}
    for canal in canais:
        base = slug(canal["nome"])
        usados[base] = usados.get(base, 0) + 1
        if usados[base] > 1:
            base = f"{base}-{usados[base]}"
        canal["slug"] = base
        canal["tvg_id"] = f"smbr-{base}"
    return entradas, canais


def indice_logos():
    """Logotipos por nome, de fontes brasileiras publicas e do
    guia plt publicado. Primeiro registo vence."""
    indice = {}
    for fonte_logos in (FONTE_LOGOS, FONTE_LOGOS_2):
        try:
            estado, bruto = get(fonte_logos, timeout=60)
            if estado != 200:
                continue
            for linha in bruto.decode("utf-8", "replace").splitlines():
                if linha.startswith("#EXTINF"):
                    m = re.search(r'tvg-logo="([^"]+)"', linha)
                    nome = linha.split(",", 1)[1] if "," in linha else ""
                    nome = re.sub(r"\s*\(\d+p\)\s*$", "", nome)
                    if m:
                        indice.setdefault(norm(limpar_nome(nome)),
                                          m.group(1))
        except Exception:
            continue
    for url, gz in ((GUIA_FONTE, False), (GUIA_LOGOS, True)):
        try:
            estado, bruto = get(url, timeout=60)
            if estado != 200:
                continue
            raiz = ET.fromstring(gzip.decompress(bruto) if gz else bruto)
            for canal in raiz.findall("channel"):
                icon = canal.find("icon")
                if icon is None or not icon.get("src"):
                    continue
                for dn in canal.findall("display-name"):
                    if dn.text:
                        indice.setdefault(norm(limpar_nome(dn.text)),
                                          icon.get("src"))
        except Exception:
            continue
    return indice


def programas_fonte():
    """Programas por nome limpo, da fonte de guia brasileira."""
    programas = {}
    try:
        estado, bruto = get(GUIA_FONTE, timeout=60)
        if estado != 200:
            return programas
        raiz = ET.fromstring(bruto)
    except Exception:
        return programas
    nomes = {}
    for canal in raiz.findall("channel"):
        nome = canal.findtext("display-name") or ""
        nomes[canal.get("id") or ""] = norm(limpar_nome(nome))
    for programa in raiz.findall("programme"):
        chave = nomes.get(programa.get("channel") or "")
        if chave:
            programas.setdefault(chave, []).append(programa)
    return programas


def preparar_logo(bruto):
    """Branco em silhueta definida e cores sem quadrado, quadrado
    transparente de 512 por 512, conteudo ampliado ate 496
    pixeis, nome do canal inteiro, sombras fora."""
    from PIL import Image, ImageFilter
    from collections import Counter
    imagem = Image.open(io.BytesIO(bruto)).convert("RGBA")
    caixa = imagem.getchannel("A").point(lambda a: 255 if a > 160 else 0).getbbox()
    if caixa:
        imagem = imagem.crop(caixa)
    w, h = imagem.size
    pixeis = list(imagem.getdata())
    opacos = [p for p in pixeis if p[3] > 160]
    if not opacos:
        vazio = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
        return vazio, vazio.copy()
    fill = len(opacos) / len(pixeis)
    quant = Counter((r // 32, g // 32, b // 32) for r, g, b, a in opacos)
    (qr, qg, qb), qn = quant.most_common(1)[0]
    dom_share = qn / len(opacos)
    badge = (qr * 32 + 16, qg * 32 + 16, qb * 32 + 16)
    def dist(p):
        return ((p[0]-badge[0])**2 + (p[1]-badge[1])**2 +
                (p[2]-badge[2])**2) ** 0.5
    linhas = [0] * h
    for i, p in enumerate(pixeis):
        if p[3] > 160:
            linhas[i // w] += 1
    linhas_ord = sorted(linhas)
    rowcov = linhas_ord[int(0.75 * (h - 1))] / w if w else 0
    solido = fill > 0.72 or (fill > 0.60 and dom_share > 0.5 and rowcov > 0.9)
    mascara = [False] * len(pixeis)
    if solido:
        cand = [[p[3] > 160 and dist(p) > 70 for p in pixeis],
                [p[3] > 160 and max(p[:3]) - min(p[:3]) < 45 for p in pixeis],
                [p[3] > 160 and dist(p) > 130 for p in pixeis]]
        def score(m):
            sh = sum(m) / len(opacos)
            return abs(sh - 0.10) if 0.015 < sh < 0.5 else 9
        mascara = cand[0] if dom_share > 0.8 else min(cand, key=score)
        if sum(mascara) / len(opacos) > 0.75:
            mascara = [p[3] > 160 for p in pixeis]
            solido = False
    else:
        mascara = [p[3] > 160 for p in pixeis]
        luz = sum(1 for p in opacos if max(p[:3]) > 200 and sum(p[:3]) / 3 > 110)
        escuro = [p[3] > 160 and sum(p[:3]) / 3 < 80 and
                  max(p[:3]) - min(p[:3]) < 80 for p in pixeis]
        if luz / len(opacos) > 0.25 and 0.01 < sum(escuro) / len(opacos) < 0.45:
            mascara = [m and not e for m, e in zip(mascara, escuro)]
    # contorno da forma quando nao e rectangulo cheio
    contorno = [False] * len(pixeis)
    if solido and fill < 0.94:
        alfa = imagem.getchannel("A").point(lambda a: 255 if a > 160 else 0)
        erodido = alfa.filter(ImageFilter.MinFilter(5))
        contorno = [a > 0 and e == 0 for a, e in
                    zip(alfa.getdata(), erodido.getdata())]
    branco_dados = [(255, 255, 255, 255) if (m or c) else (255, 255, 255, 0)
                    for m, c in zip(mascara, contorno)]
    cor_dados = []
    for p, m, c in zip(pixeis, mascara, contorno):
        if m:
            cor_dados.append((p[0], p[1], p[2], 255))
        elif c:
            cor_dados.append((30, 30, 30, 255) if sum(badge) / 3 > 220
                             else (badge[0], badge[1], badge[2], 255))
        else:
            cor_dados.append((0, 0, 0, 0))
    # linha preta a volta das partes brancas na versao de cor
    claro = Image.new("L", (w, h), 0)
    claro.putdata([255 if (m and sum(p[:3]) / 3 > 200) else 0
                   for p, m in zip(pixeis, mascara)])
    if sum(1 for v in claro.getdata() if v) > 20:
        dilatado = claro.filter(ImageFilter.MaxFilter(5))
        cor_dados = [(25, 25, 25, 255) if (d and not m and not c) else cd
                     for cd, d, m, c in zip(cor_dados, dilatado.getdata(),
                                            mascara, contorno)]
    def montar(dados):
        img = Image.new("RGBA", (w, h))
        img.putdata(dados)
        caixa2 = img.getchannel("A").getbbox()
        if caixa2:
            img = img.crop(caixa2)
        escala = min(496 / img.width, 496 / img.height)
        novo = (max(1, round(img.width * escala)),
                max(1, round(img.height * escala)))
        img = img.resize(novo, Image.LANCZOS)
        img = img.filter(ImageFilter.UnsharpMask(radius=2, percent=80,
                                                 threshold=2))
        saida = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
        saida.alpha_composite(img, ((512 - novo[0]) // 2,
                                    (512 - novo[1]) // 2))
        return saida
    return montar(branco_dados), montar(cor_dados)
