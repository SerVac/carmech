"""Agent tools backed by vehicle-bound services and the authoritative KB API."""

from . import clients, kb_client, scoring, store, vehicles, verify
from .gate import Gate


def _schema(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties, "required": required},
    }}


SCHEMAS = {
    "get_diagnosis": _schema(
        "get_diagnosis", "Return the diagnosis for the bound vehicle check.",
        {"vehicle_id": {"type": "string"}, "session_id": {"type": "string"}},
        ["vehicle_id", "session_id"],
    ),
    "search_manual": _schema(
        "search_manual", "Search the applicable vehicle manual. Search terms should use manual terminology.",
        {"query": {"type": "string", "description": "Search text"}}, ["query"],
    ),
    "mechanic_kb_quote": _schema(
        "mechanic_kb_quote", "Verify an exact excerpt against current manual evidence before citing it.",
        {
            "engine_model": {"type": "string"},
            "evidence_id": {"type": "string"}, "manual": {"type": "string"},
            "pdf_page": {"type": "integer"}, "text": {"type": "string"},
            "fragment_id": {"type": "string"}, "node": {"type": "string"},
            "row_label": {"type": "string"}, "column_header": {"type": "string"},
            "modification": {"type": "string"},
        }, ["engine_model", "evidence_id", "manual", "pdf_page", "text"],
    ),
    "create_ticket": _schema(
        "create_ticket", "Prepare a repair ticket draft for mechanic confirmation. It is not sent.",
        {
            "conclusion": {"type": "string"},
            "operations": {"type": "array", "items": {"type": "string"}},
            "spare_parts": {"type": "array", "items": {"type": "string"}},
            "references": {"type": "array", "items": {"type": "object", "properties": {
                "engine_model": {"type": "string"}, "evidence_id": {"type": "string"}, "manual": {"type": "string"},
                "pdf_page": {"type": "integer"}, "text": {"type": "string"},
                "fragment_id": {"type": "string"}, "node": {"type": "string"},
                "row_label": {"type": "string"}, "column_header": {"type": "string"},
                "modification": {"type": "string"},
            }, "required": ["engine_model", "evidence_id", "manual", "pdf_page", "text"]}},
        }, ["conclusion", "operations", "references"],
    ),
}


def _validate_arguments(schema: dict, arguments: dict) -> str | None:
    """Small JSON-schema subset validator for the toolbox's fixed input schemas."""
    expected_types = {"string": str, "integer": int, "object": dict, "array": list}

    def validate_object(object_schema: dict, value: dict, path: str) -> str | None:
        properties = object_schema.get("properties", {})
        if set(value) - set(properties):
            return f"unexpected argument in {path}"
        if set(object_schema.get("required", ())) - set(value):
            return f"missing required argument in {path}"
        for key, item in value.items():
            prop = properties[key]
            kind = prop.get("type")
            expected = expected_types.get(kind)
            if expected is not None and (not isinstance(item, expected)
                                         or (expected is int and isinstance(item, bool))):
                location = key if path == "arguments" else f"{path}.{key}"
                return f"invalid type for {location}"
            if kind == "object":
                error = validate_object(prop, item, f"{path}.{key}")
                if error:
                    return error
            elif kind == "array":
                item_schema = prop.get("items", {})
                item_type = expected_types.get(item_schema.get("type"))
                for index, entry in enumerate(item):
                    if item_type is not None and (not isinstance(entry, item_type)
                                                  or (item_type is int and isinstance(entry, bool))):
                        return f"invalid item type for {path}.{key}"
                    if item_schema.get("type") == "object":
                        error = validate_object(item_schema, entry, f"{path}.{key}[{index}]")
                        if error:
                            return error
        return None

    return validate_object(schema, arguments, "arguments")


