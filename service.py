"""Manual Safari service. The numbers source never imports this during a scan."""

import json
from pathlib import Path
import subprocess
import time


SAFARI = Path(__file__).with_name("safari.js")
BATCH_SIZE = 100


def safari(action, payload):
    result = subprocess.run(
        ["/usr/bin/osascript", "-l", "JavaScript", str(SAFARI), action],
        input=json.dumps(payload, ensure_ascii=False), capture_output=True, text=True,
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "Служба Safari завершилась с ошибкой.")
    return json.loads(result.stdout)


def refresh(apps, prepare, save):
    if not apps:
        safari("message", "В ASO Jet нет приложений с числовым App Store ID.")
        return
    selection = safari("choose", apps)
    if selection is None:
        return
    app = next(app for app in apps if app["id"] == selection["id"])
    results = []
    for country in selection["countries"]:
        if country not in app["countries"]:
            raise ValueError("Выбранная страна отсутствует у приложения.")
        request = prepare(app["id"], country)
        terms = request["keywords"]
        if not terms:
            results.append(f"{country} — нет ключей для обновления.")
            continue
        received = 0
        processed = 0
        for offset in range(0, len(terms), BATCH_SIZE):
            batch = {**request, "keywords": terms[offset:offset + BATCH_SIZE], "checked_at": int(time.time())}
            try:
                reply = safari("fetch", batch)
                received += save({"request": batch, **reply})
                processed += len(batch["keywords"])
            except (ValueError, RuntimeError) as error:
                results.append(f"{country} — сохранено {received}, обработано {processed} из {len(terms)}.")
                safari("message", "\n".join([app["name"], *results, str(error)]))
                return
        results.append(f"{country} — сохранено {received} из {len(terms)}, без числа {len(terms) - received}.")
    safari("message", "\n".join([app["name"], *results]))
