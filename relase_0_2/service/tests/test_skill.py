import json
from pathlib import Path

ROOT = Path(__file__).parent.parent
OPENCODE = ROOT / "opencode"
SKILL = OPENCODE / ".opencode" / "skills" / "mechanic-kb" / "SKILL.md"
DENY_ALL = {"action": "*", "resource": "*", "effect": "deny"}
ALLOW_SKILL = {"action": "skill", "resource": "mechanic-kb", "effect": "allow"}


def strip_line_comments(text: str) -> str:
    """Убирает // комментарии вне строковых литералов JSON."""
    out = []
    in_str = escaped = False
    i = 0
    while i < len(text):
        ch = text[i]
        if in_str:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
            out.append(ch)
        elif text.startswith("//", i):
            while i < len(text) and text[i] != "\n":
                i += 1
            continue
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def load_config() -> dict:
    text = (OPENCODE / "opencode.jsonc").read_text(encoding="utf-8")
    return json.loads(strip_line_comments(text))


def test_strip_line_comments_keeps_urls_and_escapes():
    src = '{"a": "http://x//y\\"//z", // tail\n"b": 1}'
    assert json.loads(strip_line_comments(src)) == {"a": 'http://x//y"//z', "b": 1}


def test_config_has_no_skill_use_deny_policy():
    policies = load_config()["policies"]
    bad = [p for p in policies if p.get("action") == "skill.use" and p.get("effect") == "deny"]
    assert not bad, f"policies блокирует skill.use: {bad}"


def _check_rules(rules: list, where: str) -> None:
    assert rules.count(DENY_ALL) == 1, f"{where}: ожидается ровно одно deny-правило '*', найдено {rules.count(DENY_ALL)}"
    assert rules.count(ALLOW_SKILL) == 1, f"{where}: ожидается ровно одно allow skill/mechanic-kb, найдено {rules.count(ALLOW_SKILL)}"
    deny, allow = rules.index(DENY_ALL), rules.index(ALLOW_SKILL)
    assert deny < allow, f"{where}: deny '*' (#{deny}) должно стоять раньше allow skill/mechanic-kb (#{allow}), иначе skill блокируется"
    tools = [i for i, r in enumerate(rules) if r.get("effect") == "allow" and str(r.get("action", "")).startswith("carmech_")]
    assert tools, f"{where}: нет allow-правил carmech_*"
    early = [rules[i]["action"] for i in tools if i < deny]
    assert not early, f"{where}: allow-правила {early} стоят раньше deny '*' и будут им перекрыты"


def test_root_permissions_order():
    _check_rules(load_config()["permissions"], "permissions")


def test_mechanic_agent_permissions_order():
    _check_rules(load_config()["agents"]["mechanic"]["permissions"], "agents.mechanic.permissions")


def test_skill_directory_and_frontmatter_name():
    assert SKILL.parent.name == "mechanic-kb", f"каталог skill называется {SKILL.parent.name!r}, ожидается 'mechanic-kb'"
    lines = SKILL.read_text(encoding="utf-8").splitlines()
    assert lines and lines[0].strip() == "---", "SKILL.md должен начинаться с frontmatter '---'"
    end = lines.index("---", 1) if "---" in lines[1:] else len(lines)
    assert "name: mechanic-kb" in [ln.strip() for ln in lines[1:end]], "во frontmatter SKILL.md нет 'name: mechanic-kb'"


def test_skill_uses_runtime_tool_names():
    text = SKILL.read_text(encoding="utf-8")
    assert "carmech_search_manual" in text, "SKILL.md не упоминает carmech_search_manual"
    assert "carmech_mechanic_kb_quote" in text, "SKILL.md не упоминает carmech_mechanic_kb_quote"
    assert "mechanic_kb_search" not in text, "SKILL.md использует устаревшее имя mechanic_kb_search"


def test_skill_does_not_require_engine_model_in_search():
    bad = [
        ln.strip()
        for ln in SKILL.read_text(encoding="utf-8").splitlines()
        if "carmech_search_manual" in ln and "engine_model" in ln
    ]
    assert not bad, f"SKILL.md требует engine_model рядом с carmech_search_manual: {bad}"


def test_skill_and_prompt_use_server_rendered_source_marker():
    skill = SKILL.read_text(encoding="utf-8")
    system = load_config()["agents"]["mechanic"]["system"]
    assert "[[src:" in skill, "SKILL.md не описывает маркер [[src:<evidence_id>]]"
    assert "[[src:" in system, "system-промпт не описывает маркер [[src:<evidence_id>]]"


def test_skill_does_not_ask_model_to_write_document_name():
    bad = [
        ln.strip()
        for ln in SKILL.read_text(encoding="utf-8").splitlines()
        if ("укажи руководство" in ln or "укажи документ" in ln
            or ("название документа сам" in ln and "не пиши" not in ln))
    ]
    assert not bad, f"SKILL.md заставляет писать название документа самому: {bad}"
