"""PDF из docs/manuals → pages.json. Запуск: python -m scripts.build_kb"""

from app.config import MANUALS_DIR, PAGES_PATH
from app.kb import build

TITLES = {
    "236-3902150-Б РЭ": "236-3902150-Б РЭ",
    "236.01.01 РК": "236.01.01 РК",
    "536.3902150 РЭ": "536.3902150 РЭ",
    "536.01.02 РК": "536.01.02 РК",
    "ЗМЗ-5234.10": "Двигатели ЗМЗ-5234.10 со сцеплением. Руководство по ремонту",
    "ЗМЗ-40904.10": "Руководство по эксплуатации, техническому обслуживанию и ремонту ЗМЗ-40904.10 и ЗМЗ-40905.10",
}


def main() -> None:
    pdfs = sorted(MANUALS_DIR.glob("*.pdf"))
    if not pdfs:
        raise SystemExit(f"нет PDF в {MANUALS_DIR}")
    mapping = {}
    for path in pdfs:
        key = next((k for k in TITLES if k.replace(" ", "") in path.stem.replace(" ", "")), path.stem)
        mapping[TITLES.get(key, path.stem)] = path
    count = build.build(mapping, PAGES_PATH)
    print(f"{count} страниц → {PAGES_PATH}")


if __name__ == "__main__":
    main()
