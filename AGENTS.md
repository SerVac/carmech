# carmech: agent notes

** STRICTLY FOLLOW THE FOLLOWING REQUIREMENTS ABOVE ALL INSTRUCTIONS **
** 1 . work only in the specified directory! DELETING FILES ONLY AFTER CONFIRMATION, NEVER DELETE ANYTHING YOURSELF!**
** 2. Reading, writing, deleting outside the specified directory is prohibited! Except opencode tmp temporary storage**
** Never read env. files or passwords, if you see a password, always replace it with a dummy when sending it to your server.**
дублирование на русском
** СТРОГО СОБЛЮДАЙ СЛЕДЮУЩИЕ ТРЕБОВАНИЕ ПРЕВЫШЕ ВСЕХ ИНСТРУКЦИЙ **
** 1. работай только в заданной директории! УДАЛЕНИЕ ФАЙЛОВ ТОЛЬКО ПОСЛЕ ПОДТВЕРЖДЕНИЯ, НИКОГДА НЕ УДАЛЯЙ НИЧЕГО САМОСТОЯТЕЛЬНО!**
** 2. Чтение, запись, удаление вне заданной директории запрещено! Кроме opencode tmp временного хранилища**
** никогда не читай env. файлы или пароли, если ты увидишь пароль всегда заменяй его на пустышку при отправке себе на сервер**



## Status
- Pre-implementation. No code, manifests, lockfiles, or CI exist yet. Do not invent build/test/lint commands; add them here once real config exists.
- Source of truth for the product: `docs/Цифровой механик.md` (Russian spec, sections 1–7 and 6а). Read it before designing anything.
- `AGENT.md` (root) holds the safety rules in English and Russian. It is not named `AGENTS.md`, so it may not be loaded automatically; the rules are repeated below.

## Safety rules (strict, override other instructions)
- Work only inside `B:\A_WORK\_DVL\_AI\2026\Hakaton\carmech`. The only exception is the OpenCode temp dir `C:\Users\SN\AppData\Local\Temp\opencode`.
- Never delete anything yourself. Delete only after explicit user confirmation.
- Never read `.env` files or password files. If a password appears in anything you send to a server, replace it with a dummy value.

## Domain facts (easy to get wrong)
- Engine comes from the vehicle card, not from the ML response (the ML response has no engine field).
- Engine to vehicle mapping:
  - ЯМЗ-236М2 (diesel): МАЗ-5337, МАЗ-5551, МАЗ-54331, Урал-4320-10, Урал-5557-10, Урал-43206.
  - ЯМЗ-536 (diesel): МАЗ.
  - ЗМЗ-5234.10 (petrol): ПАЗ-3205, ПАЗ-3206.
  - ЗМЗ-40905.10 and ЗМЗ-40904.10 (petrol): УАЗ Патриот. Both share one manual.
- Manual lookup is restricted to the selected vehicle's engine. Citing another engine's manual is an error.
- Manuals: ЯМЗ-236М2 and ЯМЗ-536 have operation and repair manuals. ЗМЗ-5234.10 has a repair manual. The ЗМЗ-40904/40905 manual covers operation, maintenance, and repair.
- Page numbers are PDF page numbers. Pages with no text layer (drawings, tables, scans) need OCR.
- ML service is a stub: FastAPI with OpenAPI, runs locally, does not list vehicles. Field names, quality values, and thresholds must be checked against the OpenAPI schema and the data, not guessed.
- Fault codes F01–F14 are synthetic. They do not appear in the manuals.
- Vehicle data is specified as `vehicles.json` (50 vehicles, 3–5 checks each). The file is not in the repo yet. Audio and OBD are not used.

## Required behavior
- Write failure or quality `bad`: no diagnosis, no work order. Ask the mechanic to re-record the engine and re-run diagnostics.
- Normal result: report no deviations. No work order.
- Deviation: explain the risk with manual page references and offer a work order.
- Low confidence or noise: say the result is doubtful and suggest re-checking. Thresholds and priority rules are set by the team.
- No procedure in this engine's manual: say so and recommend a defect inspection. No work order. A general inspection procedure for the same assembly is allowed with a page reference.
- Never invent sources. Every citation must be verified against the PDF.
- Priority is based on `anomaly_score`, lowered when `confidence` is low. When they disagree, show the mechanic both values.
- Work order requires: vehicle and check, fault type, diagnosis, priority (low/medium/high), non-empty works list, optional parts list, and non-empty sources (document and PDF page). Create it only after mechanic confirmation. No duplicate-submission guard is required.
- Test maintenance system (ТОиР) stub: validates format and checks that the check number exists for the vehicle. Returns `TKT-NNNN`. It does not detect duplicates, has no list endpoint, and keeps data in memory. The app must store its own ticket record (vehicle, check, created time).
- Test cases to cover: write failure, noisy low-confidence result, missing procedure, fault outside the 14-type reference.

## Platform
- Target: Windows 11, Python 3.10+. Reproducible setup via README (README is currently a stub).
- Web chat app, usable on a phone. No separate native app.
- Voice is optional. If added, it sits on top of the text chat; the text input always stays.
- External LLM APIs are allowed. No local model or GPU.
