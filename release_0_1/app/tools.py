"""Три инструмента агента. Двигатель, приоритет и отправка — на стороне кода."""

from . import clients, scoring, store, vehicles, verify
from .gate import Gate
from .kb.index import PageIndex

SCHEMAS = {
    "get_diagnosis": {
        "type": "function",
        "function": {
            "name": "get_diagnosis",
            "description": "Результат акустической проверки двигателя по машине и проверке.",
            "parameters": {
                "type": "object",
                "properties": {
                    "vehicle_id": {"type": "string"},
                    "session_id": {"type": "string"},
                },
                "required": ["vehicle_id", "session_id"],
            },
        },
    },
    "search_manual": {
        "type": "function",
        "function": {
            "name": "search_manual",
            "description": (
                "Поиск по руководству двигателя этой машины. Формулируй запрос терминами "
                "руководства: названия узлов, деталей, признаков. Возвращает страницы PDF."
            ),
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "поисковая строка"}},
                "required": ["query"],
            },
        },
    },
    "create_ticket": {
        "type": "function",
        "function": {
            "name": "create_ticket",
            "description": (
                "Собрать черновик заявки на дефектовку. Заявка не отправляется: механик "
                "подтверждает её отдельно. Приоритет назначает система, присланное поле "
                "urgency игнорируется."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "conclusion": {"type": "string"},
                    "operations": {"type": "array", "items": {"type": "string"}},
                    "spare_parts": {"type": "array", "items": {"type": "string"}},
                    "references": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "manual": {"type": "string"},
                                "pdf_page": {"type": "integer"},
                            },
                            "required": ["manual", "pdf_page"],
                        },
                    },
                },
                "required": ["conclusion", "operations", "references"],
            },
        },
    },
}


class Toolbox:
    def __init__(self, vehicle_id: str, session_id: str, gate: Gate, index: PageIndex | None = None):
        self.vehicle_id = vehicle_id
        self.session_id = session_id
        self.gate = gate
        self.index = index
        self.served: set[tuple[str, int]] = set()
        self.draft: dict | None = None
        self.searches_used = 0
        self.result: dict | None = None
        self._manuals = vehicles.manuals_of(vehicle_id)

    def schemas(self) -> list[dict]:
        return [SCHEMAS[name] for name in self.gate.allowed]

    def call(self, name: str, args: dict) -> dict:
        if name not in self.gate.allowed:
            store.log_call(self.session_id, name, args, False)
            return {"error": "not_allowed"}
        try:
            out = getattr(self, f"_{name}")(**(args or {}))
        except TypeError as exc:
            out = {"error": f"bad_arguments: {exc}"}
        store.log_call(self.session_id, name, args, "error" not in out)
        return out

    def _get_diagnosis(self, vehicle_id: str, session_id: str) -> dict:
        try:
            result = clients.diagnose(vehicle_id, session_id)
        except LookupError:
            return {"error": "not_found"}
        self.result = result
        return result

    def _search_manual(self, query: str) -> dict:
        if self.searches_used >= self.gate.searches:
            return {"error": "budget_exhausted"}
        if self.index is None or not self.index.has_pages(self._manuals):
            return {"error": "no_corpus"}
        self.searches_used += 1
        pages = self.index.search(query, self._manuals)
        self.served.update((p["manual"], p["page"]) for p in pages)
        if not pages:
            return {"pages": [], "note": "ничего не найдено, попробуй другие слова руководства"}
        return {"pages": [{"manual": p["manual"], "page": p["page"],
                           "text": p["text"][:1200]} for p in pages]}

    def _create_ticket(self, conclusion: str, operations: list[str],
                       references: list[dict], spare_parts: list[str] | None = None,
                       **_ignored) -> dict:
        draft = {
            "vehicle_id": self.vehicle_id,
            "session_id": self.session_id,
            "anomaly_type": (self.result or {}).get("anomaly_type"),
            "conclusion": conclusion,
            "urgency": scoring.urgency(self.result or {}),
            "operations": operations,
            "spare_parts": spare_parts or [],
            "references": references,
        }
        found = verify.problems(draft, self.served, self._manuals)
        if found:
            return {"status": "rejected", "problems": found}
        self.draft = draft
        store.save_draft(self.vehicle_id, self.session_id, draft)
        return {"status": "pending_confirmation", "draft": draft}