class Toolbox:
    def __init__(self, vehicle_id: str, session_id: str, gate: Gate):
        self.vehicle_id = vehicle_id
        self.session_id = session_id
        self.gate = gate
        self.engine_model = vehicles.engine_of(vehicle_id)
        self.evidence: dict[str, dict] = {}
        self.corpus_version: str | None = None
        self.draft: dict | None = None
        self.searches_used = 0
        self.result: dict | None = None
        # Verified source excerpts produced during this request only.
        self.confirmed_quotes: list[dict] = []

    def schemas(self) -> list[dict]:
        return [SCHEMAS[name] for name in self.gate.allowed]

    def call(self, name: str, args: dict) -> dict:
        if not isinstance(args, dict):
            return {"error": "bad_arguments"}
        if name not in self.gate.allowed:
            self._log_call(name, args, False)
            return {"error": "not_allowed"}
        schema = SCHEMAS.get(name)
        if schema is None:
            self._log_call(name, args, False)
            return {"error": "unknown_tool"}
        validation_error = _validate_arguments(schema["function"]["parameters"], args)
        if validation_error:
            self._log_call(name, args, False)
            return {"error": "bad_arguments", "detail": validation_error}
        try:
            # Dispatch only registered tools; caller-controlled names never form attributes.
            out = getattr(self, f"_{name}")(**args)
        except (ConnectionError, TimeoutError):
            out = {"error": "knowledge_base_unavailable"}
        except RuntimeError as exc:
            out = {"error": "knowledge_base_error", "detail": str(exc)}
        except Exception:
            # A faulty backend or implementation must not terminate the MCP request.
            out = {"error": "tool_failed"}
        ok = isinstance(out, dict) and "error" not in out and out.get("status") != "rejected"
        self._log_call(name, args, ok)
        return out

    def _log_call(self, name: str, args: dict, ok: bool) -> None:
        try:
            store.log_call(self.session_id, name, args, ok)
        except Exception:
            # Logging is diagnostic; it must not make a tool result disappear.
            pass

    def _get_diagnosis(self, vehicle_id: str, session_id: str) -> dict:
        if vehicle_id != self.vehicle_id or session_id != self.session_id:
            return {"error": "not_found"}
        try:
            result = clients.diagnose(vehicle_id, session_id)
        except LookupError:
            return {"error": "not_found"}
        self.result = result
        return result

    def _search_manual(self, query: str) -> dict:
        if self.searches_used >= self.gate.searches:
            return {"error": "budget_exhausted"}
        self.searches_used += 1
        try:
            result = kb_client.search(self.engine_model, query, limit=4)
        except (ConnectionError, TimeoutError):
            return {"error": "knowledge_base_unavailable"}
        except RuntimeError as exc:
            if "unknown_engine_model" in str(exc):
                return {"error": "unknown_engine_model"}
            return {"error": "knowledge_base_error", "detail": str(exc)}
        version = result.get("corpus_version")
        if self.corpus_version is not None and version != self.corpus_version:
            self.evidence.clear()
            store.clear_evidence(self.vehicle_id, self.session_id)
        self.corpus_version = version
        pages = []
        for item in result.get("pages", []):
            evidence_id = item["evidence_id"]
            evidence = {"manual": item["manual"], "pdf_page": item["pdf_page"],
                        "corpus_version": version}
            self.evidence[evidence_id] = evidence
            if version is not None:
                store.save_evidence(self.vehicle_id, self.session_id,
                                    evidence_id, evidence, version)
            fragments = item.get("matched_fragments", [])
            text = "\n".join(fragment.get("text", "") for fragment in fragments)
            if not text:
                text = item.get("excerpt", "")
            page = {"evidence_id": evidence_id, "manual": item["manual"],
                    "pdf_page": item["pdf_page"], "page": item["pdf_page"],
                    "text": text[:1600], "matched_fragments": fragments,
                    "has_continuation": bool(item.get("has_continuation"))}
            if item.get("continuation_of"):
                page["continuation_of"] = item["continuation_of"]
            pages.append(page)
        if not pages:
            return {"pages": [], "no_hit": True, "engine_model": self.engine_model,
                    "corpus_version": version,
                    "retrieval": result.get("retrieval"),
                    "reranked": result.get("reranked", False),
                    "note": "No applicable manual passage was found."}
        return {"pages": pages, "no_hit": False, "engine_model": self.engine_model,
                "corpus_version": version,
                "retrieval": result.get("retrieval"), "reranked": result.get("reranked", False)}

    def _mechanic_kb_quote(self, engine_model: str, evidence_id: str, manual: str, pdf_page: int,
                           text: str, fragment_id: str | None = None,
                           node: str | None = None, row_label: str | None = None,
                           column_header: str | None = None,
                           modification: str | None = None) -> dict:
        if engine_model != self.engine_model:
            return {"quote_supported": False, "normative_confirmed": False,
                    "reason": "engine_model_mismatch"}
        reference = {"engine_model": engine_model, "evidence_id": evidence_id, "manual": manual, "pdf_page": pdf_page,
                     "text": text}
        for field, value in (("fragment_id", fragment_id), ("node", node),
                             ("row_label", row_label), ("column_header", column_header),
                             ("modification", modification)):
            if value is not None:
                reference[field] = value
        try:
            result = verify.verify_reference(reference, self.evidence, self.engine_model)
        except (ConnectionError, TimeoutError):
            return {"error": "knowledge_base_unavailable", "quote_supported": False}
        except RuntimeError as exc:
            if "unknown_engine_model" in str(exc):
                return {"error": "unknown_engine_model", "quote_supported": False}
            return {"error": "knowledge_base_error", "detail": str(exc), "quote_supported": False}
        if result.get("quote_supported") is True:
            self._remember_quote(evidence_id, text, manual, pdf_page,
                                 result.get("normative_confirmed") is True)
        return result

    def _remember_quote(self, evidence_id: str, text: str, manual: str, pdf_page: int,
                        normative_confirmed: bool) -> None:
        """Подтверждённая выдержка: один формат для mechanic_kb_quote и create_ticket."""
        for quote in self.confirmed_quotes:
            if (quote.get("evidence_id"), quote.get("text"), quote.get("pdf_page")) == (
                    evidence_id, text, pdf_page):
                return
        self.confirmed_quotes.append({
            "text": text,
            "manual": manual,
            "pdf_page": pdf_page,
            "evidence_id": evidence_id,
            "normative_confirmed": normative_confirmed,
            "quote_supported": True,
        })

    def _create_ticket(self, conclusion: str, operations: list[str], references: list[dict],
                       spare_parts: list[str] | None = None, **_ignored) -> dict:
        draft = {
            "vehicle_id": self.vehicle_id, "session_id": self.session_id,
            "anomaly_type": (self.result or {}).get("anomaly_type"),
            "conclusion": conclusion, "urgency": scoring.urgency(self.result or {}),
            "operations": operations, "spare_parts": spare_parts or [],
            "references": references,
            "corpus_version": self.corpus_version,
            "evidence": self.evidence,
        }
        found = verify.problems(draft, self.evidence, self.engine_model)
        if found:
            return {"status": "rejected", "problems": found}
        self.draft = draft
        store.save_draft(self.vehicle_id, self.session_id, draft)
        # Ссылки заявки проверены так же, как в mechanic_kb_quote: без записи в
        # confirmed_quotes sanitize_answer вырежет уже подтверждённые выдержки из ответа.
        for reference in references:
            try:
                result = verify.verify_reference(reference, self.evidence, self.engine_model)
            except (ConnectionError, TimeoutError, RuntimeError):
                continue
            if result.get("quote_supported") is True:
                self._remember_quote(reference.get("evidence_id"), reference.get("text", ""),
                                     reference.get("manual"), reference.get("pdf_page"),
                                     result.get("normative_confirmed") is True)
        return {"status": "pending_confirmation", "draft": draft}
