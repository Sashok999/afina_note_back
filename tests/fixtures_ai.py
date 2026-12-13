import json


def completion(prompt, data, model=None):
    if '"insufficient"' in prompt:
        raise AssertionError("Unexpected prompt")
    if "Предложи" in prompt:
        assert "фотосинтез" in data["source"].lower()
        result = {
            "title": "Фотосинтез",
            "summary": "Образование органических веществ на свету.",
            "topics": ["Хлорофилл", "Газообмен"],
            "concepts": ["Хлоропласт", "Глюкоза"],
        }
    elif "ровно 5" in prompt:
        pairs = [
            ("Что поглощает свет?", ["Хлорофилл", "Кислород", "Вода", "Глюкоза"]),
            ("Какой газ выделяется?", ["Азот", "Кислород", "Метан", "Водород"]),
            ("Где протекает процесс?", ["Ядро", "Рибосома", "Хлоропласт", "Вакуоль"]),
            (
                "Какой газ поглощается?",
                ["Азот", "Водород", "Кислород", "Углекислый газ"],
            ),
            (
                "Какой углевод образуется?",
                ["Глюкоза", "Лактоза", "Крахмал", "Целлюлоза"],
            ),
        ]
        result = {
            "questions": [
                {
                    "q": q,
                    "answer": variants[i % 4],
                    "wrong": [v for j, v in enumerate(variants) if j != i % 4],
                    "why": "По тексту — " + variants[i % 4],
                    "topic": i % 2,
                }
                for i, (q, variants) in enumerate(pairs)
            ]
        }
    elif "Отве" in prompt:
        result = {
            "sources": "Хлорофилл поглощает свет.",
            "extra": "Дополнительное пояснение.",
        }
    elif "устную" in prompt:
        result = {
            "script": [
                "Разберём роль хлорофилла при фотосинтезе.",
                "Он поглощает свет.",
                "Теперь вспомним газообмен.",
            ]
        }
    elif "Сожми" in prompt:
        result = {"summary": "Фотосинтез"}
    else:
        assert data["score"] >= 0 and "weak" in data
        result = {
            "sections": [
                {
                    "title": t,
                    "text": "Как работает фотосинтез",
                    "points": ["Свет", "Вода"],
                }
                for t in data["analysis"]["topics"]
            ]
        }
    return json.dumps(result, ensure_ascii=False)
