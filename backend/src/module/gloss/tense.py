"""Marcação de tempo verbal na glosa (ver docs/ai-and-translation.md e docs/ai-and-translation.md).

O vlibras-translator põe os verbos no infinitivo: "Eu vou/fui até o mercado" viram a mesma glosa.
Aqui, pela morfologia do spaCy, a frase ganha PASSADO ou FUTURO, **só quando não tem advérbio ou
expressão de tempo** (com ele, a glosa já marca o tempo).

Detecção só por tokens (lema, texto em minúsculas, dependência e vizinhos), sem regex sobre o texto.
"""

from typing import Any, Literal

Marker = Literal["PASSADO", "FUTURO"]

# Posição do marcador na glosa da frase: início da oração, o padrão em Libras.
# PENDENTE: confirmar com alguém fluente em Libras antes de produção.
MARKER_POSITION = 0

PAST_TENSES = frozenset({"Past", "Imp", "Pqp"})
FUTURE_TENSES = frozenset({"Fut"})

TIME_ADVERBS = frozenset(
    {"ontem", "anteontem", "hoje", "amanhã", "agora", "antes", "depois", "logo", "já", "ainda", "cedo", "daqui"}
)
TIME_NOUNS = frozenset(
    {"dia", "dias", "semana", "semanas", "mês", "meses", "ano", "anos", "fim", "noite", "tempo", "século", "década"}
)
TIME_MODIFIERS = frozenset(
    {"passado", "passada", "passados", "passadas", "próximo", "próxima", "próximos", "próximas",
     "último", "última", "últimos", "últimas", "retrasado", "retrasada"}
)
WEEKDAYS = frozenset(
    {"segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo",
     "sábados", "domingos"}
)
MONTHS = frozenset(
    {"janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
     "novembro", "dezembro"}
)


def _lower(token: Any) -> str:
    return token.text.lower()


def _next(sent: Any, token: Any) -> Any | None:
    index = token.i + 1
    return sent.doc[index] if index < sent.end else None


def has_time_expression(sent: Any) -> bool:
    for token in sent:
        word = _lower(token)
        if word in TIME_ADVERBS or word in WEEKDAYS or word in MONTHS:
            return True
        following = _next(sent, token)
        # "semana passada", "próximo mês", "ano que vem"
        if word in TIME_NOUNS:
            if any(_lower(child) in TIME_MODIFIERS for child in token.children):
                return True
            if following is not None and _lower(following) == "que":
                after = _next(sent, following)
                if after is not None and _lower(after) == "vem":
                    return True
        if word in TIME_MODIFIERS and following is not None and _lower(following) in TIME_NOUNS:
            return True
        # "há cinco anos", "há muito tempo"
        if word == "há" and following is not None:
            if following.pos_ == "NUM" or _lower(following) in TIME_NOUNS or _lower(following) == "muito":
                return True
        # "em 2020"
        if word == "em" and following is not None and following.text.isdigit() and len(following.text) == 4:
            return True
    return False


def _finite_tense(token: Any) -> str | None:
    if "Fin" not in token.morph.get("VerbForm"):
        return None
    tenses = token.morph.get("Tense")
    return tenses[0] if tenses else None


def verb_tense(sent: Any) -> Marker | None:
    """Tempo do predicado principal: ROOT, seus auxiliares e cópula ("fui" em "fui ao mercado").
    Perífrase "ir no presente + infinitivo" ("vou comprar") é futuro."""
    root = sent.root
    helpers = [child for child in root.children if child.dep_ in ("aux", "aux:pass", "cop")]

    if "Inf" in root.morph.get("VerbForm"):
        for helper in helpers:
            if helper.lemma_ == "ir" and _finite_tense(helper) == "Pres":
                return "FUTURO"

    candidates = sorted([root, *helpers], key=lambda token: token.i)
    if not any(_finite_tense(token) for token in candidates):
        # Só verbos dentro do trecho analisado (numa oração, os conj de fora são outras orações).
        candidates = [
            child for child in root.children
            if child.dep_ == "conj" and child.pos_ in ("VERB", "AUX") and sent.start <= child.i < sent.end
        ][:1]

    for token in candidates:
        tense = _finite_tense(token)
        if tense in PAST_TENSES:
            return "PASSADO"
        if tense in FUTURE_TENSES:
            return "FUTURO"
        if tense is not None:
            return None
    return None


