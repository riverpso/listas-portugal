#!/usr/bin/env python3
"""Logótipos Pluto tratados para o guia rearrumado.

Lê os canais e os icon do plt-epg.xml.gz, descarrega cada logótipo
original e produz PNG quadrado 512x512 transparente em logos-plt/,
com o desenho centrado na horizontal e na vertical, escalado para
ocupar o máximo do quadrado com margem de 8 píxeis e nitidez melhorada.

Só sai marca de plataforma ou de terceiro que não é o nome do canal:
Pluto, Pluto TV, by Pluto, by outra marca ou patrocinador sem by,
como OREO no Cine Navidad e IRGA num Pluto TV Junior, decisão do
Pedro em 2026-12-22. Nos canais com by no nome, como Cold Case Files
by A&E ou Pawn Stars Plus by History, o by mais a marca saem por
completo. O nome do canal nunca sai, nem parte dele. News em CNN
News, BBC News ou Sky News faz parte do nome e fica. A detecção é por
OCR do texto da imagem, com caixas de texto que sejam pluto, comecem
por by, sejam a marca indicada depois do by no nome do canal ou
sejam patrocinador conhecido, mais a regra da palavra pluto amarela
em linha separada. Perante dúvida, o canal fica falhado no estado,
com nome e razão, sem marca pequena deixada e sem nome cortado. Nos
falhados o guia mantém o icon original do Pluto.

Só reprocessa logótipos novos ou alterados face a
estado-plt-logos.json. No fim reescreve os icon do guia para os
tratados limpos e verifica a transparência de todos os tratados.
"""
import argparse
import concurrent.futures
import gzip
import hashlib
import io
import json
import re
import sys
import unicodedata
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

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


BASE = Path(__file__).resolve().parent.parent
GUIA = "plt-epg.xml.gz"
ESTADO = "estado-plt-logos.json"
PASTA = "logos-plt"
URL_BASE = ("https://raw.githubusercontent.com/riverpso/"
            "listas-portugal/main/logos-plt/")
LIMITE = 496
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36")

# Patrocinadores sem by, confirmados pelo Pedro. Só texto exacto ou
# prefixo destes sai; patrocinador novo sem certeza fica falhado
# nomeado para decisão, nunca sai por palpite.
PATROCINADORES = {
    "oreo", "irga", "institutoriograndensedoarroz", "viafree",
    "elektra", "liverpool", "airtox", "assai", "atacadista",
    "spaten", "walmart", "buscapina", "myspass", "spass",
    "digitalunitedstudios", "digitalunstudios", "digitalun", "allfreeclear",
    "allfroeclear", "runtime",
}

# Palavra genérica mais by antes da marca do canal não é título:
# Stories by AMC fica só AMC, decisão do Pedro em 2026-12-22.
GENERICO_BY = {"stories"}

_ocr = None


def ocr():
    global _ocr
    if _ocr is None:
        from rapidocr_onnxruntime import RapidOCR
        _ocr = RapidOCR()
    return _ocr


def normalizar(texto):
    texto = unicodedata.normalize("NFKD", texto or "")
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]", "", texto.lower())


def bandas(alfa):
    linhas = np.where(alfa.max(axis=1) > 10)[0]
    if len(linhas) == 0:
        return []
    resultado = []
    inicio = anterior = int(linhas[0])
    for y in linhas[1:]:
        y = int(y)
        if y - anterior > 6:
            resultado.append((inicio, anterior + 1))
            inicio = y
        anterior = y
    resultado.append((inicio, anterior + 1))
    return resultado


def caixa_desenho(alfa):
    ys, xs = np.where(alfa > 10)
    if len(xs) == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def mascara_amarela(arr):
    r = arr[:, :, 0].astype(np.int16)
    g = arr[:, :, 1].astype(np.int16)
    b = arr[:, :, 2].astype(np.int16)
    return ((r > 150) & (g > 120) & (b < 120) & (r - b > 80)
            & (g - b > 50) & (arr[:, :, 3] > 0))


def dilatar(mascara, vezes=3):
    img = Image.fromarray((mascara * 255).astype(np.uint8))
    for _ in range(vezes):
        img = img.filter(ImageFilter.MaxFilter(3))
    return np.array(img) > 0


