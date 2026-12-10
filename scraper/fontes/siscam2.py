"""Adaptador da versão nova do SISCAM (SINO Informática), embutida no site da câmara.

Usado por Cordeirópolis-SP: https://www.camaracordeiropolis.sp.gov.br/siscam. Os itens da lista
têm o mesmo formato da versão antiga (div.data-list-item, rótulos em <strong>), mas mudam:

- a pesquisa: /siscam/Documentos?Pesquisa=Avancada&GrupoId=<grupo>&TipoId=<tipo>&Data=…&DataFinal=…
  &CurrentPage=<n>, até 100 itens por página;
- o link de cada documento: /Siscam/Documentos/Details?id=<id>;
- a lista de autores, que vem em JSON de /siscam/Documentos?handler=autor&tipoAutorId=1;
- a lista de vereadores, que fica no site da câmara (/Vereadores), fora do /siscam.

Respostas do Executivo não são um tipo pesquisável: aparecem como "Documentos Relacionados"
de cada requerimento ("Resposta Nº 1/2026"), e a data é lida da página da própria resposta.
"""
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode

from bs4 import BeautifulSoup

from config import de_br
from .base import Fonte, familia, limpa, ordenar_autores, sem_acento
from .siscam import _br, _campos, _nomes, _por_ano, eh_coletivo

POR_PAGINA = 100
RX_DOC = re.compile(r"/siscam/Documentos/Details\?id=(\d+)", re.I)
RX_ID_LISTA = re.compile(r'<h4[^>]*>\s*<a href="/siscam/Documentos/Details\?id=(\d+)', re.I)


# ---------------------------------------------------------------- leitura de HTML (funções puras)

def _doc_id(href):
    m = RX_DOC.search(href or "")
    return int(m.group(1)) if m else None


def _links(item, rotulo):
    """[(id, título)] dos documentos ligados a um rótulo ('Documentos Relacionados')."""
    for st in item.find_all("strong"):
        if limpa(st.get_text()).rstrip(":") == rotulo:
            return [(_doc_id(a["href"]), limpa(a.get_text()))
                    for a in st.parent.find_all("a", href=RX_DOC)]
    return []


def ler_lista(html):
    """Itens de uma página de resultado, no mesmo formato de siscam.ler_lista."""
    soup = BeautifulSoup(html, "lxml")
    itens = []
    for it in soup.select("div.data-list-item"):
        h4 = it.find("h4")
        a = h4.find("a", href=RX_DOC) if h4 else None
        if not a:
            continue
        campos = _campos(it)
        # a versão nova diz "Autor"/"Autores" onde a antiga dizia "Autoria"
        for r in ("Autor", "Autores"):
            if r in campos and "Autoria" not in campos:
                campos["Autoria"] = campos.pop(r)
        itens.append({
            "id": _doc_id(a["href"]),
            "titulo": limpa(a.get_text()),
            "campos": campos,
            "relacionados": _links(it, "Documentos Relacionados"),
        })
    return itens


def ids_da_lista(html):
    return [int(i) for i in RX_ID_LISTA.findall(html)]


def total_da_lista(html):
    m = re.search(r"(\d+)\s+registros?\s+encontrados", html)
    return int(m.group(1)) if m else None


def para_propositura(item, tipo, base, rx_executivo):
    c = item["campos"]
    m = re.search(r"N[ºo°]\s*(\d+)\s*/\s*(\d{4})", item["titulo"])
    autoria = _nomes(c.get("Autoria")) + _nomes(c.get("Coautoria"))
    return {
        "id": item["id"],
        "tipo": tipo,
        "familia": familia(tipo),
        "titulo": item["titulo"],
        "numero": int(m.group(1)) if m else None,
        "ano": int(m.group(2)) if m else None,
        "data": de_br(c.get("Data")),
        "situacao": c.get("Situação", ""),
        "url": f"{base}/Documentos/Details?id={item['id']}",
        "autoria": autoria,
        "autores": None,
        "executivo": any(rx_executivo.search(sem_acento(n)) for n in autoria),
        "assunto": c.get("Assunto", ""),
        "obs": c.get("Observações", ""),
        "relacionados": [t for _, t in item["relacionados"]],
    }


def ler_vereadores(html, raiz):
    """Cartões de /Vereadores no site da câmara: [{id, nome, partido, foto, perfil}]."""
    soup = BeautifulSoup(html, "lxml")
    out, vistos = [], set()
    for card in soup.select("article.vereador-card"):
        a = card.find("a", href=re.compile(r"/Vereadores/Details\?id=\d+"))
        h = card.find(["h3", "h4"])
        if not a or not h:
            continue
        vid = int(re.search(r"id=(\d+)", a["href"]).group(1))
        nome = limpa(h.get_text())
        if vid in vistos or not nome or eh_coletivo(nome):
            continue
        vistos.add(vid)
        logo = card.find("img", class_="logo-partido")
        foto = card.select_one(".foto-box img")
        # o texto do cartão ("União Brasil") e não o alt do logo, que é abreviado ("UNI")
        span = card.find(class_="partido")
        partido = limpa(span.get_text()) if span else (logo.get("alt", "") if logo else "")
        out.append({
            "id": vid, "nome": nome, "partido": partido,
            "foto": raiz + foto["src"] if foto and foto.get("src", "").startswith("/") else "",
            "perfil": f"{raiz}/Vereadores/Details?id={vid}",
        })
    return out


