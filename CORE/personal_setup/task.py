"""Task specification and lightweight requirement analysis.

The runtime does **not** run an LLM here.  Requirement analysis is a
deterministic, explainable classifier over the task text plus optional explicit
requirements supplied by the calling agent.  An LLM-backed analyser can be
plugged in later by implementing :class:`TaskAnalyzer`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Protocol

from .util import dumps_canonical, sha256_bytes

# Keyword lexicon.  Multilingual by design (English + Portuguese), because the
# agent calling the runtime may describe a task in either language.
CAPABILITY_LEXICON: dict[str, list[str]] = {
    "copywriting": ["copy", "copywriting", "texto", "anúncio", "anuncio", "redação", "redacao", "headline"],
    "advertising": ["ads", "anúncio", "anuncio", "campanha", "campaign", "advertising", "mídia paga", "paid media"],
    "market-research": ["pesquisa de mercado", "market research", "público", "publico", "concorrência", "concorrencia", "audience"],
    "content-strategy": ["estratégia de conteúdo", "estrategia de conteudo", "content strategy", "calendário editorial"],
    "funnel-design": ["funil", "funnel", "conversão", "conversao", "jornada"],
    "seo": ["seo", "search engine", "palavras-chave", "keywords", "ranqueamento"],
    "email-marketing": ["email marketing", "e-mail", "newsletter", "sequência de emails"],
    "code-generation": ["implementar", "implement", "desenvolver código", "desenvolver codigo", "code", "feature"],
    "debugging": ["bug", "erro", "error", "corrigir", "fix", "debug", "falha", "traceback", "stack trace"],
    "code-review": ["revisão de código", "revisao de codigo", "code review", "review"],
    "testing": ["teste", "test", "cobertura", "coverage", "pytest"],
    "refactoring": ["refator", "refactor", "arquitetura de código", "cleanup"],
    "web-search": ["pesquisar", "research", "buscar na web", "web search", "fontes", "sources", "search"],
    "data-analysis": ["análise de dados", "analise de dados", "data analysis", "dashboard", "métricas", "metricas"],
    "image-generation": ["imagem", "image", "logo", "ilustração", "ilustracao"],
    "api-integration": ["api", "integração", "integracao", "webhook", "endpoint"],
    "documentation": ["documentação", "documentacao", "documentation", "readme", "manual"],
    "planning": ["planejar", "planejamento", "plan", "roadmap", "cronograma"],
    "security-review": ["segurança", "seguranca", "security", "vulnerabilidade", "pentest"],
    "security-testing": ["pentest", "penetration test", "vulnerabilidade", "vulnerability", "exploit", "security assessment", "segurança ofensiva", "seguranca ofensiva"],
    "visual-design": ["design", "design visual", "ux", "ui", "interface", "layout", "tipografia", "identidade visual", "wireframe", "protótipo", "prototipo"],
    "screenwriting": ["roteiro", "roteirista", "screenplay", "screenwriter", "roteiro de série", "roteiro de serie", "personagem", "roteirização", "roteirizacao"],
    "product-management": ["produto", "product", "backlog", "priorização"],
    "pricing": ["preço", "preco", "pricing", "precificação"],
    "launch": ["lançamento", "lancamento", "launch", "go-to-market"],
    "sales": ["vendas", "sales", "proposta comercial", "pitch"],
    "branding": ["marca", "branding", "posicionamento", "brand"],
    "video-script": ["roteiro", "script de vídeo", "video", "vídeo"],
}

CATEGORY_LEXICON: dict[str, list[str]] = {
    "marketing": [
        "marketing", "campanha", "campaign", "anúncio", "anuncio", "ads", "copy",
        "copywriting", "audiência", "audiencia", "funil", "funnel", "marca", "branding",
        "lançamento", "lancamento", "público-alvo", "publico-alvo", "conteúdo", "conteudo",
    ],
    "engineering": [
        "código", "codigo", "code", "bug", "erro de código", "software", "programa",
        "refatorar", "refactor", "implementar", "deploy", "teste", "test", "api",
        "backend", "frontend", "debug", "traceback", "repository", "repositório",
    ],
    "research": ["pesquisa", "research", "estudo", "fontes", "sources", "investigar"],
    "business": ["negócio", "negocio", "empresa", "business", "finanças", "financeiro"],
    "ops": ["operação", "operacao", "infra", "devops", "monitoramento"],
    "security": ["segurança", "seguranca", "security", "vulnerabilidade", "pentest", "vulnerability", "exploit"],
    "design": ["design", "ux", "ui", "interface", "layout", "identidade visual", "wireframe", "protótipo", "prototipo", "tipografia", "estética", "estetica"],
    "entertainment": ["roteiro", "roteirista", "série", "serie", "episódio", "episodio", "storytelling", "narrativa", "entretenimento", "roteirização", "roteirizacao"],
    "generic": [],
}

INTENT_LEXICON: dict[str, list[str]] = {
    "create": ["criar", "create", "desenvolver", "develop", "escrever", "write", "gerar", "generate", "montar", "produzir"],
    "analyze": ["analisar", "analyze", "avaliar", "evaluate", "investigar", "investigate", "pesquisar", "research", "analisa"],
    "fix": ["corrigir", "fix", "consertar", "reparar", "resolver erro", "solve", "corrija", "conserte"],
    "review": ["revisar", "review", "auditar", "audit", "validar", "validate"],
    "plan": ["planejar", "plan", "organizar", "organize", "estruturar", "strategy", "estratégia"],
    "execute": ["executar", "execute", "rodar", "run", "aplicar", "apply"],
    "explain": ["explicar", "explain", "documentar", "document", "descrever"],
}

STOPWORDS = {
    # pt
    "para", "uma", "um", "de", "da", "do", "das", "dos", "com", "sem", "por", "que", "e", "o", "a",
    "os", "as", "em", "no", "na", "nos", "nas", "ao", "aos", "se", "ou", "como", "mais", "muito",
    "sobre", "esse", "essa", "este", "esta", "isso", "aquilo", "ser", "são", "sao", "foi", "é",
    # en
    "the", "a", "an", "of", "to", "for", "and", "or", "in", "on", "with", "without", "by", "is",
    "are", "be", "this", "that", "these", "those", "it", "its", "as", "at", "from", "into", "we",
    "you", "i", "they", "he", "she", "my", "our", "your", "their", "can", "will", "should", "must",
}

WORD_RE = re.compile("[a-zà-ÿ0-9][a-zà-ÿ0-9_-]*", re.IGNORECASE)


@dataclass
class TaskSpec:
    text: str
    task_id: str = ""
    intents: list[str] = field(default_factory=list)
    categories: list[str] = field(default_factory=list)
    capabilities: list[str] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)
    language: str = "unknown"
    explicit: dict[str, Any] = field(default_factory=dict)
    signals: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "text": self.text,
            "intents": self.intents,
            "categories": self.categories,
            "capabilities": self.capabilities,
            "keywords": self.keywords,
            "language": self.language,
            "explicit": self.explicit,
        }


class TaskAnalyzer(Protocol):  # pragma: no cover - structural typing
    def analyze(self, text: str, explicit: dict[str, Any] | None = None) -> TaskSpec: ...


class HeuristicTaskAnalyzer:
    """Deterministic keyword/intent classifier.  No model, no network."""

    def __init__(self, lexicon: dict[str, list[str]] | None = None):
        self.capability_lexicon = lexicon or CAPABILITY_LEXICON

    def analyze(self, text: str, explicit: dict[str, Any] | None = None) -> TaskSpec:
        explicit = explicit or {}
        lowered = text.lower()
        tokens = [t.lower() for t in WORD_RE.findall(lowered)]
        content_tokens = [t for t in tokens if len(t) > 2 and t not in STOPWORDS]

        capabilities = sorted(
            {
                cap
                for cap, terms in self.capability_lexicon.items()
                if any(_term_hit(lowered, tokens, term) for term in terms)
            }
        )
        categories = sorted(
            {
                cat
                for cat, terms in CATEGORY_LEXICON.items()
                if cat != "generic" and any(_term_hit(lowered, tokens, term) for term in terms)
            }
        )
        intents = sorted(
            {
                intent
                for intent, terms in INTENT_LEXICON.items()
                if any(_term_hit(lowered, tokens, term) for term in terms)
            }
        )
        language = _detect_language(tokens)

        # Explicit requirements override/append.  They come from the calling agent,
        # which may know more than the raw text.
        capabilities = sorted(set(capabilities) | set(explicit.get("capabilities", []) or []))
        categories = sorted(set(categories) | set(explicit.get("categories", []) or []))
        intents = sorted(set(intents) | set(explicit.get("intents", []) or []))
        keywords = list(explicit.get("keywords", []) or []) or content_tokens[:12]

        spec = TaskSpec(
            text=text,
            intents=intents,
            categories=categories,
            capabilities=capabilities,
            keywords=keywords,
            language=language,
            explicit=explicit,
        )
        spec.task_id = "task." + sha256_bytes(
            dumps_canonical(
                {
                    "text": text,  # text normalised by the sanitizer before hashing happens
                    "explicit": explicit,
                }
            ).encode("utf-8")
        )[:12]
        spec.signals = {
            "tokens": len(tokens),
            "content_tokens": len(content_tokens),
            "lexicon_hits": {c: True for c in capabilities},
        }
        return spec


def _term_hit(lowered_text: str, tokens: list[str], term: str) -> bool:
    """Prefix match with a 2-character slack.

    The slack covers inflection: Portuguese "desenvolva"/"desenvolver" and
    "corrija"/"corrigir" share a stem but differ inside the term.  Matching is
    still anchored at the start of a token, so "ads" does not match "adsl".
    """
    term = term.lower()
    if " " in term or "-" in term:
        return term in lowered_text
    if len(term) <= 3:
        return term in tokens
    for tok in tokens:
        if tok.startswith(term):
            return True
        common = 0
        for a, b in zip(tok, term):
            if a != b:
                break
            common += 1
        if common >= len(term) - 2 and common >= 4:
            return True
    return False


def _detect_language(tokens: list[str]) -> str:
    pt_markers = {"de", "para", "uma", "não", "nao", "com", "código", "campanha", "anúncio", "desenvolva"}
    en_markers = {"the", "a", "for", "with", "develop", "campaign", "ads", "code", "fix"}
    pt = sum(1 for t in tokens if t in pt_markers)
    en = sum(1 for t in tokens if t in en_markers)
    if pt > en:
        return "pt"
    if en > pt:
        return "en"
    return "unknown"


def default_analyzer() -> HeuristicTaskAnalyzer:
    return HeuristicTaskAnalyzer()