def ler_ocr(im, ambos=False):
    """Caixas de texto em fundo preto e em fundo branco."""
    caixas = []
    for fundo in ((0, 0, 0), (255, 255, 255)):
        bg = Image.new("RGB", im.size, fundo)
        bg.paste(im, (0, 0), im)
        resultado, _ = ocr()(np.array(bg))
        for caixa, texto, conf in resultado or []:
            xs = [p[0] for p in caixa]
            ys = [p[1] for p in caixa]
            caixas.append({
                "texto": texto,
                "norm": normalizar(texto),
                "x0": int(min(xs)), "y0": int(min(ys)),
                "x1": int(max(xs)) + 1, "y1": int(max(ys)) + 1,
                "conf": float(conf),
            })
        if caixas and not ambos:
            break
    return caixas


def marca_do_nome(nome):
    """Nome com by: devolve nome sem by e tokens da marca.

    Great by Choice fica fora: by faz parte do nome.
    """
    if nome.strip().lower() == "great by choice":
        return nome, []
    # By seguido de artigo é título, como Touched By An Angel.
    if re.search(r"\bby\s+(an|the)\s+\w", nome, re.I):
        return nome, []
    m = re.match(r"^(.*?)\s+(?:presented\s+by|by)\s+(.+)$",
                 nome.strip(), re.I)
    if not m:
        return nome, []
    tokens = [normalizar(t) for t in re.split(r"[^A-Za-z0-9]+",
                                              m.group(2)) if t]
    return m.group(1), [t for t in tokens if t]


def texto_patrocinador(norm, nome=""):
    # Patrocinador que faz parte do nome do canal nunca sai, como
    # Runtime no canal Runtime.
    if norm and norm in normalizar(nome):
        return False
    return norm in PATROCINADORES or any(
        p in norm for p in PATROCINADORES if len(p) >= 4)


def texto_de_marca(norm):
    """Só pluto ou by no início. Nome do canal nunca entra aqui."""
    if not norm:
        return False
    if norm == "pluto" or norm.startswith("plutotv") or norm == "bypluto":
        return True
    if norm.startswith("presentedby") or norm.startswith("poweredby") or \
            norm.startswith("broughttoyouby") or norm in ("presented", "powered"):
        return True
    if norm == "by" or re.match(r"^by[a-z0-9]{2,}$", norm):
        return True
    return False


def suspeito(nome, arr, lista_bandas):
    # OCR sempre: patrocinador sem by pode vir sem aviso no nome.
    return True
    if "pluto" in nome.lower() or re.search(r"\bby\b", nome, re.I):
        return True
    alfa = arr[:, :, 3]
    total = max(1, int((alfa > 10).sum()))
    if mascara_amarela(arr).sum() / total > 0.01:
        return True
    if len(lista_bandas) >= 2:
        altura = lista_bandas[-1][1] - lista_bandas[0][0]
        primeira = lista_bandas[0][1] - lista_bandas[0][0]
        ultima = lista_bandas[-1][1] - lista_bandas[-1][0]
        if primeira < 0.22 * altura or ultima < 0.22 * altura:
            return True
    return False