def tense_marker(sent: Any) -> Marker | None:
    if has_time_expression(sent):
        return None
    return verb_tense(sent)


# --- Tempo por oração (docs/ai-and-translation.md, "Tempo por oração") -----------------------------

# Subordinadas ficam com a oração de cima ("disse que eu preciso"): só o verbo principal decide.
SUBORDINATE = frozenset({"ccomp", "advcl", "csubj", "acl", "acl:relcl", "xcomp"})
CLAUSE_LINKS = frozenset({"conj", "parataxis"})
HELPER_DEPS = frozenset({"aux", "aux:pass", "cop"})


def _is_finite(token: Any) -> bool:
    return "Fin" in token.morph.get("VerbForm")


def _has_finite_verb(token: Any) -> bool:
    if token.pos_ in ("VERB", "AUX") and _is_finite(token):
        return True
    return any(child.dep_ in HELPER_DEPS and _is_finite(child) for child in token.children)


def _is_clause_head(token: Any, sent: Any) -> bool:
    if token == sent.root:
        return True
    if token.dep_ in HELPER_DEPS or not _has_finite_verb(token):
        return False
    if token.dep_ not in CLAUSE_LINKS and not any(child.dep_.startswith("nsubj") for child in token.children):
        return False
    node = token
    while node != sent.root and node.head != node:
        if node.dep_ in SUBORDINATE:
            return False
        node = node.head
    return True


# Dependentes que abrem a própria oração (sujeito, cópula/auxiliar, conjunção, advérbio...).
# Não entram nmod/obl/obj: o parser às vezes pendura neles frases inteiras de outra oração.
CLAUSE_START_DEPS = frozenset(
    {"nsubj", "nsubj:pass", "expl", "cop", "aux", "aux:pass", "cc", "mark", "advmod", "case", "det", "punct"}
)


def _clause_start(head: Any) -> int:
    """Início da oração: o elemento mais à esquerda dela própria (núcleo e dependentes que a abrem)."""
    left = [child.left_edge.i for child in head.children if child.dep_ in CLAUSE_START_DEPS and child.i < head.i]
    return min([head.i, *left])


def split_clauses(sent: Any) -> list[Any]:
    """Orações coordenadas da frase, como trechos contíguos, na ordem. Uma oração só: [sent]."""
    starts = {sent.start}
    for token in sent:
        if token != sent.root and _is_clause_head(token, sent):
            starts.add(_clause_start(token))
    bounds = sorted(start for start in starts if sent.start <= start < sent.end)
    spans = [sent.doc[start:end] for start, end in zip(bounds, [*bounds[1:], sent.end], strict=True)]
    # Trecho só de pontuação (vírgula solta) não é oração.
    clauses = [span for span in spans if any(not token.is_punct for token in span)]
    return clauses or [sent]


def clause_markers(clauses: list[Any]) -> list[Marker | None]:
    """Marcador no início da oração quando o tempo MUDA em relação ao contexto da frase.

    O contexto começa no presente. Oração com advérbio de tempo não ganha marcador, mas fixa o
    contexto no tempo do verbo dela. Oração no presente nunca ganha marcador (nada é inventado)."""
    if len(clauses) == 1:
        return [tense_marker(clauses[0])]
    context: Marker | None = None
    markers: list[Marker | None] = []
    for clause in clauses:
        tense = verb_tense(clause)
        if has_time_expression(clause):
            markers.append(None)
        elif tense is not None and tense != context:
            markers.append(tense)
        else:
            markers.append(None)
        context = tense
    return markers


def clause_text(clause: Any) -> str:
    """Texto da oração sem a pontuação do começo (a vírgula que a separa da anterior)."""
    start = next((token.i for token in clause if not token.is_punct), clause.end)
    return clause.doc[start:clause.end].text


def apply_marker(tokens: list[str], marker: Marker | None) -> list[str]:
    if marker is None:
        return tokens
    return [*tokens[:MARKER_POSITION], marker, *tokens[MARKER_POSITION:]]
