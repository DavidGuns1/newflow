"""Two files with which the owner reads the notes in Obsidian. They are written once and are the owner's from then on."""

from pathlib import Path

from newflow import textio
from newflow.brain import store

HOME = """\
# Память проекта

Здесь лежит всё, чему набор NEWFLOW научился в этом проекте. Заметки пишет ИИ, когда заканчивает работу, и сам берёт из них нужное.

## Таблицы

- [[Lessons.base#Активные|Активные]]: уроки и решения, которыми ИИ пользуется сейчас
- [[Lessons.base#Не закончено|Не закончено]]: где работа остановилась и что дальше
- [[Lessons.base#Помогли|Помогли]]: уроки, которые уже пригодились
- [[Lessons.base#Устаревшие|Устаревшие]]: заменены новыми, ИИ их больше не получает

Таблицы показывает сам Obsidian (функция Bases, версия 1.9 или новее). Плагины не нужны.

## Папки

Они видны слева, в списке файлов.

- `lessons/`: что сломалось, почему и что помогло
- `decisions/`: почему выбрали так, а не иначе
- `handoffs/`: где работа остановилась

Ещё есть [[log|журнал]]: одна строка на каждую законченную или отложенную работу.

## Что можно менять

- Любую заметку можно править, переименовать или дополнить своими свойствами. Не меняйте только `id`.
- Урок неверный? Поставьте в его свойствах `status` значение `outdated`, и ИИ перестанет его получать.
- Эту страницу и таблицы набор больше не перезаписывает, настраивайте их под себя.
"""

LESSONS = """\
formulas:
  lesson: 'if(ru, file.asLink(ru), file.asLink())'
  kind: 'if(type == "handoff", "пауза", if(type == "decision", "решение", if(type == "feature", "новое", "исправление")))'
properties:
  formula.lesson:
    displayName: Заметка
  formula.kind:
    displayName: Вид
  note.date:
    displayName: Дата
  note.helped:
    displayName: Помогла раз
  note.files:
    displayName: Файлы
  note.branch:
    displayName: Ветка
  note.tool:
    displayName: Где работали
  note.superseded_by:
    displayName: Чем заменена
views:
  - type: table
    name: Активные
    filters:
      and:
        - 'status == "active"'
    order:
      - formula.lesson
      - formula.kind
      - note.date
      - note.helped
      - note.files
    sort:
      - property: note.date
        direction: DESC
  - type: table
    name: Не закончено
    filters:
      or:
        - 'status == "open"'
        - 'status == "draft"'
    order:
      - formula.lesson
      - note.date
      - note.branch
      - note.tool
    sort:
      - property: note.date
        direction: DESC
  - type: table
    name: Помогли
    filters:
      and:
        - 'helped > 0'
    order:
      - formula.lesson
      - note.helped
      - formula.kind
      - note.date
    sort:
      - property: note.helped
        direction: DESC
  - type: table
    name: Устаревшие
    filters:
      and:
        - 'status == "outdated"'
    order:
      - formula.lesson
      - note.superseded_by
      - note.date
    sort:
      - property: note.date
        direction: DESC
"""


def write(root: Path) -> list[Path]:
    """The files that were missing and are there now."""
    brain = root / "brain"
    texts = {store.place(brain, "Home.md"): HOME, store.place(brain, "views", "Lessons.base"): LESSONS}
    missing = [path for path in texts if not path.exists()]
    for path in missing:
        textio.write_text(path, texts[path])
    return missing
