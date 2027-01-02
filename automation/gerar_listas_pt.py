#!/usr/bin/env python3
"""Guias XMLTV para rk TV Portugal e lugo Channels Portugal.

Reconstrói os guias canal a canal a partir de várias fontes públicas:
API gizmo da rk (mercados pt, uk, es), guias lugo por país do
BuddyChewChew, guias i.mjh.nz (plt, sm TV Plus), guia Xumo
e guia rk UK. Os identificadores casam com as listas apsattv que
o utilizador usa. Sem programas inventados: canal sem fonte datada
verificável fica sem guia e nomeado no last-run.json.
"""
import gzip
import hashlib
import json
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
from xml.sax.saxutils import escape

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE / "automation"))
import logos_98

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


_LOGOS_LUGO = None


def logos_lugo():
    global _LOGOS_LUGO
    if _LOGOS_LUGO is None:
        try:
            dados = json.loads(
                (BASE / "automation" / "logos-lugo.json").read_text(
                    encoding="utf-8"))
            _LOGOS_LUGO = dados if isinstance(dados, dict) else {}
        except Exception:
            _LOGOS_LUGO = {}
    return _LOGOS_LUGO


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

INCLUIR_GCT = True  # Global Champions Tour: canal separavel no guia
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36")
LISBOA = timezone(timedelta(hours=0))  # substituído por cálculo de fuso abaixo


def fuso_lisboa(dt_utc):
    """Offset de Lisboa para o instante (WET +0000, WEST +0100)."""
    ano = dt_utc.year
    # último domingo de Março 01:00 UTC até último domingo de Outubro 01:00 UTC
    def ultimo_domingo(mes):
        d = datetime(ano, mes, 28, tzinfo=timezone.utc)
        while d.weekday() != 6:
            d += timedelta(days=1)
        return d.replace(hour=1)
    inicio = ultimo_domingo(3)
    fim = ultimo_domingo(10)
    return "+0100" if inicio <= dt_utc < fim else "+0000"


def fmt(dt_utc):
    off = fuso_lisboa(dt_utc)
    local = dt_utc + timedelta(hours=1 if off == "+0100" else 0)
    return local.strftime("%Y%m%d%H%M%S ") + off


def norm(s):
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]", "", s.lower())


def sem_numero(s):
    return re.sub(r"^\d+\s+", "", (s or "").strip())


def slug(s):
    n = unicodedata.normalize("NFKD", s or "")
    n = "".join(c for c in n if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "-", n.lower()).strip("-")


def nome_visivel(s):
    # Correcção do Pedro: Em Família com F maiúsculo.
    n = (s or "").strip()
    return "Em Família" if sem_numero(n) == "Em família" else n


