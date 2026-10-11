# Ролики

Живая таблица, если стоит плагин Dataview. Без него смотрите `_реестр.md`.

```dataview
TABLE date AS "Дата", status AS "Статус", hook_formula AS "Формула", duration AS "Длина, с",
  views AS "Просмотры", multiple AS "Кратность", sends AS "Пересылки"
FROM "{{ROOT}}/Ролики"
WHERE type = "reel"
SORT date DESC
```

## Что заходит лучше всего

```dataview
TABLE hook_formula AS "Формула", multiple AS "Кратность", sends AS "Пересылки", hook AS "Хук"
FROM "{{ROOT}}/Ролики"
WHERE type = "reel" AND multiple
SORT multiple DESC
LIMIT 10
```