def limpar(nome, im):
    """Devolve imagem limpa, estado e razão. Dúvida fica falhado."""
    arr = np.array(im).astype(np.int16)
    alfa = arr[:, :, 3].copy()
    caixa = caixa_desenho(alfa)
    if caixa is None:
        return im, "falhado", "logótipo vazio"
    altura_desenho = caixa[3] - caixa[1]
    lista_bandas = bandas(alfa)
    if not suspeito(nome, arr, lista_bandas):
        return im, "sem_marca", ""
    nome_sem_by, tokens_marca = marca_do_nome(nome)
    generico_by = normalizar(nome_sem_by) in GENERICO_BY \
        and bool(tokens_marca)
    caixas = ler_ocr(im, ambos=bool(tokens_marca))
    marcas = [c for c in caixas if texto_de_marca(c["norm"])
              or texto_patrocinador(c["norm"], nome)]
    # Marca indicada depois do by no nome: by A&E, by History, by AMC.
    # Caixa que seja a marca, by mais marca, ou by lido como buy.
    for c in caixas:
        if c in marcas or not tokens_marca:
            continue
        norm = c["norm"]
        if (norm in tokens_marca and not generico_by) or \
                norm == "buy" or \
                (norm.endswith("by") and normalizar(
                    nome_sem_by).startswith(norm[:-2][:6])) or \
                any(norm == "by" + t or norm.startswith("by" + t)
                    for t in tokens_marca) or \
                (len(norm) <= 3 and norm in
                 [t[:1] for t in tokens_marca]
                 and c["y0"] > caixa[1] + 0.55 * altura_desenho):
            marcas.append(c)
    # pluto solto dentro de caixa maior só conta se a caixa for curta,
    # para nunca cortar parte do nome do canal.
    for c in caixas:
        if c in marcas:
            continue
        if "pluto" in c["norm"] and len(c["norm"]) <= 12:
            marcas.append(c)
    removido = False
    alfa_total = max(1, int((alfa > 10).sum()))
    amarelo_total = mascara_amarela(arr)
    for c in marcas:
        removido_antes = removido
        # Patrocinador ou marca do by em banda extrema só sua: a banda
        # inteira sai, como OREO, IRGA e a caixa AMC. Nome fica.
        if texto_patrocinador(c["norm"], nome) or \
                c["norm"] in tokens_marca:
            for indice, (by0, by1) in enumerate(lista_bandas):
                if indice not in (0, len(lista_bandas) - 1):
                    continue
                if by0 <= c["y0"] < by1 or by0 < c["y1"] <= by1:
                    tokens_nome = [normalizar(x) for x in re.split(
                        r"[^A-Za-z0-9]+", nome_sem_by) if len(x) > 2]
                    outras = [o for o in caixas if o not in marcas
                              and o["norm"] in tokens_nome
                              and by0 <= (o["y0"] + o["y1"]) // 2 < by1]
                    if not outras and \
                            by1 - by0 <= 0.62 * altura_desenho:
                        alfa[by0:by1, :] = 0
                        removido = True
                    break
            if removido and not removido_antes and \
                    texto_patrocinador(c["norm"], nome):
                continue
        # Nome colado ao by na mesma caixa, como STORIESBY: sai só a
        # parte final do by, por proporção de letras.
        if tokens_marca and c["norm"].endswith("by") and \
                normalizar(nome_sem_by).startswith(
                    c["norm"][:-2][:6]):
            if generico_by:
                # Stories by não é título: banda inteira sai, AMC fica.
                for by0, by1 in lista_bandas:
                    if by0 <= c["y0"] < by1:
                        alfa[by0:by1, :] = 0
                        break
                removido = True
                continue
            frac = (len(c["norm"]) - 2) / len(c["norm"])
            x_corte = int(c["x0"] + frac * (c["x1"] - c["x0"])) - 6
            alfa[max(0, c["y0"] - 4):c["y1"] + 4, x_corte:] = 0
            removido = True
            continue
        if "pluto" in c["norm"]:
            x0 = max(0, c["x0"] - 4)
            x1 = min(im.width, c["x1"] + 4)
            y0 = max(0, c["y0"] - 4)
            y1 = min(im.height, c["y1"] + 4)
            alvo = dilatar(amarelo_total[y0:y1, x0:x1], 3)
            dentro_alfa = alfa[y0:y1, x0:x1] > 10
            if dentro_alfa.sum() and alvo.sum() / dentro_alfa.sum() > 0.55:
                alfa[y0:y1, x0:x1] = np.where(
                    alvo, 0, alfa[y0:y1, x0:x1])
                removido = True
                continue
        altura_caixa = c["y1"] - c["y0"]
        limite_altura = 0.60 if "pluto" in c["norm"] else 0.42
        if tokens_marca or texto_patrocinador(c["norm"], nome):
            limite_altura = 0.85
        if altura_caixa > limite_altura * altura_desenho:
            return im, "falhado", (
                f"texto de marca inseparável do nome: {c['texto']}")
        x0 = max(0, c["x0"] - 4)
        x1 = min(im.width, c["x1"] + 4)
        y0 = max(0, c["y0"] - 4)
        y1 = min(im.height, c["y1"] + 4)
        dentro = int((alfa[y0:y1, x0:x1] > 10).sum())
        limite_dentro = 0.45 if "pluto" in c["norm"] else 0.35
        if tokens_marca or texto_patrocinador(c["norm"], nome):
            limite_dentro = 0.85
        if dentro / alfa_total > limite_dentro:
            return im, "falhado", (
                f"caixa de marca cobre desenho a mais: {c['texto']}")
        # Caixa da marca do by na metade de baixo: alarga aos lados e
        # até ao fundo do desenho, para não ficar resto da marca,
        # como o E do A&E. Nome acima não é tocado.
        if (tokens_marca or texto_patrocinador(c["norm"], nome)) and \
                c["y0"] > caixa[1] + 0.45 * altura_desenho:
            margem = 64 if texto_patrocinador(c["norm"], nome) else 24
            x0 = max(0, x0 - margem)
            x1 = min(im.width, x1 + margem)
            if texto_patrocinador(c["norm"], nome):
                y0 = max(0, y0 - 36)
            y1 = caixa[3]
        alfa[y0:y1, x0:x1] = 0
        removido = True
    # Regra da palavra pluto amarela em linha separada, quando o OCR
    # não a leu. Só linha de cima ou de baixo, pequena face ao desenho,
    # quase só amarela e com proporção de palavra curta.
    amarelo = mascara_amarela(arr)
    for indice, (y0, y1) in enumerate(lista_bandas):
        if indice not in (0, len(lista_bandas) - 1):
            continue
        if len(lista_bandas) < 2:
            continue
        altura_banda = y1 - y0
        if not (0.07 * altura_desenho <= altura_banda
                <= 0.38 * altura_desenho):
            continue
        banda_alfa = alfa[y0:y1] > 10
        if banda_alfa.sum() == 0:
            continue
        frac_amarela = amarelo[y0:y1].sum() / banda_alfa.sum()
        ys, xs = np.where(banda_alfa)
        largura_banda = int(xs.max()) - int(xs.min()) + 1
        if frac_amarela < 0.45 or largura_banda > 0.62 * im.width:
            continue
        if not (2.2 <= largura_banda / max(1, altura_banda) <= 5.5):
            continue
        if frac_amarela > 0.60:
            alfa[y0:y1, :] = 0
        else:
            alvo = dilatar(amarelo[y0:y1], 3)
            resto = banda_alfa & ~alvo
            if resto.sum() / banda_alfa.sum() > 0.15:
                if "pluto" in nome.lower() or re.search(
                        r"\bby\b", nome, re.I):
                    return im, "falhado", (
                        "linha amarela separada com resto não amarelo, "
                        "dúvida entre marca e nome")
                continue
            alfa[y0:y1] = np.where(alvo, 0, alfa[y0:y1])
        removido = True
    if caixa_desenho(alfa) is None:
        return im, "falhado", "limpeza apagava o desenho todo"
    if not removido:
        if tokens_marca:
            # Nome com by mas imagem sem by nem marca visível, como
            # The Great Christmas Light Fight: fica sem marca.
            textos = " ".join(c["norm"] for c in caixas)
            tokens_nome = [normalizar(t) for t in re.split(
                r"[^A-Za-z0-9]+", nome_sem_by) if len(t) > 2]
            achados = sum(1 for t in tokens_nome if t in textos)
            if "by" not in textos and not any(
                    t in textos for t in tokens_marca) and \
                    tokens_nome and achados >= len(tokens_nome) / 2:
                return im, "sem_marca", ""
            return im, "falhado", (
                "nome com by e marca não localizada com certeza, "
                "dúvida para decisão")
        return im, "sem_marca", ""
    saida = arr.copy()
    saida[:, :, 3] = alfa
    limpo = Image.fromarray(saida.astype(np.uint8), "RGBA")
    # Confirmação: marca nenhuma pode ficar, nem pequena.
    for c in ler_ocr(limpo, ambos=bool(tokens_marca)):
        if texto_de_marca(c["norm"]) or \
                texto_patrocinador(c["norm"], nome) or (
                "pluto" in c["norm"] and len(c["norm"]) <= 12) or (
                tokens_marca and not generico_by
                and c["norm"] in tokens_marca) or (
                generico_by and c["norm"].endswith("by")):
            return im, "falhado", (
                f"marca continuou visível depois da limpeza: "
                f"{c['texto']}")
    return limpo, "limpo", ""


def tratar(im):
    alfa = np.array(im)[:, :, 3]
    caixa = caixa_desenho(alfa)
    recorte = im.crop(caixa)
    escala = min(LIMITE / recorte.width, LIMITE / recorte.height)
    novo = (max(1, round(recorte.width * escala)),
            max(1, round(recorte.height * escala)))
    redim = recorte.resize(novo, Image.LANCZOS)
    redim = redim.filter(
        ImageFilter.UnsharpMask(radius=2, percent=80, threshold=2))
    tela = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    tela.alpha_composite(redim, ((512 - novo[0]) // 2,
                                 (512 - novo[1]) // 2))
    return tela


def verificar(im):
    arr = np.array(im)
    alfa = arr[:, :, 3]
    return {
        "modo": im.mode,
        "tamanho": list(im.size),
        "cantos_alfa_zero": bool(
            alfa[0, 0] == 0 and alfa[0, 511] == 0
            and alfa[511, 0] == 0 and alfa[511, 511] == 0),
        "transparente_pct": round(float((alfa == 0).mean() * 100), 2),
    }


def descarregar(url):
    pedido = urllib.request.Request(url, headers={"User-Agent": UA})
    with _urlopen_espacado(pedido, timeout=60) as resposta:
        return resposta.read()


def processar(tarefa):
    cid, nome, url, dados = tarefa
    registo = {"nome": nome, "logo_original": url,
               "sha256_original": hashlib.sha256(dados).hexdigest()}
    try:
        im = Image.open(io.BytesIO(dados)).convert("RGBA")
    except Exception as e:
        registo.update(estado="falhado",
                       razao=f"imagem ilegível: {type(e).__name__}")
        return cid, registo, None
    limpo, estado, razao = limpar(nome, im)
    registo["estado"] = estado
    registo["razao"] = razao
    if estado == "falhado":
        return cid, registo, None
    tratado = tratar(limpo)
    registo["ficheiro"] = f"{PASTA}/{cid}.png"
    registo["transparencia"] = verificar(tratado)
    registo["desenho_origem"] = list(
        Image.open(io.BytesIO(dados)).size)
    buf = io.BytesIO()
    tratado.save(buf, "PNG", optimize=True)
    return cid, registo, buf.getvalue()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default=str(BASE))
    parser.add_argument("--trabalhadores", type=int, default=4)
    args = parser.parse_args()
    base = Path(args.base)
    pasta = base / PASTA
    pasta.mkdir(parents=True, exist_ok=True)
    guia_bytes = (base / GUIA).read_bytes()
    raiz = ET.fromstring(gzip.decompress(guia_bytes))
    canais = []
    for canal in raiz.findall("channel"):
        icon = canal.find("icon")
        canais.append((canal.get("id"),
                       canal.findtext("display-name") or "",
                       icon.get("src") if icon is not None else ""))
    estado_ant = {}
    p_estado = base / ESTADO
    if p_estado.exists():
        try:
            estado_ant = json.loads(
                p_estado.read_text(encoding="utf-8")).get("canais", {})
        except Exception:
            estado_ant = {}
    registos = {}
    tarefas = []
    reutilizados = 0
    for cid, nome, url in canais:
        antigo = estado_ant.get(cid)
        if url.startswith(URL_BASE) and antigo:
            url = antigo.get("logo_original", url)
        ficheiro = pasta / f"{cid}.png"
        if (antigo and antigo.get("logo_original") == url
                and antigo.get("estado") in ("limpo", "sem_marca")
                and ficheiro.exists()):
            registos[cid] = antigo
            reutilizados += 1
        elif antigo and antigo.get("logo_original") == url \
                and antigo.get("estado") == "falhado":
            registos[cid] = antigo
            reutilizados += 1
        else:
            tarefas.append((cid, nome, url))
    print(f"canais {len(canais)}, reutilizados {reutilizados}, "
          f"a processar {len(tarefas)}")
    com_dados = []

    def baixar(tarefa):
        cid, nome, url = tarefa
        try:
            return cid, nome, url, descarregar(url), ""
        except Exception as e:
            return cid, nome, url, None, f"{type(e).__name__}: {e}"

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
        for cid, nome, url, dados, erro in ex.map(baixar, tarefas):
            if dados is None:
                registos[cid] = {
                    "nome": nome, "logo_original": url,
                    "estado": "falhado",
                    "razao": f"descarregar falhou: {erro}"}
            else:
                com_dados.append((cid, nome, url, dados))
    with concurrent.futures.ProcessPoolExecutor(
            max_workers=args.trabalhadores) as executor:
        for cid, registo, png in executor.map(processar, com_dados):
            # Alterado só no endereço, desenho igual: mantém o tratado.
            antigo = estado_ant.get(cid)
            if (antigo and png is not None
                    and antigo.get("sha256_original")
                    == registo.get("sha256_original")
                    and (pasta / f"{cid}.png").exists()):
                registo = antigo
                registo["logo_original"] = com_dados[
                    [t[0] for t in com_dados].index(cid)][2]
                png = None
            registos[cid] = registo
            if png is not None:
                (pasta / f"{cid}.png").write_bytes(png)
    # Verificação de transparência de todos os tratados publicados.
    falhas_transparencia = []
    tamanho_total = 0
    for cid, registo in registos.items():
        if registo.get("estado") not in ("limpo", "sem_marca"):
            continue
        ficheiro = pasta / f"{cid}.png"
        if not ficheiro.exists():
            falhas_transparencia.append((cid, registo["nome"],
                                         "ficheiro em falta"))
            registo["estado"] = "falhado"
            registo["razao"] = "ficheiro tratado em falta"
            continue
        tamanho_total += ficheiro.stat().st_size
        with Image.open(ficheiro) as im:
            v = verificar(im.convert("RGBA"))
        registo["transparencia"] = v
        if v["tamanho"] != [512, 512] or not v["cantos_alfa_zero"]:
            falhas_transparencia.append((cid, registo["nome"], str(v)))
            registo["estado"] = "falhado"
            registo["razao"] = "transparência não verificada"
    # Icon do guia: tratado limpo quando existe, original nos falhados.
    aplicados = 0
    for canal in raiz.findall("channel"):
        cid = canal.get("id")
        registo = registos.get(cid, {})
        if registo.get("estado") in ("limpo", "sem_marca"):
            icon = canal.find("icon")
            if icon is None:
                icon = ET.SubElement(canal, "icon", {})
            icon.set("src", URL_BASE + f"{cid}.png")
            aplicados += 1
    xml = ET.tostring(raiz, encoding="utf-8", xml_declaration=True)
    dados = gzip.compress(xml)
    (base / GUIA).write_bytes(dados)
    contagem = {"total": len(canais), "limpos": 0, "sem_marca": 0,
                "falhados": 0}
    falhados = []
    for cid, registo in registos.items():
        estado = registo.get("estado")
        if estado == "limpo":
            contagem["limpos"] += 1
        elif estado == "sem_marca":
            contagem["sem_marca"] += 1
        else:
            contagem["falhados"] += 1
            falhados.append({"id": cid, "nome": registo.get("nome"),
                             "razao": registo.get("razao", "")})
    estado = {
        "gerado_em_utc": datetime.now(timezone.utc).isoformat(),
        "regra": ("só sai Pluto, Pluto TV, by Pluto, by outra "
                  "marca ou patrocinador sem by confirmado; nome "
                  "do canal nunca sai; dúvida fica falhado "
                  "nomeado, sem marca pequena"),
        "contagem": contagem,
        "reutilizados": reutilizados,
        "icon_tratados_no_guia": aplicados,
        "tamanho_total_png_bytes": tamanho_total,
        "falhas_transparencia": falhas_transparencia,
        "falhados": sorted(falhados, key=lambda x: x["nome"].lower()),
        "canais": registos,
    }
    p_estado.write_text(json.dumps(estado, ensure_ascii=False,
                                   indent=1) + "\n", encoding="utf-8")
    print(f"total {contagem['total']}, limpos {contagem['limpos']}, "
          f"sem marca {contagem['sem_marca']}, "
          f"falhados {contagem['falhados']}, "
          f"icon tratados {aplicados}, "
          f"PNG {tamanho_total} bytes")
    for f in estado["falhados"]:
        print(f"FALHADO {f['nome']} | {f['razao']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