def get(url, headers=None, timeout=40):
    h = {"User-Agent": UA}
    if headers:
        h.update(headers)
    ultimo = None
    for tentativa in range(3):
        try:
            req = urllib.request.Request(url, headers=h)
            with _urlopen_espacado(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:
            ultimo = e
            time.sleep(2 * (tentativa + 1))
    raise ultimo


def get_texto(url, headers=None):
    return get(url, headers).decode("utf-8", "ignore")


# ---------- listas apsattv (só leitura de nomes e identificadores) ----------

def ler_lista(url):
    txt = get_texto(url)
    entradas = []
    for linha in txt.splitlines():
        linha = linha.strip()
        if linha.startswith("#EXTINF"):
            tid = re.search(r'tvg-id="([^"]*)"', linha)
            logo = re.search(r'tvg-logo="([^"]*)"', linha)
            entradas.append({
                "tvg_id": tid.group(1) if tid else "",
                "logo": logo.group(1) if logo else "",
                "nome": linha.rsplit(",", 1)[-1].strip(),
            })
    return entradas


# ---------- fontes ----------

def episodio_xmltv(season_id, episode_id, subtitle=""):
    """Numero de episodio em formato xmltv_ns a partir da fonte gizmo.

    season_id e episode_id sao slugs com o numero no fim; sem numeros
    legiveis tenta o padrao S/E do subtitulo. Sem numero legivel
    devolve vazio, sem inventar.
    """
    def ultimo_numero(v):
        m = re.search(r"(\d+)\s*$", str(v or ""))
        return int(m.group(1)) if m else None
    s_num = ultimo_numero(season_id)
    e_num = ultimo_numero(episode_id)
    if s_num is None or e_num is None:
        m = re.search(r"S(\d+)\s*[:.]?\s*E(\d+)", subtitle or "", re.I)
        if m:
            s_num, e_num = int(m.group(1)), int(m.group(2))
    if s_num is None or e_num is None or s_num < 1 or e_num < 1:
        return ""
    return f"{s_num - 1}.{e_num - 1}."


def gizmo(market, locale, cls):
    """Devolve {id: canal} e {nome_norm: canal}; canal com programas."""
    cab = {"Origin": "https://rakuten.tv", "Referer": "https://rakuten.tv/",
           "Accept": "application/json, text/plain, */*",
           "Accept-Language": f"{locale}-{market.upper()},{locale};q=0.9"}
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    end = now + timedelta(hours=72)
    canais = []
    for page in range(1, 10):
        p = {"classification_id": str(cls), "device_identifier": "web",
             "device_stream_audio_quality": "2.0", "device_stream_hdr_type": "NONE",
             "device_stream_video_quality": "FHD", "epg_duration_minutes": "360",
             "epg_ends_at": end.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
             "epg_starts_at": now.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
             "locale": locale, "market_code": market,
             "per_page": "50", "page": str(page),
             "epg_ends_at_timestamp": str(int(end.timestamp())),
             "epg_starts_at_timestamp": str(int(now.timestamp()))}
        url = "https://gizmo.rakuten.tv/v3/live_channels?" + urlencode(p)
        dados = json.loads(get(url, cab).decode("utf-8", "ignore"))
        ch = dados.get("data") or []
        canais += ch
        if len(ch) < 50:
            break
        time.sleep(0.3)
    por_id, por_nome = {}, {}
    for c in canais:
        categorias_canal = [t.get("name") for t in
                            ((c.get("labels") or {}).get("tags") or [])
                            if t.get("name")]
        progs = []
        for it in c.get("live_programs", []):
            try:
                ini = datetime.strptime(it["starts_at"], "%Y-%m-%dT%H:%M:%S.000%z")
                fim = datetime.strptime(it["ends_at"], "%Y-%m-%dT%H:%M:%S.000%z")
            except Exception:
                continue
            cls = it.get("classification") or {}
            progs.append({"inicio": ini.astimezone(timezone.utc),
                          "fim": fim.astimezone(timezone.utc),
                          "titulo": it.get("title") or "",
                          "sub": it.get("subtitle") or "",
                          "desc": it.get("description") or "",
                          "rating": cls.get("name") or "",
                          "episodio": episodio_xmltv(it.get("season_id"),
                                                     it.get("episode_id"),
                                                     it.get("subtitle") or ""),
                          "categoria": categorias_canal})
        canal = {"id": str(c.get("id")), "nome": c.get("title") or "",
                 "logo": (c.get("images") or {}).get("artwork_negative") or "",
                 "logo_cor": (c.get("images") or {}).get("artwork") or "",
                 "programas": progs}
        por_id[canal["id"]] = canal
        por_nome.setdefault(norm(canal["nome"]), canal)
    return por_id, por_nome


def xmltv(url):
    """Devolve {id: canal} e {nome_norm: canal} de um XMLTV (gz ou não)."""
    bruto = get(url)
    if url.endswith(".gz"):
        bruto = gzip.decompress(bruto)
    root = ET.fromstring(bruto)
    por_id, por_nome = {}, {}
    for c in root.findall("channel"):
        cid = c.get("id") or ""
        nome = c.findtext("display-name") or ""
        icon = c.find("icon")
        logo_fonte = icon.get("src") if icon is not None else ""
        canal = {"id": cid, "nome": nome,
                 "logo": logo_fonte,
                 "logo_cor": logo_fonte if "/artwork/" in logo_fonte else "",
                 "programas": []}
        por_id[cid] = canal
        if nome:
            por_nome.setdefault(norm(nome), canal)
            # variantes com prefixo de país, por exemplo "UK: Fail Army"
            sem_prefixo = re.sub(r"^[A-Za-z]{2,3}:\s*", "", nome)
            sem_prefixo = re.sub(r"\s*-\s*Rakuten TV$", "", sem_prefixo)
            if sem_prefixo != nome:
                por_nome.setdefault(norm(sem_prefixo), canal)
    for p in root.findall("programme"):
        cid = p.get("channel") or ""
        if cid not in por_id:
            continue
        ini = parse_xmltv_dt(p.get("start"))
        fim = parse_xmltv_dt(p.get("stop"))
        if ini is None:
            continue
        if fim is None or fim <= ini:
            fim = ini + timedelta(hours=1)
        ep = ""
        for en in p.findall("episode-num"):
            if en.get("system") == "xmltv_ns" and (en.text or "").strip():
                ep = en.text.strip()
                break
        rat = p.find("rating/value")
        por_id[cid]["programas"].append({
            "inicio": ini, "fim": fim,
            "titulo": p.findtext("title") or "",
            "sub": p.findtext("sub-title") or "",
            "desc": p.findtext("desc") or "",
            "categoria": [c.text for c in p.findall("category") if c.text],
            "episodio": ep,
            "rating": rat.text if rat is not None and rat.text else ""})
    for canal in por_id.values():
        canal["programas"].sort(key=lambda x: x["inicio"])
    return por_id, por_nome


def parse_xmltv_dt(s):
    if not s:
        return None
    m = re.match(r"(\d{14})\s*([+-]\d{4})?", s.strip())
    if not m:
        return None
    dt = datetime.strptime(m.group(1), "%Y%m%d%H%M%S")
    off = m.group(2) or "+0000"
    sinal = 1 if off[0] == "+" else -1
    delta = timedelta(hours=int(off[1:3]), minutes=int(off[3:5])) * sinal
    return (dt - delta).replace(tzinfo=timezone.utc)


# canais sazonais: a grelha lugo traz a variante de Natal do mesmo canal
ALIAS = {
    # Qello na fonte Plex chama-se so Qello Concerts.
    "qelloconcertsbystingray": "qelloconcerts",
    "stingrayhotcountry": "stingrayhotcountrychristmas",
    "stingraysoulstorm": "stingraysoulstormchristmas",
}

FONTES_XMLTV = [
    ("lg_pt", "https://raw.githubusercontent.com/BuddyChewChew/lg-playlist-generator/main/LG_Channels_EPG_output/LG_Channels_PT.xml"),
    ("lg_br", "https://raw.githubusercontent.com/BuddyChewChew/lg-playlist-generator/main/LG_Channels_EPG_output/LG_Channels_BR.xml"),
    ("lg_es", "https://raw.githubusercontent.com/BuddyChewChew/lg-playlist-generator/main/LG_Channels_EPG_output/LG_Channels_ES.xml"),
    ("lg_gb", "https://raw.githubusercontent.com/BuddyChewChew/lg-playlist-generator/main/LG_Channels_EPG_output/LG_Channels_GB.xml"),
    ("rakuten_uk", "https://raw.githubusercontent.com/BuddyChewChew/RakutenTV/main/epg.xml"),
    ("pluto_all", "https://i.mjh.nz/PlutoTV/all.xml.gz"),
    ("samsung_all", "https://i.mjh.nz/SamsungTVPlus/all.xml.gz"),
    ("xumo", "https://raw.githubusercontent.com/BuddyChewChew/xumo-playlist-generator/main/playlists/xumo_epg.xml.gz"),
    ("roku", "https://i.mjh.nz/Roku/all.xml.gz"),
    ("epgshare_rakuten", "https://epgshare01.online/epgshare01/epg_ripper_RAKUTEN1.xml.gz"),
    # Reserva no fim da ordem rk, decisao do Pedro em 2026-12-27:
    # programas do Qello Concerts e do Stingray Naturescape, que
    # nenhuma fonte anterior traz. So entra onde nada antes deu
    # programas, sem trocar guia de canal nenhum.
    ("plex_all", "https://i.mjh.nz/Plex/all.xml.gz"),
]


# ---------- construção ----------

# Logótipos corrigidos na verificação de logótipos de texto de
# 2026-12-19 (grupos G1/G3): substituem o logótipo da fonte perante
# canal com logótipo errado ou em falta na fonte. Ficheiros em
# logos/ deste repositório.
LOGOS_CORRIGIDOS = {
    ("rakuten", "that-s-70s"): "https://raw.githubusercontent.com/riverpso/listas-portugal/main/logos/rakuten-that-s-70s.png",
    ("lg", "newid_003"): "https://raw.githubusercontent.com/riverpso/listas-portugal/main/logos/lg-newid_003.png",
    ("lg", "newid_005"): "https://raw.githubusercontent.com/riverpso/listas-portugal/main/logos/lg-newid_005.png",
}


# Guias rk e lugo só com canais das listas próprias. Cada canal
# entra duas vezes: entrada branca com o identificador da lista,
# para casamento automático, e entrada repetida a cores com sufixo
# .cor e nome visível seguido de (Color), para escolha manual.
# No lugo, os logótipos branco e a cores vêm do registo
# automation/logos-lugo.json, por identificador do canal.


def montar_xmltv(canais, traduzir_textos=True, duplicar_cor=False):
    """canais: lista de {id, nomes[], logo, programas[]}."""
    partes = ['<?xml version="1.0" encoding="UTF-8"?>',
              '<tv generator-info-name="listas-portugal" '
              'generator-info-url="https://github.com/riverpso/listas-portugal">']
    for c in canais:
        entradas = [(c["id"], c["nomes"], c.get("logo", ""))]
        if duplicar_cor:
            entradas.append((c["id"] + ".cor",
                             [n + " (Color)" for n in c["nomes"]],
                             c.get("logo_cor") or c.get("logo", "")))
        c["_entradas"] = entradas
        for cid, nomes, logo in entradas:
            partes.append(f'  <channel id="{escape(cid, {chr(34): "&quot;"})}">')
            for n in nomes:
                partes.append(f'    <display-name lang="pt">{escape(n)}</display-name>')
            if logo:
                partes.append(f'    <icon src="{escape(logo, {chr(34): "&quot;"})}" />')
            partes.append("  </channel>")
    total = 0
    for c in canais:
        for p in c["programas"]:
          for cid, _nomes, _logo in c.get("_entradas", [(c["id"], c["nomes"], c.get("logo", ""))]):
            partes.append(f'  <programme channel="{escape(cid, {chr(34): "&quot;"})}" '
                          f'start="{fmt(p["inicio"])}" stop="{fmt(p["fim"])}">')
            partes.append(f'    <title lang="pt">{escape(p["titulo"])}</title>')
            sub = p.get("sub") or ""
            if c["id"] == "pingu-rakuten-tv" and p.get("desc"):
                # os nomes dos episódios vêm no resumo, separados por « | »;
                # passam para o sub-title e o resumo fica como está
                episodios = [e.strip() for e in p["desc"].split("|") if e.strip()]
                if episodios:
                    sub = " · ".join(episodios)
            if sub:
                if traduzir_textos:
                    sub = traduzir(sub, subtitulo=True)
                partes.append(f'    <sub-title lang="pt">{escape(sub)}</sub-title>')
            if p.get("desc"):
                desc = traduzir(p["desc"]) if traduzir_textos else p["desc"]
                partes.append(f'    <desc lang="pt">{escape(desc)}</desc>')
            for cat in p.get("categoria") or []:
                partes.append(f'    <category lang="pt">{escape(cat)}</category>')
            if p.get("episodio"):
                partes.append(f'    <episode-num system="xmltv_ns">'
                              f'{escape(p["episodio"])}</episode-num>')
            if p.get("rating"):
                partes.append(f'    <rating system="PT">'
                              f'<value>{escape(p["rating"])}</value></rating>')
            partes.append("  </programme>")
            total += 1
    partes.append("</tv>")
    return ("\n".join(partes) + "\n").encode("utf-8"), total


def contar_anterior(nome_ficheiro):
    p = BASE / nome_ficheiro
    if not p.exists():
        return None
    try:
        root = ET.fromstring(gzip.decompress(p.read_bytes()))
        return len([c for c in root.findall("channel")
                    if not (c.get("id") or "").endswith(".cor")])
    except Exception:
        return None



def _extrair_logos_embutidos():
    import importlib.util
    caminho = BASE / "automation" / "extrair_logos.py"
    spec = importlib.util.spec_from_file_location("extrair_logos", caminho)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo.extrair_logos()

def main():
    _extrair_logos_embutidos()
    relatorio = {"gerado_em_utc": datetime.now(timezone.utc).isoformat(),
                 "servicos": {}}
    falhas = []

    # fontes
    fontes = {}
    for nome, args in [("gizmo_pt", ("pt", "pt", 64)),
                       ("gizmo_uk", ("uk", "en", 18)),
                       ("gizmo_es", ("es", "es", 5))]:
        try:
            fontes[nome] = gizmo(*args)
            print(f"{nome}: {len(fontes[nome][0])} canais")
        except Exception as e:
            print(f"{nome}: FALHA {e}", file=sys.stderr)
            fontes[nome] = ({}, {})
            falhas.append(nome)
    for nome, url in FONTES_XMLTV:
        try:
            fontes[nome] = xmltv(url)
            print(f"{nome}: {len(fontes[nome][0])} canais")
        except Exception as e:
            print(f"{nome}: FALHA {e}", file=sys.stderr)
            fontes[nome] = ({}, {})
            falhas.append(nome)
    relatorio["fontes_falhadas"] = falhas

    ordem_rakuten = ["gizmo_pt", "gizmo_uk", "gizmo_es", "lg_pt",
                     "rakuten_uk", "pluto_all", "samsung_all", "xumo",
                     "roku", "epgshare_rakuten", "plex_all"]
    ordem_lg = ["lg_pt", "gizmo_pt", "lg_es", "lg_gb", "gizmo_uk",
                "gizmo_es", "rakuten_uk", "pluto_all", "samsung_all", "xumo",
                "roku", "epgshare_rakuten"]
    ordem_lg_br = ["lg_br", "lg_pt", "gizmo_pt", "lg_es", "lg_gb",
                   "gizmo_uk", "gizmo_es", "rakuten_uk", "pluto_all",
                   "samsung_all", "xumo", "roku", "epgshare_rakuten"]

    logos_gizmo = {}
    for fnome in ("gizmo_pt", "gizmo_uk", "gizmo_es"):
        por_id, por_nome = fontes.get(fnome, ({}, {}))
        for chave, canal_fonte in list(por_id.items()) + list(por_nome.items()):
            if canal_fonte.get("logo_cor"):
                logos_gizmo.setdefault(chave, canal_fonte)

    servicos = [
        ("rakuten", "https://www.apsattv.com/rakuten_pt.m3u",
         "rk-epg.xml.gz", ordem_rakuten, True),
        ("lg", "https://www.apsattv.com/ptlg.m3u",
         "lugo-epg.xml.gz", ordem_lg, False),
    ]

    for servico, url_lista, ficheiro, ordem, usa_tvg_id in servicos:
        try:
            lista = ler_lista(url_lista)
        except Exception as e:
            print(f"{servico}: lista inacessível {e}", file=sys.stderr)
            relatorio["servicos"][servico] = {"estado": "lista_inacessivel"}
            continue
        if servico == "lg":
            # Daystar TV fora do guia LG por decisao do Pedro
            # em 2026-12-27.
            lista = [e for e in lista
                     if sem_numero(e["nome"]) != "Daystar TV"]
            # Portugal primeiro, Brasil depois, na mesma lista e
            # no mesmo guia. Identificador brasileiro leva sufixo
            # -br para nao colidir com canal igual de Portugal.
            try:
                def _chave(nome):
                    n = unicodedata.normalize(
                        "NFKD", sem_numero(nome).lower())
                    n = "".join(c for c in n
                                if not unicodedata.combining(c))
                    return re.sub(r"[^a-z0-9]+", "", n)
                nomes_pt = {_chave(e["nome"]) for e in lista}
                excluidos_br = {_chave(x) for x in ['Record News', 'Z Nation Brazil', 'Homeful', 'Sony One Shark Tank Brasil', 'Baby Shark TV', 'SFT Combat', 'Runtime', 'Euronews Português', 'CBS News 24/7', 'Pluto TV Canal UOL', 'O Encantador de Cães', 'Comedy Central Pluto TV', 'Pluto TV Natureza', 'Smithsonian Channel Pluto TV', 'Pluto TV Negócio Fechado', 'MTV Catfish', 'Pluto TV Animais', 'Pluto TV Vida Real', 'Pluto TV História', 'Pluto TV Investigação', 'Os Arquivos do FBI', 'Assombrações', 'Pluto TV Mistérios', 'MTV Pluto TV', 'MTV Com o Ex', 'MTV Are you the One?', 'MTV Jovens e Mães', 'MTV Shore', 'Pluto TV Retrô', 'Detetives Médicos', 'Pluto TV KFOOD', 'Pluto TV Turbo', 'BET Pluto TV', 'Pluto TV Esportes', 'Super Onze', 'Pluto TV Junior', 'Pluto TV Kids', 'Bob Esponja Calça Quadrada', 'Oggy e as Baratas Tontas', 'Os Padrinhos Mágicos', 'Nickelodeon Toons', 'Beyblade', 'Nickelodeon Teen', 'Kenan & Kel', 'Nickelodeon iCarly', 'Hunter x Hunter', 'Pluto TV Anime', 'Pluto TV Anime Ação', 'Naruto', 'Death Note', 'Tokusato', 'Boruto: Naruto Next Generations', 'PFL MMA', 'MTV Biggest Pop', 'Pluto TV Cine Sucessos', 'Pluto TV Filmes Ação', 'Pluto TV Cine Comédia', 'Pluto TV Cine Drama', 'Pluto TV Cine Terror', 'Filmes Suspense', 'Pluto TV Filmes Nacionais', 'Pluto TV Cine Clássicos', 'Pluto TV Cine Romance', 'Pluto TV Cine Comédia Romântica', 'Pluto TV Ficção Científica', 'Pluto TV Cine Família', 'SBT News', 'CNN Brasil', 'TV Aparecida', 'Redevida', 'Rede Vida', 'Canal Rural', 'BR IN TV', 'BRINTV', 'Receitas Fast', 'Receitas FAST', 'Tastemade', 'Zenlife by Stingray', 'Stingray Naturescape', 'Sato +', 'Sato+', 'DiaTV', 'GE TV', 'Canal Goat', 'Fuel TV', 'Racer Brasil', 'Trace Brasil', 'Porta TV', 'Just for Laughs Gags', 'Manual do Mundo', 'Heartland', 'The Chosen', 'Rookie Blue', 'Sony One Emoções', 'Runtime Ação', 'Adrenalina Pura TV', 'Adrenalina Pura TV Halloween', 'Filmelier TV', 'Moviesphere', 'Jovem Pan', 'Rádio BandNews FM', 'Metropoles', 'Metrópoles', 'Malhacao', 'Malhação', 'Amor de Aluguel by Noverama TV', 'Amor de Aluguel', 'MasterChef Brasil', 'DPA', 'D.P.A', 'Ubisoft TV Brasil', 'UBISOFT TV Brasil', 'Canal Like', 'Canal Like+', 'Caras+', 'Caras', 'TV Flow', 'Top Barca Spanish', 'Top Barca', 'Spark TV Luz E Amor', 'Spark TV', 'Filmelier TV Esperança', 'Filmelier Esperanca', 'Filmelier Esperança']}
                for e_br in ler_lista("https://www.apsattv.com/brlg.m3u"):
                    if _chave(e_br["nome"]) in nomes_pt or _chave(e_br["nome"]) in excluidos_br:
                        continue
                    # CNN MONEY sai por decisao e CNN Brasil entra
                    # no mesmo lugar do guia, com programas e
                    # logotipos branco e Color da CNN Brasil.
                    if _chave(e_br["nome"]) == _chave("CNN MONEY"):
                        e_br["nome"] = "CNN Brasil"
                    # Nome pedido pelo Pedro em 2026-12-27:
                    # TikTok Radio, sem By Stingray nem Brasil, nome no ecra.
                    # Identificador e logotipo ficam os antigos.
                    if sem_numero(e_br["nome"]) == \
                            "Tik Tok Radio By Stingray Brasil":
                        e_br["_nome_antigo"] = sem_numero(e_br["nome"])
                        e_br["nome"] = "TikTok Radio"
                    e_br["_br"] = True
                    lista.append(e_br)
            except Exception as e:
                print(f"lg br: lista inacessível {e}", file=sys.stderr)
                falhas.append("lg_br_lista")
        canais = []
        detalhe = []
        sem_guia = []
        ids_lista = {e.get("tvg_id") for e in lista}
        if servico == "rakuten" and INCLUIR_GCT and \
                "global-champions-tour-gctv-eng" not in ids_lista:
            lista = lista + [{"nome": "Global Champions Tour",
                              "tvg_id": "global-champions-tour-gctv-eng",
                              "logo": ""}]
        if servico == "rakuten" and "eurovision-sport" not in ids_lista:
            lista = lista + [{"nome": "Eurovision Sport",
                              "tvg_id": "eurovision-sport",
                              "logo": ""}]
        for e in lista:
            nome_limpo = sem_numero(e["nome"])
            achado = None
            fonte_usada = ""
            for fnome in (ordem_lg_br if e.get("_br") else ordem):
                por_id, por_nome = fontes.get(fnome, ({}, {}))
                cand = None
                if usa_tvg_id and e["tvg_id"] and e["tvg_id"] in por_id:
                    cand = por_id[e["tvg_id"]]
                elif norm(nome_limpo) in por_nome:
                    cand = por_nome[norm(nome_limpo)]
                elif norm(nome_limpo) in ALIAS and \
                        ALIAS[norm(nome_limpo)] in por_nome:
                    cand = por_nome[ALIAS[norm(nome_limpo)]]
                    fnome = fnome + (" (variante de Natal)" if "christmas" in ALIAS[norm(nome_limpo)] else " (alias)")
                if cand and cand["programas"]:
                    achado = cand
                    fonte_usada = fnome
                    break
            if achado is None:
                sem_guia.append(e["nome"])
                detalhe.append({"nome": e["nome"], "fonte": "", "programas": 0})
                if not e.get("_br"):
                    continue
                achado = {"id": "", "programas": [], "logo": "",
                          "logo_cor": ""}
            if usa_tvg_id:
                cid = e["tvg_id"]
                nomes = [nome_visivel(e["nome"])]
            elif e.get("_br"):
                cid = slug(e.get("_nome_antigo", nome_limpo)) + "-br"
                nomes = [nome_visivel(nome_limpo)]
            else:
                cid = achado["id"]
                # LG: nome visível sem número inicial, na entrada
                # branca e na repetida (Color).
                nomes = [nome_visivel(nome_limpo)]
            logo = (LOGOS_CORRIGIDOS.get((servico, cid))
                    or LOGOS_CORRIGIDOS.get((servico, norm(nome_limpo)))
                    or e["logo"] or achado.get("logo", ""))
            if cid in {c["id"] for c in canais}:
                detalhe.append({"nome": e["nome"], "fonte": fonte_usada,
                                "programas": len(achado["programas"]),
                                "duplicado_ignorado": True})
                continue
            canal_logo = (logos_gizmo.get(cid)
                          or logos_gizmo.get(norm(nome_limpo)) or {})
            if servico == "lg" and e.get("_br"):
                # Branco por silhueta predefinido, cor para escolha.
                base_logo = slug(e.get("_nome_antigo", nome_limpo))
                if (BASE / "logos-lugobr" / f"{base_logo}.png").exists():
                    logo = (f"https://raw.githubusercontent.com/riverpso/"
                            f"listas-portugal/main/logos-lugobr/"
                            f"{base_logo}.png")
                else:
                    logo = e["logo"] or logo
                if (BASE / "logos-lugobr-cor" /
                        f"{base_logo}.png").exists():
                    logo_cor = (f"https://raw.githubusercontent.com/"
                                f"riverpso/listas-portugal/main/"
                                f"logos-lugobr-cor/{base_logo}.png")
                else:
                    logo_cor = logo
            elif servico == "lg":
                registo = logos_lugo().get(cid) or {}
                if registo.get("branco"):
                    logo = registo["branco"]
                logo_cor = registo.get("cor") or logo
            else:
                logo_cor = (achado.get("logo_cor")
                            or canal_logo.get("logo_cor") or logo)
            par98 = logos_98.urls(
                "rakuten" if servico == "rakuten" else "lg",
                nome_limpo, cid)
            if par98:
                logo, logo_cor = par98
            canais.append({"id": cid, "nomes": nomes,
                           "logo": logo,
                           "logo_cor": logo_cor,
                           "programas": achado["programas"]})
            detalhe.append({"nome": e["nome"], "fonte": fonte_usada,
                            "programas": len(achado["programas"])})
        anterior = contar_anterior(ficheiro)
        estado = "ok"
        if not canais:
            estado = "sem_canais_com_guia"
        elif anterior and len(canais) < 0.6 * anterior:
            estado = "mantido_queda"
        nprog = 0
        if estado == "ok":
            if servico == "rakuten":
                # Fonte rk sem traducao fica so em ficheiro
                # temporario fora do repositorio, para programas
                # PT do guia sm. Publicado fica so rk-epg.xml.gz
                # com traducao em cache.
                xml, nprog = montar_xmltv(canais, traduzir_textos=False,
                                          duplicar_cor=True)
                Path("/tmp/rk-fonte.xml.gz").write_bytes(
                    gzip.compress(xml))
                xml, nprog = montar_xmltv(canais, traduzir_textos=True,
                                          duplicar_cor=True)
                (BASE / ficheiro).write_bytes(gzip.compress(xml))
            else:
                xml, nprog = montar_xmltv(canais, traduzir_textos=True,
                                          duplicar_cor=True)
                (BASE / ficheiro).write_bytes(gzip.compress(xml))
        else:
            nprog = sum(len(c["programas"]) for c in canais)
            pass
        relatorio["servicos"][servico] = {
            "lista": url_lista,
            "canais_lista": len(lista),
            "canais_com_guia": len(canais),
            "programas": nprog,
            "sem_guia": sem_guia,
            "estado": estado,
            "detalhe": detalhe,
        }
        print(f"{servico}: {len(canais)}/{len(lista)} com guia, "
              f"{nprog} programas, estado {estado}, sem guia: {sem_guia}")

    (BASE / "last-run.json").write_text(
        json.dumps(relatorio, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8")

    maus = [s for s, v in relatorio["servicos"].items()
            if v.get("estado") != "ok" and not (BASE / (
                "rk-epg.xml.gz" if s == "rakuten" else "lugo-epg.xml.gz")).exists()]
    if maus:
        print(f"ERRO: serviços sem guia publicado: {maus}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