def ler_data_documento(html):
    """Data de uma página de documento (/Documentos/Details?id=…)."""
    soup = BeautifulSoup(html, "lxml")
    for st in soup.find_all("strong"):
        if limpa(st.get_text()).rstrip(":") == "Data":
            return de_br(limpa(st.parent.get_text(" ")))
    return None


def nome_parlamentar(nome):
    """'Paulo Cesar Morais de Oliveira (Paulo da Educação)' → 'Paulo da Educação'."""
    m = re.search(r"\(([^()]+)\)\s*$", nome or "")
    return limpa(m.group(1)) if m else limpa(nome)


def eh_resposta(titulo):
    return sem_acento(titulo).startswith("resposta")


# ---------------------------------------------------------------- adaptador

class Siscam2(Fonte):
    sistema = "siscam2"

    def __init__(self, cfg, cliente=None):
        super().__init__(cfg, cliente)
        self.base = cfg["url_base"].rstrip("/")
        self.raiz = re.sub(r"/siscam$", "", self.base, flags=re.I)
        s = cfg.get("siscam2", {})
        self.grupo = s.get("grupo", 3)
        self.tipo_veto = s.get("tipo_veto")
        self.tipos = {int(k): v for k, v in cfg["codigos_tipos"].items()}
        self.rx_exec = re.compile(cfg.get("executivo", r"prefeit|executivo"))
        self.mesclar = {int(k): int(v) for k, v in cfg.get("mesclar_autores", {}).items()}
        self.paralelo = s.get("paralelo", 4)
        self.apelidos = {}
        self._autores = None
        #: id do documento → [(id, título)] dos relacionados, guardado na passada das proposituras
        self._rel = {}
        self._familia_doc = {}
        self._data_resposta = {}

    # -- acesso
    def _url(self, tipo, desde, ate, pagina, autor=None):
        q = {"Pesquisa": "Avancada", "GrupoId": self.grupo, "TipoId": tipo or "", "Numeracao": "Documento",
             "Data": _br(desde), "DataFinal": _br(ate), "Ordenacao": 3, "ItemsPerPage": POR_PAGINA,
             "NoTexto": "false", "CurrentPage": pagina}
        if autor:
            q.update({"TipoAutorId": 1, "AutorId": autor})
        return f"{self.base}/Documentos?{urlencode(q)}"

    def _paginas(self, tipo, desde, ate, autor=None, ler=ler_lista):
        """Percorre as páginas até vir uma sem item novo ou até o total anunciado."""
        todos, vistos, n = [], set(), 1
        while True:
            html = self.http.html(self._url(tipo, desde, ate, n, autor))
            itens = ler(html)
            novos = [i for i in itens if (i if isinstance(i, int) else i["id"]) not in vistos]
            if not novos:
                return todos
            vistos.update(i if isinstance(i, int) else i["id"] for i in novos)
            todos += novos
            total = total_da_lista(html)
            if len(itens) < POR_PAGINA or (total is not None and len(todos) >= total):
                return todos
            n += 1

    def _em_paralelo(self, tarefas):
        with ThreadPoolExecutor(max_workers=self.paralelo) as ex:
            return list(ex.map(lambda t: t(), tarefas))

    def autores(self, todos=True):
        """{id: nome} dos autores do tipo vereador, lidos do JSON que alimenta o filtro de autor."""
        if todos and self._autores is not None:
            return self._autores
        out, pagina = {}, 1
        while True:
            d = self.http.json(f"{self.base}/Documentos", {"handler": "autor", "tipoAutorId": 1,
                                                          "todos": "true" if todos else "false", "pagina": pagina})
            for r in d.get("results", []):
                if r.get("tipoId") == 1 and not eh_coletivo(r.get("text", "")):
                    out[int(r["id"])] = limpa(r.get("nomeApelido") or r.get("text"))
            if not d.get("more") or not d.get("results"):
                break
            pagina += 1
        if todos:
            self._autores = out
        return out

    # -- interface
    def proposituras(self, desde, ate, familias=None):
        tipos = {c: n for c, n in self.tipos.items() if familia(n) and (not familias or familia(n) in familias)}
        tarefas, rotulos = [], []
        for cod, nome in tipos.items():
            for a, b in _por_ano(desde, ate):
                tarefas.append(lambda cod=cod, a=a, b=b: self._paginas(cod, a, b))
                rotulos.append(nome)
        props, vistos = [], set()
        for nome, itens in zip(rotulos, self._em_paralelo(tarefas)):
            for it in itens:
                if it["id"] not in vistos:
                    vistos.add(it["id"])
                    p = para_propositura(it, nome, self.base, self.rx_exec)
                    props.append(p)
                    self._rel[p["id"]] = it["relacionados"]
                    self._familia_doc[p["id"]] = p["familia"]
        print(f"  {len(props)} proposituras de {_br(desde)} a {_br(ate)}" + (f" ({', '.join(familias)})" if familias else ""))
        if not familias:
            self._atribuir_autores(props, desde, ate)
        return props

    def _atribuir_autores(self, props, desde, ate):
        """Segunda passada: uma pesquisa por autor, só para pegar os ids dos documentos."""
        candidatos = self.autores()
        # só quem apresentou algo no período: evita uma pesquisa para cada um dos ~160 ex-vereadores
        nomes_no_periodo = {n for p in props for n in p["autoria"]}
        ids = [i for i, nome in candidatos.items() if nome in nomes_no_periodo] or list(candidatos)
        listas = self._em_paralelo([(lambda i=i: self._paginas(None, desde, ate, autor=i, ler=ids_da_lista)) for i in ids])
        por_doc = {}
        for aid, docs in zip(ids, listas):
            alvo = self.mesclar.get(aid, aid)
            for d in docs:
                if alvo not in por_doc.setdefault(d, []):
                    por_doc[d].append(alvo)
        for p in props:
            p["autores"] = por_doc.get(p["id"], [])
            if len(p["autores"]) == 1 and len(p["autoria"]) == 1:
                self.apelidos[p["autoria"][0]] = p["autores"][0]
        for aid, nome in candidatos.items():
            self.apelidos.setdefault(nome, self.mesclar.get(aid, aid))
        for p in props:
            ordenar_autores(p, self.apelidos)
        print(f"  autoria conferida para {len(ids)} autores ({sum(1 for p in props if p['autores'])} documentos de vereadores)")

    def vereadores(self, inicio, fim, ativos=()):
        atuais = ler_vereadores(self.http.html(f"{self.raiz}/Vereadores"), self.raiz)
        if not atuais:   # site da câmara sem os cartões: usa a lista de autores em exercício
            atuais = [{"id": i, "nome": n, "partido": "", "foto": "", "perfil": f"{self.raiz}/Vereadores/Details?id={i}"}
                      for i, n in self.autores(todos=False).items()]
        nomes = self.autores()
        for v in atuais:
            v["situacao"] = "titular"
            v["nome"] = nome_parlamentar(nomes.get(v["id"], v["nome"]))   # o nome pelo qual a cidade conhece
        ids = {v["id"] for v in atuais}
        for i in ativos:
            if i not in ids:
                atuais.append({"id": i, "nome": nome_parlamentar(nomes.get(i, f"Autor {i}")), "partido": "", "foto": "",
                               "perfil": f"{self.raiz}/Vereadores/Details?id={i}", "situacao": "fora"})
        return atuais

    def respostas(self, desde, ate):
        """Respostas ligadas a requerimentos do período; a data vem da página de cada resposta."""
        pares = [(rid, doc, t) for doc, rel in self._rel.items() if self._familia_doc.get(doc) == "requerimento"
                 for rid, t in rel if rid and eh_resposta(t)]
        faltam = sorted({rid for rid, _, _ in pares if rid not in self._data_resposta})
        datas = self._em_paralelo([(lambda r=r: ler_data_documento(self.http.html(f"{self.base}/Documentos/Details?id={r}")))
                                   for r in faltam])
        self._data_resposta.update(zip(faltam, datas))
        out, vistos = [], set()
        for rid, doc, titulo in pares:
            if (rid, doc) in vistos:
                continue
            vistos.add((rid, doc))
            out.append({"id": rid, "doc": doc, "data": self._data_resposta.get(rid), "titulo": titulo})
        print(f"  {len(out)} respostas do Executivo")
        return out

    def vetos(self, desde, ate):
        if not self.tipo_veto:
            return None
        listas = self._em_paralelo([(lambda a=a, b=b: self._paginas(self.tipo_veto, a, b)) for a, b in _por_ano(desde, ate)])
        out, vistos = [], set()
        for it in (i for l in listas for i in l):
            if it["id"] in vistos:
                continue
            vistos.add(it["id"])
            c = it["campos"]
            assunto = c.get("Assunto", "")
            tipo = "Total" if re.search(r"veto total", sem_acento(assunto)) else "Parcial" if re.search(r"veto parcial", sem_acento(assunto)) else ""
            alvo = it["relacionados"][0] if it["relacionados"] else (None, "")
            out.append({
                "id": it["id"], "titulo": it["titulo"], "data": de_br(c.get("Data")), "tipo": tipo,
                "alvo": alvo[1], "alvo_id": alvo[0], "assunto": assunto, "obs": c.get("Observações", ""),
                "situacao": c.get("Situação", ""), "url": f"{self.base}/Documentos/Details?id={it['id']}",
            })
        print(f"  {len(out)} vetos")
        return out

    def sessoes(self, desde, ate, conhecidas=None, vereadores=()):
        self.avisos["presenca"] = ("Esta versão do sistema da câmara não publica a lista de presença das sessões "
                                   "em um formato que dê para ler automaticamente.")
        return None
